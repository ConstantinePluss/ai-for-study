"""Создание FastAPI-приложения."""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import routes_data, routes_system, ws
from app.core import paths
from app.core.lifecycle import lifecycle
from app.core.security import HostOriginMiddleware
from app.services import models_check
from app.services.asr import asr_service
from app.services.dialog import dialog_service
from app.services.downloads import downloads
from app.services.llm import llm_service
from app.services.tts import tts_service

logger = logging.getLogger(__name__)


class NoCacheStatic(StaticFiles):
    """Статика без кэша браузера: после обновления версии не должно остаться старых js/html."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response


@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.info("Server started")
    loop = asyncio.get_running_loop()

    def on_loop_error(_loop: asyncio.AbstractEventLoop, context: dict) -> None:
        # исключения фоновых задач (название, конспект, озвучка), которые иначе пропали бы молча
        exc = context.get("exception")
        logger.error("Async task error: %s", context.get("message", "-"), exc_info=exc if exc else None)

    loop.set_exception_handler(on_loop_error)

    def reload_speech() -> None:
        tts_service.ensure_loading(retry=True)
        asr_service.ensure_loading(retry=True)

    # загрузка идёт в своём потоке, а сервисы речи запускаются только в event loop
    models_check.set_ready_hook(lambda: loop.call_soon_threadsafe(reload_speech))
    models_check.recheck()
    tts_service.ensure_loading()
    asr_service.ensure_loading()
    lifecycle.register_stopper("downloads", lambda: asyncio.to_thread(downloads.cancel_all))
    lifecycle.register_stopper("dialog", dialog_service.cancel_all)
    lifecycle.register_stopper("tts", tts_service.close)
    lifecycle.register_stopper("asr", asr_service.close)
    lifecycle.register_stopper("llm", llm_service.close)
    lifecycle.start_watchdog()
    yield
    await lifecycle.cleanup()
    logger.info("Server stopped")


def create_app() -> FastAPI:
    app = FastAPI(title="AITutor", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(HostOriginMiddleware)
    app.include_router(routes_system.public)
    app.include_router(routes_system.router)
    app.include_router(routes_data.router)
    app.include_router(routes_data.media)
    app.include_router(ws.router)
    app.mount("/", NoCacheStatic(directory=paths.STATIC, html=True), name="static")
    return app
