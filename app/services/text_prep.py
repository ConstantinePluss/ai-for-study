"""Подготовка текста к озвучке: очистка, предложения, куски для синтеза.

clean()        — убирает код, ссылки, символы разметки, эмодзи;
sentences()    — очистка + деление на предложения + дробление длинных;
Chunker        — собирает предложения в куски (для потока от модели); при tts.split_text: false отдаёт весь текст одним куском;
plan_chunks()  — то же для готового текста целиком (повторное воспроизведение).
"""
import re
import unicodedata

from app.core.config import get_config

_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MARKUP = re.compile(r"[*_#~|<>\[\]{}\\^`]")
_VARIATION = re.compile(r"[\ufe00-\ufe0f\u200b-\u200f\u2060\ufeff]")
_DROP_CATEGORIES = {"So", "Cs", "Co", "Cn"}
# конец предложения; не режем, если дальше строчная буква («т. е. что»); перенос строки режет всегда
_SENTENCE_END = re.compile(r"(?:(?<=[.!?…])|(?<=[.!?…][»”\")]))\s+(?![a-zà-ÿа-яё])|\n+")
_ABBREVIATIONS = {"рис", "стр", "гл", "напр", "см", "им", "т.е", "т.к"}
_CLAUSE_END = re.compile(r"[,;:]\s+")
_TAIL_MIN_CHARS = 40
_NO_LIMIT = 10 ** 9   # режим split_text: false, предложения не дробятся


def clean(text: str) -> str:
    """Текст без кода, ссылок, разметки и эмодзи; пробелы схлопнуты."""
    text = _CODE.sub(" ", text)
    text = _URL.sub(" ", text)
    text = _VARIATION.sub("", text)
    text = _MARKUP.sub(" ", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) not in _DROP_CATEGORIES)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n[ \t]*", "\n", text)).strip()


def _has_speakable(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def _ends_with_abbreviation(piece: str) -> bool:
    if not piece.endswith("."):
        return False
    words = piece[:-1].split()
    return bool(words) and words[-1].lower().strip("(«\"") in _ABBREVIATIONS


def split_sentences(text: str) -> list[str]:
    """Деление на предложения; сокращения вроде «рис.» не считаются концом предложения."""
    result: list[str] = []
    glue = False
    for piece in (p.strip() for p in _SENTENCE_END.split(text)):
        if not piece:
            continue
        if glue and result:
            result[-1] += " " + piece
        else:
            result.append(piece)
        glue = _ends_with_abbreviation(result[-1])
    return result


def split_long(sentence: str, limit: int) -> list[str]:
    """Дробит длинное предложение по запятым и другим паузам, в крайнем случае по пробелам."""
    parts: list[str] = []
    rest = sentence.strip()
    while len(rest) > limit:
        ends = [m.end() for m in _CLAUSE_END.finditer(rest[: limit + 1])]
        cut = ends[-1] if ends and ends[-1] >= limit // 3 else rest.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        parts.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        parts.append(rest)
    return parts


def sentences(text: str, max_chars: int) -> list[str]:
    """Чистые предложения не длиннее max_chars; куски без букв и цифр отбрасываются."""
    result: list[str] = []
    for sentence in split_sentences(clean(text)):
        for part in split_long(sentence, max_chars):
            if _has_speakable(part):
                result.append(part)
    return result


class Chunker:
    """Накапливает предложения и отдаёт куски по правилам из config.tts."""

    def __init__(self) -> None:
        cfg = get_config().tts
        self._min, self._max = cfg.chunk_sentences
        self._max_chars = cfg.chunk_max_chars
        self._whole = not cfg.split_text   # True: ничего не режем, весь текст уходит одним куском
        self._pending: list[str] = []

    def add(self, text: str) -> None:
        self._pending.extend(sentences(text, _NO_LIMIT if self._whole else self._max_chars))

    @property
    def empty(self) -> bool:
        return not self._pending

    def total_chars(self) -> int:
        return sum(len(s) for s in self._pending) + max(0, len(self._pending) - 1)

    def take_all(self) -> str:
        """Весь накопленный текст одним куском."""
        text = " ".join(self._pending)
        self._pending.clear()
        return text

    def take(self, hungry: bool, final: bool) -> str | None:
        """Следующий кусок или None.

        Кусок готов, если набрался максимум предложений или знаков, либо текст закончился (final),
        либо есть свободный синтезатор (hungry) и набран минимум предложений.
        """
        count = len(self._pending)
        if count == 0:
            return None
        if self._whole:
            return self.take_all() if final else None   # ждём конец текста и отдаём его целиком
        if not (final or count >= self._max or self.total_chars() >= self._max_chars
                or (hungry and count >= self._min)):
            return None
        group: list[str] = []
        size = 0
        while self._pending and len(group) < self._max:
            nxt = self._pending[0]
            if group and size + len(nxt) + 1 > self._max_chars:
                break
            group.append(self._pending.pop(0))
            size += len(nxt) + 1
        if final and self._pending:
            rest = sum(len(s) + 1 for s in self._pending)
            if rest < _TAIL_MIN_CHARS and size + rest <= self._max_chars:
                group.extend(self._pending)
                self._pending.clear()
        return " ".join(group)


def plan_chunks(parts: list[str]) -> list[str]:
    """Куски для готового текста. Короткий текст (до single_chunk_max_chars) идёт одним куском."""
    chunker = Chunker()
    for part in parts:
        chunker.add(part)
    if chunker.empty:
        return []
    cfg = get_config().tts
    if not cfg.split_text or chunker.total_chars() <= cfg.single_chunk_max_chars:
        return [chunker.take_all()]
    result: list[str] = []
    while (chunk := chunker.take(hungry=True, final=True)) is not None:
        result.append(chunk)
    return result
