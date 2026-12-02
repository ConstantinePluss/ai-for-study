"""Синтез Supertonic 3 напрямую через ONNX Runtime (полная модель Supertone с файлами .json).

sherpa-onnx читает только свои .bin (unicode_indexer.bin, voice.bin), а оригинальная модель Supertone
содержит unicode_indexer.json и voice_styles/*.json. Этот движок повторяет официальный py/helper.py:
текст нормализуется, оборачивается в <lang>...</lang>, символы переводятся через unicode_indexer.json,
дальше duration_predictor -> text_encoder -> vector_estimator (по шагам) -> vocoder.
Сессии потокобезопасны, поэтому один экземпляр обслуживает все рабочие потоки пула.
"""
import json
import logging
import re
import threading
from pathlib import Path
from unicodedata import normalize

import numpy as np

logger = logging.getLogger(__name__)

LANGS = frozenset(
    "ar bg hr cs da nl en et fi fr de el hi hu id it ja ko lv lt pl pt ro ru sk sl es sv tr uk vi na".split())
DEFAULT_SPEED = 1.05

_EMOJI = re.compile("[\U0001f600-\U0001f64f\U0001f300-\U0001f5ff\U0001f680-\U0001f6ff\U0001f700-\U0001f77f"
                    "\U0001f780-\U0001f7ff\U0001f800-\U0001f8ff\U0001f900-\U0001f9ff\U0001fa00-\U0001fa6f"
                    "\U0001fa70-\U0001faff\u2600-\u26ff\u2700-\u27bf\U0001f1e6-\U0001f1ff]+", flags=re.UNICODE)
_REPLACE = {"–": "-", "‑": "-", "—": "-", "¯": " ", "_": " ", "“": '"', "”": '"', "‘": "'", "’": "'",
            "´": "'", "`": "'", "[": " ", "]": " ", "|": " ", "/": " ", "#": " ", "→": " ", "←": " "}
_SPECIAL = re.compile("[♥☆♡©\\\\]")
_END = re.compile(r"[.!?;:,'\"')\]}…。」』】〉》›»]$")


def preprocess_text(text: str, lang: str) -> str:
    """Нормализация текста как в официальном helper.py и обёртка языковым тегом."""
    text = normalize("NFKD", text)
    text = _EMOJI.sub("", text)
    for src, dst in _REPLACE.items():
        text = text.replace(src, dst)
    text = _SPECIAL.sub("", text)
    text = text.replace("@", " at ")
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    if text and not _END.search(text):
        text += "."
    lang = lang if lang in LANGS else "na"
    return f"<{lang}>{text}</{lang}>"


def _length_to_mask(lengths: np.ndarray, max_len: int | None = None) -> np.ndarray:
    max_len = int(max_len or lengths.max())
    mask = (np.arange(max_len) < np.expand_dims(lengths, axis=1)).astype(np.float32)
    return mask.reshape(-1, 1, max_len)


class OrtSupertonic:
    def __init__(self, files: dict[str, Path], threads: int) -> None:
        import onnxruntime as ort  # импорт здесь: пакет нужен только для полной модели

        cfg = json.loads(Path(files["tts_json"]).read_text(encoding="utf-8"))
        self.sample_rate = int(cfg["ae"]["sample_rate"])
        self._base_chunk = int(cfg["ae"]["base_chunk_size"])
        self._compress = int(cfg["ttl"]["chunk_compress_factor"])
        self._latent_dim = int(cfg["ttl"]["latent_dim"])
        self._indexer = json.loads(Path(files["unicode_indexer"]).read_text(encoding="utf-8"))
        self._style_dir = Path(files["voice_style"]).parent
        self._styles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._styles_lock = threading.Lock()

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        providers = ["CPUExecutionProvider"]

        def load(key: str) -> "ort.InferenceSession":
            return ort.InferenceSession(str(files[key]), sess_options=opts, providers=providers)

        self._dp = load("duration_predictor")
        self._enc = load("text_encoder")
        self._vec = load("vector_estimator")
        self._voc = load("vocoder")

    def _style(self, voice: str) -> tuple[np.ndarray, np.ndarray]:
        with self._styles_lock:
            if voice not in self._styles:
                path = self._style_dir / f"{voice}.json"
                if not path.is_file():
                    raise FileNotFoundError(f"Нет файла голоса: {path}")
                data = json.loads(path.read_text(encoding="utf-8"))
                ttl, dp = data["style_ttl"], data["style_dp"]
                self._styles[voice] = (
                    np.asarray(ttl["data"], dtype=np.float32).reshape(1, ttl["dims"][1], ttl["dims"][2]),
                    np.asarray(dp["data"], dtype=np.float32).reshape(1, dp["dims"][1], dp["dims"][2]))
            return self._styles[voice]

    def _text_ids(self, text: str) -> tuple[np.ndarray, np.ndarray]:
        ids = [self._indexer[ord(ch)] for ch in text if ord(ch) < len(self._indexer)]
        ids = [i for i in ids if i >= 0]
        arr = np.asarray([ids], dtype=np.int64)
        return arr, _length_to_mask(np.asarray([len(ids)], dtype=np.int64))

    def synthesize(self, text: str, voice: str, lang: str, steps: int,
                   speed: float = DEFAULT_SPEED) -> np.ndarray:
        """Один кусок текста -> float32 моно при self.sample_rate."""
        style_ttl, style_dp = self._style(voice)
        text_ids, text_mask = self._text_ids(preprocess_text(text, lang))
        if text_ids.shape[1] == 0:
            return np.zeros(0, dtype=np.float32)

        dur = self._dp.run(None, {"text_ids": text_ids, "style_dp": style_dp, "text_mask": text_mask})[0]
        dur = np.asarray(dur, dtype=np.float32).reshape(1) / speed
        text_emb = self._enc.run(None, {"text_ids": text_ids, "style_ttl": style_ttl,
                                        "text_mask": text_mask})[0]

        chunk = self._base_chunk * self._compress
        wav_len = (dur * self.sample_rate).astype(np.int64)
        latent_len = int((int(wav_len.max()) + chunk - 1) // chunk)
        latent_mask = _length_to_mask((wav_len + chunk - 1) // chunk, latent_len)
        xt = np.random.randn(1, self._latent_dim * self._compress, latent_len).astype(np.float32) * latent_mask

        total = np.asarray([steps], dtype=np.float32)
        for step in range(steps):
            xt = self._vec.run(None, {
                "noisy_latent": xt, "text_emb": text_emb, "style_ttl": style_ttl, "text_mask": text_mask,
                "latent_mask": latent_mask, "current_step": np.asarray([step], dtype=np.float32),
                "total_step": total})[0]
        wav = self._voc.run(None, {"latent": xt})[0]
        return np.asarray(wav, dtype=np.float32).reshape(-1)[: int(self.sample_rate * float(dur[0]))]
