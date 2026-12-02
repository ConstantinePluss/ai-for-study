"""Маршруты данных: настройки, API-ключ, чаты, загрузки, заглушки уроков и материалов."""
import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse

from app.core.config import get_config
from app.core.security import require_token, require_token_or_query
from app.schemas import ApiKeyIn, ChatCreate, ChatPatch, SettingsUpdate
from app.services import models_check, uploads
from app.services.asr import asr_service
from app.services.tts import tts_service
from app.services.history import history_service
from app.services.llm import llm_service
from app.services.secret import ManagedKeyError, SecretError, secret_service
from app.services.settings import settings_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])
media = APIRouter(prefix="/api/uploads")

_NOT_FOUND = "Не найдено"


def settings_payload() -> dict[str, Any]:
    """Настройки и статус ключа. Сам ключ наружу не отдаётся."""
    data = settings_service.get().model_dump()
    data["voice"], data["pitch"] = settings_service.voice(), settings_service.pitch()   # с учётом config.yaml
    data["reasoning_enabled"] = settings_service.reasoning_enabled()
    data["reasoning_effort"] = settings_service.reasoning_effort()
    cfg = get_config().llm
    limits = {"efforts": ["low", "high", "max"], "default": cfg.reasoning_effort, "default_enabled": cfg.reasoning_enabled}
    return {**data, "reasoning_limits": limits, "api_key": secret_service.status()}


def apply_speech_switches() -> None:
    """Включение/отключение озвучки и распознавания: останавливает работающее, запускает загрузку в память."""
    if not models_check.is_enabled("tts"):
        tts_service.stop_all()
    tts_service.ensure_loading()
    asr_service.ensure_loading()


# ---------- настройки и ключ ----------

@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return settings_payload()


@router.put("/settings")
def put_settings(body: SettingsUpdate) -> dict[str, Any]:
    try:
        settings_service.update(body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Некорректные настройки") from exc
    if "tts_enabled" in body.model_fields_set or "asr_enabled" in body.model_fields_set:
        apply_speech_switches()
    return settings_payload()


@router.post("/settings/api-key")
def save_api_key(body: ApiKeyIn) -> dict[str, bool]:
    try:
        secret_service.set(body.key)
    except ManagedKeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Некорректный ключ") from exc
    except SecretError as exc:
        logger.error("Cannot save API key: %s", exc)
        raise HTTPException(status_code=500, detail="Не удалось сохранить ключ") from exc
    logger.info("API key saved")
    return secret_service.status()


@router.delete("/settings/api-key")
def delete_api_key() -> dict[str, bool]:
    try:
        secret_service.delete()
    except ManagedKeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    logger.info("API key deleted")
    return secret_service.status()


@router.post("/settings/api-key/test")
async def test_api_key() -> dict[str, Any]:
    result = await llm_service.ping()
    logger.info("API key test: ok=%s code=%s", result["ok"], result["code"])
    return result


# ---------- чаты ----------

@router.get("/chats")
def list_chats(q: str = "") -> dict[str, Any]:
    return {"chats": history_service.list_all(q)}


@router.post("/chats", status_code=201)
def create_chat(body: ChatCreate) -> dict[str, Any]:
    return history_service.create(body.title, body.source, body.context.model_dump())


@router.get("/chats/{chat_id}")
def get_chat(chat_id: str) -> dict[str, Any]:
    chat = history_service.get(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return chat


@router.patch("/chats/{chat_id}")
def rename_chat(chat_id: str, body: ChatPatch) -> dict[str, Any]:
    chat = history_service.rename(chat_id, body.title)
    if chat is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return chat


@router.delete("/chats/{chat_id}", status_code=204, response_class=Response)
def delete_chat(chat_id: str) -> Response:
    chat = history_service.get(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    for message in chat.get("messages", []):
        for upload_id in message.get("attachments") or []:
            if isinstance(upload_id, str):
                uploads.delete(upload_id)
    history_service.delete(chat_id)
    return Response(status_code=204)


# ---------- заглушки ----------

@router.get("/lessons")
def lessons() -> dict[str, str]:
    return {"status": "soon"}


@router.get("/materials")
def materials() -> dict[str, str]:
    return {"status": "soon"}


# ---------- загрузки ----------

@media.post("", dependencies=[Depends(require_token)])
def upload_image(file: UploadFile = File(...)) -> dict[str, Any]:
    data = file.file.read(uploads.MAX_BYTES + 1)
    try:
        if (file.filename or "").lower().endswith((".pdf", ".docx", ".txt")):
            return uploads.save_document(data, file.filename or "")
        if not get_config().llm.vision_enabled:
            raise HTTPException(status_code=403, detail="Загрузка изображений отключена")
        return uploads.save_image(data)
    except uploads.UploadError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


@media.get("/{upload_id}/info", dependencies=[Depends(require_token_or_query)])
def upload_info(upload_id: str) -> dict[str, Any]:
    result = uploads.info(upload_id)
    if result is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return result


@media.get("/{upload_id}", dependencies=[Depends(require_token_or_query)])
def get_upload(upload_id: str) -> FileResponse:
    path = uploads.find(upload_id)
    if path is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return FileResponse(path, media_type=uploads.mime_for(path),
                        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@media.delete("/{upload_id}", status_code=204, response_class=Response,
              dependencies=[Depends(require_token)])
def delete_upload(upload_id: str) -> Response:
    if not uploads.delete(upload_id):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return Response(status_code=204)
