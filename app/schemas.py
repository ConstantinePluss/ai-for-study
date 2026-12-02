"""Pydantic-схемы запросов и ответов."""
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import PITCH_LIMIT

NAME_MAX = 40


class ClientLog(BaseModel):
    """Запись журнала от браузера (POST /api/log)."""

    level: Literal["warning", "error"]
    message: str = Field(max_length=1000)
    source: str = Field(default="", max_length=200)


class UserSettings(BaseModel):
    """Настройки пользователя (data/settings.json)."""

    language: str
    auto_send_asr: bool = True
    auto_speak: bool = True           # озвучивать ответы автоматически
    name: str = Field(default="", max_length=NAME_MAX)
    voice: str | None = None          # None = голос из config.yaml
    pitch: float | None = Field(default=None, ge=-PITCH_LIMIT, le=PITCH_LIMIT)   # None = тембр из config.yaml
    tts_enabled: bool = True          # пользователь может отключить озвучку
    asr_enabled: bool = True          # и распознавание речи
    reasoning_enabled: bool | None = None            # None = значение из config.yaml
    reasoning_effort: Literal["low", "high", "max"] | None = None   # None = значение из config.yaml
    asr_dir: str = ""                 # свой путь к уже скачанной модели ("" = не задан)
    tts_dir: str = ""


class SettingsUpdate(BaseModel):
    """Частичное обновление настроек (PUT /api/settings)."""

    language: str | None = None
    auto_send_asr: bool | None = None
    auto_speak: bool | None = None
    name: str | None = Field(default=None, max_length=NAME_MAX)
    voice: str | None = None
    pitch: float | None = Field(default=None, ge=-PITCH_LIMIT, le=PITCH_LIMIT)
    tts_enabled: bool | None = None
    asr_enabled: bool | None = None
    reasoning_enabled: bool | None = None
    reasoning_effort: Literal["low", "high", "max"] | None = None


class ApiKeyIn(BaseModel):
    key: str = Field(max_length=512)


class ChatContext(BaseModel):
    lesson_id: str | None = Field(default=None, max_length=200)
    material_path: str | None = Field(default=None, max_length=500)


class ChatCreate(BaseModel):
    title: str = Field(default="", max_length=200)
    source: Literal["learning", "lesson", "material"] = "learning"
    context: ChatContext = ChatContext()


class ChatPatch(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class WsChatId(BaseModel):
    """Сообщения chat.next, chat.question_mode, chat.stop."""

    chat_id: str = Field(max_length=64)


class WsTtsPlay(WsChatId):
    """Сообщение tts.play: повторная озвучка сохранённого блока."""

    block_id: str = Field(max_length=64)


class WsTtsStop(BaseModel):
    """Сообщение tts.stop: gen_id необязателен (без него останавливается текущая озвучка)."""

    gen_id: int | None = Field(default=None, ge=0)


class WsChatSend(WsChatId):
    """Сообщение chat.send."""

    text: str = Field(default="", max_length=8000)
    mode: Literal["learn", "chat"] = "learn"   # learn = обучение по плану, chat = обычный чат
    attachments: list[str] = Field(default_factory=list, max_length=5)
