from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any
from fastapi import Response

from app.config import get_settings

ACCESS_COOKIE_NAME = "ctx_access"
REFRESH_COOKIE_NAME = "ctx_refresh"
AGENT_KEY_PREFIX = "ctx_agt_"


# OWASP's advice for PBKDF2-SHA256. Hashes from before this was raised have no number in them.
PASSWORD_ROUNDS = 600_000
OLD_PASSWORD_ROUNDS = 120_000


def _password_digest(password: str, salt: str, rounds: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), rounds).hex()


def hash_password(password: str) -> str:
    salt = os.urandom(16).hex()
    return f"pbkdf2_sha256${PASSWORD_ROUNDS}${salt}${_password_digest(password, salt, PASSWORD_ROUNDS)}"


def needs_rehash(stored_hash: str) -> bool:
    return not stored_hash.startswith(f"pbkdf2_sha256${PASSWORD_ROUNDS}$")


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) == 3:
        parts.insert(1, str(OLD_PASSWORD_ROUNDS))
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256" or not parts[1].isdigit():
        return False
    _, rounds, salt, expected_hex = parts
    return hmac.compare_digest(_password_digest(password, salt, int(rounds)), expected_hex)


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def generate_agent_api_key() -> tuple[str, str]:
    """Generate a scoped local-device agent Bearer token and display prefix."""
    raw = f"{AGENT_KEY_PREFIX}{secrets.token_urlsafe(32)}"
    return raw, raw[:16]


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(val: str) -> bytes:
    pad = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + pad)


def create_access_token(
    actor_id: str,
    workspace_id: str,
    session_id: str | None = None,
    ttl_seconds: int | None = None,
) -> str:
    settings = get_settings()
    if not settings.auth_secret_key:
        raise RuntimeError("AUTH_SECRET_KEY must be set before signing tokens")
    secret = settings.auth_secret_key.encode("utf-8")
    now = int(time.time())
    ttl = settings.access_token_ttl_seconds if ttl_seconds is None else int(ttl_seconds)

    claims: dict[str, Any] = {
        "sub": actor_id,
        "wid": workspace_id,
        "typ": "access",
        "jti": secrets.token_hex(8),
        "iat": now,
        "exp": now + ttl,
    }
    if session_id:
        claims["sid"] = session_id

    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url_encode(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url_encode(hmac.new(secret, signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def decode_access_token(token: str) -> dict[str, Any] | None:
    try:
        secret_str = get_settings().auth_secret_key
        if not secret_str:
            return None
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        secret = secret_str.encode("utf-8")
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = _b64url_encode(hmac.new(secret, signing_input, hashlib.sha256).digest())
        if not hmac.compare_digest(sig_b64, expected_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if payload.get("typ") and payload.get("typ") != "access":
            return None
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def set_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
) -> None:
    settings = get_settings()
    secure = settings.effective_cookie_secure
    samesite = (settings.cookie_samesite or "lax").strip().lower()
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax"

    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        max_age=settings.access_token_ttl_seconds,
        httponly=True,
        secure=secure,
        samesite=samesite,  # type: ignore[arg-type]
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=settings.refresh_token_ttl_seconds,
        httponly=True,
        secure=secure,
        samesite=samesite,  # type: ignore[arg-type]
        path="/api/auth",
    )


def clear_auth_cookies(response: Response) -> None:
    settings = get_settings()
    secure = settings.effective_cookie_secure
    samesite = (settings.cookie_samesite or "lax").strip().lower()
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax"

    response.delete_cookie(
        key=ACCESS_COOKIE_NAME,
        httponly=True,
        secure=secure,
        samesite=samesite,  # type: ignore[arg-type]
        path="/",
    )
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        httponly=True,
        secure=secure,
        samesite=samesite,  # type: ignore[arg-type]
        path="/api/auth",
    )


def create_password_reset_token(participant_id: str, password_hash: str | None, ttl_seconds: int = 86400) -> str:
    """Signed, expiring reset token. It covers the current password hash, so it works only once."""
    expires = int(time.time()) + ttl_seconds
    return f"{participant_id}.{expires}.{_reset_signature(participant_id, expires, password_hash)}"


def password_reset_subject(token: str) -> str:
    """Whose token this claims to be. Nothing is proven until verify_password_reset_token."""
    return token.split(".", 1)[0]


def verify_password_reset_token(token: str, participant_id: str, password_hash: str | None) -> bool:
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != participant_id or not parts[1].isdigit():
        return False
    expected = _reset_signature(participant_id, int(parts[1]), password_hash)
    return hmac.compare_digest(parts[2].encode(), expected.encode()) and int(parts[1]) >= int(time.time())


def _reset_signature(participant_id: str, expires: int, password_hash: str | None) -> str:
    secret = get_settings().auth_secret_key
    if not secret:
        raise RuntimeError("AUTH_SECRET_KEY must be set before signing tokens")
    message = f"password-reset:{participant_id}:{expires}:{password_hash or ''}"
    return _b64url_encode(hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).digest())
