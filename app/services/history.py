"""История чатов: data/chats/{uuid}.json, индекс для списка, свёртка старых сообщений."""
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from app.core import paths
from app.core.config import get_config
from app.services.storage import read_json, write_json_atomic

logger = logging.getLogger(__name__)

DEFAULT_TITLE = "Новый чат"
_UPDATABLE = {"title", "plan", "awaiting", "summary", "summarized_count", "context", "mode"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(chat_id: str) -> str | None:
    """Нормализованный uuid или None. Защищает от выхода за папку чатов."""
    try:
        return str(uuid.UUID(chat_id))
    except (ValueError, AttributeError, TypeError):
        return None


def _summary(chat: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": chat["id"],
        "title": chat.get("title", DEFAULT_TITLE),
        "source": chat.get("source", "learning"),
        "created_at": chat.get("created_at", ""),
        "updated_at": chat.get("updated_at", ""),
        "messages": len(chat.get("messages", [])),
    }


class HistoryService:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._index: dict[str, dict[str, Any]] | None = None

    def _ensure_index(self) -> dict[str, dict[str, Any]]:
        if self._index is None:
            index: dict[str, dict[str, Any]] = {}
            for file in paths.CHATS.glob("*.json"):
                chat = read_json(file)
                if isinstance(chat, dict) and chat.get("id"):
                    index[chat["id"]] = _summary(chat)
            self._index = index
        return self._index

    def _write(self, chat: dict[str, Any]) -> None:
        chat["updated_at"] = _now()
        write_json_atomic(paths.CHATS / f"{chat['id']}.json", chat)
        self._ensure_index()[chat["id"]] = _summary(chat)

    def create(self, title: str, source: str, context: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        chat = {
            "id": str(uuid.uuid4()),
            "title": title.strip() or DEFAULT_TITLE,
            "source": source,
            "context": {"lesson_id": context.get("lesson_id"), "material_path": context.get("material_path")},
            "plan": None,
            "mode": "learn",
            "awaiting": "none",
            "summary": "",
            "summarized_count": 0,
            "created_at": now,
            "updated_at": now,
            "messages": [],
        }
        with self._lock:
            self._write(chat)
        logger.info("Chat created: id=%s source=%s", chat["id"], source)
        return chat

    def get(self, chat_id: str) -> dict[str, Any] | None:
        cid = _norm(chat_id)
        if cid is None:
            return None
        with self._lock:
            chat = read_json(paths.CHATS / f"{cid}.json")
        return chat if isinstance(chat, dict) else None

    def list_all(self, query: str = "") -> list[dict[str, Any]]:
        needle = query.strip().casefold()
        with self._lock:
            items = list(self._ensure_index().values())
        if needle:
            items = [c for c in items if needle in c["title"].casefold()]
        return sorted(items, key=lambda c: c["updated_at"], reverse=True)

    def save(self, chat: dict[str, Any]) -> None:
        """Сохраняет чат целиком (для dialog)."""
        with self._lock:
            self._write(chat)

    def update_fields(self, chat_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            chat = self.get(chat_id)
            if chat is None:
                return None
            chat.update({k: v for k, v in fields.items() if k in _UPDATABLE})
            self._write(chat)
            return chat

    def rename(self, chat_id: str, title: str) -> dict[str, Any] | None:
        chat = self.update_fields(chat_id, {"title": title.strip() or DEFAULT_TITLE})
        return _summary(chat) if chat else None

    def add_message(self, chat_id: str, message: dict[str, Any]) -> dict[str, Any] | None:
        """Добавляет сообщение; id и время проставляются, если их нет."""
        with self._lock:
            chat = self.get(chat_id)
            if chat is None:
                return None
            message = {"id": uuid.uuid4().hex, "created_at": _now(), **message}
            chat["messages"].append(message)
            self._write(chat)
            return message

    def delete(self, chat_id: str) -> bool:
        cid = _norm(chat_id)
        if cid is None:
            return False
        with self._lock:
            file = paths.CHATS / f"{cid}.json"
            if not file.exists():
                return False
            file.unlink()
            self._ensure_index().pop(cid, None)
        logger.info("Chat deleted: id=%s", cid)
        return True

    # ---- контекст для LLM ----

    # Окно истории для модели сдвигается не на каждом сообщении, а рывком: сразу вместе с обновлением конспекта.
    # Пока окно не сдвинулось, начало запроса к модели не меняется и берётся из кеша провайдера.
    _WINDOW_SLACK = 8   # на сколько сообщений окно сжимается при сдвиге

    @staticmethod
    def recent_messages(chat: dict[str, Any]) -> list[dict[str, Any]]:
        """Сообщения, ещё не свёрнутые в конспект. Жёсткий предел: если свёртка не удаётся, окно скользит."""
        limit = get_config().llm.context_max_messages
        hard = limit + 2 * HistoryService._WINDOW_SLACK
        messages = chat["messages"]
        start = max(chat.get("summarized_count", 0), len(messages) - hard)
        return messages[start:]

    @staticmethod
    def overflow_for_summary(chat: dict[str, Any]) -> list[dict[str, Any]]:
        """Старые сообщения для свёртки в конспект: пусто, пока окно не превысило context_max_messages;
        иначе сворачивается столько, чтобы окно сжалось до limit - _WINDOW_SLACK."""
        limit = get_config().llm.context_max_messages
        done = chat.get("summarized_count", 0)
        size = len(chat["messages"]) - done
        if size <= limit:
            return []
        return chat["messages"][done:done + size - (limit - HistoryService._WINDOW_SLACK)]

    def set_summary(self, chat_id: str, summary: str, summarized_count: int) -> None:
        self.update_fields(chat_id, {"summary": summary, "summarized_count": summarized_count})


history_service = HistoryService()
