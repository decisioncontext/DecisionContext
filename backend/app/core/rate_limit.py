from __future__ import annotations

import asyncio
from collections import defaultdict
import logging
import time
import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger("decisioncontext.rate_limit")

_lock = asyncio.Lock()
_rate_buckets: dict[str, list[float]] = defaultdict(list)
_login_failures: dict[str, list[float]] = defaultdict(list)
_login_lockouts: dict[str, float] = {}


# No window is longer than this, so an older entry no longer matters.
_KEEP_SECONDS = 3600
_next_prune = 0.0


def _prune(now: float) -> None:
    """Forget old entries once a minute, or a server that runs for months keeps every address it ever saw."""
    global _next_prune
    if now < _next_prune:
        return
    _next_prune = now + 60
    for store in (_rate_buckets, _login_failures):
        for key in [k for k, times in store.items() if not times or times[-1] < now - _KEEP_SECONDS]:
            del store[key]
    for email in [e for e, until in _login_lockouts.items() if until <= now]:
        del _login_lockouts[email]


def reset_in_memory_state() -> None:
    """Clear in-memory rate limit and lockout state (used in tests)."""
    _rate_buckets.clear()
    _login_failures.clear()
    _login_lockouts.clear()


async def _get_redis() -> aioredis.Redis | None:
    url = (get_settings().redis_url or "").strip()
    if not url:
        return None
    return aioredis.from_url(url, decode_responses=True, socket_timeout=2.0)


async def check_rate_limit(key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    """Fixed/sliding window rate limit check returning (allowed, retry_after_seconds)."""
    if limit <= 0:
        return True, 0

    r = await _get_redis()
    if r is not None:
        try:
            rkey = f"rl:{key}"
            count = await r.incr(rkey)
            if count == 1:
                await r.expire(rkey, window_seconds)
            ttl = await r.ttl(rkey)
            if count > limit:
                return False, max(1, int(ttl if ttl and ttl > 0 else window_seconds))
            return True, 0
        except Exception as exc:
            logger.warning("Redis rate limit failed, using in-process fallback: %s", exc)
        finally:
            await r.aclose()

    now = time.monotonic()
    cutoff = now - window_seconds
    async with _lock:
        _prune(now)
        recent = [ts for ts in _rate_buckets[key] if ts > cutoff]
        if len(recent) >= limit:
            _rate_buckets[key] = recent
            retry_after = max(1, int(recent[0] + window_seconds - now) + 1)
            return False, retry_after
        recent.append(now)
        _rate_buckets[key] = recent
        return True, 0


async def check_login_lockout(email: str) -> int:
    """Return remaining lockout seconds for an email, or 0 if not locked."""
    norm = email.strip().lower()
    if not norm:
        return 0

    r = await _get_redis()
    if r is not None:
        try:
            ttl = await r.ttl(f"lockout:{norm}")
            return max(0, int(ttl)) if ttl and ttl > 0 else 0
        except Exception as exc:
            logger.warning("Redis lockout check failed: %s", exc)
        finally:
            await r.aclose()

    now = time.monotonic()
    async with _lock:
        until = _login_lockouts.get(norm)
        if until is None:
            return 0
        if until <= now:
            _login_lockouts.pop(norm, None)
            return 0
        return max(1, int(until - now) + 1)


async def record_login_failure(email: str) -> int:
    """Record failed login attempt; returns active lockout seconds if threshold reached."""
    settings = get_settings()
    norm = email.strip().lower()
    if not norm:
        return 0
    threshold = max(1, settings.rate_limit_lockout_threshold)
    lock_sec = max(10, settings.rate_limit_lockout_seconds)

    r = await _get_redis()
    if r is not None:
        try:
            fkey = f"fail:{norm}"
            fails = await r.incr(fkey)
            if fails == 1:
                await r.expire(fkey, lock_sec)
            if fails >= threshold:
                await r.setex(f"lockout:{norm}", lock_sec, "1")
                return lock_sec
            return 0
        except Exception as exc:
            logger.warning("Redis login failure tracking failed: %s", exc)
        finally:
            await r.aclose()

    now = time.monotonic()
    cutoff = now - lock_sec
    async with _lock:
        recent = [ts for ts in _login_failures[norm] if ts > cutoff]
        recent.append(now)
        _login_failures[norm] = recent
        if len(recent) >= threshold:
            _login_lockouts[norm] = now + lock_sec
            return lock_sec
        return 0


async def clear_login_failures(email: str) -> None:
    norm = email.strip().lower()
    if not norm:
        return

    r = await _get_redis()
    if r is not None:
        try:
            await r.delete(f"fail:{norm}", f"lockout:{norm}")
            return
        except Exception as exc:
            logger.warning("Redis clear_login_failures failed: %s", exc)
        finally:
            await r.aclose()

    async with _lock:
        _login_failures.pop(norm, None)
        _login_lockouts.pop(norm, None)
