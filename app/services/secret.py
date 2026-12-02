"""API-ключ: зашифрованная строка (см. keycrypt), режимы file / env / dev_config."""
import logging
import os
import re
import threading

from app.core import paths
from app.core.config import get_config
from app.services.keycrypt import decrypt_key
from app.services.storage import write_bytes_atomic

logger = logging.getLogger(__name__)

_KEY_RE = re.compile(r"[\x21-\x7e]{8,512}")  # печатные ASCII без пробелов


class SecretError(Exception):
    """Не удалось выполнить операцию с ключом."""


class ManagedKeyError(SecretError):
    """Ключ задаёт разработчик (env или dev_config), менять его в интерфейсе нельзя."""


class SecretService:
    def __init__(self) -> None:
        self._lock = threading.Lock()

    @property
    def managed(self) -> bool:
        """True, если ключ задаёт разработчик, а не пользователь."""
        return get_config().llm.api_key_source != "file" or bool(self._cf_token())

    @staticmethod
    def _cf_token() -> str:
        llm = get_config().llm
        return llm.cloudflare.api_token if llm.provider == "cloudflare" else ""

    def get(self) -> str | None:
        if self._cf_token():
            return self._cf_token()
        mode = get_config().llm.api_key_source
        if mode == "env":
            token = os.environ.get(get_config().llm.env_var_name, "")
        elif mode == "dev_config":
            token = get_config().llm.dev_api_key
        else:
            try:
                token = paths.API_KEY_FILE.read_text(encoding="ascii")
            except FileNotFoundError:
                return None
            except (OSError, UnicodeDecodeError):
                logger.exception("Cannot read API key file")
                return None
        if not token.strip():
            return None
        try:
            return decrypt_key(token) or None
        except ValueError:
            logger.warning("API key has invalid characters, key must be re-entered")
            return None

    def is_configured(self) -> bool:
        return self.get() is not None

    def status(self) -> dict[str, bool]:
        return {"configured": self.is_configured(), "managed": self.managed}

    def set(self, key: str) -> None:
        if self.managed:
            raise ManagedKeyError("Ключ задаётся разработчиком")
        key = key.strip()
        if not _KEY_RE.fullmatch(key):
            raise ValueError("invalid key format")
        with self._lock:
            write_bytes_atomic(paths.API_KEY_FILE, key.encode("ascii"))

    def delete(self) -> None:
        if self.managed:
            raise ManagedKeyError("Ключ задаётся разработчиком")
        with self._lock:
            paths.API_KEY_FILE.unlink(missing_ok=True)


secret_service = SecretService()
