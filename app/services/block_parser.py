"""Потоковый разбор ответа модели: теги show, speech, check, type, next.

Конечный автомат принимает куски текста и выдаёт события:
  show    — очередная порция текста для экрана;
  speech  — готовое предложение для озвучки;
  check   — вердикт проверки ответа ученика (correct / wrong);
  type    — вид блока (explain / task);
  next    — модель отметила, что дальше есть что объяснять.

Устойчив к незакрытым и перепутанным тегам. Если ответ начался не с тега,
весь текст считается show. Текст вне тегов до первого <show> тоже идёт на экран
(модели часто пишут <type>…</type> и сразу текст). Блоки <think> игнорируются.
Знак ударения U+0301 остаётся только в speech, из show он вырезается.
Если speech не пришёл, он строится из show; если не пришёл и show, на экран идёт
весь очищенный от тегов ответ, чтобы пользователь никогда не получал пустоту.
"""
import re
from dataclasses import dataclass

_TAG_RE = re.compile(r"<\s*(/?)\s*(show|speech|check|type|next|think|thinking|reasoning)\s*(/?)\s*>", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")
_STRESS = "\u0301"  # знак ударения нужен только озвучке, на экране его быть не должно
_MAX_PARTIAL_TAG = 12  # длиннейший тег "</speech >" плюс запас


@dataclass
class Event:
    kind: str
    value: str = ""


def simplify_markdown(text: str) -> str:
    """Грубое упрощение Markdown и LaTeX до читаемого текста для озвучки."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\$\$?([^$]*)\$\$?", r"\1", text)
    text = re.sub(r"\\[a-zA-Z]+", " ", text)
    text = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|\d+[.)]|>)\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`~|{}\\]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_END.split(text)]
    return [p for p in parts if p]


class BlockParser:
    def __init__(self) -> None:
        self._buf = ""
        self._raw = ""                 # весь ответ целиком, на случай запасного разбора
        self._show_seen = False        # тег show уже встречался
        self._mode: str | None = None  # None пока не ясно, "plain" или "tagged"
        self._tag: str | None = None
        self._content = ""             # накопленное содержимое speech/check/type
        self.show_text = ""
        self.speech: list[str] = []
        self.kind = ""
        self.check = ""
        self.has_next = False

    # ---------- публичный интерфейс ----------

    def feed(self, chunk: str) -> list[Event]:
        self._buf += chunk
        self._raw += chunk
        return self._drain(final=False)

    def finish(self) -> list[Event]:
        events = self._drain(final=True)
        if self._tag is not None:
            self._end_tag(events)
        if not self.show_text.strip():
            self._fallback_show(events)
        if not self.speech and self.show_text.strip():
            for sentence in split_sentences(simplify_markdown(self.show_text)):
                self.speech.append(sentence)
                events.append(Event("speech", sentence))
        return events

    # ---------- внутренняя логика ----------

    def _fallback_show(self, events: list[Event]) -> None:
        """show пуст: берём speech, а если и его нет, весь ответ без тегов и блоков размышлений."""
        text = " ".join(self.speech).strip()
        if not text:
            cleaned = re.sub(r"<\s*(think|thinking|reasoning|type|check)\s*>.*?<\s*/\s*\1\s*>", " ", self._raw,
                             flags=re.DOTALL | re.IGNORECASE)
            text = _TAG_RE.sub(" ", cleaned).strip()
        text = text.replace(_STRESS, "")
        if text:
            self.show_text = text
            events.append(Event("show", text))

    def _drain(self, final: bool) -> list[Event]:
        events: list[Event] = []
        if self._mode is None:
            stripped = self._buf.lstrip()
            if not stripped:
                return events
            self._buf = stripped
            if stripped[0] == "<":
                self._mode = "tagged"
            else:
                self._mode = "plain"
                self._tag = "show"
                self._show_seen = True
        while True:
            match = _TAG_RE.search(self._buf)
            if self._tag is None:
                end = match.start() if match else self._safe_end(final)
                self._on_stray(self._buf[:end], events)
                if match is None:
                    self._buf = self._buf[end:]
                    break
                self._buf = self._buf[match.end():]
                self._on_tag(match, events)
                continue
            end = match.start() if match else self._safe_end(final)
            self._on_text(self._buf[:end], events)
            if match is None:
                self._buf = self._buf[end:]
                break
            self._buf = self._buf[match.end():]
            self._on_tag(match, events)
        return events

    def _on_stray(self, text: str, events: list[Event]) -> None:
        """Текст вне тегов: до первого <show> считаем его показываемым, после show отбрасываем."""
        text = text.replace(_STRESS, "")
        if self._show_seen or not text:
            return
        if not self.show_text:
            text = text.lstrip()
            if not text:
                return
        self.show_text += text
        events.append(Event("show", text))

    def _safe_end(self, final: bool) -> int:
        """Граница текста, который точно не является началом тега."""
        if final:
            return len(self._buf)
        cut = self._buf.rfind("<")
        if cut != -1 and ">" not in self._buf[cut:] and len(self._buf) - cut <= _MAX_PARTIAL_TAG:
            return cut
        return len(self._buf)

    def _partial_tail(self) -> str:
        """Вне тегов остаётся только возможное начало тега."""
        cut = self._buf.rfind("<")
        if cut != -1 and ">" not in self._buf[cut:] and len(self._buf) - cut <= _MAX_PARTIAL_TAG:
            return self._buf[cut:]
        return ""

    def _on_tag(self, match: re.Match[str], events: list[Event]) -> None:
        closing, name, self_closing = bool(match.group(1)), match.group(2).lower(), bool(match.group(3))
        if closing:
            if name == self._tag:
                self._end_tag(events)
            return
        if self._tag is not None:
            self._end_tag(events)  # новый тег без закрытия предыдущего
        if name == "next":
            if not self.has_next:
                self.has_next = True
                events.append(Event("next"))
            return
        if self_closing:
            return
        self._tag = name
        self._content = ""
        if name == "show":
            self._show_seen = True

    def _on_text(self, text: str, events: list[Event]) -> None:
        if not text:
            return
        if self._tag == "show":
            text = text.replace(_STRESS, "")
            if not self.show_text:
                text = text.lstrip()
            if text:
                self.show_text += text
                events.append(Event("show", text))
        elif self._tag == "speech":
            self._content += text
            self._flush_speech(events, final=False)
        else:
            self._content += text

    def _flush_speech(self, events: list[Event], final: bool) -> None:
        pieces = _SENTENCE_END.split(self._content)
        rest = "" if final else pieces.pop()
        for piece in pieces:
            self._emit_speech(piece, events)
        self._content = rest
        if final:
            self._content = ""

    def _emit_speech(self, raw: str, events: list[Event]) -> None:
        sentence = simplify_markdown(raw)
        if sentence:
            self.speech.append(sentence)
            events.append(Event("speech", sentence))

    def _end_tag(self, events: list[Event]) -> None:
        tag = self._tag
        if tag == "speech":
            self._flush_speech(events, final=True)
        elif tag in ("check", "type"):
            value = self._content.strip().lower()
            if value:
                if tag == "check":
                    self.check = value
                else:
                    self.kind = value
                events.append(Event(tag, value))
        self._tag = None
        self._content = ""
