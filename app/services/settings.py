"""Настройки пользователя: data/settings.json."""
import logging
import threading
from typing import Any

from app.core import paths
from app.core.config import LangCodes, get_config
from app.schemas import UserSettings
from app.services.storage import read_json, write_json_atomic
from app.services.tts_voices import VOICES

logger = logging.getLogger(__name__)

_KEYS = ("language", "auto_send_asr", "auto_speak", "name", "voice", "pitch", "tts_enabled", "asr_enabled",
         "reasoning_enabled", "reasoning_effort", "asr_dir", "tts_dir")


class SettingsService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: UserSettings | None = None

    @staticmethod
    def _defaults() -> dict[str, Any]:
        return {"language": get_config().ui.default_language, "auto_send_asr": True, "auto_speak": True,
                "name": "", "voice": None, "pitch": None,
                "tts_enabled": True, "asr_enabled": True,
                "reasoning_enabled": None, "reasoning_effort": None, "asr_dir": "", "tts_dir": ""}

    def _load(self) -> UserSettings:
        stored = read_json(paths.SETTINGS_FILE, {})
        if not isinstance(stored, dict):
            stored = {}
        defaults = self._defaults()
        data = {**defaults, **{k: v for k, v in stored.items() if k in _KEYS}}
        try:
            settings = UserSettings.model_validate(data)
        except ValueError:
            logger.warning("Invalid settings.json, using defaults")
            settings = UserSettings.model_validate(defaults)
        if settings.language not in get_config().ui.languages:
            settings = settings.model_copy(update={"language": defaults["language"]})
        return settings

    def get(self) -> UserSettings:
        with self._lock:
            if self._cache is None:
                self._cache = self._load()
            return self._cache.model_copy()

    def update(self, patch: dict[str, Any]) -> UserSettings:
        """Применяет частичное обновление. ValueError при некорректных значениях."""
        patch = {k: v for k, v in patch.items() if k in _KEYS and v is not None}
        if "language" in patch and patch["language"] not in get_config().ui.languages:
            raise ValueError("unknown language")
        if "voice" in patch and patch["voice"] not in VOICES:
            raise ValueError("unknown voice")
        if "name" in patch:
            patch["name"] = " ".join(str(patch["name"]).split())
        with self._lock:
            if self._cache is None:
                self._cache = self._load()
            new = UserSettings.model_validate({**self._cache.model_dump(), **patch})
            if new != self._cache:
                write_json_atomic(paths.SETTINGS_FILE, new.model_dump())
                self._cache = new
                logger.info("Settings changed: %s", ", ".join(f"{k}={v}" for k, v in patch.items()))
            return new.model_copy()

    def voice(self) -> str:
        """Голос: выбор пользователя в интерфейсе важнее config.yaml."""
        chosen = self.get().voice
        return chosen if chosen in VOICES else get_config().tts.voice

    def pitch(self) -> float:
        """Тембр в полутонах: выбор пользователя в интерфейсе важнее config.yaml."""
        chosen = self.get().pitch
        return chosen if chosen is not None else get_config().tts.pitch

    def reasoning_enabled(self) -> bool:
        """Размышления при ответе: выбор в интерфейсе важнее config.yaml."""
        chosen = self.get().reasoning_enabled
        return chosen if chosen is not None else get_config().llm.reasoning_enabled

    def reasoning_effort(self) -> str:
        """Глубина размышлений (low | high | max): выбор в интерфейсе важнее config.yaml."""
        chosen = self.get().reasoning_effort
        return chosen if chosen is not None else get_config().llm.reasoning_effort

    def language_codes(self) -> LangCodes:
        """Коды языка для ASR и TTS по текущей настройке."""
        return get_config().ui.languages[self.get().language]


settings_service = SettingsService()
