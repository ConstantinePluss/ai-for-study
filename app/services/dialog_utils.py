"""Вспомогательные функции диалога: промпты, разбор плана, содержимое сообщений для модели."""
import base64
import json
import re
import uuid
from functools import lru_cache
from typing import Any

from app.core import paths
from app.core.config import get_config
from app.services import uploads
from app.services.settings import settings_service

_LANG_NAMES = {"ru": "русский", "en": "English", "de": "Deutsch", "fr": "français", "bg": "български",
               "es": "español", "it": "italiano"}
_FINAL_TITLES = {"ru": "Реши похожую задачу самостоятельно", "en": "Solve a similar problem on your own",
                 "de": "Löse eine ähnliche Aufgabe selbstständig", "fr": "Résous seul un problème similaire",
                 "bg": "Реши самостоятелно подобна задача", "es": "Resuelve un problema similar por tu cuenta",
                 "it": "Risolvi da solo un problema simile"}
_GREETING_TITLES = {"ru": "Знакомство и выбор темы", "en": "Getting acquainted and choosing a topic",
                    "de": "Kennenlernen und Themenwahl", "fr": "Présentation et choix du sujet",
                    "bg": "Запознанство и избор на тема", "es": "Presentación y elección del tema",
                    "it": "Presentazione e scelta dell'argomento"}


@lru_cache(maxsize=None)
def prompt(name: str) -> str:
    return (paths.PROMPTS / name).read_text(encoding="utf-8")


def section(name: str, section: str) -> str:
    text = prompt(name)
    match = re.search(rf"^## @{section}\s*\n(.*?)(?=^## @|\Z)", text, re.DOTALL | re.MULTILINE)
    if match is None:
        raise RuntimeError(f"В {name} нет раздела @{section}")
    return match.group(1).strip()


def fill(template: str, values: dict[str, Any]) -> str:
    """Подставляет {имя}; незнакомые фигурные скобки (LaTeX, JSON) не трогает."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0),
                  template)


def language_name() -> str:
    code = settings_service.get().language
    return _LANG_NAMES.get(code, code)


def new_id() -> str:
    return uuid.uuid4().hex


STRESS = "\u0301"  # комбинируемое ударение, ставится после ударной гласной


def stress_rule() -> str:
    """Правило про ударения для system.md. Пусто, если выключено в config или язык не русский."""
    if not get_config().generation.stress_marks or settings_service.get().language != "ru":
        return ""
    return (f"Ударения только в <speech>: после ударной гласной ставь U+0301, напр. молоко{STRESS}, зада{STRESS}ча. "
            "Размечай слова от двух слогов; не размечай односложные и слова с «ё». В <show> ударений нет.")


def answer_ways() -> str:
    """Как ученик может прислать ответ на задачу."""
    if get_config().llm.vision_enabled:
        return "ответ можно написать текстом или прикрепить фотографию решения, написанного от руки"
    return "ответ можно написать текстом"


def task_line(plan: dict[str, Any]) -> str:
    """Условие задачи ученика для промптов шагов (пусто, если конкретной задачи нет)."""
    task = plan.get("task")
    return f"Задача ученика (работай именно с ней, с её числами): {task}\n" if task else ""


def plan_finished(plan: dict[str, Any]) -> bool:
    """План закончен: все шаги пройдены или ученик сказал, что всё понятно."""
    return bool(plan.get("closed")) or plan["done"] >= len(plan["steps"])


def steps_list(plan: dict[str, Any]) -> str:
    done = plan.get("done", 0)
    return "\n".join(f"{i}. {s['title']}" + (" (задача)" if s["kind"] == "task" else "")
                     + (" (уже пройдено)" if i <= done else "")
                     for i, s in enumerate(plan["steps"], 1))


def plan_brief(plan: dict[str, Any]) -> str:
    """Компактный план для промпта шага: пройденное, текущий шаг и то, что делать рано."""
    done = plan.get("done", 0)
    titles = [s["title"] for s in plan["steps"]]
    passed = "; ".join(titles[:done])
    now = f"{done + 1}) {titles[done]}" if done < len(titles) else ""
    later = "; ".join(f"{i}) {t}" for i, t in enumerate(titles[done + 1:], done + 2))
    return ((f"Пройдено: {passed}. " if passed else "") + (f"Сейчас: {now}. " if now else "")
            + (f"Позже, не трогать: {later}." if later else "")).strip()


_GREETING_WORDS = {"привет", "приветик", "приветствую", "здравствуй", "здравствуйте", "здрасте", "здорово", "хай",
                   "хэй", "хелло", "салют", "добрый", "доброе", "доброго", "день", "вечер", "утро", "время",
                   "суток", "всем", "ку", "как", "дела", "делишки", "жизнь", "ты", "вы", "что", "нового", "поживаешь",
                   "поживаете", "спасибо", "пока", "ок", "окей", "ладно", "hello", "hi", "hey", "good", "morning", "evening", "day",
                   "hallo", "guten", "tag", "morgen", "abend", "bonjour", "salut", "bonsoir", "merci", "hola", "buenos",
                   "dias", "buenas", "tardes", "noches", "gracias", "ciao", "buongiorno", "buonasera", "grazie",
                   "здравей", "здравейте", "добър", "ден", "вечер", "утро", "благодаря"}


def is_greeting(text: str, attachments: list[str]) -> bool:
    """Короткое сообщение без вложений и цифр, целиком состоящее из приветствия: планировать нечего."""
    if attachments or not text or len(text) > 40 or any(c.isdigit() for c in text):
        return False
    words = re.findall(r"[a-zà-ÿа-яё]+", text.lower().replace("ё", "е"))
    return 0 < len(words) <= 4 and all(w in _GREETING_WORDS for w in words)


def greeting_plan() -> dict[str, Any]:
    return {"mode": "explain", "task": "", "title": "",
            "steps": [{"title": _GREETING_TITLES.get(settings_service.get().language, _GREETING_TITLES["ru"]), "kind": "explain"}]}


def clean_title(raw: Any) -> str:
    return " ".join(str(raw or "").replace('"', "").replace("«", "").replace("»", "").split()).rstrip(".")[:60]


def _clean_steps(items: Any) -> list[dict[str, str]]:
    steps = []
    for item in items or []:
        if isinstance(item, str):
            item = {"title": item}
        title = str(item.get("title", "")).strip() if isinstance(item, dict) else ""
        if title:
            steps.append({"title": title[:120], "kind": "task" if item.get("kind") == "task" else "explain"})
    return steps


def _with_final_task(steps: list[dict[str, str]], max_steps: int) -> list[dict[str, str]]:
    """Ровно один шаг-задача и только в конце: ученик решает похожую задачу сам. Остальные шаги объясняют."""
    room = max(1, max_steps - 1)
    if steps and steps[-1]["kind"] == "task":
        body, last = steps[:-1][:room], steps[-1]
    else:
        body, last = steps[:room], {"title": _FINAL_TITLES.get(settings_service.get().language, _FINAL_TITLES["ru"]), "kind": "task"}
    return [{**s, "kind": "explain"} for s in body] + [last]


def _json_object(raw: str) -> dict[str, Any] | None:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def parse_plan(raw: str, max_steps: int) -> dict[str, Any] | None:
    data = _json_object(raw)
    steps = _clean_steps(data.get("steps")) if data else []
    if not steps:
        return None
    if len(steps) > 1:   # единственный шаг: приветствие или запрос без темы, задачи не нужно
        steps = _with_final_task(steps, max_steps)
    else:
        steps = [{**steps[0], "kind": "explain"}]
    task = " ".join(str(data.get("task") or "").split())[:800]
    return {"mode": "solve" if data.get("mode") == "solve" else "explain", "task": task, "steps": steps,
            "title": clean_title(data.get("title"))}


def parse_plan_update(raw: str, max_steps: int) -> list[dict[str, str]] | None:
    """Новый список оставшихся шагов или None, если менять ничего не нужно."""
    data = _json_object(raw)
    if not data or not data.get("changed"):
        return None
    steps = _clean_steps(data.get("steps"))
    return _with_final_task(steps, max_steps) if steps else None


def user_content(message: dict[str, Any]) -> Any:
    """Текст сообщения ученика, с изображениями в формате image_url, если они есть."""
    text = message.get("text", "")
    parts: list[dict[str, Any]] = []
    docs: list[str] = []
    for upload_id in message.get("attachments") or []:
        doc = uploads.document_text(upload_id)
        if doc is not None:
            docs.append(f"[Файл «{doc[0]}»]\n{doc[1]}\n[Конец файла]")
            continue
        loaded = uploads.read(upload_id) if uploads.is_image(upload_id) else None
        if loaded is not None:
            data, mime = loaded
            url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
    if docs:
        text = (text or "Посмотри на файл.") + "\n\n" + "\n\n".join(docs)
    if not parts:
        return text
    return [{"type": "text", "text": text or "Посмотри на изображение."}, *parts]
