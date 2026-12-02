"""Учёт расходов на модель: токены и деньги по каждому вызову.

Файлы в папке логов:
  llm_usage.txt         - читаемый отчёт: один блок на каждый ответ ИИ (токены, цена, накопленный итог);
  llm_usage.csv         - то же таблицей, одна строка на вызов (открывается в Excel);
  llm_usage_total.txt   - итоги: за сегодня, за всё время, по типам вызовов (переписывается после каждого вызова);
  llm_usage_total.json  - те же итоги для программы (по нему копится счётчик между запусками).
Тарифы берутся из config.yaml: llm.pricing.
"""
import csv
import json
import logging
import threading
from datetime import datetime
from typing import Any

from app.core.config import get_config
from app.core.log_setup import get_log_dir

logger = logging.getLogger(__name__)
_lock = threading.Lock()

_PURPOSE = {
    "plan": "план ответа", "plan_update": "правка плана после вопроса", "summary": "конспект занятия",
    "ping": "проверка ключа", "block:step": "блок объяснения (шаг плана)", "block:question": "ответ на вопрос ученика",
    "block:check": "проверка ответа ученика",
}
_CSV_HEAD = ["время", "id", "чат", "тип вызова", "модель", "статус", "секунд", "запросов", "вход всего", "из кэша",
             "новые", "кэш %", "выход всего", "размышления", "видимый ответ", "всего токенов", "руб новый вход",
             "руб кэш", "руб выход", "руб итого", "руб без кэша", "usage получен", "usage.cost"]
_COUNTERS = ("calls", "prompt", "prompt_cf", "cached", "new", "completion", "reasoning", "rub", "rub_nocache")


def _n(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _money(value: float) -> str:
    return f"{value:.4f}"


def sum_usage(usages: list[dict[str, Any]]) -> dict[str, int]:
    """Складывает usage всех HTTP-запросов вызова (продолжения при length тоже платные)."""
    total = {"prompt": 0, "cached": 0, "new": 0, "completion": 0, "reasoning": 0}
    for usage in usages:
        prompt = int(usage.get("prompt_tokens") or 0)
        pdet = usage.get("prompt_tokens_details") or {}
        cached = pdet.get("cached_tokens")
        if cached is None:   # DeepSeek напрямую отдаёт prompt_cache_hit_tokens
            cached = usage.get("prompt_cache_hit_tokens", usage.get("cached_tokens"))
        cached = min(int(cached or 0), prompt)
        miss = usage.get("prompt_cache_miss_tokens")
        total["prompt"] += prompt
        total["cached"] += cached
        total["new"] += int(miss) if miss is not None else prompt - cached
        total["completion"] += int(usage.get("completion_tokens") or 0)
        total["reasoning"] += int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
    return total


def reported_cost(usages: list[dict[str, Any]]) -> float | None:
    """Фактическая стоимость из usage.cost (Selectel/OpenRouter), если провайдер её прислал."""
    vals = [u.get("cost") for u in usages if isinstance(u.get("cost"), (int, float))]
    return float(sum(vals)) if vals else None


def has_cache_field(usages: list[dict[str, Any]]) -> bool:
    """Прислал ли провайдер вообще поле про кеш. Нет поля = кеш не измерить (это не то же самое, что 0 попаданий)."""
    for usage in usages:
        pdet = usage.get("prompt_tokens_details") or {}
        if any(k in pdet for k in ("cached_tokens",)) or any(
                k in usage for k in ("prompt_cache_hit_tokens", "cached_tokens", "prompt_cache_miss_tokens")):
            return True
    return False


def cost(tok: dict[str, int]) -> dict[str, float]:
    """Стоимость в рублях. Размышления входят в completion_tokens и оплачиваются как выход."""
    price = get_config().llm.pricing
    new_in = tok["new"] * price.input_per_m / 1e6
    cache = tok["cached"] * price.cache_read_per_m / 1e6
    out = tok["completion"] * price.output_per_m / 1e6
    nocache = tok["prompt"] * price.input_per_m / 1e6 + out
    return {"new": new_in, "cache": cache, "out": out, "total": new_in + cache + out, "nocache": nocache}


def _fit_add(state: dict[str, Any], tok: dict[str, int], real: float) -> None:
    """Копит суммы для подбора фактических ставок по usage.cost (метод наименьших квадратов, x в тыс. токенов)."""
    x = [tok["new"] / 1e3, tok["cached"] / 1e3, tok["completion"] / 1e3]
    f = state.setdefault("fit", {"n": 0, "xx": [0.0] * 9, "xy": [0.0] * 3, "yy": 0.0, "sy": 0.0})
    f["n"] += 1
    for i in range(3):
        f["xy"][i] += x[i] * real
        for j in range(3):
            f["xx"][3 * i + j] += x[i] * x[j]
    f["yy"] += real * real
    f["sy"] += real


def _det3(m: list[float]) -> float:
    return (m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6])
            + m[2] * (m[3] * m[7] - m[4] * m[6]))


def _fit_solve(f: dict[str, Any]) -> tuple[list[float], float] | None:
    """Ставки ₽ за 1 млн (новый вход, кэш, выход) и средняя относительная ошибка подбора."""
    if not f or f["n"] < 4:
        return None
    a, b = f["xx"], f["xy"]
    det = _det3(a)
    if abs(det) <= 1e-9 * abs(a[0] * a[4] * a[8]):   # вызовы слишком однотипны, ставки не разделить
        return None
    beta = []
    for k in range(3):
        m = list(a)
        for r in range(3):
            m[3 * r + k] = b[r]
        beta.append(_det3(m) / det)
    sse = max(0.0, f["yy"] - sum(beta[i] * b[i] for i in range(3)))
    mean = f["sy"] / f["n"]
    err = (sse / f["n"]) ** 0.5 / mean if mean else 0.0
    return [v * 1000 for v in beta], err   # ₽ за тыс. токенов -> ₽ за 1 млн


def _write_rates(state: dict[str, Any]) -> None:
    """logs/llm_rates.txt: тариф из config против ставок, которые реально применил провайдер (по usage.cost)."""
    price = get_config().llm.pricing
    cfg = [price.input_per_m, price.cache_read_per_m, price.output_per_m]
    f = state.get("fit") or {}
    lines = ["СТАВКИ: config против фактических (подбор по usage.cost провайдера)",
             f"Обновлено: {datetime.now():%Y-%m-%d %H:%M:%S}", f"Вызовов в подборе: {f.get('n', 0)}", ""]
    res = _fit_solve(f)
    if res is None:
        lines.append("Данных пока мало (нужно от 4 вызовов с usage.cost и полем кэша, с разным соотношением токенов).")
    else:
        fact, err = res
        lines.append(f"{'₽ за 1 млн':<14}{'в config':>10}{'по факту':>10}{'разница':>10}")
        bad = False
        for name, c, v in zip(("новый вход", "чтение кэша", "выход"), cfg, fact):
            ratio = v / c if c else 0
            bad = bad or abs(ratio - 1) > 0.15
            lines.append(f"{name:<14}{c:>10.2f}{v:>10.2f}{'x' + format(ratio, '.2f'):>10}")
        lines += ["", f"Точность подбора: средняя ошибка {100 * err:.1f}% (близко к 0% = ставки определены надёжно)"]
        if bad:
            lines.append("ВНИМАНИЕ: фактические ставки отличаются от config больше чем на 15%. "
                         "Проверьте прайс провайдера или обратитесь в поддержку.")
    (get_log_dir() / "llm_rates.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _empty() -> dict[str, float]:
    return {k: 0 for k in _COUNTERS}


def _add(bucket: dict[str, float], tok: dict[str, int], money: dict[str, float], has_field: bool = True) -> None:
    bucket["calls"] += 1
    if has_field:   # знаменатель кэш-% только по вызовам, где провайдер прислал поле кэша
        bucket["prompt_cf"] = bucket.get("prompt_cf", 0) + tok["prompt"]
    for key in ("prompt", "cached", "new", "completion", "reasoning"):
        bucket[key] = bucket.get(key, 0) + tok[key]
    bucket["rub"] += money["total"]
    bucket["rub_nocache"] += money["nocache"]


def _load(path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def _bucket_line(title: str, b: dict[str, float], cur: str) -> str:
    pcf = b.get("prompt_cf", 0)
    hit = f"{min(100, 100 * b['cached'] / pcf):.0f}%" if pcf else "н/д"   # только по вызовам с полем кэша
    return (f"{title:<34}вызовов {_n(int(b['calls'])):>6} | вход {_n(int(b['prompt'])):>10} (кэш {hit:>4}) | "
            f"выход {_n(int(b['completion'])):>9} | {_money(b['rub']):>10} {cur}")


def _write_totals(state: dict[str, Any], cur: str, today: str) -> None:
    all_b = state.get("all") or _empty()
    day_b = (state.get("days") or {}).get(today) or _empty()
    lines = ["ИТОГИ РАСХОДОВ НА МОДЕЛЬ", f"Обновлено: {datetime.now():%Y-%m-%d %H:%M:%S}", "",
             _bucket_line(f"Сегодня ({today})", day_b, cur), _bucket_line("За всё время", all_b, cur), "",
             f"Экономия от кэша за всё время: {_money(all_b['rub_nocache'] - all_b['rub'])} {cur}", "",
             "По типам вызовов (за всё время):"]
    for name, b in sorted((state.get("by_purpose") or {}).items(), key=lambda kv: -kv[1]["rub"]):
        lines.append(_bucket_line("  " + _PURPOSE.get(name, name), b, cur))
    lines += ["", "По дням:"]
    for day, b in sorted((state.get("days") or {}).items(), reverse=True)[:60]:
        lines.append(_bucket_line("  " + day, b, cur))
    (get_log_dir() / "llm_usage_total.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _report(rec: dict[str, Any], tok: dict[str, int], money: dict[str, float], state: dict[str, Any],
            number: int, cur: str, today: str) -> str:
    price = get_config().llm.pricing
    visible = max(0, tok["completion"] - tok["reasoning"])
    hit = f" ({100 * tok['cached'] / tok['prompt']:.1f}% входа)" if tok["prompt"] else ""
    purpose = rec["purpose"]
    day_b = state["days"][today]
    lines = [
        "=" * 72,
        f"ОТВЕТ ИИ № {number}   {rec['started']}   id {rec['id']}",
        f"Тип вызова : {purpose}" + (f" ({_PURPOSE[purpose]})" if purpose in _PURPOSE else ""),
        f"Чат        : {rec['chat'] or '-'}",
        f"Модель     : {rec['model']}",
        f"Время      : {rec['seconds']:.1f} с, запросов к API: {rec['requests']}, статус: {rec['status']}",
        "-" * 72, "ТОКЕНЫ",
        f"  Вход (всего)       : {_n(tok['prompt']):>10}",
        f"    из кэша          : {_n(tok['cached']):>10}{hit}",
        f"    новые (без кэша) : {_n(tok['new']):>10}",
        f"  Выход (всего)      : {_n(tok['completion']):>10}",
        f"    размышления      : {_n(tok['reasoning']):>10}",
        f"    видимый ответ    : {_n(visible):>10}",
        f"  Итого токенов      : {_n(tok['prompt'] + tok['completion']):>10}",
        "-" * 72, f"СТОИМОСТЬ, {cur}",
        f"  Новый вход : {_n(tok['new']):>9} ток x {price.input_per_m} за 1 млн = {_money(money['new']):>9}",
        f"  Чтение кэша: {_n(tok['cached']):>9} ток x {price.cache_read_per_m} за 1 млн = {_money(money['cache']):>9}",
        f"  Выход      : {_n(tok['completion']):>9} ток x {price.output_per_m} за 1 млн = {_money(money['out']):>9}",
        f"  ИТОГО за ответ                              = {_money(money['total']):>9} {cur}",
        f"  Без кэша стоило бы {_money(money['nocache'])} {cur}, экономия {_money(money['nocache'] - money['total'])} {cur}",
    ]
    if rec.get("usage_cost") is not None:
        lines.append(f"  Факт по usage.cost от провайдера: {rec['usage_cost']} (оценка по тарифу выше: {_money(money['total'])})")
    if not rec["has_usage"]:
        lines.append("  ВНИМАНИЕ: провайдер не прислал статистику токенов (или вызов прерван): расход не учтён.")
    elif not rec.get("cache_field"):
        lines.append("  ВНИМАНИЕ: провайдер не присылает поле кеша в usage: попадания в кеш не видны (0 здесь = «нет данных»).")
    lines += ["-" * 72, "НАКОПЛЕНО",
              _bucket_line(f"  Сегодня ({today})", day_b, cur), _bucket_line("  За всё время", state["all"], cur), ""]
    return "\n".join(lines)


def record(rec: dict[str, Any], usages: list[dict[str, Any]]) -> None:
    """Записывает расход одного вызова во все файлы. Сбой записи не должен ломать ответ."""
    try:
        cur = get_config().llm.pricing.currency
        tok = sum_usage(usages)
        money = cost(tok)
        rec = {**rec, "has_usage": bool(usages), "cache_field": has_cache_field(usages),
               "usage_cost": reported_cost(usages)}
        today = datetime.now().strftime("%Y-%m-%d")
        with _lock:
            log_dir = get_log_dir()
            state = _load(log_dir / "llm_usage_total.json")
            state.setdefault("all", _empty())
            state.setdefault("days", {}).setdefault(today, _empty())
            state.setdefault("by_purpose", {}).setdefault(rec["purpose"], _empty())
            for bucket in (state["all"], state["days"][today], state["by_purpose"][rec["purpose"]]):
                _add(bucket, tok, money, rec["cache_field"])
            (log_dir / "llm_usage_total.json").write_text(json.dumps(state, ensure_ascii=False, indent=1),
                                                          encoding="utf-8")
            with open(log_dir / "llm_usage.txt", "a", encoding="utf-8") as fh:
                fh.write(_report(rec, tok, money, state, int(state["all"]["calls"]), cur, today))
            csv_path = log_dir / "llm_usage.csv"
            fresh = not csv_path.exists()
            with open(csv_path, "a", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh, delimiter=";")
                if fresh:
                    writer.writerow(_CSV_HEAD)
                comma = lambda x: f"{x:.6f}".replace(".", ",")  # noqa: E731  (Excel в русской локали)
                pct = f"{100 * tok['cached'] / tok['prompt']:.1f}".replace(".", ",") if tok["prompt"] else ""
                writer.writerow([rec["started"], rec["id"], rec["chat"], rec["purpose"], rec["model"], rec["status"],
                                 f"{rec['seconds']:.1f}".replace(".", ","), rec["requests"], tok["prompt"],
                                 tok["cached"], tok["new"], pct, tok["completion"], tok["reasoning"],
                                 max(0, tok["completion"] - tok["reasoning"]), tok["prompt"] + tok["completion"],
                                 comma(money["new"]), comma(money["cache"]), comma(money["out"]),
                                 comma(money["total"]), comma(money["nocache"]), "да" if usages else "нет",
                                 "" if rec["usage_cost"] is None else str(rec["usage_cost"]).replace(".", ",")])
            if rec["usage_cost"] is not None and rec["cache_field"] and usages:
                _fit_add(state, tok, rec["usage_cost"])
                (log_dir / "llm_usage_total.json").write_text(json.dumps(state, ensure_ascii=False, indent=1),
                                                              encoding="utf-8")
            _write_rates(state)
            _write_totals(state, cur, today)
    except Exception:
        logger.exception("Usage log write failed")
