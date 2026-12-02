"""Автозагрузка моделей в папку проекта: .part + Range, SHA-256, безопасная распаковка.

Работает в фоновом потоке (по одному на тип модели). Состояние читается из любого потока
через info(). Статусы absent/broken/ready по-прежнему определяет models_check, а этот модуль
только скачивает и раскладывает файлы. Прерванная загрузка продолжается с места обрыва.
"""
import hashlib
import json
import logging
import concurrent.futures
import os
import shutil
import tarfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import httpx

from app.core.config import ModelCfg

logger = logging.getLogger(__name__)

_CHUNK = 256 * 1024
_RETRIES = 4                       # попыток на один адрес при обрывах сети и ответах 5xx
_WINDOW_SEC = 5.0                  # окно для скорости
_MAX_UNPACKED = 4 * 1024 ** 3      # защита от архива-бомбы
_ACTIVE = ("downloading", "verifying", "extracting")
_TMP_PREFIX = ".tmp_"
_PROBE_BYTES = 512 * 1024         # сколько качаем для замера скорости источника
_MIN_HF_SPEED = 100 * 1024       # ниже этого Hugging Face считается неподходящим (байт/с)
_SKIP_HF = {".gitattributes", "README.md"}
_UA = {"User-Agent": "AITutor (+https://github.com/ConstantinePluss/ai-for-study)"}

Finished = Callable[[str, bool], None]


class _Stop:
    """Остановка: общая (выход из приложения) или одной загрузки (кнопка «Стоп»)."""

    def __init__(self, *events: "threading.Event | None") -> None:
        self._events = [e for e in events if e is not None]

    def is_set(self) -> bool:
        return any(e.is_set() for e in self._events)

    def wait(self, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.is_set():
                return True
            time.sleep(0.1)
        return self.is_set()


class DownloadError(Exception):
    """Загрузка не удалась по понятной причине (текст показывается пользователю)."""


class _Transient(Exception):
    """Временный сбой: можно повторить, продолжив с места обрыва."""


class _Cancelled(Exception):
    """Остановка приложения."""


def _part_name(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12] + ".part"


def _sha256(path: Path, cancel: threading.Event) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            if cancel.is_set():
                raise _Cancelled
            digest.update(chunk)
    return digest.hexdigest()


def _total_from_range(header: str) -> int:
    """Полный размер из Content-Range вида «bytes 100-199/200» или «bytes */200»."""
    try:
        return int(header.rsplit("/", 1)[1])
    except (IndexError, ValueError):
        return 0


def _find_model_root(base: Path, files: dict[str, list[str]]) -> Path | None:
    """Папка внутри распакованного архива (до 2 уровней), где есть хотя бы один вариант каждого файла."""
    folders = [base] + [p for p in base.rglob("*") if p.is_dir() and len(p.relative_to(base).parts) <= 2]
    for folder in folders:
        if all(any((folder / name).is_file() for name in names) for names in files.values()):
            return folder
    return None


class Downloads:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, dict[str, Any]] = {}
        self._failed: dict[str, str] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._global = threading.Event()
        self._stops: dict[str, threading.Event] = {}
        self._tl = threading.local()

    @property
    def _cancel(self) -> _Stop:
        return _Stop(self._global, getattr(self._tl, "ev", None))

    def stop(self, kind: str) -> None:
        """Кнопка «Стоп»: загрузка прерывается, скачанное сохраняется для продолжения."""
        with self._lock:
            ev = self._stops.get(kind)
        if ev is not None:
            ev.set()

    @staticmethod
    def has_partial(target: Path) -> bool:
        """Есть ли недокачанные файлы, с которых можно продолжить."""
        parent = target.parent
        try:
            if any(parent.glob("*.part")):
                return True
            stage = parent / f"dl_{target.parent.name}"
            return any(stage.iterdir()) if stage.is_dir() else False
        except OSError:
            return False

    # ---------- состояние ----------

    def info(self, kind: str) -> dict[str, Any] | None:
        """Копия состояния активной загрузки или None."""
        with self._lock:
            st = self._state.get(kind)
            if st is None:
                return None
            out = dict(st)
        remaining = out["total"] - out["done"]
        out["eta_sec"] = int(remaining / out["speed"]) if out["speed"] > 0 and out["total"] else None
        return out

    def active(self, kind: str) -> bool:
        with self._lock:
            return kind in self._state

    def any_active(self) -> bool:
        """Идёт ли сейчас любая загрузка: одновременно качается только одна модель."""
        with self._lock:
            return bool(self._state)

    def failed(self, kind: str) -> str | None:
        with self._lock:
            return self._failed.get(kind)

    def clear_failed(self, kind: str) -> None:
        with self._lock:
            self._failed.pop(kind, None)

    def mark_failed(self, kind: str, message: str) -> None:
        with self._lock:
            self._failed[kind] = message
        logger.error("Model download %s: %s", kind, message)

    def _set(self, kind: str, **fields: Any) -> None:
        with self._lock:
            if kind in self._state:
                self._state[kind].update(fields)

    # ---------- запуск и остановка ----------

    def start(self, kind: str, cfg: ModelCfg, target: Path, on_finished: Finished) -> bool:
        """Запускает загрузку в фоне. False, если для этого типа она уже идёт."""
        with self._lock:
            if self._state:                 # уже качается эта или другая модель
                return False
            self._failed.pop(kind, None)
            self._stops[kind] = threading.Event()
            self._state[kind] = {"phase": "downloading", "done": 0, "total": 0, "speed": 0.0, "source": ""}
            thread = threading.Thread(target=self._run, args=(kind, cfg, target, on_finished),
                                      name=f"download-{kind}", daemon=True)
            self._threads[kind] = thread
        thread.start()
        return True

    def cancel_all(self) -> None:
        """Остановка при завершении: .part остаётся, загрузка продолжится при следующем запуске."""
        self._global.set()
        for thread in list(self._threads.values()):
            thread.join(timeout=3)

    # ---------- основной ход ----------

    def _run(self, kind: str, cfg: ModelCfg, target: Path, on_finished: Finished) -> None:
        ok = False
        self._tl.ev = self._stops.get(kind)
        try:
            self._install(kind, cfg, target)
            ok = True
            (target.parent / f"dl_{kind}.src").unlink(missing_ok=True)
            logger.info("Model download %s: done, folder %s", kind, target)
        except _Cancelled:
            logger.info("Model download %s: stopped, can be resumed", kind)
        except DownloadError as exc:
            self.mark_failed(kind, str(exc))
        except Exception as exc:
            logger.exception("Model download %s crashed", kind)
            self.mark_failed(kind, f"непредвиденная ошибка: {str(exc)[:200]}")
        finally:
            with self._lock:
                self._state.pop(kind, None)
                self._threads.pop(kind, None)
                self._stops.pop(kind, None)
        try:
            on_finished(kind, ok)
        except Exception:
            logger.exception("Model download %s: finish handler failed", kind)

    def _install(self, kind: str, cfg: ModelCfg, target: Path) -> None:
        dl = cfg.download
        if not dl.urls and not dl.hf_repo:
            raise DownloadError(f"в config.yaml не указан источник: models.{kind}.download")
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        self._cleanup(parent)
        self._set(kind, phase="selecting")
        source = self._saved_source(kind, dl, parent) or self._choose_source(kind, dl)   # один раз, без переключений
        if self._cancel.is_set():
            raise _Cancelled
        (parent / f"dl_{kind}.src").write_text(json.dumps({"type": source[0], "name": source[1],
                                                           "url": source[2] if source[0] == "archive" else ""}))
        logger.info("Model download %s: source chosen: %s", kind, source[1])
        self._set(kind, source=source[1])
        try:
            if source[0] == "hf":
                self._install_hf(kind, cfg, target, source[1], source[2])
            else:
                url = source[2]
                part = parent / _part_name(url)
                self._download_with_retries(kind, url, part)
                self._verify(kind, part, dl.sha256)
                self._unpack(kind, part, target, cfg.files)
        except DownloadError as exc:
            raise DownloadError(f"{source[1]}: {exc}") from exc

    # ---------- выбор источника ----------

    def _saved_source(self, kind: str, dl: Any, parent: Path) -> tuple[str, str, Any] | None:
        """Источник прерванной загрузки: продолжаем с него, чтобы докачка не началась заново."""
        marker = parent / f"dl_{kind}.src"
        try:
            saved = json.loads(marker.read_text())
            if saved["type"] == "hf" and dl.hf_repo and saved["name"] in dl.hf_hosts:
                return "hf", saved["name"], self._hf_list(saved["name"], dl.hf_repo)
            if saved["type"] == "archive" and saved["url"].startswith("https://") and any(
                    saved["url"].endswith(u.rsplit("/", 1)[-1]) for u in dl.urls):
                return "archive", saved["name"], saved["url"]
        except Exception:
            pass
        return None

    def _probe(self, url: str) -> float:
        """Скорость (байт/с) по первым ~512 КБ; 0 при любой ошибке."""
        start = time.monotonic()
        got = 0
        try:
            headers = {**_UA, "Range": f"bytes=0-{_PROBE_BYTES - 1}"}
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(6.0, read=8.0)) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code not in (200, 206):
                        return 0.0
                    for chunk in resp.iter_bytes(64 * 1024):
                        got += len(chunk)
                        if got >= _PROBE_BYTES or self._cancel.is_set() or time.monotonic() - start > 8:
                            break
        except Exception:
            return 0.0
        elapsed = max(time.monotonic() - start, 0.05)
        return got / elapsed if got >= 16 * 1024 else 0.0

    def _hf_list(self, host: str, repo: str) -> list[tuple[str, int]]:
        """Файлы репозитория (имя, размер) через API Hugging Face или зеркала."""
        url = f"{host}/api/models/{repo}/tree/main"
        with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(8.0, read=12.0)) as client:
            resp = client.get(url, headers=_UA)
        if resp.status_code != 200:
            raise DownloadError(f"список файлов: ответ {resp.status_code}")
        out = []
        for item in resp.json():
            name = item.get("path", "")
            if item.get("type") != "file" or "/" in name or name in _SKIP_HF:
                continue
            size = int((item.get("lfs") or {}).get("size") or item.get("size") or 0)
            out.append((name, size))
        if not out:
            raise DownloadError("репозиторий пуст")
        return out

    def _choose_source(self, kind: str, dl: Any) -> tuple[str, str, Any]:
        """('hf', host, [(имя, размер)]) или ('archive', адрес, url). Сначала Hugging Face, потом самое быстрое зеркало."""
        if dl.hf_repo:
            for host in dl.hf_hosts:
                try:
                    files = self._hf_list(host, dl.hf_repo)
                    biggest = max(files, key=lambda f: f[1])[0]
                    speed = self._probe(f"{host}/{dl.hf_repo}/resolve/main/{biggest}")
                except (httpx.HTTPError, ValueError, DownloadError, OSError) as exc:
                    logger.info("Model download %s: %s unavailable (%s)", kind, host, exc)
                    continue
                logger.info("Model download %s: %s speed %.0f KB/s", kind, host, speed / 1024)
                if speed >= _MIN_HF_SPEED:
                    return "hf", host, files
        if not dl.urls:
            raise DownloadError("Hugging Face недоступен или слишком медленный, других источников нет")
        candidates: list[str] = []
        for url in dl.urls:
            if url.startswith("https://github.com/"):
                candidates += [m + url for m in dl.mirrors]
            candidates.append(url)
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(candidates)) as pool:
            speeds = list(pool.map(self._probe, candidates))
        for url, speed in zip(candidates, speeds):
            logger.info("Model download %s: mirror %s speed %.0f KB/s", kind, url.split("/")[2], speed / 1024)
        best = max(range(len(candidates)), key=lambda i: speeds[i])
        if speeds[best] <= 0:
            raise DownloadError("ни один источник не отвечает, проверьте интернет")
        url = candidates[best]
        return "archive", url.split("/")[2], url

    def _install_hf(self, kind: str, cfg: ModelCfg, target: Path, host: str, files: list[tuple[str, int]]) -> None:
        """Скачивает файлы по одному в промежуточную папку (с докачкой) и переносит в папку модели."""
        parent = target.parent
        stage = parent / f"dl_{kind}"
        stage.mkdir(exist_ok=True)
        grand = sum(size for _, size in files)
        base = 0
        for name, size in files:
            dest = stage / name
            if dest.is_file() and (not size or dest.stat().st_size == size):
                base += dest.stat().st_size
                self._set(kind, done=base, total=grand)
                continue
            part = stage / (name + ".part")
            self._download_with_retries(kind, f"{host}/{cfg.download.hf_repo}/resolve/main/{name}", part,
                                        base=base, grand=grand)
            if size and part.stat().st_size != size:
                part.unlink(missing_ok=True)
                raise DownloadError(f"размер файла {name} не совпал")
            os.replace(part, dest)
            base += dest.stat().st_size
        if _find_model_root(stage, cfg.files) is None:
            shutil.rmtree(stage, ignore_errors=True)
            raise DownloadError("в репозитории нет нужных файлов")
        self._set(kind, phase="extracting")
        old: Path | None = None
        try:
            if target.exists():
                old = parent / f"{_TMP_PREFIX}old_{uuid.uuid4().hex[:8]}"
                os.replace(target, old)
            os.replace(stage, target)
        except OSError as exc:
            raise DownloadError(f"ошибка записи на диск: {str(exc)[:150]}") from exc
        finally:
            if old is not None:
                shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def _cleanup(parent: Path) -> None:
        """Убирает хвосты прерванной распаковки; чужие .part остаются для возобновления."""
        for item in parent.glob(_TMP_PREFIX + "*"):
            shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)

    # ---------- скачивание ----------

    def _download_with_retries(self, kind: str, url: str, part: Path, base: int = 0, grand: int = 0) -> None:
        last = ""
        for attempt in range(_RETRIES):
            try:
                self._stream(kind, url, part, base, grand)
                return
            except _Transient as exc:
                last = str(exc)
            except (httpx.TransportError, OSError) as exc:
                last = f"{type(exc).__name__}: {str(exc)[:120]}"
            logger.warning("Model download %s: attempt %d/%d failed: %s", kind, attempt + 1, _RETRIES, last)
            if self._cancel.wait(min(2 ** attempt, 10)):
                raise _Cancelled
        raise DownloadError(f"нет связи с сервером после {_RETRIES} попыток ({last})")

    def _stream(self, kind: str, url: str, part: Path, base: int = 0, grand: int = 0) -> None:
        offset = part.stat().st_size if part.exists() else 0
        headers = dict(_UA)
        if offset:
            headers["Range"] = f"bytes={offset}-"
        timeout = httpx.Timeout(30.0, read=60.0)
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            with client.stream("GET", url, headers=headers) as resp:
                code = resp.status_code
                if code == 416:                     # .part уже целиком или не подходит
                    if _total_from_range(resp.headers.get("content-range", "")) == offset:
                        self._set(kind, done=base + offset, total=grand or offset)
                        return
                    part.unlink(missing_ok=True)
                    raise _Transient("файл для докачки не подошёл, начинаем заново")
                if code >= 500:
                    raise _Transient(f"сервер ответил {code}")
                if code not in (200, 206):
                    raise DownloadError(f"сервер ответил {code}")
                if code == 206:
                    total = _total_from_range(resp.headers.get("content-range", "")) or 0
                    mode = "ab"
                else:                               # Range не поддержан: качаем с нуля
                    offset, mode = 0, "wb"
                    total = int(resp.headers.get("content-length") or 0)
                self._set(kind, phase="downloading", done=base + offset, total=grand or total)
                self._copy(kind, resp, part, mode, offset, total, base, grand)

    def _copy(self, kind: str, resp: httpx.Response, part: Path, mode: str, offset: int, total: int,
              base: int = 0, grand: int = 0) -> None:
        window: deque[tuple[float, int]] = deque([(time.monotonic(), base + offset)])
        done, last_report = offset, 0.0
        with part.open(mode) as out:
            for chunk in resp.iter_bytes(_CHUNK):
                if self._cancel.is_set():
                    raise _Cancelled
                out.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if now - last_report >= 0.25:
                    last_report = now
                    window.append((now, base + done))
                    while len(window) > 2 and now - window[0][0] > _WINDOW_SEC:
                        window.popleft()
                    span = window[-1][0] - window[0][0]
                    speed = (window[-1][1] - window[0][1]) / span if span > 0 else 0.0
                    self._set(kind, done=base + done, speed=speed)
        if total and done != total:
            raise _Transient(f"получено {done} из {total} байт")
        self._set(kind, done=base + done, total=grand or total or done, speed=0.0)

    # ---------- проверка и распаковка ----------

    def _verify(self, kind: str, part: Path, expected: str) -> None:
        if not expected:
            logger.warning("Model download %s: sha256 not set, checksum skipped", kind)
            return
        self._set(kind, phase="verifying")
        actual = _sha256(part, self._cancel)
        if actual != expected:
            part.unlink(missing_ok=True)
            raise DownloadError("контрольная сумма не совпала, файл удалён")

    def _unpack(self, kind: str, archive: Path, target: Path, files: dict[str, list[str]]) -> None:
        self._set(kind, phase="extracting")
        parent = target.parent
        tmp = parent / f"{_TMP_PREFIX}{kind}_{uuid.uuid4().hex[:8]}"
        old: Path | None = None
        try:
            self._extract(archive, tmp)
            root = _find_model_root(tmp, files)
            if root is None:
                raise DownloadError("в архиве нет нужных файлов, проверьте models.%s.files в config.yaml" % kind)
            if target.exists():                     # битую папку в проекте заменяем, а не смешиваем
                old = parent / f"{_TMP_PREFIX}old_{uuid.uuid4().hex[:8]}"
                os.replace(target, old)
            os.replace(root, target)
        except DownloadError:
            archive.unlink(missing_ok=True)         # такой архив повторно распаковывать бессмысленно
            raise
        except (tarfile.TarError, EOFError) as exc:
            archive.unlink(missing_ok=True)
            raise DownloadError(f"архив повреждён ({str(exc)[:100]}), файл удалён") from exc
        except OSError as exc:
            raise DownloadError(f"ошибка записи на диск: {str(exc)[:150]}") from exc
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            if old is not None:
                shutil.rmtree(old, ignore_errors=True)
        archive.unlink(missing_ok=True)

    def _extract(self, archive: Path, dest: Path) -> None:
        """Распаковка без ссылок, абсолютных путей и выхода за папку назначения."""
        dest.mkdir(parents=True)
        base = dest.resolve()
        total = 0
        with tarfile.open(archive, "r:*") as tar:
            for member in tar:
                if self._cancel.is_set():
                    raise _Cancelled
                if not (member.isfile() or member.isdir()):
                    continue
                name = PurePosixPath(member.name)
                if name.is_absolute() or ".." in name.parts:
                    raise DownloadError("в архиве небезопасный путь, распаковка отменена")
                out = (base / member.name).resolve()
                if base != out and base not in out.parents:
                    raise DownloadError("в архиве небезопасный путь, распаковка отменена")
                if member.isdir():
                    out.mkdir(parents=True, exist_ok=True)
                    continue
                total += member.size
                if total > _MAX_UNPACKED:
                    raise DownloadError("архив слишком большой после распаковки")
                out.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(member)
                if src is None:
                    continue
                with src, out.open("wb") as fh:
                    shutil.copyfileobj(src, fh, _CHUNK)


downloads = Downloads()
