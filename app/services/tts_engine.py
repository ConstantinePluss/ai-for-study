"""Движок синтеза и постобработка звука.

Если найдены файлы sherpa-onnx (unicode_indexer.bin, voice.bin), работает пул sherpa-onnx OfflineTts:
ключи файлов совпадают с полями OfflineTtsSupertonicModelConfig. Если у модели оригинальные .json от Supertone
(полная версия), синтез идёт напрямую через ONNX Runtime (services/tts_ort.py).
"""
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.services.tts_ort import DEFAULT_SPEED as DEFAULT_ORT_SPEED
from app.services.tts_voices import VOICES

logger = logging.getLogger(__name__)

_SILENCE_FRACTION = 0.03   # порог тишины: доля от пика
_SILENCE_MARGIN_MS = 15    # запас вокруг речи при обрезке
_FADE_MS = 8
_MIN_PEAK = 1e-4


@dataclass
class Synthesized:
    pcm: bytes             # int16 little-endian, моно; пусто, если синтез дал тишину
    sample_rate: int
    synth_ms: float
    audio_ms: float


def voice_sid(voice: str) -> int:
    """Номер голоса по имени (F1..F5, M1..M5); неизвестное имя даёт первый голос."""
    if voice in VOICES:
        return VOICES.index(voice)
    logger.warning("Unknown tts.voice=%s, using %s", voice, VOICES[0])
    return 0


def finalize_audio(samples: Any, sample_rate: int) -> bytes:
    """Обрезает тишину по краям, добавляет fade и переводит в PCM16. Пустые байты = нет звука."""
    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    if data.size == 0:
        return b""
    peak = float(np.max(np.abs(data)))
    if peak < _MIN_PEAK:
        return b""
    loud = np.flatnonzero(np.abs(data) >= peak * _SILENCE_FRACTION)
    margin = int(sample_rate * _SILENCE_MARGIN_MS / 1000)
    start = max(0, int(loud[0]) - margin)
    end = min(data.size, int(loud[-1]) + 1 + margin)
    data = data[start:end].copy()
    fade = min(int(sample_rate * _FADE_MS / 1000), data.size // 2)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        data[:fade] *= ramp
        data[-fade:] *= ramp[::-1]
    return (np.clip(data, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def pitch_factor(semitones: float) -> float:
    """Во сколько раз меняется частота при сдвиге на заданное число полутонов."""
    return 2.0 ** (semitones / 12.0)


def shift_pitch(samples: Any, factor: float) -> np.ndarray:
    """Меняет тембр передискретизацией: factor > 1 выше и короче. Длительность вернёт синтез (см. speed)."""
    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    if abs(factor - 1.0) < 1e-3 or data.size < 2:
        return data
    count = max(2, int(round(data.size / factor)))
    return np.interp(np.linspace(0, data.size - 1, count), np.arange(data.size), data).astype(np.float32)


class EnginePool:
    """Пул OfflineTts: столько экземпляров, сколько рабочих потоков, чтобы синтез шёл параллельно."""

    def __init__(self, files: dict[str, Path], workers: int) -> None:
        self._files = files
        self._threads = max(1, (os.cpu_count() or 1) // workers)
        self._free: queue.Queue[Any] = queue.Queue()
        self.sample_rate = 0
        self._ort_mode = any(files[key].suffix.lower() == ".json" for key in ("unicode_indexer", "voice_style"))
        self._ort: Any = None
        self._ort_lock = threading.Lock()

    def _create_ort(self) -> None:
        from app.services.tts_ort import OrtSupertonic

        with self._ort_lock:  # сессии потокобезопасны: один экземпляр на все рабочие потоки
            if self._ort is None:
                self._ort = OrtSupertonic(self._files, self._threads * 2)
                self.sample_rate = self._ort.sample_rate

    def create_one(self) -> None:
        """Создаёт один экземпляр (долго: читает модель). Вызывается из рабочего потока."""
        if self._ort_mode:
            self._create_ort()
            return
        import sherpa_onnx  # импорт здесь: пакет тяжёлый и нужен только при озвучке

        paths = {key: str(path) for key, path in self._files.items()}
        model = sherpa_onnx.OfflineTtsModelConfig(
            supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(**paths),
            num_threads=self._threads, debug=False, provider="cpu")
        engine = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model, max_num_sentences=1))
        self.sample_rate = int(engine.sample_rate)
        self._free.put(engine)

    def synthesize(self, text: str, sid: int, lang: str, steps: int, pitch: float = 0.0) -> Synthesized:
        """Синтез одного куска. Блокирующий вызов: запускать в потоке.

        pitch — тембр в полутонах: синтез идёт медленнее/быстрее в нужное число раз, а затем звук
        передискретизируется, поэтому темп речи остаётся прежним, меняется только высота голоса.
        """
        factor = pitch_factor(pitch)
        if self._ort_mode:
            started = time.perf_counter()
            samples = self._ort.synthesize(text, VOICES[sid], lang, steps, speed=DEFAULT_ORT_SPEED / factor)
            synth_ms = (time.perf_counter() - started) * 1000
            pcm = finalize_audio(shift_pitch(samples, factor), self.sample_rate)
            return Synthesized(pcm, self.sample_rate, synth_ms, len(pcm) / 2 / self.sample_rate * 1000)
        import sherpa_onnx

        gen = sherpa_onnx.GenerationConfig()
        gen.sid = sid
        gen.num_steps = steps
        gen.speed = 1.0 / factor
        gen.extra = {"lang": lang}
        engine = self._free.get()
        try:
            started = time.perf_counter()
            audio = engine.generate(text, gen)
            synth_ms = (time.perf_counter() - started) * 1000
        finally:
            self._free.put(engine)
        rate = int(audio.sample_rate)
        pcm = finalize_audio(shift_pitch(audio.samples, factor), rate)
        return Synthesized(pcm, rate, synth_ms, len(pcm) / 2 / rate * 1000)

    def close(self) -> None:
        while True:
            try:
                self._free.get_nowait()
            except queue.Empty:
                return
