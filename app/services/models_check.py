"""Проверка файлов моделей ASR и TTS и их статусы.

Статусы: absent, broken, ready — определяет эта проверка по файлам.
downloading — идёт автозагрузка (состояние берётся из services/downloads).
loading, active, error — выставляют сервисы asr/tts через set_runtime().

Модель ищется по пути из config (models.*.dir), затем в папке проекта {app}\\models.
Если нигде нет и включён models.auto_download, она скачивается в папку проекта.
"""
import logging
import threading
from pathlib import Path
from typing import Any, Callable, Literal

from app.core.config import default_model_dir, get_config, model_dir
from app.services.downloads import downloads
from app.services.settings import settings_service

logger = logging.getLogger(__name__)

Kind = Literal["asr", "tts"]
KINDS: tuple[Kind, ...] = ("asr", "tts")
_LABELS = {"asr": "распознавания речи", "tts": "озвучки"}
_REASONS = {
    "missing": "не найден",
    "empty": "пустой",
    "small": "слишком маленький, возможно скачан не полностью",
    "lfs": "является заглушкой Git LFS, а не настоящим файлом",
    "html": "содержит веб-страницу вместо модели, скачивание не удалось",
}
_RUNTIME_OK = {"loading", "active", "error"}
_NOT_USABLE = ("absent", "broken", "downloading")
_PHASE_TEXT = {"selecting": "выбор быстрого источника", "downloading": "скачивание", "verifying": "проверка файла", "extracting": "распаковка"}

_lock = threading.Lock()
_cache: dict[str, dict[str, Any]] = {}
_runtime: dict[str, tuple[str, str]] = {}
_ready_hook: Callable[[], None] | None = None


def _problem(path: Path, min_bytes: int) -> str | None:
    """Код проблемы файла или None. Минимальный размер применяется только к .onnx."""
    try:
        if not path.is_file():
            return "missing"
        size = path.stat().st_size
        if size == 0:
            return "empty"
        with path.open("rb") as fh:
            head = fh.read(256)
    except OSError:
        return "missing"
    if head.startswith(b"version https://git-lfs"):
        return "lfs"
    if head.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
        return "html"
    if path.suffix == ".onnx" and size < min_bytes:
        return "small"
    return None


def _folders(base: Path) -> list[Path]:
    """Сама папка и подпапки до 2 уровней (onnx/, sherpa/ и т.п.), скрытые вроде .cache пропускаются."""
    def children(folder: Path) -> list[Path]:
        try:
            return sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            return []
    level1 = children(base)
    return [base, *level1, *(sub for folder in level1 for sub in children(folder))]


def _find(names: list[str], folders: list[Path], min_bytes: int) -> tuple[Path | None, str, str]:
    """Первый исправный файл по списку имён: (путь, код проблемы, имя проблемного файла)."""
    problem, problem_name = "missing", names[0]
    for name in names:
        for folder in folders:
            code = _problem(folder / name, min_bytes)
            if code is None:
                return folder / name, "", ""
            if code != "missing" and problem == "missing":
                problem, problem_name = code, name
    return None, problem, problem_name


def _detect_variant(found: dict[str, Path], fallback: str) -> str:
    """int8 / full / mixed по именам найденных .onnx."""
    kinds = {"int8" if ".int8." in path.name else "full" for path in found.values() if path.suffix == ".onnx"}
    if len(kinds) == 1:
        return kinds.pop()
    return "mixed" if kinds else fallback


def _inspect(kind: Kind) -> dict[str, Any]:
    cfg = getattr(get_config().models, kind)
    configured = model_dir(kind)
    custom = getattr(settings_service.get(), f"{kind}_dir", "")
    bases = [Path(custom)] if custom else []
    bases.append(configured)
    if default_model_dir(kind) != configured:        # запасная папка проекта, куда идёт автозагрузка
        bases.append(default_model_dir(kind))
    roots = [_folders(base) for base in bases]
    min_bytes = cfg.min_size_kb * 1024
    found: dict[str, Path] = {}
    bad: list[dict[str, str]] = []
    for key, names in cfg.files.items():             # каждый файл ищется независимо: сначала в папке
        hit, problem, problem_name = None, "missing", names[0]      # разработчика, потом в проекте
        for folders in roots:
            path, code, name = _find(names, folders, min_bytes)
            if path is not None:
                hit = path
                break
            if code != "missing" and problem == "missing":
                problem, problem_name = code, name
        if hit is not None:
            found[key] = hit
        else:
            bad.append({"name": " / ".join(names) if problem == "missing" else problem_name, "problem": problem})
    label = _LABELS[kind]
    if not found and all(f["problem"] == "missing" for f in bad):
        status = "absent"
        message = ""
        logger.info("Model %s absent: folder %s, files %s", kind, configured, "; ".join(f["name"] for f in bad))
    elif bad:
        status = "broken"
        message = "Файлы модели повреждены или скачаны не полностью"
        logger.warning("Model %s broken: %s (folder %s)", kind, bad, configured)
    else:
        status, message = "ready", ""
    variant = _detect_variant(found, cfg.variant)
    folder = next(iter(found.values())).parent if found and status != "absent" else configured
    return {"id": cfg.id, "variant": variant, "status": status, "message": message, "dir": str(folder),
            "files": {key: str(path) for key, path in found.items()}, "problems": bad}


def recheck(retry: bool = False, auto: bool = True) -> dict[str, dict[str, Any]]:
    """Повторная проверка файлов. retry=True сбрасывает прошлую неудачу автозагрузки.

    auto=False не запускает загрузку (вызов из самой загрузки, чтобы не зациклиться).
    """
    with _lock:
        for kind in KINDS:
            result = _inspect(kind)
            _cache[kind] = result
            if result["status"] != "ready":
                _runtime.pop(kind, None)
            logger.info("Model check: %s id=%s status=%s variant=%s", kind, result["id"], result["status"],
                        result["variant"] or "-")
            if result["status"] == "ready":
                logger.info("Model %s files: %s", kind, result["files"])
    if auto and get_config().models.auto_download:
        for kind in KINDS:
            if _cache[kind]["status"] in ("absent", "broken") and is_enabled(kind):
                _autodownload(kind, retry)
    return statuses()


def is_enabled(kind: Kind) -> bool:
    """Пользователь не отключил компонент в настройках."""
    s = settings_service.get()
    return s.tts_enabled if kind == "tts" else s.asr_enabled


def download_now(kind: Kind) -> None:
    """Ручная загрузка модели из настроек: работает и при models.auto_download = false."""
    recheck(auto=False)
    if _cache[kind]["status"] in ("absent", "broken"):
        _autodownload(kind, True)


def set_custom_dir(kind: Kind, path: str) -> dict[str, Any]:
    """Указать папку с уже скачанной моделью ("" = сбросить). ValueError, если папка не подходит."""
    path = path.strip().strip('"')
    if path:
        folder = Path(path).expanduser()
        if not folder.is_dir():
            raise ValueError("папка не найдена")
        settings_service.update({f"{kind}_dir": str(folder)})
        recheck(auto=False)
        if _cache[kind]["status"] != "ready":
            settings_service.update({f"{kind}_dir": ""})
            recheck(auto=False)
            raise ValueError("в папке нет нужных файлов модели (искал и в подпапках)")
    else:
        settings_service.update({f"{kind}_dir": ""})
        recheck(auto=False)
    return statuses()


def _autodownload(kind: Kind, retry: bool) -> None:
    if retry:
        downloads.clear_failed(kind)
    if downloads.failed(kind) or downloads.active(kind) or downloads.any_active():
        return
    cfg = getattr(get_config().models, kind)
    target = default_model_dir(kind)
    logger.info("Model %s not found, downloading to %s", kind, target)
    downloads.start(kind, cfg, target, _on_download_finished)


def _on_download_finished(kind: str, ok: bool) -> None:
    """Вызывается из потока загрузки: перепроверяет файлы и будит сервисы речи."""
    result = recheck(auto=False)
    if ok and result[kind]["status"] in ("absent", "broken"):
        downloads.mark_failed(kind, f"архив скачан, но модель не прошла проверку")
    if _ready_hook is not None:
        _ready_hook()


def stop_download(kind: Kind) -> None:
    downloads.stop(kind)


def set_ready_hook(fn: Callable[[], None]) -> None:
    """Функция, которую вызывают после завершения загрузки (из любого потока)."""
    global _ready_hook
    _ready_hook = fn


def _download_text(info: dict[str, Any]) -> str:
    phase = _PHASE_TEXT.get(info["phase"], info["phase"])
    if info["phase"] != "downloading" or not info["total"]:
        return f"Загрузка: {phase}…"
    mb = 1024 * 1024
    text = f"Загрузка: {info['done'] / mb:.0f} из {info['total'] / mb:.0f} МБ"
    if info["speed"] > 0:
        text += f", {info['speed'] / mb:.1f} МБ/с"
    if info.get("source"):
        text += f" [{info['source']}]"
    if info["eta_sec"] is not None:
        text += f", осталось около {info['eta_sec']} с"
    return text


def statuses() -> dict[str, dict[str, Any]]:
    """Текущие статусы с учётом загрузки и сервисов. Файлы проверяются при первом обращении."""
    with _lock:
        missing = [k for k in KINDS if k not in _cache]
    if missing:
        return recheck()
    with _lock:
        out: dict[str, dict[str, Any]] = {}
        for kind in KINDS:
            item = dict(_cache[kind])
            progress = downloads.info(kind)
            if progress is not None and item["status"] in ("absent", "broken"):
                item["status"], item["message"] = "downloading", _download_text(progress)
                item["download"] = {k: progress[k] for k in ("phase", "done", "total", "speed", "eta_sec")}
            elif item["status"] in ("absent", "broken") and downloads.failed(kind):
                item["message"] = f"Загрузка не удалась: {downloads.failed(kind)}"
            elif item["status"] == "ready" and kind in _runtime:
                item["status"], extra = _runtime[kind]
                if extra:
                    item["message"] = extra
            item["partial"] = (item["status"] in ("absent", "broken") and progress is None
                               and downloads.has_partial(default_model_dir(kind)))
            item["enabled"] = is_enabled(kind)
            out[kind] = item
        return out


def resolved_dir(kind: Kind) -> Path | None:
    """Папка с проверенными файлами модели или None, если модель не готова."""
    info = statuses()[kind]
    if not info["enabled"]:
        return None
    return Path(info["dir"]) if info["status"] not in _NOT_USABLE else None


def resolved_files(kind: Kind) -> dict[str, Path] | None:
    """Найденные файлы модели (ключ из config -> полный путь) или None, если модель не готова."""
    info = statuses()[kind]
    if info["status"] in _NOT_USABLE or not info["enabled"]:
        return None
    return {key: Path(path) for key, path in info["files"].items()}


def set_runtime(kind: Kind, status: str, message: str = "") -> None:
    """Статус загрузки модели (loading, active, error); действует только для готовых файлов."""
    if status not in _RUNTIME_OK:
        raise ValueError(f"Недопустимый статус: {status}")
    with _lock:
        _runtime[kind] = (status, message)
