"""Системные маршруты: health, bootstrap, status, shutdown, журнал браузера."""
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from collections import deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError

from app.api.routes_data import settings_payload
from app.core.config import APP_VERSION, get_config
from app.core.lifecycle import lifecycle
from app.core.log_setup import get_log_dir
from app.core.security import require_token
from app.schemas import PITCH_LIMIT, ClientLog
from app.services import models_check
from app.services.asr import asr_service
from app.services.tts import tts_service
from app.services.tts_voices import VOICES
from app.services.secret import secret_service
from app.services.settings import settings_service

logger = logging.getLogger(__name__)
client_logger = logging.getLogger("client")

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])

_MAX_LOG_BODY = 8192
_LOG_LIMIT_PER_MIN = 60
_log_times: deque[float] = deque(maxlen=_LOG_LIMIT_PER_MIN)


def build_status() -> dict[str, Any]:
    """Сводка состояния: сервер, модели речи, настройка LLM."""
    llm = get_config().llm
    return {"server": "ok", "version": APP_VERSION, "connections": lifecycle.connections,
            "models": models_check.statuses(),
            "llm": {"key": secret_service.is_configured(), "model": bool(llm.active_model)}}


@public.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "app": "aitutor"}


@router.get("/bootstrap")
def bootstrap() -> dict[str, Any]:
    cfg = get_config()
    return {
        "version": APP_VERSION,
        "settings": settings_payload(),
        "languages": list(cfg.ui.languages),
        "vision_enabled": cfg.llm.vision_enabled,
        "ping_interval_sec": 5,
        "asr": {"max_record_sec": cfg.asr.max_record_sec, "min_record_sec": cfg.asr.min_record_sec},
        "tts": {"pause_ms": cfg.tts.pause_ms, "voices": VOICES, "default_voice": cfg.tts.voice,
                "default_pitch": cfg.tts.pitch, "pitch_limit": PITCH_LIMIT},
        "status": build_status(),
    }


@router.get("/status")
async def status() -> dict[str, Any]:
    return build_status()


@router.post("/models/recheck")
async def recheck_models() -> dict[str, Any]:
    models_check.recheck(retry=True)
    tts_service.ensure_loading(retry=True)
    asr_service.ensure_loading(retry=True)
    return build_status()


@router.post("/models/{kind}/download")
async def download_model(kind: str) -> dict[str, Any]:
    """Кнопка «Загрузить модели» в настройках: включает компонент и скачивает/перезагружает его."""
    if kind not in models_check.KINDS:
        raise HTTPException(status_code=404, detail="Неизвестный компонент")
    settings_service.update({f"{kind}_enabled": True})
    models_check.download_now(kind)
    tts_service.ensure_loading(retry=True)
    asr_service.ensure_loading(retry=True)
    return build_status()


@router.post("/models/{kind}/stop")
async def stop_model_download(kind: str) -> dict[str, Any]:
    """Кнопка «Стоп»: остановить загрузку, скачанное сохраняется."""
    if kind not in models_check.KINDS:
        raise HTTPException(status_code=404, detail="Неизвестный компонент")
    models_check.stop_download(kind)
    return build_status()


def _native_folder_dialog() -> str:
    """Системное окно выбора папки с дисками и всеми папками. "" = отмена. Исключение = окно недоступно."""
    if sys.platform == "win32":
        script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                  "Add-Type -AssemblyName System.Windows.Forms;"
                  "$f=New-Object System.Windows.Forms.Form;$f.TopMost=$true;"
                  "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
                  "$d.Description='Выберите папку с моделью';$d.ShowNewFolderButton=$false;"
                  "if($d.ShowDialog($f) -eq 'OK'){Write-Output $d.SelectedPath}")
        res = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script], capture_output=True,
                             timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if res.returncode != 0:
            raise RuntimeError(res.stderr.decode("utf-8", "replace")[:200])
        return res.stdout.decode("utf-8", "replace").strip()
    if sys.platform == "darwin":
        res = subprocess.run(["osascript", "-e", 'POSIX path of (choose folder with prompt "Model folder")'],
                             capture_output=True, timeout=600)
        if res.returncode != 0:
            if b"-128" in res.stderr:            # пользователь нажал «Отмена»
                return ""
            raise RuntimeError(res.stderr.decode("utf-8", "replace")[:200])
        return res.stdout.decode("utf-8", "replace").strip()
    import shutil
    if shutil.which("zenity"):
        res = subprocess.run(["zenity", "--file-selection", "--directory"], capture_output=True, timeout=600)
        return res.stdout.decode("utf-8", "replace").strip() if res.returncode in (0, 1) else ""
    raise RuntimeError("no native dialog")


@router.post("/models/pick-folder")
def pick_folder() -> dict[str, Any]:
    """Системное окно выбора папки. unavailable=True: окно не открылось, интерфейс покажет свой обзор папок."""
    try:
        return {"path": _native_folder_dialog(), "unavailable": False}
    except Exception:
        logger.warning("Native folder dialog failed", exc_info=True)
        return {"path": "", "unavailable": True}


@router.get("/fs/list")
def fs_list(path: str = "") -> dict[str, Any]:
    """Список папок для встроенного обзора: пустой путь = диски (или корень)."""
    if not path:
        if sys.platform == "win32":
            drives = [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]
            return {"path": "", "parent": None, "dirs": [{"name": d, "path": d} for d in drives]}
        path = os.path.expanduser("~")
    folder = Path(path)
    if not folder.is_dir():
        raise HTTPException(status_code=400, detail="Папка не найдена")
    parent = str(folder.parent) if folder.parent != folder else ("" if sys.platform == "win32" else None)
    dirs = []
    try:
        for item in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
            try:
                if item.is_dir() and not item.name.startswith((".", "$")):
                    dirs.append({"name": item.name, "path": str(item)})
            except OSError:
                continue
    except OSError:
        raise HTTPException(status_code=400, detail="Нет доступа к папке")
    return {"path": str(folder), "parent": parent, "dirs": dirs}


@router.post("/models/{kind}/path")
async def set_model_path(kind: str, body: dict[str, Any]) -> dict[str, Any]:
    """Указать папку с уже скачанной моделью (пустая строка сбрасывает)."""
    if kind not in models_check.KINDS:
        raise HTTPException(status_code=404, detail="Неизвестный компонент")
    try:
        models_check.set_custom_dir(kind, str(body.get("path", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    settings_service.update({f"{kind}_enabled": True})
    tts_service.ensure_loading(retry=True)
    asr_service.ensure_loading(retry=True)
    return build_status()


@router.post("/shutdown")
async def shutdown() -> dict[str, str]:
    await lifecycle.shutdown("user_request")
    return {"status": "closing"}


@router.post("/open-logs")
def open_logs() -> dict[str, str]:
    """Открывает папку логов в файловом менеджере (Windows, macOS, Linux)."""
    folder = get_log_dir()
    try:
        if sys.platform == "win32":
            os.startfile(folder)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except OSError:
        return {"path": str(folder), "opened": "no"}
    return {"path": str(folder), "opened": "yes"}


@router.post("/log", status_code=204, response_class=Response)
async def client_log(request: Request) -> Response:
    body = await request.body()
    if len(body) > _MAX_LOG_BODY:
        raise HTTPException(status_code=413, detail="too large")
    try:
        entry = ClientLog.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="invalid log entry") from exc

    now = time.monotonic()
    if len(_log_times) == _LOG_LIMIT_PER_MIN and now - _log_times[0] < 60:
        return Response(status_code=204)  # слишком часто: молча отбрасываем
    _log_times.append(now)

    message = " ".join(entry.message.split())
    source = " ".join(entry.source.split())
    level = logging.ERROR if entry.level == "error" else logging.WARNING
    client_logger.log(level, "client: %s%s", message, f" ({source})" if source else "")
    return Response(status_code=204)
