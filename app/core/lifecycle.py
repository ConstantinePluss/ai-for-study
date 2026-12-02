"""Порт, единственный экземпляр (server.lock), таймеры закрытия, корректное завершение."""
import asyncio
import inspect
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from app.core import paths

logger = logging.getLogger(__name__)

_LOCK_WAIT_SEC = 20
_STOPPER_TIMEOUT_SEC = 5


# ---------- порт ----------

def pick_port(host: str, base: int, count: int) -> int:
    for port in range(base, base + count):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"Нет свободного порта в диапазоне {base}-{base + count - 1}")


# ---------- server.lock ----------

def _read_lock() -> dict[str, Any] | None:
    try:
        data = json.loads(paths.LOCK_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _health_ok(host: str, port: int) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://{host}:{port}/health", timeout=1.5) as resp:
            return json.loads(resp.read()).get("app") == "aitutor"
    except (OSError, ValueError):
        return False


def acquire_instance(host: str) -> dict[str, Any] | None:
    """Возвращает данные уже работающего сервера (port, token) или None, если lock занят нами."""
    deadline = time.monotonic() + _LOCK_WAIT_SEC
    while True:
        try:
            fd = os.open(paths.LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"pid": os.getpid(), "port": 0, "token": ""}, fh)
            return None

        info = _read_lock()
        if info is None:
            try:
                fresh = time.time() - paths.LOCK_FILE.stat().st_mtime < 2
            except OSError:
                fresh = False
            if fresh:
                time.sleep(0.2)
                continue
        elif info.get("port") and _health_ok(host, int(info["port"])):
            return info
        elif _pid_alive(int(info.get("pid", 0))) and time.monotonic() < deadline:
            time.sleep(0.3)  # другой экземпляр ещё запускается
            continue
        logger.warning("Removing stale server.lock")
        paths.LOCK_FILE.unlink(missing_ok=True)


def update_lock(port: int, token: str) -> None:
    tmp = paths.LOCK_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"pid": os.getpid(), "port": port, "token": token}), encoding="utf-8")
    os.replace(tmp, paths.LOCK_FILE)


def remove_lock() -> None:
    info = _read_lock()
    if info is None or info.get("pid") == os.getpid():
        paths.LOCK_FILE.unlink(missing_ok=True)


# ---------- замена старого экземпляра ----------

_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def _listening_pids(base: int, count: int) -> dict[int, int]:
    """port -> pid процессов, слушающих порты диапазона (Windows: netstat; иначе пусто)."""
    if sys.platform != "win32":
        return {}
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                             timeout=10, creationflags=_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found: dict[int, int] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[3].upper() != "LISTENING":
            continue
        try:
            port = int(parts[1].rsplit(":", 1)[1])
            pid = int(parts[4])
        except (ValueError, IndexError):
            continue
        if base <= port < base + count:
            found[port] = pid
    return found


def _kill_pid(pid: int) -> None:
    logger.warning("Force killing old instance pid=%d", pid)
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                           timeout=10, creationflags=_NO_WINDOW)
        else:
            os.kill(pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        logger.exception("Cannot kill pid=%d", pid)


def _wait_dead(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.2)
    return not _pid_alive(pid)


def wait_port_free(host: str, port: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sys.platform != "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # как у uvicorn
            try:
                sock.bind((host, port))
                return True
            except OSError:
                pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def _request_shutdown(host: str, port: int, token: str) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(f"http://{host}:{port}/api/shutdown", method="POST",
                                 headers={"X-Token": token})
    try:
        opener.open(req, timeout=12).read()
    except (OSError, ValueError):
        pass  # сервер мог закрыться, не успев ответить


def stop_previous(host: str, base: int, count: int) -> None:
    """Гасит ранее запущенные копии сервера (по server.lock и по портам диапазона).

    Сначала вежливо (/api/shutdown), затем принудительно. Чужие процессы не трогаем:
    убиваем только то, что отвечает на /health как aitutor.
    """
    targets: dict[int, tuple[int, str]] = {}  # pid -> (port, token)
    info = _read_lock()
    if info is not None:
        try:
            pid, port = int(info.get("pid", 0)), int(info.get("port", 0))
        except (TypeError, ValueError):
            pid = port = 0
        if pid and pid != os.getpid() and port and _pid_alive(pid) and _health_ok(host, port):
            targets[pid] = (port, str(info.get("token", "")))
    for port, pid in _listening_pids(base, count).items():
        if pid != os.getpid() and pid not in targets and _health_ok(host, port):
            targets[pid] = (port, "")  # потерянный сервер без lock-файла

    for pid, (port, token) in targets.items():
        logger.info("Stopping old instance pid=%d port=%d", pid, port)
        if token:
            _request_shutdown(host, port, token)
        if not _wait_dead(pid, 6):
            _kill_pid(pid)
            _wait_dead(pid, 5)
        wait_port_free(host, port, 5)
    if targets:
        info = _read_lock()
        if info is not None and not _pid_alive(int(info.get("pid", 0) or 0)):
            paths.LOCK_FILE.unlink(missing_ok=True)


# ---------- жизненный цикл ----------

class Lifecycle:
    def __init__(self) -> None:
        self._grace_sec = 10
        self._startup_wait_sec = 120
        self._connections = 0
        self._ever_connected = False
        self._shutting_down = False
        self._grace_task: asyncio.Task | None = None
        self._startup_task: asyncio.Task | None = None
        self._stoppers: list[tuple[str, Callable[[], Any]]] = []
        self._server: Any = None

    @property
    def connections(self) -> int:
        return self._connections

    @property
    def shutting_down(self) -> bool:
        return self._shutting_down

    def configure(self, grace_sec: int, startup_wait_sec: int) -> None:
        self._grace_sec = grace_sec
        self._startup_wait_sec = startup_wait_sec

    def attach_server(self, server: Any) -> None:
        self._server = server

    def register_stopper(self, name: str, fn: Callable[[], Any]) -> None:
        """Функция остановки сервиса (обычная или async), вызывается при завершении."""
        self._stoppers.append((name, fn))

    def start_watchdog(self) -> None:
        """Ждёт первое WebSocket-подключение; вызывать внутри работающего event loop."""
        self._startup_task = asyncio.create_task(self._startup_watch())

    def stop_watchdog(self) -> None:
        for task in (self._grace_task, self._startup_task):
            if task is not None:
                task.cancel()

    def on_connect(self) -> None:
        self._connections += 1
        self._ever_connected = True
        for task in (self._grace_task, self._startup_task):
            if task is not None and task is not asyncio.current_task():
                task.cancel()
        self._grace_task = self._startup_task = None

    def on_disconnect(self) -> None:
        self._connections = max(0, self._connections - 1)
        if self._connections == 0 and not self._shutting_down:
            logger.info("No tabs connected, shutdown in %ds unless a tab returns", self._grace_sec)
            self._grace_task = asyncio.create_task(self._grace_watch())

    async def _startup_watch(self) -> None:
        await asyncio.sleep(self._startup_wait_sec)
        if not self._ever_connected:
            await self.shutdown("no_first_connection")

    async def _grace_watch(self) -> None:
        await asyncio.sleep(self._grace_sec)
        if self._connections == 0:
            await self.shutdown("all_tabs_closed")

    async def _run_stoppers(self) -> None:
        for name, fn in self._stoppers:
            try:
                result = fn()
                if inspect.isawaitable(result):
                    await asyncio.wait_for(result, _STOPPER_TIMEOUT_SEC)
            except Exception:
                logger.exception("Stopper failed: %s", name)
        remove_lock()

    async def shutdown(self, reason: str) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        logger.info("Shutdown: reason=%s", reason)
        await self._run_stoppers()
        if self._server is not None:
            # небольшая задержка, чтобы ответ /api/shutdown дошёл до браузера
            asyncio.get_running_loop().call_later(0.3, setattr, self._server, "should_exit", True)

    async def cleanup(self) -> None:
        """Вызывается при остановке сервера любым путём (Ctrl+C, SIGTERM): освобождает ресурсы."""
        self.stop_watchdog()
        if self._shutting_down:
            return
        self._shutting_down = True
        logger.info("Cleanup on server stop")
        await self._run_stoppers()


lifecycle = Lifecycle()
