"""Озвучка: загрузка моделей, сессии синтеза, отправка звука по WebSocket строго по порядку кусков.

Сообщения сервера:
  JSON  tts.start {gen_id, chat_id, block_id}   — началась озвучка блока;
  бинарный кадр (little-endian)                 — один кусок звука:
        0  u8  version = 1
        1  u8  kind = 1 (PCM16, моно)
        2  u16 flags = 0
        4  u32 gen_id
        8  u32 chunk_index   (нумерация подряд, начиная с 0)
        12 u32 sample_rate
        16 u32 pause_ms      (пауза после куска)
        20 ... int16 PCM
  JSON  tts.end {gen_id, chunks}                — все куски отправлены.
Сообщения клиента: tts.play {chat_id, block_id}, tts.stop {gen_id?}.
gen_id отделяет текущую озвучку от устаревшей: клиент отбрасывает кадры чужого gen_id.
"""
import asyncio
import itertools
import logging
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from app.core.config import get_config
from app.services import models_check
from app.services.block_parser import simplify_markdown
from app.services.history import history_service
from app.services.settings import settings_service
from app.services.text_prep import Chunker, plan_chunks
from app.services.tts_engine import EnginePool, Synthesized, voice_sid

logger = logging.getLogger(__name__)

HEADER = struct.Struct("<BBHIIII")
FRAME_VERSION = 1
KIND_PCM16 = 1
MAX_CHUNK_ERRORS = 2
_LIVE_EVENTS_END = ("block.end", "chat.state", "chat.stopped")

Send = Callable[[dict[str, Any]], Awaitable[None]]


class _Conn(Protocol):
    async def send_json(self, payload: dict[str, Any]) -> None: ...

    async def send_bytes(self, data: bytes) -> None: ...


@dataclass(eq=False)
class _Session:
    gen_id: int
    conn: _Conn
    chat_id: str
    block_id: str
    sid: int
    pitch: float               # тембр в полутонах (настройка пользователя или config.yaml)
    lang: str
    live: bool                 # True: текст приходит потоком от модели, False: готовый блок
    chunker: Chunker = field(default_factory=Chunker)
    created: float = field(default_factory=time.perf_counter)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    tasks: set[asyncio.Task] = field(default_factory=set)
    ready: dict[int, Synthesized | None] = field(default_factory=dict)
    next_index: int = 0        # сколько кусков отдано в синтез
    sent: int = 0              # сколько кусков разобрано по порядку (отправлено или пропущено)
    frames: int = 0            # сколько кадров реально отправлено
    inflight: int = 0
    errors: int = 0
    text_done: bool = False
    cancelled: bool = False
    ended: bool = False


class TtsService:
    def __init__(self) -> None:
        self._gen = itertools.count(1)
        self._sessions: dict[Any, _Session] = {}
        self._pool: EnginePool | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._load_task: asyncio.Task | None = None
        self._failed = False

    # ---------- загрузка моделей ----------

    def ensure_loading(self, retry: bool = False) -> None:
        """Запускает фоновую загрузку моделей, если файлы готовы. Вызывать из event loop."""
        if models_check.resolved_dir("tts") is None:
            return
        if self._load_task is not None and not (retry and self._failed and self._load_task.done()):
            return
        self._failed = False
        self._load_task = asyncio.create_task(self._load())

    async def _load(self) -> None:
        cfg = get_config()
        files = models_check.resolved_files("tts")
        if files is None:
            return
        models_check.set_runtime("tts", "loading")
        started = time.perf_counter()
        try:
            pool = EnginePool(files, cfg.tts.workers)
            await asyncio.gather(*(asyncio.to_thread(pool.create_one) for _ in range(cfg.tts.workers)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("TTS model load failed")
            self._failed = True
            models_check.set_runtime("tts", "error", f"Не удалось загрузить модель озвучки: {str(exc)[:200]}")
            return
        self._pool = pool
        self._executor = ThreadPoolExecutor(max_workers=cfg.tts.workers, thread_name_prefix="tts")
        models_check.set_runtime("tts", "active")
        logger.info("TTS loaded: id=%s variant=%s workers=%d rate=%d in %.1f s", cfg.models.tts.id,
                    models_check.statuses()["tts"]["variant"] or "-", cfg.tts.workers, pool.sample_rate,
                    time.perf_counter() - started)

    async def _wait_ready(self) -> bool:
        self.ensure_loading()
        task = self._load_task
        if task is None:
            return False
        if not task.done():
            await asyncio.shield(task)
        return self._pool is not None and not self._failed

    def _usable(self) -> bool:
        self.ensure_loading()
        return not self._failed and models_check.resolved_dir("tts") is not None

    # ---------- вход: события диалога и повторное воспроизведение ----------

    def tap(self, conn: _Conn) -> Send:
        """Функция отправки для диалога: пересылает сообщения клиенту и запускает озвучку по их ходу."""
        send = conn.send_json

        async def tapped(msg: dict[str, Any]) -> None:
            await send(msg)
            try:
                await self._on_event(conn, msg)
            except Exception:
                logger.exception("TTS event failed: type=%s", msg.get("type"))

        return tapped

    async def _on_event(self, conn: _Conn, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "block.start":
            if self._usable() and settings_service.get().auto_speak:
                await self._open(conn, msg["chat_id"], msg["block_id"], live=True)
            else:
                self.stop(conn)
            return
        session = self._sessions.get(conn)
        if session is None or not session.live or session.cancelled:
            return
        if kind == "block.speech_ready" and msg.get("block_id") == session.block_id:
            session.chunker.add(str(msg.get("text", "")))
        elif kind in _LIVE_EVENTS_END and msg.get("chat_id") == session.chat_id:
            session.text_done = True
        else:
            return
        await self._pump(session)

    async def play_saved(self, conn: _Conn, chat_id: str, block_id: str) -> str | None:
        """Озвучивает сохранённый блок заново. Возвращает код ошибки или None."""
        if not self._usable():
            return "tts_unavailable"
        chat = history_service.get(chat_id)
        message = next((m for m in chat["messages"] if m.get("id") == block_id and m.get("role") == "assistant"),
                       None) if chat else None
        if message is None:
            return "not_found"
        parts = message.get("speech") or [simplify_markdown(message.get("text", ""))]
        chunks = plan_chunks(parts)
        if not chunks:
            return "nothing_to_say"
        session = await self._open(conn, chat_id, block_id, live=False)
        session.text_done = True
        for text in chunks:
            self._dispatch(session, text)
        return None

    def stop(self, conn: _Conn, gen_id: int | None = None) -> None:
        """Останавливает озвучку соединения (если указан gen_id, только эту)."""
        session = self._sessions.get(conn)
        if session is not None and (gen_id is None or session.gen_id == gen_id):
            self._cancel(session)

    def stop_all(self) -> None:
        for session in list(self._sessions.values()):
            self._cancel(session)

    def close(self) -> None:
        for session in list(self._sessions.values()):
            self._cancel(session)
        if self._load_task is not None:
            self._load_task.cancel()
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
        if self._pool is not None:
            self._pool.close()
        logger.info("TTS stopped")

    # ---------- сессия ----------

    async def _open(self, conn: _Conn, chat_id: str, block_id: str, live: bool) -> _Session:
        self.stop(conn)
        session = _Session(next(self._gen), conn, chat_id, block_id, voice_sid(settings_service.voice()),
                           settings_service.pitch(), settings_service.language_codes().tts, live)
        self._sessions[conn] = session
        try:
            await conn.send_json({"type": "tts.start", "gen_id": session.gen_id, "chat_id": chat_id,
                                  "block_id": block_id})
        except Exception:
            self._cancel(session)
            raise
        logger.debug("TTS session start: gen=%d live=%s", session.gen_id, live)
        return session

    def _cancel(self, session: _Session) -> None:
        session.cancelled = True
        if self._sessions.get(session.conn) is session:
            del self._sessions[session.conn]
        current = asyncio.current_task()
        for task in list(session.tasks):
            if task is not current:
                task.cancel()

    async def _pump(self, session: _Session) -> None:
        """Нарезает накопленный текст на куски и отдаёт их в синтез."""
        if session.cancelled:
            return
        workers = get_config().tts.workers
        while (text := session.chunker.take(hungry=session.inflight < workers,
                                            final=session.text_done)) is not None:
            self._dispatch(session, text)
        await self._maybe_end(session)

    def _dispatch(self, session: _Session, text: str) -> None:
        index = session.next_index
        session.next_index += 1
        session.inflight += 1
        task = asyncio.create_task(self._run_chunk(session, index, text))
        session.tasks.add(task)
        task.add_done_callback(session.tasks.discard)

    async def _run_chunk(self, session: _Session, index: int, text: str) -> None:
        queued = time.perf_counter()
        result: Synthesized | None = None
        load_failed = False
        try:
            if not await self._wait_ready():
                load_failed = True
            else:
                steps = get_config().tts.steps
                result = await asyncio.get_running_loop().run_in_executor(
                    self._executor, self._pool.synthesize, text, session.sid, session.lang, steps, session.pitch)
        except asyncio.CancelledError:
            raise
        except Exception:
            session.errors += 1
            logger.exception("TTS chunk failed: gen=%d chunk=%d chars=%d", session.gen_id, index, len(text))
        finally:
            session.inflight -= 1
        if session.cancelled:
            return
        if load_failed or session.errors >= MAX_CHUNK_ERRORS:
            await self._fail(session)
            return
        if result is not None:
            wait_ms = (time.perf_counter() - queued) * 1000 - result.synth_ms
            logger.debug("TTS chunk: gen=%d chunk=%d chars=%d synth=%.0f ms audio=%.0f ms rtf=%.2f wait=%.0f ms",
                         session.gen_id, index, len(text), result.synth_ms, result.audio_ms,
                         result.synth_ms / result.audio_ms if result.audio_ms else 0.0, wait_ms)
        session.ready[index] = result if result is not None and result.pcm else None
        await self._flush(session)
        await self._pump(session)

    async def _flush(self, session: _Session) -> None:
        """Отправляет готовые куски строго по порядку; кусок без звука пропускается."""
        pause_ms = get_config().tts.pause_ms
        async with session.lock:
            while not session.cancelled and session.sent in session.ready:
                item = session.ready.pop(session.sent)
                if item is not None:
                    header = HEADER.pack(FRAME_VERSION, KIND_PCM16, 0, session.gen_id, session.frames,
                                         item.sample_rate, pause_ms)
                    try:
                        await session.conn.send_bytes(header + item.pcm)
                    except Exception:
                        logger.debug("TTS send failed, session cancelled: gen=%d", session.gen_id)
                        self._cancel(session)
                        return
                    if session.frames == 0:
                        logger.debug("TTS first audio: gen=%d after %.0f ms", session.gen_id,
                                     (time.perf_counter() - session.created) * 1000)
                    session.frames += 1
                session.sent += 1

    async def _maybe_end(self, session: _Session) -> None:
        if (session.ended or session.cancelled or not session.text_done or not session.chunker.empty
                or session.inflight or session.sent < session.next_index):
            return
        session.ended = True
        if self._sessions.get(session.conn) is session:
            del self._sessions[session.conn]
        if session.errors and session.frames == 0:
            await self._notify_error(session)  # ни один кусок не озвучен: сказать об этом
        await self._notify_end(session)
        logger.debug("TTS session end: gen=%d chunks=%d", session.gen_id, session.frames)

    async def _fail(self, session: _Session) -> None:
        self._cancel(session)
        await self._notify_error(session)
        await self._notify_end(session)

    @staticmethod
    async def _notify_error(session: _Session) -> None:
        try:
            await session.conn.send_json({"type": "error", "code": "tts_failed", "recoverable": True,
                                          "message": "Не удалось озвучить ответ", "chat_id": session.chat_id})
        except Exception:
            logger.debug("TTS error not delivered: gen=%d", session.gen_id)

    @staticmethod
    async def _notify_end(session: _Session) -> None:
        try:
            await session.conn.send_json({"type": "tts.end", "gen_id": session.gen_id, "chunks": session.frames})
        except Exception:
            logger.debug("TTS end not delivered: gen=%d", session.gen_id)


tts_service = TtsService()
