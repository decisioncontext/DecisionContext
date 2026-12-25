from __future__ import annotations

import base64
import hashlib
import logging
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

logger = logging.getLogger("decisioncontext.crypto")

ENCRYPTED_PREFIX = "enc:v1:"
SECRET_INTEGRATION_FIELDS = (
    "openrouter_api_key",
    "bedrock_api_key",
    "custom_api_key",
    "smtp_password",
    "imap_password",
    "webhook_secret",
)


def _derive_fernet() -> Fernet:
    settings = get_settings()
    raw_key = (settings.settings_encryption_key or "").strip()
    if raw_key:
        if len(raw_key) == 44:
            try:
                return Fernet(raw_key.encode("ascii"))
            except Exception:
                pass
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    fallback_seed = b"1context-settings-enc-v1:" + (settings.auth_secret_key or "").encode("utf-8")
    digest = hashlib.sha256(fallback_seed).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(value: str | None) -> str:
    """Encrypt a workspace integration secret at rest using Fernet."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith(ENCRYPTED_PREFIX):
        return cleaned
    token = _derive_fernet().encrypt(cleaned.encode("utf-8")).decode("ascii")
    return f"{ENCRYPTED_PREFIX}{token}"


def decrypt_secret(value: str | None) -> str:
    """Decrypt an 'enc:v1:' integration secret, tolerating legacy plaintext entries."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if not cleaned.startswith(ENCRYPTED_PREFIX):
        return cleaned
    raw_token = cleaned[len(ENCRYPTED_PREFIX) :]
    try:
        return _derive_fernet().decrypt(raw_token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        logger.warning("Failed to decrypt integration secret; key mismatch or corrupted ciphertext")
        return ""


def encrypt_integrations(integ: dict[str, Any] | None) -> dict[str, Any]:
    """Return a shallow copy of integrations with secret fields encrypted."""
    out = dict(integ or {})
    for field in SECRET_INTEGRATION_FIELDS:
        val = out.get(field)
        if isinstance(val, str) and val.strip():
            out[field] = encrypt_secret(val)
        elif field in out and not (isinstance(val, str) and val.strip()):
            out.pop(field, None)
    return out


def decrypt_integrations(integ: dict[str, Any] | None) -> dict[str, Any]:
    """Return a shallow copy of integrations with secret fields decrypted."""
    out = dict(integ or {})
    for field in SECRET_INTEGRATION_FIELDS:
        val = out.get(field)
        if isinstance(val, str) and val.strip():
            out[field] = decrypt_secret(val)
    return out
