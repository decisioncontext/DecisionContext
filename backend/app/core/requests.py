"""Who is calling, from which page, and how much they may send. Shared by every route."""
from __future__ import annotations

from urllib.parse import urlparse

from fastapi import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import get_settings

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
# The largest file, plus the form around it.
MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 1024 * 1024


def client_ip(request: Request) -> str:
    """The caller's address. Behind a proxy, the entry our own proxy added.

    Each proxy adds the address it saw at the end, so anything further left came from the
    caller, who can write whatever they like there to get around the rate limits.
    """
    settings = get_settings()
    if settings.trust_proxy_headers:
        seen = [part.strip() for part in ",".join(request.headers.getlist("x-forwarded-for")).split(",")]
        seen = [part for part in seen if part]
        if seen:
            return seen[-min(max(1, settings.trusted_proxy_count), len(seen))][:64]
    return (request.client.host if request.client else "") or "unknown"


def is_trusted_origin(origin: str | None) -> bool:
    """Whether a browser page may use a person's session. No Origin means it is not a browser page."""
    cleaned = (origin or "").strip().rstrip("/")
    if not cleaned:
        return True
    settings = get_settings()
    allowed = {o.rstrip("/") for o in settings.cors_origin_list}
    if settings.public_base_url.strip():
        allowed.add(settings.public_base_url.strip().rstrip("/"))
    if cleaned in allowed:
        return True
    parsed = urlparse(cleaned)
    return (
        not settings.is_production
        and parsed.scheme in {"http", "https"}
        and (parsed.hostname or "") in {"localhost", "127.0.0.1"}
    )


class _BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """Refuse a request that is too large before it fills the server's memory."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = MAX_BODY_BYTES
        if scope["path"].rstrip("/") in {"/mcp", "/api/mcp/rpc"}:
            limit = get_settings().mcp_max_body_bytes
        too_large = JSONResponse({"detail": "This request is too large"}, status_code=413)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await too_large(scope, receive, send)
            return

        received, exceeded, started = 0, False, False

        async def counted_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise _BodyTooLarge
            return message

        async def watched_send(message: Message) -> None:
            nonlocal started
            if exceeded and not started:
                return  # the route's own error for the body it could not read; answered below
            started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, watched_send)
        except _BodyTooLarge:
            pass
        if exceeded and not started:
            await too_large(scope, receive, send)
