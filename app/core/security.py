"""Токен сессии, проверка Host и Origin."""
import hmac
import logging
import secrets

from fastapi import Header, HTTPException, Query

logger = logging.getLogger(__name__)


class _State:
    token: str = ""
    host: str = ""
    port: int = 0


_state = _State()


def init_security(host: str, port: int) -> str:
    """Генерирует токен сессии (32 случайных байта) и запоминает допустимые Host/Origin."""
    _state.token = secrets.token_urlsafe(32)
    _state.host = host
    _state.port = port
    return _state.token


def token_valid(candidate: str | None) -> bool:
    if not candidate or not _state.token:
        return False
    return hmac.compare_digest(candidate.encode(), _state.token.encode())


async def require_token(x_token: str | None = Header(default=None, alias="X-Token")) -> None:
    if not token_valid(x_token):
        raise HTTPException(status_code=401, detail="invalid token")


async def require_token_or_query(
    x_token: str | None = Header(default=None, alias="X-Token"),
    t: str | None = Query(default=None),
) -> None:
    """Для ресурсов, которые браузер грузит сам (<img src>): токен в заголовке или параметре t."""
    if not (token_valid(x_token) or token_valid(t)):
        raise HTTPException(status_code=401, detail="invalid token")


def _allowed_hosts() -> set[str]:
    """127.0.0.1 и localhost равнозначны: ссылка с localhost тоже должна работать."""
    hosts = {f"{_state.host}:{_state.port}"}
    if _state.host in ("127.0.0.1", "localhost"):
        hosts |= {f"127.0.0.1:{_state.port}", f"localhost:{_state.port}"}
    return hosts


def _origin_ok(headers: dict[str, str]) -> bool:
    allowed = _allowed_hosts()
    if headers.get("host") not in allowed:
        return False
    origin = headers.get("origin")
    return origin is None or origin in {f"http://{h}" for h in allowed}


class HostOriginMiddleware:
    """ASGI-прослойка: проверяет Host и Origin у HTTP и WebSocket."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            if not _origin_ok(headers):
                logger.warning("Rejected request: bad Host/Origin, path=%s", scope.get("path"))
                if scope["type"] == "http":
                    await send({"type": "http.response.start", "status": 403,
                                "headers": [(b"content-type", b"application/json")]})
                    await send({"type": "http.response.body", "body": b'{"detail":"forbidden"}'})
                else:
                    await receive()
                    await send({"type": "websocket.close", "code": 1008})
                return
        await self.app(scope, receive, send)
