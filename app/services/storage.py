"""Атомарная запись файлов и чтение JSON с замками на путь."""
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_locks: dict[str, threading.RLock] = {}
_guard = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = os.path.abspath(path)
    with _guard:
        lock = _locks.get(key)
        if lock is None:
            lock = _locks[key] = threading.RLock()
        return lock


def _replace(src: Path, dst: Path) -> None:
    for attempt in range(5):  # на Windows антивирус может ненадолго удерживать файл
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Пишет во временный файл рядом и заменяет целевой."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock_for(path):
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            _replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def write_json_atomic(path: Path, data: Any) -> None:
    write_bytes_atomic(path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def read_json(path: Path, default: Any = None) -> Any:
    """Читает JSON. Нет файла: default. Битый файл переименовывается в *.corrupt, возвращается default."""
    with _lock_for(path):
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return default
        except OSError:
            logger.exception("Cannot read %s", path.name)
            return default
        try:
            return json.loads(raw)
        except ValueError:
            logger.warning("Corrupt JSON moved aside: %s", path.name)
            try:
                _replace(path, path.with_name(path.name + ".corrupt"))
            except OSError:
                logger.exception("Cannot move corrupt file %s", path.name)
            return default
