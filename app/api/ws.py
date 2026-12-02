"""WebSocket: подключение, маршрутизация сообщений по type, рассылка."""
import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ValidationError

from app.core.lifecycle import lifecycle
from app.core.security import token_valid
from app.schemas import WsChatId, WsChatSend, WsTtsPlay, WsTtsStop
from app.services.asr import asr_service
from app.services.dialog import dialog_service
from app.services.tts import tts_service

logger = logging.getLogger(__name__)

router = APIRouter()


class Connection:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.id = uuid.uuid4().hex[:6]
        self._send_lock = asyncio.Lock()  # диалог и озвучка пишут в сокет из разных задач

    async def send_json(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            await self.ws.send_text(json.dumps(payload, ensure_ascii=False))

    async def send_bytes(self, data: bytes) -> None:
        async with self._send_lock:
            await self.ws.send_bytes(data)

    async def send_error(self, code: str, message: str, recoverable: bool = True) -> None:
        await self.send_json({"type": "error", "code": code, "message": message, "recoverable": recoverable})


Handler = Callable[[Connection, dict[str, Any]], Awaitable[None]]

_handlers: dict[str, Handler] = {}
connections: set[Connection] = set()


def handler(msg_type: str) -> Callable[[Handler], Handler]:
    """Регистрирует обработчик сообщения клиента. Долгие операции обработчик запускает задачей."""

    def decorator(fn: Handler) -> Handler:
        _handlers[msg_type] = fn
        return fn

    return decorator


async def broadcast(payload: dict[str, Any]) -> None:
    for conn in list(connections):
        try:
            await conn.send_json(payload)
        except Exception:
            logger.debug("Broadcast failed for ws=%s", conn.id)


@handler("ping")
async def _ping(conn: Connection, _: dict[str, Any]) -> None:
    await conn.send_json({"type": "pong"})


@handler("client.hello")
async def _hello(conn: Connection, msg: dict[str, Any]) -> None:
    logger.debug("Hello from ws=%s version=%s", conn.id, msg.get("version"))


def _parse(model: type[BaseModel], msg: dict[str, Any]) -> Any:
    try:
        return model.model_validate(msg)
    except ValidationError:
        return None


async def _reject(conn: Connection, code: str, message: str, chat_id: str = "") -> None:
    await conn.send_json({"type": "error", "code": code, "message": message, "recoverable": True,
                          "chat_id": chat_id})


@handler("chat.send")
async def _chat_send(conn: Connection, msg: dict[str, Any]) -> None:
    data = _parse(WsChatSend, msg)
    if data is None or not (data.text.strip() or data.attachments):
        await _reject(conn, "bad_message", "Пустое или некорректное сообщение")
    elif dialog_service.busy(data.chat_id):
        await _reject(conn, "busy", "Подождите, ответ ещё формируется", data.chat_id)
    else:
        tts_service.stop(conn)   # старая озвучка не должна мешать новой
        dialog_service.send_message(conn, data.chat_id, tts_service.tap(conn), data.text.strip(), data.attachments,
                                  data.mode)


@handler("chat.next")
async def _chat_next(conn: Connection, msg: dict[str, Any]) -> None:
    data = _parse(WsChatId, msg)
    if data is None:
        await _reject(conn, "bad_message", "Не указан чат")
    elif dialog_service.busy(data.chat_id):
        await _reject(conn, "busy", "Подождите, ответ ещё формируется", data.chat_id)
    else:
        tts_service.stop(conn)   # «Далее» обрывает прежнюю озвучку и сразу идёт к новому блоку
        dialog_service.next_block(conn, data.chat_id, tts_service.tap(conn))


@handler("chat.question_mode")
async def _chat_question(conn: Connection, msg: dict[str, Any]) -> None:
    data = _parse(WsChatId, msg)
    if data is None or dialog_service.busy(data.chat_id):
        await _reject(conn, "bad_message", "Сейчас задать вопрос нельзя", getattr(data, "chat_id", ""))
        return
    error = await dialog_service.question_mode(data.chat_id, conn.send_json)
    if error:
        await _reject(conn, error, "Сейчас задать вопрос нельзя", data.chat_id)


@handler("chat.finish")
async def _chat_finish(conn: Connection, msg: dict[str, Any]) -> None:
    data = _parse(WsChatId, msg)
    if data is None or dialog_service.busy(data.chat_id):
        await _reject(conn, "bad_message", "Сейчас завершить нельзя", getattr(data, "chat_id", ""))
        return
    error = await dialog_service.finish_topic(data.chat_id, conn.send_json)
    if error:
        await _reject(conn, error, "Сейчас завершить нельзя", data.chat_id)


@handler("chat.stop")
async def _chat_stop(conn: Connection, msg: dict[str, Any]) -> None:
    data = _parse(WsChatId, msg)
    if data is not None:
        await dialog_service.stop(data.chat_id)


@handler("tts.play")
async def _tts_play(conn: Connection, msg: dict[str, Any]) -> None:
    data = _parse(WsTtsPlay, msg)
    if data is None:
        await _reject(conn, "bad_message", "Не указан блок для озвучки")
        return
    error = await tts_service.play_saved(conn, data.chat_id, data.block_id)
    if error:
        text = {"tts_unavailable": "Компонент озвучки не готов", "not_found": "Блок не найден",
                "nothing_to_say": "В этом блоке нечего озвучивать"}.get(error, "Не удалось озвучить")
        await _reject(conn, error, text, data.chat_id)


@handler("tts.stop")
async def _tts_stop(conn: Connection, msg: dict[str, Any]) -> None:
    data = _parse(WsTtsStop, msg)
    if data is not None:
        tts_service.stop(conn, data.gen_id)


_ASR_ERRORS = {"asr_unavailable": "Компонент распознавания речи не готов",
               "asr_too_long": "Запись слишком длинная",
               "asr_bad_audio": "Не удалось принять запись"}


async def _asr_error(conn: Connection, code: str) -> None:
    await conn.send_error(code, _ASR_ERRORS.get(code, "Не удалось принять запись"))


@handler("asr.start")
async def _asr_start(conn: Connection, _: dict[str, Any]) -> None:
    error = asr_service.start(conn)
    if error:
        await _asr_error(conn, error)
    else:
        await conn.send_json({"type": "asr.ready"})


@handler("asr.stop")
async def _asr_stop(conn: Connection, _: dict[str, Any]) -> None:
    asr_service.stop(conn)


@handler("asr.cancel")
async def _asr_cancel(conn: Connection, _: dict[str, Any]) -> None:
    asr_service.cancel(conn)


async def _dispatch(conn: Connection, raw: str) -> None:
    try:
        msg = json.loads(raw)
    except ValueError:
        await conn.send_error("bad_json", "Некорректное сообщение")
        return
    msg_type = msg.get("type") if isinstance(msg, dict) else None
    if not isinstance(msg_type, str):
        await conn.send_error("bad_message", "Не указан тип сообщения")
        return
    fn = _handlers.get(msg_type)
    if fn is None:
        await conn.send_error("unknown_type", "Неизвестный тип сообщения")
        return
    try:
        await fn(conn, msg)
    except Exception:
        logger.exception("Handler failed: type=%s ws=%s", msg_type, conn.id)
        await conn.send_error("internal", "Внутренняя ошибка")


@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket) -> None:
    if lifecycle.shutting_down or not token_valid(websocket.query_params.get("t")):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    conn = Connection(websocket)
    connections.add(conn)
    lifecycle.on_connect()
    logger.info("Tab connected: ws=%s total=%d", conn.id, lifecycle.connections)
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("text") is not None:
                await _dispatch(conn, message["text"])
            elif message.get("bytes") is not None:
                error = asr_service.feed(conn, message["bytes"])
                if error:
                    await _asr_error(conn, error)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("WebSocket error: ws=%s", conn.id)
    finally:
        connections.discard(conn)
        dialog_service.cancel_owned(conn)
        tts_service.stop(conn)
        asr_service.cancel(conn)
        lifecycle.on_disconnect()
        logger.info("Tab disconnected: ws=%s total=%d", conn.id, lifecycle.connections)
