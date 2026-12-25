from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger("decisioncontext.ws_tickets")

_lock = asyncio.Lock()
_tickets: dict[str, tuple[float, dict[str, str]]] = {}


async def issue_ws_ticket(actor_id: str, workspace_id: str, scope: str) -> str:
    """Issue a short-lived single-use ticket for WebSocket / SSE authentication."""
    settings = get_settings()
    ttl = max(10, int(settings.ws_ticket_ttl_seconds))
    ticket = secrets.token_urlsafe(24)
    payload = {
        "actor_id": actor_id,
        "workspace_id": workspace_id,
        "scope": scope,
    }

    redis_url = (settings.redis_url or "").strip()
    if redis_url:
        r = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=2.0)
        try:
            await r.setex(f"wsticket:{ticket}", ttl, json.dumps(payload))
            return ticket
        except Exception as exc:
            logger.warning("Redis ticket issue failed, falling back to memory: %s", exc)
        finally:
            await r.aclose()

    now = time.monotonic()
    async with _lock:
        expired = [k for k, (exp, _) in _tickets.items() if exp <= now]
        for k in expired:
            del _tickets[k]
        _tickets[ticket] = (now + ttl, payload)
    return ticket


async def redeem_ws_ticket(ticket: str | None, expected_scope: str) -> dict[str, str] | None:
    """Atomically consume a single-use realtime ticket and verify scope."""
    if not ticket or not ticket.strip():
        return None
    clean = ticket.strip()

    redis_url = (get_settings().redis_url or "").strip()
    if redis_url:
        r = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=2.0)
        try:
            raw = await r.getdel(f"wsticket:{clean}")
            if raw:
                data = json.loads(raw)
                if data.get("scope") == expected_scope:
                    return data
            return None
        except Exception as exc:
            logger.warning("Redis ticket redeem failed, checking memory fallback: %s", exc)
        finally:
            await r.aclose()

    now = time.monotonic()
    async with _lock:
        entry = _tickets.pop(clean, None)
    if not entry:
        return None
    exp, payload = entry
    if exp <= now or payload.get("scope") != expected_scope:
        return None
    return payload
