"""Загрузки изображений: проверка сигнатуры, сжатие до 2048 px, data/uploads."""
import io
import logging
import re
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from app.core import paths

logger = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024
MAX_SIDE = 2048
_ID_RE = re.compile(r"[0-9a-f]{32}")
_MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
_DOC_EXTS = ("txt", "pdf", "docx")
_EXTS = (*_MIME, *_DOC_EXTS)
DOC_MAX_CHARS = 20000       # сколько текста документа уходит в модель
_DOC_MIME = {"txt": "text/plain; charset=utf-8", "pdf": "application/pdf",
             "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}

Image.MAX_IMAGE_PIXELS = 50_000_000  # защита от «бомб» распаковки


class UploadError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _detect(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def mime_for(path: Path) -> str:
    ext = path.suffix.lstrip(".")
    return _MIME.get(ext) or _DOC_MIME.get(ext, "application/octet-stream")


def is_image(upload_id: str) -> bool:
    path = find(upload_id)
    return path is not None and path.suffix.lstrip(".") in _MIME


def _doc_kind(data: bytes, name: str) -> str | None:
    ext = Path(name).suffix.lower().lstrip(".")
    if ext == "pdf" and data.startswith(b"%PDF"):
        return "pdf"
    if ext == "docx" and data.startswith(b"PK"):
        return "docx"
    if ext == "txt" and b"\x00" not in data[:4096]:
        return "txt"
    return None


def _extract_text(data: bytes, kind: str) -> str:
    if kind == "txt":
        for enc in ("utf-8-sig", "cp1251"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", "replace")
    if kind == "docx":
        import zipfile
        from xml.etree import ElementTree as ET
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                raise ValueError("too large")
            root = ET.fromstring(z.read("word/document.xml"))
        lines = ["".join(t.text or "" for t in p.iter(ns + "t")) for p in root.iter(ns + "p")]
        return "\n".join(lines)
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    out, size = [], 0
    for page in reader.pages:
        out.append(page.extract_text() or "")
        size += len(out[-1])
        if size > DOC_MAX_CHARS * 2:
            break
    return "\n".join(out)


def save_document(data: bytes, name: str) -> dict[str, Any]:
    """Сохраняет Word/PDF/TXT; текст достаётся при отправке в модель."""
    if len(data) > MAX_BYTES:
        raise UploadError(413, "Файл слишком большой (максимум 10 МБ)")
    kind = _doc_kind(data, name)
    if kind is None:
        raise UploadError(415, "Поддерживаются PNG, JPEG, WebP, PDF, DOCX и TXT")
    try:
        text = _extract_text(data, kind)
    except Exception as exc:
        raise UploadError(422, "Не удалось прочитать документ") from exc
    if not text.strip():
        raise UploadError(422, "В документе не найден текст (возможно, это скан)")
    upload_id = uuid.uuid4().hex
    paths.UPLOADS.mkdir(parents=True, exist_ok=True)
    (paths.UPLOADS / f"{upload_id}.{kind}").write_bytes(data)
    (paths.UPLOADS / f"{upload_id}.name").write_text(Path(name).name[:120], encoding="utf-8")
    logger.info("Document saved: id=%s type=%s size=%d chars=%d", upload_id, kind, len(data), len(text))
    return {"id": upload_id, "kind": kind, "name": Path(name).name[:120], "size": len(data), "mime": _DOC_MIME[kind]}


def info(upload_id: str) -> dict[str, Any] | None:
    path = find(upload_id)
    if path is None:
        return None
    ext = path.suffix.lstrip(".")
    name_file = paths.UPLOADS / f"{upload_id}.name"
    name = name_file.read_text(encoding="utf-8") if name_file.is_file() else path.name
    return {"id": upload_id, "kind": ext if ext in _DOC_EXTS else "image", "name": name,
            "size": path.stat().st_size}


def document_text(upload_id: str) -> tuple[str, str] | None:
    """(имя, текст) документа для модели или None, если это не документ."""
    path = find(upload_id)
    ext = path.suffix.lstrip(".") if path else ""
    if path is None or ext not in _DOC_EXTS:
        return None
    try:
        text = _extract_text(path.read_bytes(), ext)
    except Exception:
        logger.warning("Document read failed: id=%s", upload_id)
        return None
    text = text.strip()
    if len(text) > DOC_MAX_CHARS:
        text = text[:DOC_MAX_CHARS] + "\n[…текст обрезан]"
    return info(upload_id)["name"], text


def save_image(data: bytes) -> dict[str, Any]:
    """Проверяет и сжимает изображение. Метаданные (EXIF, GPS) не сохраняются."""
    if len(data) > MAX_BYTES:
        raise UploadError(413, "Файл слишком большой (максимум 10 МБ)")
    kind = _detect(data)
    if kind is None:
        raise UploadError(415, "Поддерживаются только PNG, JPEG и WebP")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (OSError, Image.DecompressionBombError, ValueError) as exc:
        raise UploadError(422, "Не удалось прочитать изображение") from exc

    img = ImageOps.exif_transpose(img)
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    if kind == "jpg":
        img.convert("RGB").save(out, "JPEG", quality=85, optimize=True)
    elif kind == "webp":
        img.convert("RGBA" if "A" in img.getbands() else "RGB").save(out, "WEBP", quality=85)
    else:
        img.save(out, "PNG", optimize=True)

    upload_id = uuid.uuid4().hex
    paths.UPLOADS.mkdir(parents=True, exist_ok=True)
    (paths.UPLOADS / f"{upload_id}.{kind}").write_bytes(out.getvalue())
    logger.info("Upload saved: id=%s type=%s in=%d out=%d size=%dx%d",
                upload_id, kind, len(data), out.tell(), img.width, img.height)
    return {"id": upload_id, "width": img.width, "height": img.height,
            "size": out.tell(), "mime": _MIME[kind]}


def find(upload_id: str) -> Path | None:
    if not _ID_RE.fullmatch(upload_id or ""):
        return None
    for ext in _EXTS:
        path = paths.UPLOADS / f"{upload_id}.{ext}"
        if path.is_file():
            return path
    return None



def delete(upload_id: str) -> bool:
    path = find(upload_id)
    if path is None:
        return False
    path.unlink(missing_ok=True)
    (paths.UPLOADS / f"{upload_id}.name").unlink(missing_ok=True)
    return True


def read(upload_id: str) -> tuple[bytes, str] | None:
    """Байты и MIME для отправки в LLM."""
    path = find(upload_id)
    if path is None:
        return None
    return path.read_bytes(), mime_for(path)
