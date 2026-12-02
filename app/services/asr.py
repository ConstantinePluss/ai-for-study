"""Распознавание речи: sherpa-onnx OnlineRecognizer, запись обрабатывается целиком после остановки.

Сообщения клиента:
  JSON  asr.start    — начать приём записи (ответ asr.ready или error);
  бинарный кадр      — PCM16 little-endian, моно, 16 кГц; несколько кадров склеиваются;
  JSON  asr.stop     — запись закончена, распознать (ответ asr.final);
  JSON  asr.cancel   — отбросить запись.
Сообщения сервера: asr.ready {loaded}, asr.final {text, audio_ms, decode_ms}, error {code: asr_*}.
Тексты распознавания в логи не пишутся, только длительности и число символов.
"""
import asyncio
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from app.core.config import get_config
from app.services import models_check
from app.services.settings import settings_service

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
_BYTES_PER_SAMPLE = 2
_EXTRA_SEC = 2          # запас сверх asr.max_record_sec: клиент может остановиться чуть позже лимита


class _Conn(Protocol):
    async def send_json(self, payload: dict[str, Any]) -> None: ...


@dataclass(eq=False)
class _Recording:
    buffer: bytearray = field(default_factory=bytearray)
    stopping: bool = False
    cancelled: bool = False


def _decode_samples(recognizer: Any, pcm: bytes, lang: str, tail: int) -> tuple[str, float]:
    """Распознавание одной записи. Блокирующий вызов: запускать в рабочем потоке."""
    started = time.perf_counter()
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    stream = recognizer.create_stream()
    stream.set_option("language", lang)
    stream.accept_waveform(SAMPLE_RATE, samples)
    stream.accept_waveform(SAMPLE_RATE, np.zeros(tail, dtype=np.float32))  # хвост тишины: модель дописывает конец
    stream.input_finished()
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    result = recognizer.get_result(stream)
    text = " ".join(str(getattr(result, "text", result)).split())
    return text, (time.perf_counter() - started) * 1000


def _create_recognizer(files: dict[str, Path]) -> Any:
    import sherpa_onnx  # импорт здесь: пакет тяжёлый

    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(files["tokens"]), encoder=str(files["encoder"]),
        decoder=str(files["decoder"]), joiner=str(files["joiner"]),
        num_threads=max(1, (os.cpu_count() or 2) // 2), sample_rate=SAMPLE_RATE,
        decoding_method="greedy_search", provider="cpu")


class AsrService:
    def __init__(self) -> None:
        self._recordings: dict[Any, _Recording] = {}
        self._tasks: set[asyncio.Task] = set()
        self._recognizer: Any = None
        self._load_task: asyncio.Task | None = None
        self._failed = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="asr")
        self._lock = asyncio.Lock()      # одно распознавание за раз

    # ---------- загрузка модели ----------

    def ensure_loading(self, retry: bool = False) -> None:
        """Запускает фоновую загрузку модели, если файлы готовы. Вызывать из event loop."""
        if models_check.resolved_dir("asr") is None:
            return
        if self._load_task is not None and not (retry and self._failed and self._load_task.done()):
            return
        self._failed = False
        self._load_task = asyncio.create_task(self._load())

    async def _load(self) -> None:
        cfg = get_config()
        files = models_check.resolved_files("asr")
        if files is None:
            return
        models_check.set_runtime("asr", "loading")
        started = time.perf_counter()
        try:
            recognizer = await asyncio.to_thread(_create_recognizer, files)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("ASR model load failed")
            self._failed = True
            models_check.set_runtime("asr", "error", f"Не удалось загрузить модель распознавания: {str(exc)[:200]}")
            return
        self._recognizer = recognizer
        models_check.set_runtime("asr", "active")
        logger.info("ASR loaded: id=%s in %.1f s", cfg.models.asr.id, time.perf_counter() - started)

    async def _wait_ready(self) -> Any:
        self.ensure_loading()
        task = self._load_task
        if task is None:
            raise RuntimeError("ASR model files are not ready")
        if not task.done():
            await asyncio.shield(task)
        if self._recognizer is None:
            raise RuntimeError("ASR model is not loaded")
        return self._recognizer

    def _usable(self) -> bool:
        self.ensure_loading()
        return not self._failed and models_check.resolved_dir("asr") is not None

    # ---------- приём записи ----------

    def start(self, conn: _Conn) -> str | None:
        """Открывает приём записи (прежняя запись соединения отбрасывается). Код ошибки или None."""
        if not self._usable():
            return "asr_unavailable"
        self.cancel(conn)
        self._recordings[conn] = _Recording()
        return None

    def feed(self, conn: _Conn, data: bytes) -> str | None:
        """Добавляет бинарный кадр к записи. Кадр без активной записи молча игнорируется."""
        rec = self._recordings.get(conn)
        if rec is None or rec.stopping:
            return None
        limit = int((get_config().asr.max_record_sec + _EXTRA_SEC) * SAMPLE_RATE) * _BYTES_PER_SAMPLE
        if len(data) % _BYTES_PER_SAMPLE:
            self.cancel(conn)
            return "asr_bad_audio"
        if len(rec.buffer) + len(data) > limit:
            self.cancel(conn)
            return "asr_too_long"
        rec.buffer += data
        return None

    def cancel(self, conn: _Conn) -> None:
        """Отбрасывает запись соединения; идущее распознавание не отправит результат."""
        rec = self._recordings.pop(conn, None)
        if rec is not None:
            rec.cancelled = True

    def stop(self, conn: _Conn) -> None:
        """Запускает распознавание записи задачей, чтобы не блокировать приём сообщений."""
        task = asyncio.create_task(self._finish(conn))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def close(self) -> None:
        for conn in list(self._recordings):
            self.cancel(conn)
        for task in list(self._tasks):
            task.cancel()
        if self._load_task is not None:
            self._load_task.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
        logger.info("ASR stopped")

    # ---------- распознавание ----------

    async def _finish(self, conn: _Conn) -> None:
        rec = self._recordings.get(conn)
        if rec is None or rec.stopping:
            await self._send(conn, {"type": "error", "code": "asr_no_recording", "recoverable": True,
                                    "message": "Запись не найдена, попробуйте ещё раз"})
            return
        rec.stopping = True
        cfg = get_config()
        audio_ms = len(rec.buffer) // _BYTES_PER_SAMPLE * 1000 / SAMPLE_RATE
        try:
            if audio_ms < cfg.asr.min_record_sec * 1000:
                await self._send(conn, {"type": "asr.final", "text": "", "audio_ms": round(audio_ms),
                                        "decode_ms": 0})
                return
            result = await self._decode(rec)
            if result is None or rec.cancelled:
                return
            text, decode_ms = result
            logger.debug("ASR done: audio=%.0f ms decode=%.0f ms rtf=%.2f chars=%d", audio_ms, decode_ms,
                         decode_ms / audio_ms, len(text))
            await self._send(conn, {"type": "asr.final", "text": text, "audio_ms": round(audio_ms),
                                    "decode_ms": round(decode_ms)})
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("ASR failed: audio=%.0f ms", audio_ms)
            if not rec.cancelled:
                await self._send(conn, {"type": "error", "code": "asr_failed", "recoverable": True,
                                        "message": "Не удалось распознать речь"})
        finally:
            if self._recordings.get(conn) is rec:
                del self._recordings[conn]

    async def _decode(self, rec: _Recording) -> tuple[str, float] | None:
        recognizer = await self._wait_ready()
        lang = settings_service.language_codes().asr
        tail = get_config().asr.tail_silence_samples
        async with self._lock:
            if rec.cancelled:
                return None
            return await asyncio.get_running_loop().run_in_executor(
                self._executor, _decode_samples, recognizer, bytes(rec.buffer), lang, tail)

    @staticmethod
    async def _send(conn: _Conn, payload: dict[str, Any]) -> None:
        try:
            await conn.send_json(payload)
        except Exception:
            logger.debug("ASR message not delivered: type=%s", payload.get("type"))


asr_service = AsrService()
