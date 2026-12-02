"""Корень установки и все пути приложения. Всё считается от корня проекта."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_DIR = ROOT / "app"
STATIC = ROOT / "static"
PROMPTS = ROOT / "prompts"
CONFIG_FILE = ROOT / "config" / "config.yaml"

MODELS = ROOT / "models"
DATA = ROOT / "data"
SECRETS = DATA / "secrets"
CHATS = DATA / "chats"
UPLOADS = DATA / "uploads"
LOGS = ROOT / "logs"
RUNTIME = ROOT / "runtime"
CACHE = RUNTIME / "cache"
LOCK_FILE = RUNTIME / "server.lock"
SETTINGS_FILE = DATA / "settings.json"
API_KEY_FILE = SECRETS / "api_key.bin"

_WRITABLE = (MODELS / "asr", MODELS / "tts", SECRETS, CHATS, UPLOADS, RUNTIME, CACHE)


def ensure_dirs() -> None:
    """Создаёт рабочие папки. Папку логов создаёт log_setup (у неё есть запасной путь)."""
    for path in _WRITABLE:
        path.mkdir(parents=True, exist_ok=True)
