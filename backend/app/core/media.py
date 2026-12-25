"""LiveKit SFU integration: access tokens and server-side room control.

LiveKit tokens are HS256 JWTs signed with the API secret (see
https://docs.livekit.io/home/get-started/authentication/). They are minted here
with the standard library so the backend needs no LiveKit SDK.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger("decisioncontext.media")


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sign_jwt(claims: dict[str, Any], secret: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    signing_input = ".".join(
        _b64url(json.dumps(part, separators=(",", ":")).encode("utf-8")) for part in (header, claims)
    )
    sig = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(sig)}"


def livekit_join_token(
    settings: Settings,
    *,
    room_name: str,
    identity: str,
    display_name: str,
) -> str:
    """Token letting one participant join one room, publish media and send data."""
    now = int(time.time())
    claims = {
        "iss": settings.livekit_api_key,
        "sub": identity,
        "name": display_name,
        "nbf": now - 10,
        "exp": now + settings.livekit_token_ttl_seconds,
        "video": {
            "room": room_name,
            "roomJoin": True,
            "canPublish": True,
            "canSubscribe": True,
            "canPublishData": True,
            "canUpdateOwnMetadata": True,
        },
    }
    return _sign_jwt(claims, settings.livekit_api_secret)


def _admin_token(settings: Settings, room_name: str) -> str:
    now = int(time.time())
    claims = {
        "iss": settings.livekit_api_key,
        "nbf": now - 10,
        "exp": now + 60,
        "video": {"room": room_name, "roomAdmin": True, "roomCreate": True},
    }
    return _sign_jwt(claims, settings.livekit_api_secret)


def ice_servers_for(settings: Settings, identity: str) -> list[dict[str, Any]]:
    """ICE servers for the peer-to-peer mesh, with short-lived TURN credentials.

    Uses the TURN REST API scheme coturn understands with `use-auth-secret`:
    username = "<expiry>:<identity>", credential = base64(HMAC-SHA1(secret, username)).
    Without TURN configured, falls back to a public STUN server.
    """
    urls = [u.strip() for u in settings.turn_urls.split(",") if u.strip()]
    if not urls or not settings.turn_secret.strip():
        return [{"urls": ["stun:stun.l.google.com:19302"]}]
    username = f"{int(time.time()) + settings.turn_credential_ttl_seconds}:{identity}"
    digest = hmac.new(settings.turn_secret.encode("utf-8"), username.encode("utf-8"), hashlib.sha1).digest()
    return [{"urls": urls, "username": username, "credential": base64.b64encode(digest).decode("ascii")}]


async def close_livekit_room(settings: Settings, room_name: str) -> None:
    """Disconnect everyone from an ended room. Best-effort: never raises."""
    if not settings.livekit_enabled:
        return
    url = f"{settings.livekit_server_api_url}/twirp/livekit.RoomService/DeleteRoom"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            res = await client.post(
                url,
                json={"room": room_name},
                headers={"Authorization": f"Bearer {_admin_token(settings, room_name)}"},
            )
        # 404 just means nobody had joined media yet.
        if res.status_code not in (200, 404):
            logger.warning("LiveKit DeleteRoom %s returned %s: %s", room_name, res.status_code, res.text[:200])
    except Exception as exc:
        logger.warning("LiveKit DeleteRoom %s failed: %s", room_name, exc)
