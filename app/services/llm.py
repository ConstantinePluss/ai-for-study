"""Клиент OpenRouter: потоковые ответы, повторы, продолжение при finish_reason=length."""
import asyncio
import contextvars
import hashlib
import json
import logging
import time
import uuid
from datetime import datetime
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.config import get_config
from app.services.secret import secret_service
from app.services import usage_log
from app.services.settings import settings_service

logger = logging.getLogger(__name__)
raw_logger = logging.getLogger("llm.raw")  # отдельный файл logs/llm_raw.log, см. log_setup

current_chat: contextvars.ContextVar[str] = contextvars.ContextVar("llm_chat", default="")  # чат текущего хода, для учёта расходов
calls_logger = logging.getLogger("llm.calls")  # одна строка на вызов, файл logs/llm_calls.log

_TIMEOUT_RETRIES = 2
_AUTO_RETRIES = 3          # автоповторы всего вызова до того, как показать ошибку пользователю
_AUTO_RETRY_DELAYS = (1.0, 2.0, 4.0)
_RETRY_CODES = {"server", "rate_limit", "network", "timeout", "stall", "empty", "bad_request"}
_RETRY_DELAYS = (1.0, 2.0)  # пауза перед повтором при сетевом сбое, секунды

# Категория ошибки: кто виноват. Быстрая классификация при разборе логов (cat=... в llm_calls.log).
_CATEGORY = {
    "no_key": "config", "no_model": "config", "auth": "config", "credits": "account", "model": "config",
    "rate_limit": "provider", "server": "provider", "bad_request": "request", "too_large": "request",
    "timeout": "network", "network": "network", "stall": "network",
    "reasoning_limit": "model", "empty": "model", "not_found": "app", "bad_state": "app",
}


def category(code: str) -> str:
    return _CATEGORY.get(code, "unknown")
# Три ступени размышлений. Число токенов пользователь не задаёт: запас сверх лимита ответа нужен только затем,
# чтобы мысли не съели сам ответ (размышления входят в max_tokens). Прямого бюджета у DeepSeek нет, только effort.
_EFFORT_RESERVE = {"low": 4000, "high": 8000, "max": 32000}
_SELECTEL_EFFORT = {"low": "low", "high": "medium", "max": "xhigh"}   # Qwen на api.tf.selcloud.ru
_CONTINUE_PROMPT = "Продолжи ровно с того места, где остановился, без повторов и без вступления."


class LlmError(Exception):
    """Ошибка обращения к модели. code нужен интерфейсу, message показывается пользователю."""

    def __init__(self, code: str, message: str, recoverable: bool = True, ref: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.recoverable = recoverable
        self.ref = ref  # id вызова в llm_calls.log / llm_raw.log: по нему находится вся запись


def _error_text(body: str) -> str:
    """Текст ошибки из тела ответа (без остального содержимого)."""
    try:
        data = json.loads(body)
        err = data.get("error")
        text = err.get("message") if isinstance(err, dict) else err
        return str(text or "")[:200]
    except (ValueError, AttributeError):
        return body.strip()[:200]  # не JSON (например, страница шлюза): первые символы как есть


def _http_error(status: int, body: str) -> LlmError:
    """Технические детали (статус, тело ответа) идут только в лог, пользователю - короткий понятный текст."""
    detail = _error_text(body)
    logger.warning("LLM HTTP %d (%s): %s", status, get_config().llm.provider, detail)
    gateway = detail.lstrip().lower().startswith(("<html", "<!doctype"))  # страница шлюза вместо JSON
    if status in (401, 403):
        return LlmError("auth", "Ключ API не принят или нет доступа. Проверьте ключ в настройках.", False)
    if status == 402:
        return LlmError("credits", "На счёте провайдера недостаточно средств.", False)
    if status in (404, 410):
        return LlmError("model", "Модель не найдена. Проверьте llm.model в config.yaml.", False)
    if status in (413, 414):
        return LlmError("too_large", "Запрос слишком большой. Начните новый чат или прикрепите файл поменьше.", False)
    if status == 429:
        return LlmError("rate_limit", "Сервис сейчас перегружен. Попробуйте повторить ещё раз.")
    if status in (408, 409, 423, 424, 425) or status >= 500 or 300 <= status < 400 or (gateway and status >= 400):
        return LlmError("server", "Сервис модели временно недоступен. Попробуйте повторить ещё раз.")
    if status < 200 or status >= 600:
        return LlmError("server", "Сервис модели вернул неожиданный ответ. Попробуйте повторить ещё раз.")
    return LlmError("bad_request", "Не удалось получить ответ. Попробуйте повторить ещё раз.")  # остальные 4xx


def raw_note(text: str) -> None:
    """Пометка со стороны приложения в llm_raw.log (например, что показано пользователю после разбора)."""
    if get_config().llm.raw_log:
        raw_logger.info("[%s] %s\n", datetime.now().strftime("%H:%M:%S"), text)


def _render_messages(messages: list[dict[str, Any]]) -> str:
    """Промпт читаемым текстом. Картинки и прочие вложения не пишутся (там base64)."""
    out: list[str] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            bits = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    bits.append(str(part.get("text", "")))
                else:
                    bits.append(f"[вложение: {part.get('type', '?') if isinstance(part, dict) else '?'}]")
            content = "\n".join(bits)
        out.append(f"[{msg.get('role', '?')}]\n{content}")
    return "\n\n".join(out)


class _RawRec:
    """Запись одного обращения к модели: что ушло, что пришло как есть, чем закончилось."""

    def __init__(self, purpose: str, model: str, messages: list[dict[str, Any]]) -> None:
        self.id = uuid.uuid4().hex[:6]
        self.chat = current_chat.get()
        self.purpose = purpose or "-"
        self.model = model
        self.messages = messages
        self.t0 = time.monotonic()
        self.started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.params = ""
        self.segments: list[dict[str, Any]] = []   # по одному на HTTP-запрос (продолжения при length)
        self.events: list[str] = []                # HTTP-ошибки, битые строки потока, ошибки потока
        self.status = "ok"
        self.t_first: float | None = None          # секунд от старта до первого слова ответа
        self.t_think: float | None = None          # секунд до первой мысли (если провайдер их присылает)
        self.retries = 0
        self.stalls = 0
        self.http = 0                              # последний HTTP-статус
        self.err = ""                              # текст ошибки от провайдера (HTTP или внутри потока)
        self.fast = False
        self.thinking = False                      # размышления в этом вызове запрошены
        first = messages[0] if messages else {}
        # Отпечаток начала запроса: одинаковый sys= в соседних вызовах значит, что префикс для кеша совпадает.
        self.sys_hash = (hashlib.md5(str(first.get("content", "")).encode("utf-8")).hexdigest()[:6]
                         if first.get("role") == "system" else "-")

    def reasoning_tokens(self) -> int:
        usage: dict[str, Any] = next((seg["usage"] for seg in reversed(self.segments) if seg["usage"]), None) or {}
        return int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)

    def summary(self) -> str:
        total = time.monotonic() - self.t0
        chars = sum(len("".join(seg["text"])) for seg in self.segments)
        think = sum(len("".join(seg["reasoning"])) for seg in self.segments)
        finish = next((seg["finish"] for seg in reversed(self.segments) if seg["finish"]), "-")
        usage: dict[str, Any] = next((seg["usage"] for seg in reversed(self.segments) if seg["usage"]), None) or {}
        details = usage.get("completion_tokens_details") or {}
        pdet = usage.get("prompt_tokens_details") or {}
        cached = pdet.get("cached_tokens", usage.get("prompt_cache_hit_tokens", usage.get("cached_tokens", "-")))
        created = pdet.get("created_cache_tokens", usage.get("created_cache_tokens", "-"))
        try:
            pct = f"{100 * int(cached) // int(usage['prompt_tokens'])}%"
        except (TypeError, ValueError, KeyError, ZeroDivisionError):
            pct = "-"
        code = self.status.split(":", 1)[1] if ":" in self.status else ""
        cat = category(code) if self.status.startswith("error") else "-"
        slow = " SLOW" if total >= get_config().llm.slow_call_sec else ""
        first = f"{self.t_first:.1f}s" if self.t_first is not None else "-"
        think_at = f"{self.t_think:.1f}s" if self.t_think is not None else "-"
        field = "yes" if usage_log.has_cache_field([seg["usage"] for seg in self.segments if seg["usage"]]) else "NO"
        money = usage_log.cost(usage_log.sum_usage([seg["usage"] for seg in self.segments if seg["usage"]]))["total"]
        real = usage_log.reported_cost([seg["usage"] for seg in self.segments if seg["usage"]])
        return (f"id={self.id} purpose={self.purpose} status={self.status} cat={cat} total={total:.1f}s "
                f"ttft={first} first_thought={think_at} chars={chars} think_chars={think} finish={finish} "
                f"sys={self.sys_hash} retries={self.retries} stalls={self.stalls} http={self.http or '-'} fast={int(self.fast)} "
                f"in_tok={usage.get('prompt_tokens', '-')} out_tok={usage.get('completion_tokens', '-')} "
                f"reason_tok={details.get('reasoning_tokens', '-')} cached_tok={cached} cache_hit={pct} cache_new={created} cache_field={field} cost={money:.4f} usage_cost={'-' if real is None else real} provider={get_config().llm.provider} "
                f"model={self.model}{slow}" + (f" err={self.err!r}" if self.err else ""))

    def new_segment(self, parts: list[str]) -> dict[str, Any]:
        seg: dict[str, Any] = {"text": parts, "reasoning": [], "finish": "", "usage": None}
        self.segments.append(seg)
        return seg

    def flush(self) -> None:
        cfg = get_config().llm
        usage_log.record({"id": self.id, "chat": self.chat, "purpose": self.purpose, "model": self.model,
                          "status": self.status, "started": self.started, "requests": len(self.segments),
                          "seconds": time.monotonic() - self.t0},
                         [seg["usage"] for seg in self.segments if seg["usage"]])
        try:
            line = self.summary()
            calls_logger.warning(line) if (self.status != "ok" or " SLOW" in line) else calls_logger.info(line)
        except Exception:
            logger.exception("LLM call summary failed")
        if not cfg.raw_log:
            return
        try:
            elapsed = time.monotonic() - self.t0
            lines = [f"===== LLM CALL {self.id} | {self.started} | purpose={self.purpose} | model={self.model} "
                     f"| {elapsed:.1f}s | status={self.status} =====",
                     f"params: {self.params or '-'}"]
            if cfg.raw_log_prompt:
                lines += ["----- PROMPT -----", _render_messages(self.messages)]
            for number, seg in enumerate(self.segments, 1):
                text = "".join(seg["text"])
                head = f"----- RESPONSE (raw), часть {number}: finish={seg['finish'] or '-'} chars={len(text)}"
                if seg["usage"]:
                    head += f" usage={json.dumps(seg['usage'], ensure_ascii=False)}"
                lines += [head + " -----", text if text else "<пусто>"]
                thought = "".join(seg["reasoning"])
                if thought and cfg.raw_log_reasoning:
                    lines += [f"----- REASONING, часть {number}, chars={len(thought)} -----", thought]
            if self.events:
                lines += ["----- EVENTS -----", *self.events]
            lines.append(f"===== END {self.id} =====\n")
            raw_logger.info("\n".join(lines))
        except Exception:  # лог не должен ломать ответ
            logger.exception("Raw LLM log write failed")


class _Stall(httpx.ReadTimeout):
    """Поток открыт, но текст ответа не идёт слишком долго (не сетевой обрыв, а зависание/долгие мысли)."""


class LlmService:
    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._use_max_completion = False  # модель не принимает max_tokens
        self._no_temperature = False      # модель не принимает temperature
        self._no_reasoning = False        # провайдер не принимает параметр reasoning (OpenRouter)
        self._no_template = False         # Selectel не принимает chat_template_kwargs
        self._no_effort = False           # Selectel не принимает reasoning_effort
        self._no_usage_opt = False        # провайдер не принимает stream_options (статистика токенов и кеша)
        self._boost = 1                   # множитель запаса на размышления; растёт только если размышления включил пользователь

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = get_config().llm.request_timeout_sec
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0))
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _payload(self, messages: list[dict[str, Any]], max_tokens: int, fast: bool = False) -> dict[str, Any]:
        """fast=True: размышления выключены принудительно (план, название, конспект, правка плана).

        Для ответов размышления включаются настройкой пользователя (галочка и три ступени глубины в UI, по умолчанию
        из config.yaml: выключены). Бюджет размышлений добавляется к лимиту ответа, чтобы не съедать его."""
        cfg = get_config().llm
        payload: dict[str, Any] = {"model": cfg.active_model, "messages": messages, "stream": True}
        cloud = cfg.provider == "cloudflare"
        think = not fast and settings_service.reasoning_enabled()
        effort = settings_service.reasoning_effort()
        budget = _EFFORT_RESERVE[effort] if think else 0
        aig = cfg.provider == "selectel_aig"
        if cfg.limits_enabled:
            payload["max_completion_tokens" if self._use_max_completion else "max_tokens"] = (
                max_tokens + budget * self._boost)
        if not self._no_temperature:
            payload["temperature"] = cfg.temperature
        if cloud:
            return payload
        if not self._no_usage_opt:
            # Без этого потоковый ответ приходит без usage: нет ни in_tok, ни cached_tok в llm_calls.log.
            payload["stream_options"] = {"include_usage": True}
        if cfg.provider == "selectel":
            # Qwen3.8: enable_thinking в chat_template_kwargs, плюс reasoning_effort верхнего уровня:
            # "none" выключает размышления, low | medium | xhigh задают глубину.
            if not self._no_template:
                payload["chat_template_kwargs"] = {"enable_thinking": bool(think)}
            if not self._no_effort:
                payload["reasoning_effort"] = _SELECTEL_EFFORT[effort] if think else "none"
        elif aig:
            # AI-роутер Selectel (DeepSeek): выключение {"reasoning": {"enabled": false}}; включение через
            # reasoning_effort (low | high | max, xhigh у DeepSeek сливается с high, поэтому верхняя ступень max).
            if think and not self._no_effort:
                payload["reasoning_effort"] = effort
            elif not self._no_reasoning:
                payload["reasoning"] = {"enabled": True, "effort": effort} if think else {"enabled": False}
        elif not self._no_reasoning:
            payload["reasoning"] = {"max_tokens": budget} if think else {"enabled": False}
        return payload

    def _adapt(self, body: str, payload: dict[str, Any]) -> bool:
        """Подстраивает параметры под модель по тексту ошибки 400. True, если что-то изменилось.

        Каждый параметр размышления отключается отдельно: отвергнутый один не убирает остальные."""
        text = body.lower()
        changed = False
        if "max_completion_tokens" in text and not self._use_max_completion:
            self._use_max_completion = changed = True
        if "temperature" in text and not self._no_temperature:
            self._no_temperature = changed = True
        if any(k in text for k in ("stream_options", "include_usage")) and not self._no_usage_opt:
            self._no_usage_opt = changed = True
        if "reasoning_effort" in text:
            if not self._no_effort:
                self._no_effort = changed = True
        elif any(k in text for k in ("chat_template", "enable_thinking")):
            if not self._no_template:
                self._no_template = changed = True
        elif "reasoning" in text and not self._no_reasoning:
            self._no_reasoning = changed = True
        if not changed and payload.get("reasoning_effort") == "none" and not self._no_effort:
            self._no_effort = changed = True   # 400 без названия параметра: снимаем самый новый из отправленных
        if changed:
            logger.info("LLM params adapted: max_completion=%s no_temperature=%s no_reasoning=%s no_template=%s "
                        "no_effort=%s no_usage_opt=%s ", self._use_max_completion, self._no_temperature,
                        self._no_reasoning, self._no_template, self._no_effort, self._no_usage_opt)
        return changed

    async def _stream_once(self, messages: list[dict[str, Any]], max_tokens: int, rec: _RawRec,
                           fast: bool = False) -> AsyncIterator[tuple[str, Any]]:
        """Один HTTP-запрос. Выдаёт ("delta", текст), ("reasoning", текст), ("finish", причина), ("usage", dict)."""
        cfg = get_config().llm
        key = secret_service.get()
        if not key:
            raise LlmError("no_key", "Не задан API-ключ. Введите его в настройках.", False)
        if not cfg.active_model:
            raise LlmError("no_model", "Не указана модель: заполните llm.model (или llm.cloudflare.model) в config.yaml.", False)
        if cfg.provider == "cloudflare" and not cfg.cloudflare.account_id:
            raise LlmError("no_model", "Не указан llm.cloudflare.account_id в config.yaml.", False)
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        if cfg.provider == "openrouter":  # HTTP-Referer / X-Title нужны только OpenRouter
            headers.update({k: v for k, v in cfg.extra_headers.items() if v})
        url = cfg.active_base_url.rstrip("/") + "/chat/completions"

        for _ in range(5):  # до четырёх подстроек параметров под модель
            payload = self._payload(messages, max_tokens, fast)
            rec.thinking = not fast and settings_service.reasoning_enabled()
            rec.params = json.dumps({k: v for k, v in payload.items() if k != "messages"}, ensure_ascii=False)
            async with self._get_client().stream("POST", url, headers=headers, json=payload) as resp:
                rec.http = resp.status_code
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", errors="replace")
                    rec.events.append(f"HTTP {resp.status_code}: {body[:4000]}")
                    rec.err = _error_text(body)
                    if resp.status_code in (400, 422) and self._adapt(body, payload):
                        continue
                    raise _http_error(resp.status_code, body)
                lines = resp.aiter_lines().__aiter__()
                t_req = time.monotonic()
                got_text = False
                while True:
                    # Сторож: если текст ответа не пошёл за first_token_timeout_sec (модель «думает» слишком долго
                    # или провайдер завис в очереди), обрываем попытку; верхний уровень повторит её без размышлений.
                    if got_text:
                        wait = float(cfg.inter_token_timeout_sec)   # пауза между порциями уже после начала ответа
                    else:
                        wait = max(1.0, cfg.first_token_timeout_sec - (time.monotonic() - t_req))
                    try:
                        line = await asyncio.wait_for(lines.__anext__(), wait)
                    except StopAsyncIteration:
                        break
                    except asyncio.TimeoutError:
                        raise _Stall(f"нет текста ответа за {int(wait)} с "
                                     f"(мыслей: {'да' if rec.t_think is not None else 'нет'})") from None
                    if not line.startswith("data:"):
                        continue  # пустые строки и комментарии ": OPENROUTER PROCESSING"
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        rec.events.append(f"не JSON в потоке: {data[:500]}")
                        continue
                    if chunk.get("usage"):
                        yield "usage", chunk["usage"]
                    if chunk.get("error"):
                        rec.events.append(f"ошибка в потоке: {data[:2000]}")
                        rec.err = _error_text(data)
                        logger.warning("LLM stream error: %s", _error_text(data))
                        raise LlmError("server", "Модель прервала ответ. Попробуйте повторить ещё раз.")
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        text = delta.get("content")
                        if text:
                            if not got_text:
                                got_text = True
                                if rec.t_first is None:
                                    rec.t_first = time.monotonic() - rec.t0
                            yield "delta", text
                        thought = delta.get("reasoning") or delta.get("reasoning_content")
                        if thought:
                            if rec.t_think is None:
                                rec.t_think = time.monotonic() - rec.t0
                            yield "reasoning", str(thought)
                        if choice.get("finish_reason"):
                            yield "finish", choice["finish_reason"]
                return
        raise LlmError("bad_request", "Не удалось получить ответ. Попробуйте повторить ещё раз.")

    async def stream(self, messages: list[dict[str, Any]], max_tokens: int | None = None, purpose: str = "",
                     fast: bool = False) -> AsyncIterator[str]:
        """Обёртка над одним вызовом. Пустой ответ из-за лимита, съеденного размышлениями:
        если размышления включил пользователь, запас растёт в 2, затем в 4 раза; если выключены,
        повтор один раз и без роста лимита (иначе модель только потратит больше токенов)."""
        leak_retried = False
        auto = 0
        while True:
            yielded = False
            try:
                async for part in self._stream(messages, max_tokens, purpose, fast):
                    yielded = True
                    yield part
                return
            except LlmError as exc:
                if exc.code == "reasoning_limit":
                    if not fast and settings_service.reasoning_enabled():
                        if self._boost >= 4:
                            raise
                        self._boost = 2 if self._boost < 2 else 4
                        logger.warning("LLM reasoning boost x%d, retrying", self._boost)
                        continue
                    if leak_retried:
                        raise
                    leak_retried = True
                    logger.warning("LLM empty answer with reasoning off: one retry without raising the limit")
                    continue
                # Временный сбой: тихо повторяем до _AUTO_RETRIES раз, пока пользователь ничего не получил.
                limit_auto = 1 if exc.code == "bad_request" else _AUTO_RETRIES  # повтор «плохого запроса» почти бесполезен
                if exc.code in _RETRY_CODES and not yielded and auto < limit_auto:
                    delay = _AUTO_RETRY_DELAYS[min(auto, len(_AUTO_RETRY_DELAYS) - 1)]
                    if exc.code == "rate_limit":
                        delay *= 3  # лимит провайдера: подождать подольше
                    auto += 1
                    logger.warning("LLM auto-retry %d/%d in %.1f s after %s (ref=%s)", auto, _AUTO_RETRIES, delay,
                                   exc.code, exc.ref or "-")
                    await asyncio.sleep(delay)
                    continue
                raise

    async def _stream(self, messages: list[dict[str, Any]], max_tokens: int | None = None, purpose: str = "",
                      fast: bool = False) -> AsyncIterator[str]:
        """Потоковый ответ. Сам досылает продолжение, если ответ оборвался по длине.

        purpose — метка для logs/llm_raw.log (plan, block:step, title ...): что именно просили у модели.
        """
        cfg = get_config().llm
        limit = max_tokens or cfg.max_tokens_block
        history = list(messages)
        rec = _RawRec(purpose, cfg.active_model, messages)
        rec.fast = fast
        continuations = 0
        resumes = 0
        total = 0
        thought_chars = 0
        last_finish = ""
        try:
            while True:
                parts: list[str] = []
                seg = rec.new_segment(parts)
                finish = ""
                retries = 0
                cut = False   # ответ оборвался посреди текста: дописываем продолжением
                while True:
                    try:
                        async for kind, value in self._stream_once(history, limit, rec, fast):
                            if kind == "delta":
                                parts.append(value)
                                total += len(value)
                                yield value
                            elif kind == "reasoning":
                                thought_chars += len(value)
                                seg["reasoning"].append(value)
                            elif kind == "usage":
                                seg["usage"] = {**(seg["usage"] or {}), **value}
                            else:
                                finish = seg["finish"] = value
                        break
                    except httpx.HTTPError as exc:
                        stalled = isinstance(exc, _Stall)
                        timed_out = isinstance(exc, httpx.TimeoutException)
                        rec.events.append(f"сеть: {type(exc).__name__}: {exc!r}")
                        if stalled:
                            rec.stalls += 1
                            fast = True  # повтор без размышлений
                            rec.fast = True
                        if parts and resumes < cfg.max_resumes:
                            resumes += 1
                            rec.retries += 1
                            cut = True
                            logger.warning("LLM %s mid-answer: %r, resume %d/%d", type(exc).__name__, exc, resumes,
                                           cfg.max_resumes)
                            await asyncio.sleep(_RETRY_DELAYS[min(resumes - 1, len(_RETRY_DELAYS) - 1)])
                            break
                        if parts or retries >= _TIMEOUT_RETRIES:
                            code = "stall" if stalled else ("timeout" if timed_out else "network")
                            logger.warning("LLM %s gave up: %r", type(exc).__name__, exc)
                            text = ("Модель слишком долго отвечает. Попробуйте повторить ещё раз."
                                    if stalled else "Нет ответа от модели. Проверьте интернет и попробуйте ещё раз.")
                            raise LlmError(code, text) from exc
                        delay = _RETRY_DELAYS[min(retries, len(_RETRY_DELAYS) - 1)]
                        retries += 1
                        rec.retries += 1
                        logger.warning("LLM %s: %r, retry %d in %.1f s", type(exc).__name__, exc, retries, delay)
                        await asyncio.sleep(delay)
                last_finish = finish or last_finish
                chunk_text = "".join(parts)
                if cut:
                    history = history + [{"role": "assistant", "content": chunk_text},
                                         {"role": "user", "content": _CONTINUE_PROMPT}]
                    continue
                if finish == "length" and chunk_text and continuations < cfg.max_continuations:
                    continuations += 1
                    logger.info("LLM continuation %d", continuations)
                    history = history + [{"role": "assistant", "content": chunk_text},
                                         {"role": "user", "content": _CONTINUE_PROMPT}]
                    continue
                break
            leaked = 0 if rec.thinking else (rec.reasoning_tokens() or (1 if thought_chars else 0))
            if leaked:
                logger.warning("Провайдер игнорирует параметр отключения размышлений: purpose=%s reasoning_tokens=%s "
                               "отправлено: %s", rec.purpose, rec.reasoning_tokens() or "?", rec.params)
            if total == 0:
                logger.warning("LLM empty answer: model=%s finish=%s reasoning_chars=%d", cfg.active_model,
                               last_finish or "-", thought_chars)
                if thought_chars and last_finish == "length":
                    if rec.thinking:
                        msg = ("Модель потратила весь лимит на размышления и не дала ответа. Увеличьте бюджет "
                               "размышлений в настройках или выберите модель без режима размышлений.")
                    else:
                        msg = ("Провайдер не выключил размышления модели: весь лимит токенов ушёл на них, ответа нет. "
                               "Подробности в logs\\app.log и llm_calls.log (reason_tok).")
                    raise LlmError("reasoning_limit", msg)
                raise LlmError("empty", "Модель вернула пустой ответ. Попробуйте повторить ещё раз.")
        except LlmError as exc:
            rec.status = f"error:{exc.code}"
            exc.ref = exc.ref or rec.id
            raise
        except BaseException as exc:  # отмена (кнопка «Стоп»), закрытие генератора, непредвиденное
            rec.status = f"aborted:{type(exc).__name__}"
            raise
        finally:
            rec.flush()  # пишем даже при ошибке и остановке: частичный ответ тоже нужен для разбора

    async def complete(self, messages: list[dict[str, Any]], max_tokens: int, purpose: str = "",
                       fast: bool = True) -> str:
        """Ответ целиком (план, название, summary): короткие служебные вызовы, по умолчанию быстрые."""
        return "".join([part async for part in self.stream(messages, max_tokens, purpose, fast)]).strip()

    async def ping(self) -> dict[str, Any]:
        """Проверка ключа и модели коротким запросом."""
        t0 = time.monotonic()
        try:
            await self.complete([{"role": "user", "content": "ping"}], max_tokens=16, purpose="ping")
        except LlmError as exc:
            if exc.code != "empty":  # пустой ответ при статусе 200: ключ и модель в порядке
                return {"ok": False, "code": exc.code, "category": category(exc.code), "message": exc.message,
                        "ref": exc.ref}
        return {"ok": True, "code": "ok", "message": "", "ms": int((time.monotonic() - t0) * 1000)}


llm_service = LlmService()
