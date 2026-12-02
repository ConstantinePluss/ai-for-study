"""Настройка логирования: app.log, error.log, llm_raw.log (сырые ответы модели), req id, перехват исключений."""
import contextvars
import logging
import sys
import tempfile
import threading
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.core import paths

FORMAT = "%(asctime)s.%(msecs)03d | %(levelname)s | %(name)s | req=%(req)s | %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"

_req_id: contextvars.ContextVar[str] = contextvars.ContextVar("req_id", default="-")
_configured = False
_log_dir: Path = paths.LOGS

logger = logging.getLogger(__name__)


class _ReqFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.req = _req_id.get()
        return True


def new_req_id() -> str:
    """Присваивает текущему контексту короткий id запроса и возвращает его."""
    rid = uuid.uuid4().hex[:6]
    _req_id.set(rid)
    return rid


def get_log_dir() -> Path:
    return _log_dir


def _writable_dir(candidate: Path) -> bool:
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write_test"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _install_excepthooks() -> None:
    def on_main(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logging.getLogger("uncaught").critical("Unhandled exception", exc_info=(exc_type, exc, tb))

    def on_thread(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:
            return
        logging.getLogger("uncaught").critical(
            "Unhandled exception in thread %s",
            getattr(args.thread, "name", "?"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = on_main
    threading.excepthook = on_thread


def setup_logging(level: str = "INFO", raw_llm: bool = True, raw_max_mb: int = 20, raw_backups: int = 5) -> Path:
    """Идемпотентная настройка. Возвращает папку, в которую реально пишутся логи."""
    global _configured, _log_dir
    if _configured:
        return _log_dir

    fallback = False
    if _writable_dir(paths.LOGS):
        _log_dir = paths.LOGS
    else:
        _log_dir = Path(tempfile.gettempdir()) / "AITutor" / "logs"
        _log_dir.mkdir(parents=True, exist_ok=True)
        fallback = True

    formatter = logging.Formatter(FORMAT, DATEFMT)
    req_filter = _ReqFilter()

    app_handler = RotatingFileHandler(
        _log_dir / "app.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    app_handler.setLevel(level)
    error_handler = RotatingFileHandler(
        _log_dir / "error.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    error_handler.setLevel(logging.ERROR)

    root = logging.getLogger()
    root.setLevel(level)
    for handler in (app_handler, error_handler):
        handler.setFormatter(formatter)
        handler.addFilter(req_filter)
        root.addHandler(handler)

    # Сырые ответы модели: свой файл, в app.log не попадают (propagate=False). Файл создаётся при первой записи.
    raw_logger = logging.getLogger("llm.raw")
    raw_logger.setLevel(logging.INFO)
    raw_logger.propagate = False
    if raw_llm:
        raw_handler = RotatingFileHandler(_log_dir / "llm_raw.log", maxBytes=max(1, raw_max_mb) * 1024 * 1024,
                                          backupCount=max(0, raw_backups),
                                          encoding="utf-8", delay=True)
        raw_handler.setFormatter(logging.Formatter("%(message)s"))
        raw_logger.addHandler(raw_handler)

    # Одна строка на каждый вызов модели: время до первого слова, итог, категория ошибки (grep по status=/cat=).
    calls = logging.getLogger("llm.calls")
    calls.setLevel(logging.INFO)
    calls_handler = RotatingFileHandler(_log_dir / "llm_calls.log", maxBytes=5 * 1024 * 1024, backupCount=3,
                                        encoding="utf-8", delay=True)
    calls_handler.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d | %(message)s", DATEFMT))
    calls.addHandler(calls_handler)  # и в app.log тоже (propagate по умолчанию)

    # uvicorn пишет через общий логгер; access-лог отключён: в URL бывает токен сессии
    for name in ("uvicorn", "uvicorn.error"):
        uv = logging.getLogger(name)
        uv.handlers.clear()
        uv.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = True
    access.setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    _install_excepthooks()
    _configured = True
    if fallback:
        logger.warning("Logs directory is not writable, using fallback: %s", _log_dir)
    return _log_dir
