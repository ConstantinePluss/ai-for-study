"""Диалог: состояния awaiting, план ответа, режимы explain/solve, блоки, уточняющие вопросы, проверка задач."""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_config
from app.services import uploads
from app.services.dialog_utils import (answer_ways, clean_title, fill, greeting_plan, is_greeting, language_name,
                                       new_id, parse_plan, parse_plan_update, plan_brief, plan_finished, prompt,
                                       section, steps_list, stress_rule, task_line, user_content)
from app.services.block_parser import BlockParser, Event
from app.services.history import DEFAULT_TITLE, history_service
from app.services.llm import LlmError, category, current_chat, llm_service, raw_note
from app.services.settings import settings_service

logger = logging.getLogger(__name__)

Send = Callable[[dict[str, Any]], Awaitable[None]]

MAX_ATTEMPTS = 2
_SUMMARY_BATCH = 4
_PLAN_UPDATE_TIMEOUT = 30  # сек: «Далее» не ждёт правку плана дольше
_SUMMARY_PROMPT = ("Ты ведёшь краткую память занятия репетитора с учеником. Обнови конспект: что уже "
                   "объяснено, какие задачи решались, где ученик ошибался. До 150 слов, только факты.")


# ---------- состояние одного хода ----------

@dataclass
class _Turn:
    chat_id: str
    send: Send
    block_id: str = ""
    step: int | None = None
    kind: str = "explain"
    started: bool = False
    speech_sent: int = 0
    parser: BlockParser = field(default_factory=BlockParser)
    t0: float = field(default_factory=time.monotonic)
    marks: dict[str, float] = field(default_factory=dict)   # метки времени этапов: plan, first_delta, done

    def mark(self, name: str) -> None:
        self.marks.setdefault(name, round(time.monotonic() - self.t0, 2))


class DialogService:
    def __init__(self) -> None:
        self._tasks: dict[str, tuple[object, asyncio.Task]] = {}
        self._background: set[asyncio.Task] = set()
        self._summarizing: set[str] = set()

    # ---------- вход из WebSocket ----------

    def busy(self, chat_id: str) -> bool:
        return chat_id in self._tasks

    def start(self, owner: object, chat_id: str, send: Send, coro_factory: Callable[[_Turn], Awaitable[None]]
              ) -> None:
        turn = _Turn(chat_id, send)
        task = asyncio.create_task(self._guard(turn, coro_factory))
        self._tasks[chat_id] = (owner, task)
        task.add_done_callback(lambda _t: self._tasks.pop(chat_id, None))

    def send_message(self, owner: object, chat_id: str, send: Send, text: str, attachments: list[str],
                     mode: str = "learn") -> None:
        self.start(owner, chat_id, send, lambda t: self._on_send(t, text, attachments, mode))

    def next_block(self, owner: object, chat_id: str, send: Send) -> None:
        self.start(owner, chat_id, send, self._on_next)

    async def question_mode(self, chat_id: str, send: Send) -> str | None:
        """Включает режим вопроса. Возвращает код ошибки или None."""
        chat = history_service.get(chat_id)
        if chat is None:
            return "not_found"
        if chat["awaiting"] != "next":
            return "bad_state"
        history_service.update_fields(chat_id, {"awaiting": "question"})
        await send({"type": "chat.state", "chat_id": chat_id, "awaiting": "question", "generating": False})
        return None

    async def finish_topic(self, chat_id: str, send: Send) -> str | None:
        """Кнопка «Всё понятно, продолжать не надо»: план закрывается, оставшиеся шаги пропускаются."""
        chat = history_service.get(chat_id)
        plan = chat.get("plan") if chat else None
        if chat is None or plan is None:
            return "not_found"
        if chat["awaiting"] not in ("next", "question"):
            return "bad_state"
        plan["closed"] = True
        plan["attempts"] = 0
        history_service.update_fields(chat_id, {"plan": plan, "awaiting": "none"})
        await send(self._plan_message(chat_id, plan))
        await send({"type": "chat.closed", "chat_id": chat_id})
        await send({"type": "chat.state", "chat_id": chat_id, "awaiting": "none", "generating": False})
        return None

    @staticmethod
    def _plan_message(chat_id: str, plan: dict[str, Any], updated: bool = False) -> dict[str, Any]:
        return {"type": "chat.plan", "chat_id": chat_id, "mode": plan["mode"],
                "steps": [s["title"] for s in plan["steps"]], "done": plan["done"],
                "closed": bool(plan.get("closed")), "updated": updated}

    async def stop(self, chat_id: str) -> None:
        entry = self._tasks.get(chat_id)
        if entry is not None:
            entry[1].cancel()

    def cancel_owned(self, owner: object) -> None:
        for chat_id, (task_owner, task) in list(self._tasks.items()):
            if task_owner is owner:
                task.cancel()

    async def cancel_all(self) -> None:
        tasks = [t for _, t in self._tasks.values()] + list(self._background)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # ---------- обёртка хода: ошибки, отмена, итоговое состояние ----------

    async def _guard(self, turn: _Turn, factory: Callable[[_Turn], Awaitable[None]]) -> None:
        logger.info("Turn start: chat=%s", turn.chat_id)
        current_chat.set(turn.chat_id)
        try:
            await factory(turn)
            turn.mark("done")
            logger.info("Turn done: chat=%s total=%.1fs marks=%s", turn.chat_id, time.monotonic() - turn.t0,
                        turn.marks)
        except asyncio.CancelledError:
            logger.info("Turn stopped: chat=%s after=%.1fs marks=%s", turn.chat_id, time.monotonic() - turn.t0,
                        turn.marks)
            await self._finish_partial(turn, interrupted=True)
            await self._notify_state(turn, stopped=True)
            raise
        except LlmError as exc:
            logger.warning("Turn failed: chat=%s code=%s cat=%s ref=%s after=%.1fs marks=%s", turn.chat_id,
                           exc.code, category(exc.code), exc.ref or "-", time.monotonic() - turn.t0, turn.marks)
            await self._finish_partial(turn, interrupted=True)
            await turn.send({"type": "error", "code": exc.code, "category": category(exc.code),
                             "message": exc.message, "ref": exc.ref, "recoverable": exc.recoverable,
                             "chat_id": turn.chat_id})
            await self._notify_state(turn)
        except Exception as exc:
            logger.exception("Turn crashed: chat=%s after=%.1fs marks=%s", turn.chat_id,
                             time.monotonic() - turn.t0, turn.marks)
            await turn.send({"type": "error", "code": "internal", "category": "app",
                             "message": "Что-то пошло не так. Попробуйте повторить ещё раз.",
                             "recoverable": True, "chat_id": turn.chat_id})
            await self._notify_state(turn)

    async def _notify_state(self, turn: _Turn, stopped: bool = False) -> None:
        chat = history_service.get(turn.chat_id)
        if chat is None:
            return
        msg = {"type": "chat.stopped" if stopped else "chat.state", "chat_id": turn.chat_id,
               "awaiting": chat["awaiting"], "generating": False}
        try:
            await turn.send(msg)
        except Exception:
            logger.debug("State notify failed: chat=%s", turn.chat_id)

    # ---------- обработчики ходов ----------

    async def _on_send(self, turn: _Turn, text: str, attachments: list[str], mode: str = "learn") -> None:
        chat = history_service.get(turn.chat_id)
        if chat is None:
            raise LlmError("not_found", "Чат не найден", False)
        vision = get_config().llm.vision_enabled
        attachments = [a for a in attachments
                       if uploads.find(a) is not None and (vision or not uploads.is_image(a))]
        message = history_service.add_message(turn.chat_id, {"role": "user", "text": text,
                                                             "attachments": attachments})
        await turn.send({"type": "chat.message", "chat_id": turn.chat_id, "message": message})

        if mode == "chat":
            await self._chat_reply(turn)
            return
        if chat.get("mode") == "chat":   # вернулись из чата в обучение: прежнего плана нет, начинаем тему заново
            history_service.update_fields(turn.chat_id, {"mode": "learn", "plan": None, "awaiting": "none"})
            chat = history_service.get(turn.chat_id)
        plan = chat.get("plan")
        finished = plan is not None and plan_finished(plan)
        if chat["awaiting"] == "answer" and plan is not None:
            await self._check_answer(turn, plan)
        elif plan is None or finished:
            await self._new_topic(turn, text, attachments, first=not chat["messages"])
        else:
            await self._answer_question(turn, plan, text)

    async def _chat_reply(self, turn: _Turn) -> None:
        """Режим «Чат»: один свободный ответ, без плана, шагов, кнопки «Далее» и проверки задач."""
        history_service.update_fields(turn.chat_id, {"mode": "chat", "plan": None, "awaiting": "none"})
        chat = history_service.get(turn.chat_id)
        if chat["title"] == DEFAULT_TITLE:
            first = next((m.get("text", "") for m in chat["messages"] if m["role"] == "user"
                          and not m.get("service")), "")
            await self._set_title(turn, " ".join(first.split()[:6]))
        turn.step, turn.kind = None, "explain"
        await self._generate(turn, section("block.md", "chat"), "chat")
        await self._end_block(turn, "none", False)
        self._spawn(self._update_summary(turn.chat_id))

    async def _on_next(self, turn: _Turn) -> None:
        chat = history_service.get(turn.chat_id)
        plan = chat.get("plan") if chat else None
        if plan is None or plan_finished(plan) or chat["awaiting"] not in ("next", "question", "answer"):
            raise LlmError("bad_state", "Сейчас переходить дальше нельзя", True)
        plan["attempts"] = 0
        await self._step_block(turn, plan)

    async def _status(self, turn: _Turn, phase: str) -> None:
        """Сообщает интерфейсу, чем занят сервер: plan, write, question, check (для анимации ожидания)."""
        try:
            await turn.send({"type": "chat.status", "chat_id": turn.chat_id, "phase": phase})
        except Exception:
            logger.debug("Status not delivered: chat=%s", turn.chat_id)

    async def _new_topic(self, turn: _Turn, request: str, attachments: list[str], first: bool) -> None:
        cfg = get_config().generation
        await self._status(turn, "plan")
        if is_greeting(request, attachments):
            plan = greeting_plan()   # приветствие: без запроса к модели
            plan.update({"done": 0, "attempts": 0, "request": request[:500]})
        else:
            plan = await self._make_plan(request, attachments, cfg.plan_steps)
        turn.mark("plan")
        title = plan.pop("title", "")
        history_service.update_fields(turn.chat_id, {"plan": plan, "awaiting": "next"})
        await turn.send(self._plan_message(turn.chat_id, plan))
        if first and title:
            await self._set_title(turn, title)
        try:
            await self._step_block(turn, plan)
        except BaseException:
            if not turn.parser.show_text.strip():
                # первый блок не получился: без плана следующее сообщение снова начнёт новую тему,
                # а не будет принято за вопрос по несостоявшемуся плану
                history_service.update_fields(turn.chat_id, {"plan": None, "awaiting": "none"})
            raise

    async def _make_plan(self, request: str, attachments: list[str], steps_range: list[int]) -> dict[str, Any]:
        low, high = steps_range
        text = fill(prompt("plan.md"), {"request": request or "(текста нет, смотри изображение)",
                                        "min_steps": low, "max_steps": high, "language_name": language_name()})
        # изображения идут в план: без них модель не видит задачу и строит абстрактный план по одному тексту
        content = user_content({"text": text, "attachments": attachments})
        raw = await llm_service.complete([{"role": "user", "content": content}], max_tokens=2500, purpose="plan")
        plan = parse_plan(raw, high)
        if plan is None:
            logger.warning("Plan parse failed, using single step")
            raw_note("APP: план не разобран (ответ модели выше), взят план из одного шага")
            plan = {"mode": "explain", "steps": [{"title": "Объяснение", "kind": "explain"}]}
        plan.update({"done": 0, "attempts": 0, "request": (request or plan.get("task") or "")[:500]})
        return plan

    # ---------- генерация блоков ----------

    async def _step_block(self, turn: _Turn, plan: dict[str, Any]) -> None:
        index = plan["done"]
        step = plan["steps"][index]
        total = len(plan["steps"])
        is_last = index == total - 1
        last_note = ("Это последний шаг: не ставь <next/>, закончи короткой фразой-итогом."
                     if is_last else "")
        instruction = fill(section("block.md", "step"), {
            "mode": plan["mode"], "step_no": index + 1, "step_total": total, "step_title": step["title"],
            "step_kind": step["kind"], "steps_list": plan_brief(plan), "last_note": last_note,
            "task_line": task_line(plan)})
        turn.step, turn.kind = index, ("task" if step["kind"] == "task" else "explain")
        await self._generate(turn, instruction, "step", final_user_text="Дальше.")
        # после успешного блока
        plan["done"] = index + 1
        finished = plan["done"] >= total
        if turn.parser.kind == "task" or step["kind"] == "task":
            awaiting = "answer"
        else:
            awaiting = "none" if finished else "next"
        history_service.update_fields(turn.chat_id, {"plan": plan, "awaiting": awaiting})
        await self._end_block(turn, awaiting, finished and awaiting == "none")
        self._spawn(self._update_summary(turn.chat_id))

    async def _answer_question(self, turn: _Turn, plan: dict[str, Any], question: str) -> None:
        total = len(plan["steps"])
        instruction = fill(section("block.md", "question"), {
            "mode": plan["mode"], "steps_list": plan_brief(plan), "done": plan["done"],
            "step_total": total, "question_end": "Закончи тегом <next/>.", "task_line": task_line(plan)})
        turn.step, turn.kind = None, "question"
        await self._generate(turn, instruction, "question")
        history_service.update_fields(turn.chat_id, {"awaiting": "next"})
        await self._send_block_end(turn, "next", False)
        # план обновляем после ответа, до появления кнопок: «Далее» не должно обгонять обновление
        await self._revise_plan(turn, plan, question, turn.parser.show_text)
        await self._notify_state(turn)
        self._spawn(self._update_summary(turn.chat_id))

    async def _revise_plan(self, turn: _Turn, plan: dict[str, Any], question: str, answer: str) -> None:
        """После уточняющего вопроса правит ОСТАВШУЮСЯ часть плана. Пройденное не трогает. Ошибки не показывает."""
        done = plan["done"]
        steps = plan["steps"]
        if done >= len(steps):
            return
        max_total = get_config().generation.plan_steps[1]
        await self._status(turn, "plan_update")
        text = fill(prompt("plan_update.md"), {
            "request": plan.get("request") or "(неизвестен)", "question": question.strip() or "(изображение)",
            "answer": " ".join(answer.split())[:700], "language_name": language_name(),
            "done_list": steps_list({"done": done, "steps": steps[:done]}) or "(пока ничего)",
            "remaining_list": "\n".join(f"{i}. {s['title']}" + (" (задача)" if s["kind"] == "task" else "")
                                        for i, s in enumerate(steps[done:], done + 1)),
            "max_steps": max(1, max_total - done)})
        try:
            raw = await asyncio.wait_for(
                llm_service.complete([{"role": "user", "content": text}], max_tokens=2000, purpose="plan_update"),
                timeout=_PLAN_UPDATE_TIMEOUT)
        except LlmError as exc:
            logger.warning("Plan update failed: chat=%s code=%s ref=%s", turn.chat_id, exc.code, exc.ref or "-")
            return
        except asyncio.TimeoutError:
            logger.warning("Plan update skipped (>%ds): chat=%s", _PLAN_UPDATE_TIMEOUT, turn.chat_id)
            raw_note(f"APP: правка плана пропущена, модель не ответила за {_PLAN_UPDATE_TIMEOUT} с")
            return
        new = parse_plan_update(raw, max(1, max_total - done))
        if new is None:
            raw_note("APP: план после вопроса не меняется (changed=false или ответ не разобран)")
            return
        plan["steps"] = steps[:done] + new
        plan["attempts"] = 0
        history_service.update_fields(turn.chat_id, {"plan": plan})
        await turn.send(self._plan_message(turn.chat_id, plan, updated=True))
        raw_note(f"APP: план обновлён, осталось шагов: {len(new)}")

    async def _check_answer(self, turn: _Turn, plan: dict[str, Any]) -> None:
        plan["attempts"] = attempt = plan.get("attempts", 0) + 1
        instruction = fill(prompt("task.md"), {"attempt": attempt, "max_attempts": MAX_ATTEMPTS})
        turn.step, turn.kind = None, "check"
        await self._generate(turn, instruction, "check")
        correct = turn.parser.check == "correct"
        if correct or attempt >= MAX_ATTEMPTS:
            plan["attempts"] = 0
            finished = plan["done"] >= len(plan["steps"])
            awaiting = "none" if finished else "next"
        else:
            awaiting, finished = "answer", False
        history_service.update_fields(turn.chat_id, {"plan": plan, "awaiting": awaiting})
        await self._end_block(turn, awaiting, finished)
        self._spawn(self._update_summary(turn.chat_id))

    async def _generate(self, turn: _Turn, instruction: str, flavor: str, final_user_text: str = "") -> None:
        """Стримит один блок: события парсера уходят клиенту, итог сохраняется в историю."""
        # Задание сохраняется в историю (service): запрос шага N+1 буквально начинается с запроса шага N,
        # иначе провайдер не переиспользует кэш. Ученику служебные сообщения не показываются.
        tail = "# Задание (служебное, не от ученика)\n" + instruction
        if final_user_text:
            tail += "\n" + final_user_text
        history_service.add_message(turn.chat_id, {"role": "user", "text": tail, "service": True})
        chat = history_service.get(turn.chat_id)
        messages = self._build_messages(chat, flavor == "chat")
        await self._status(turn, {"step": "write", "question": "question", "check": "check"}.get(flavor, "write"))
        chat_mode = flavor == "chat"
        turn.block_id = new_id()
        turn.started = True
        await turn.send({"type": "block.start", "chat_id": turn.chat_id, "block_id": turn.block_id,
                         "step": turn.step, "flavor": flavor, "kind": turn.kind})
        async for delta in llm_service.stream(messages, (get_config().llm.max_tokens_chat if chat_mode
                                                         else get_config().llm.max_tokens_block),
                                              purpose=f"block:{flavor}"):
            turn.mark("first_delta")
            await self._emit(turn, turn.parser.feed(delta))
        await self._emit(turn, turn.parser.finish())
        raw_note(f"APP chat={turn.chat_id} block={turn.block_id} flavor={flavor}: parser.kind={turn.parser.kind} "
                 f"check={turn.parser.check} показано_символов={len(turn.parser.show_text)}")
        if not turn.parser.show_text.strip():
            raise LlmError("empty", "Модель вернула пустой ответ. Повторите запрос.")
        if turn.parser.kind in ("explain", "task"):
            turn.kind = turn.parser.kind
        self._save_block(turn, interrupted=False)

    async def _emit(self, turn: _Turn, events: list[Event]) -> None:
        names = {"show": ("block.show_delta", "text"), "speech": ("block.speech_ready", "text"),
                 "check": ("block.check", "value"), "type": ("block.type", "value")}
        for event in events:
            if event.kind not in names:
                continue
            msg_type, field_name = names[event.kind]
            msg: dict[str, Any] = {"type": msg_type, "chat_id": turn.chat_id, "block_id": turn.block_id,
                                   field_name: event.value}
            if event.kind == "speech":
                msg["index"] = turn.speech_sent
                turn.speech_sent += 1
            await turn.send(msg)

    def _save_block(self, turn: _Turn, interrupted: bool) -> None:
        parser = turn.parser
        history_service.add_message(turn.chat_id, {
            "id": turn.block_id, "role": "assistant", "text": parser.show_text.strip(),
            "speech": parser.speech, "kind": turn.kind, "step": turn.step, "interrupted": interrupted})
        turn.started = False

    async def _send_block_end(self, turn: _Turn, awaiting: str, finished: bool) -> None:
        await turn.send({"type": "block.end", "chat_id": turn.chat_id, "block_id": turn.block_id,
                         "kind": turn.kind, "awaiting": awaiting, "finished": finished,
                         "interrupted": False})

    async def _end_block(self, turn: _Turn, awaiting: str, finished: bool) -> None:
        await self._send_block_end(turn, awaiting, finished)
        await self._notify_state(turn)

    async def _finish_partial(self, turn: _Turn, interrupted: bool) -> None:
        """Сохраняет недописанный блок после остановки или ошибки."""
        if not turn.started or not turn.parser.show_text.strip():
            return
        turn.parser.finish()
        self._save_block(turn, interrupted=interrupted)
        chat = history_service.get(turn.chat_id)
        plan = chat.get("plan") if chat else None
        awaiting = chat["awaiting"] if chat else "none"
        if plan is not None and turn.step is not None and plan["done"] == turn.step:
            # Прерванный шаг не засчитываем: «Далее» повторит его, а не перескочит на следующий.
            awaiting = "next"
            history_service.update_fields(turn.chat_id, {"awaiting": awaiting})
        try:
            await turn.send({"type": "block.end", "chat_id": turn.chat_id, "block_id": turn.block_id,
                             "kind": turn.kind, "awaiting": awaiting, "finished": awaiting == "none",
                             "interrupted": True})
        except Exception:
            logger.debug("block.end after stop not delivered: chat=%s", turn.chat_id)

    # ---------- сообщения для модели ----------

    def _build_messages(self, chat: dict[str, Any], free: bool = False) -> list[dict[str, Any]]:
        settings = settings_service.get()
        cfg = get_config()
        context = f"Конспект предыдущей части занятия:\n{chat['summary']}" if chat.get("summary") else ""
        # Порядок рассчитан на кеш префикса: [system: постоянная часть + данные чата] + [история, только
        # дописывается] + [задание шага, меняется каждый запрос]. Всё, что меняется от шага к шагу, стоит в
        # самом конце, поэтому совпадающее начало запроса (system и вся прошлая история) берётся из кеша.
        dynamic = fill(section("system.md", "dynamic"), {
            "student_name": settings.name or "не указано", "language_name": language_name(),
            "block_limit": ("Объём ответа не ограничен: пиши столько, сколько нужно." if free
                         else f"В блоке не больше {cfg.generation.max_block_words} слов."), "stress_rule": stress_rule(), "context": context,
            "answer_ways": answer_ways()})
        system = section("system.md", "static") + "\n\n" + dynamic
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        recent = history_service.recent_messages(chat)
        while recent and recent[0]["role"] != "user":
            recent = recent[1:]
        for item in recent:
            if item["role"] == "user":
                messages.append({"role": "user", "content": user_content(item)})
            else:
                messages.append({"role": "assistant", "content": item.get("text", "")})
        return messages   # последнее задание уже в конце истории

    # ---------- название чата и summary ----------

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _set_title(self, turn: _Turn, raw: str) -> None:
        """Название чата приходит из плана; применяется, только если чат ещё называется по умолчанию."""
        chat = history_service.get(turn.chat_id)
        title = clean_title(raw)
        if chat is None or chat["title"] != DEFAULT_TITLE or not title or title == DEFAULT_TITLE:
            return
        history_service.rename(turn.chat_id, title)
        try:
            await turn.send({"type": "chat.title", "chat_id": turn.chat_id, "title": title})
        except Exception:
            logger.debug("Title not delivered: chat=%s", turn.chat_id)

    async def _update_summary(self, chat_id: str) -> None:
        if chat_id in self._summarizing:
            return
        chat = history_service.get(chat_id)
        if chat is None:
            return
        overflow = history_service.overflow_for_summary(chat)
        if len(overflow) < _SUMMARY_BATCH:
            return
        self._summarizing.add(chat_id)
        try:
            await self._fold_summary(chat_id, chat, overflow)
        finally:
            self._summarizing.discard(chat_id)

    async def _fold_summary(self, chat_id: str, chat: dict[str, Any], overflow: list[dict[str, Any]]) -> None:
        lines = [f"{'Ученик' if m['role'] == 'user' else 'Репетитор'}: {m.get('text', '')[:600]}"
                 for m in overflow if not m.get("service")]
        user = (f"Прежний конспект:\n{chat.get('summary') or '(пусто)'}\n\nНовые сообщения:\n" + "\n".join(lines))
        try:
            summary = await llm_service.complete([{"role": "system", "content": _SUMMARY_PROMPT},
                                                  {"role": "user", "content": user}], max_tokens=400, purpose="summary")
        except LlmError as exc:
            logger.warning("Summary failed: %s", exc.code)
            return
        history_service.set_summary(chat_id, summary, chat.get("summarized_count", 0) + len(overflow))


dialog_service = DialogService()
