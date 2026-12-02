"""Запуск ИИ Репетитора (pythonw, без консоли)."""
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if sys.stdout is None:  # pythonw: потоков вывода нет
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import uvicorn  # noqa: E402

from app.core import paths  # noqa: E402
from app.core.config import ConfigError, get_config  # noqa: E402
from app.core.lifecycle import (  # noqa: E402
    acquire_instance, lifecycle, pick_port, remove_lock, stop_previous, update_lock, wait_port_free,
)
from app.core.log_setup import setup_logging  # noqa: E402
from app.core.security import init_security  # noqa: E402
from app.main import create_app  # noqa: E402

logger = logging.getLogger("start")


def _open_browser_when_ready(host: str, port: int, token: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.2)
    webbrowser.open(f"http://{host}:{port}/?t={token}")


def main() -> None:
    try:
        cfg = get_config()
    except ConfigError as exc:
        setup_logging("INFO")
        logger.critical("Config error: %s", exc)
        raise SystemExit(1) from exc

    setup_logging(cfg.app.log_level, raw_llm=cfg.llm.raw_log, raw_max_mb=cfg.llm.raw_log_max_mb,
                  raw_backups=cfg.llm.raw_log_backups)
    paths.ensure_dirs()

    # новый запуск заменяет старый: гасим прежние копии, чтобы не плодить серверы и порты
    stop_previous(cfg.app.host, cfg.app.base_port, cfg.app.port_range)
    wait_port_free(cfg.app.host, cfg.app.base_port, 5)

    running = acquire_instance(cfg.app.host)
    if running is not None:
        logger.info("Already running on port %s, opening browser", running["port"])
        webbrowser.open(f"http://{cfg.app.host}:{running['port']}/?t={running['token']}")
        return

    try:
        port = pick_port(cfg.app.host, cfg.app.base_port, cfg.app.port_range)
        token = init_security(cfg.app.host, port)
        lifecycle.configure(cfg.app.shutdown_grace_sec, cfg.app.startup_wait_sec)
        server = uvicorn.Server(
            uvicorn.Config(create_app(), host=cfg.app.host, port=port, log_config=None,
                           timeout_graceful_shutdown=3)
        )
        lifecycle.attach_server(server)
        update_lock(port, token)
        logger.info("Starting on %s:%d", cfg.app.host, port)
        threading.Thread(target=_open_browser_when_ready, args=(cfg.app.host, port, token),
                         daemon=True).start()
        server.run()
    except KeyboardInterrupt:
        logger.info("Stopped by Ctrl+C")  # uvicorn уже корректно закрыл сервер и освободил порт
    finally:
        remove_lock()
        logger.info("Process exit")
        logging.shutdown()
        # страховка: если остался зависший не-daemon поток, не держим процесс (и порт)
        killer = threading.Timer(5, os._exit, args=(0,))
        killer.daemon = True
        killer.start()


if __name__ == "__main__":
    main()
