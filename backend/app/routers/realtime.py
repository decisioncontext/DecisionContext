from __future__ import annotations

import asyncio
from collections import defaultdict
import json
import logging
import uuid
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
import redis.asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.auth import ACCESS_COOKIE_NAME
from app.core.rbac import can_access_live_room, can_access_node, resolve_actor
from app.core.realtime import realtime_manager
from app.core.requests import is_trusted_origin
from app.core.ws_tickets import redeem_ws_ticket
import app.database as app_database
from app.models import (
    ChatChannel,
    ChatChannelMember,
    LiveRoomSession,
    Participant,
    ScheduledMeeting,
    WorkNode,
)

router = APIRouter(tags=["realtime"])
logger = logging.getLogger("decisioncontext.realtime.router")

# Local process fallback when REDIS_URL is not configured
_room_peers: dict[str, dict[str, WebSocket]] = defaultdict(dict)
_room_lock = asyncio.Lock()
_WORKER_ID = uuid.uuid4().hex[:8]


async def _authenticate_realtime(
    db: AsyncSession,
    *,
    expected_scope: str,
    ticket: str | None,
    actor_id: str | None,
    authorization: str | None,
    access_cookie: str | None,
    origin: str | None,
) -> Participant | None:
    if ticket is not None and ticket.strip():
        t_data = await redeem_ws_ticket(ticket, expected_scope)
        if not t_data:
            return None
        res = await db.execute(select(Participant).where(Participant.id == t_data["actor_id"]))
        actor = res.scalar_one_or_none()
        if actor is None or not actor.is_active or actor.workspace_id != t_data["workspace_id"]:
            return None
        return actor

    if access_cookie and not is_trusted_origin(origin):
        return None  # the browser sends the cookie along even when another site opens the connection

    try:
        return await resolve_actor(
            db,
            actor_id,
            authorization=authorization,
            access_cookie=access_cookie,
        )
    except HTTPException:
        return None


async def _handle_typing_frame(actor_id: str, workspace_id: str, frame: dict) -> None:
    channel_id = str(frame.get("channel_id") or "").strip()
    if not channel_id:
        return
    is_typing = bool(frame.get("is_typing", True))

    async with app_database.AsyncSessionLocal() as db:
        ch_res = await db.execute(
            select(ChatChannel).where(
                ChatChannel.id == channel_id,
                ChatChannel.workspace_id == workspace_id,
            )
        )
        channel = ch_res.scalar_one_or_none()
        if channel is None:
            return
        if channel.kind == "public":
            await realtime_manager.broadcast_event(
                "chat.typing",
                {"channel_id": channel.id, "actor_id": actor_id, "is_typing": is_typing},
                workspace_id=workspace_id,
            )
            return

        m_res = await db.execute(
            select(ChatChannelMember.participant_id).where(ChatChannelMember.channel_id == channel.id)
        )
        member_ids = [row[0] for row in m_res.all()]
        if actor_id not in member_ids:
            return

    await realtime_manager.broadcast_event(
        "chat.typing",
        {"channel_id": channel.id, "actor_id": actor_id, "is_typing": is_typing},
        workspace_id=workspace_id,
        target_participant_ids=member_ids,
    )


@router.websocket("/ws/workspace")
async def workspace_websocket(
    websocket: WebSocket,
    actor_id: str | None = Query(default=None),
    ticket: str | None = Query(default=None),
):
    access_cookie = websocket.cookies.get(ACCESS_COOKIE_NAME)
    auth_header = websocket.headers.get("authorization")

    async with app_database.AsyncSessionLocal() as db:
        actor = await _authenticate_realtime(
            db,
            expected_scope="workspace",
            ticket=ticket,
            actor_id=actor_id,
            authorization=auth_header,
            access_cookie=access_cookie,
            origin=websocket.headers.get("origin"),
        )
        if actor is None:
            await websocket.close(code=4401)
            return
        resolved_id = actor.id
        workspace_id = actor.workspace_id
        p_res = await db.execute(
            select(Participant.id).where(
                Participant.workspace_id == workspace_id,
                Participant.is_active.is_(True),
            )
        )
        ws_member_ids = {row[0] for row in p_res.all()}

    sub = await realtime_manager.connect_ws(websocket, resolved_id)
    online_ids = [pid for pid in realtime_manager.get_online_actor_ids() if pid in ws_member_ids]
    other_ws_members = [pid for pid in ws_member_ids if pid != resolved_id]
    try:
        await websocket.send_json(
            {
                "type": "connected",
                "actor_id": resolved_id,
                "online_actor_ids": online_ids,
            }
        )
        if other_ws_members:
            await realtime_manager.broadcast_event(
                "presence.update",
                {"actor_id": resolved_id, "status": "online"},
                workspace_id=workspace_id,
                target_participant_ids=other_ws_members,
            )
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
                continue
            try:
                parsed = json.loads(msg)
            except Exception:
                continue
            if isinstance(parsed, dict) and parsed.get("type") == "chat.typing":
                await _handle_typing_frame(resolved_id, workspace_id, parsed)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("Workspace WebSocket closed with error for %s: %s", resolved_id, exc)
    finally:
        await realtime_manager.disconnect(sub)
        if other_ws_members and not realtime_manager.has_actor(resolved_id):
            await realtime_manager.broadcast_event(
                "presence.update",
                {"actor_id": resolved_id, "status": "offline"},
                workspace_id=workspace_id,
                target_participant_ids=other_ws_members,
            )


@router.websocket("/ws/room/{room_id}")
async def room_webrtc_signaling(
    websocket: WebSocket,
    room_id: str,
    actor_id: str | None = Query(default=None),
    ticket: str | None = Query(default=None),
):
    """WebRTC signaling relay guarded by ticket/cookie/JWT auth + WorkNode RBAC."""
    access_cookie = websocket.cookies.get(ACCESS_COOKIE_NAME)
    auth_header = websocket.headers.get("authorization")

    async with app_database.AsyncSessionLocal() as db:
        actor = await _authenticate_realtime(
            db,
            expected_scope=f"room:{room_id}",
            ticket=ticket,
            actor_id=actor_id,
            authorization=auth_header,
            access_cookie=access_cookie,
            origin=websocket.headers.get("origin"),
        )
        if actor is None:
            await websocket.close(code=4401)
            return
        r_res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
        room = r_res.scalar_one_or_none()
        if room is None:
            await websocket.close(code=4404)
            return
        if not await can_access_live_room(db, actor, room):
            await websocket.close(code=4403)
            return
        peer_id = actor.id

    redis_url = (get_settings().redis_url or "").strip()
    if redis_url:
        try:
            await _run_redis_room_relay(websocket, room_id, peer_id, redis_url)
            return
        except Exception as exc:
            logger.warning("Redis room relay failed; using in-process relay: %s", exc)

    await _run_local_room_relay(websocket, room_id, peer_id)


_SIGNAL_TYPES = {"webrtc.offer", "webrtc.answer", "webrtc.ice"}
_MAX_REACTION_LEN = 16


def _sanitize_room_broadcast(msg: dict) -> dict | None:
    """Validate peer-to-room broadcasts (media state, emoji reactions); None if rejected."""
    msg_type = msg.get("type")
    payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}
    if msg_type == "room.media_state":
        return {
            "type": msg_type,
            "payload": {k: bool(payload.get(k)) for k in ("mic", "cam", "screen", "hand")},
        }
    if msg_type == "room.reaction":
        emoji = payload.get("emoji")
        if not isinstance(emoji, str) or not emoji.strip() or len(emoji) > _MAX_REACTION_LEN:
            return None
        return {"type": msg_type, "payload": {"emoji": emoji.strip()}}
    return None


async def _run_local_room_relay(websocket: WebSocket, room_id: str, peer_id: str) -> None:
    await websocket.accept()
    async with _room_lock:
        existing_peers = [pid for pid in _room_peers[room_id].keys() if pid != peer_id]
        _room_peers[room_id][peer_id] = websocket
        others = [(pid, ws) for pid, ws in _room_peers[room_id].items() if pid != peer_id]

    await websocket.send_json({"type": "room.peers", "peer_id": peer_id, "peers": existing_peers})
    for pid, other_ws in others:
        try:
            await other_ws.send_json({"type": "peer.joined", "peer_id": peer_id})
        except Exception as exc:
            logger.warning("Failed notifying peer %s of join by %s: %s", pid, peer_id, exc)

    try:
        while True:
            raw = await websocket.receive_text()
            if raw == "ping":
                await websocket.send_text("pong")
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            target_id = msg.get("target_peer_id")
            msg_type = msg.get("type")
            broadcast = _sanitize_room_broadcast(msg)
            if broadcast is not None:
                async with _room_lock:
                    others = [
                        ws for pid, ws in _room_peers.get(room_id, {}).items() if pid != peer_id
                    ]
                for other_ws in others:
                    try:
                        await other_ws.send_json({**broadcast, "from_peer_id": peer_id})
                    except Exception as exc:
                        logger.warning("Room broadcast to peer failed in room=%s: %s", room_id, exc)
                continue
            if msg_type in _SIGNAL_TYPES and target_id:
                async with _room_lock:
                    target_ws = _room_peers.get(room_id, {}).get(target_id)
                if target_ws is not None:
                    await target_ws.send_json(
                        {
                            "type": msg_type,
                            "from_peer_id": peer_id,
                            "payload": msg.get("payload"),
                        }
                    )
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("Room WebSocket error for room=%s peer=%s: %s", room_id, peer_id, exc)
    finally:
        async with _room_lock:
            if _room_peers.get(room_id, {}).get(peer_id) is websocket:
                del _room_peers[room_id][peer_id]
            remaining = list(_room_peers.get(room_id, {}).items())
        for pid, other_ws in remaining:
            try:
                await other_ws.send_json({"type": "peer.left", "peer_id": peer_id})
            except Exception as exc:
                logger.warning("Failed notifying peer %s of leave by %s: %s", pid, peer_id, exc)


async def _run_redis_room_relay(
    websocket: WebSocket, room_id: str, peer_id: str, redis_url: str
) -> None:
    r = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=5.0)
    await r.ping()
    pubsub = r.pubsub()
    channel = f"decisioncontext:room:{room_id}"
    hash_key = f"room:peers:{room_id}"
    await pubsub.subscribe(channel)
    await websocket.accept()

    existing_raw = await r.hkeys(hash_key)
    existing_peers = [pid for pid in existing_raw if pid != peer_id]
    await r.hset(hash_key, peer_id, _WORKER_ID)
    await r.expire(hash_key, 3600)

    await websocket.send_json({"type": "room.peers", "peer_id": peer_id, "peers": existing_peers})
    await r.publish(
        channel,
        json.dumps({"broadcast": True, "type": "peer.joined", "peer_id": peer_id, "from_peer_id": peer_id}),
    )

    async def _forward_pubsub() -> None:
        async for m in pubsub.listen():
            if not m or m.get("type") != "message":
                continue
            try:
                ev = json.loads(m["data"])
            except Exception:
                continue
            if ev.get("from_peer_id") == peer_id and ev.get("broadcast"):
                continue
            if ev.get("target_peer_id") and ev["target_peer_id"] != peer_id:
                continue
            out = {k: v for k, v in ev.items() if k not in {"target_peer_id", "broadcast"}}
            await websocket.send_json(out)

    reader_task = asyncio.create_task(_forward_pubsub())
    try:
        while True:
            raw = await websocket.receive_text()
            if raw == "ping":
                await websocket.send_text("pong")
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            target_id = msg.get("target_peer_id")
            msg_type = msg.get("type")
            broadcast = _sanitize_room_broadcast(msg)
            if broadcast is not None:
                await r.publish(
                    channel,
                    json.dumps({**broadcast, "broadcast": True, "from_peer_id": peer_id}),
                )
                continue
            if msg_type in _SIGNAL_TYPES and target_id:
                await r.publish(
                    channel,
                    json.dumps(
                        {
                            "type": msg_type,
                            "target_peer_id": target_id,
                            "from_peer_id": peer_id,
                            "payload": msg.get("payload"),
                        }
                    ),
                )
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("Redis room relay error for room=%s peer=%s: %s", room_id, peer_id, exc)
    finally:
        reader_task.cancel()
        try:
            await reader_task
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning("Redis room reader cleanup error: %s", exc)
        try:
            await r.hdel(hash_key, peer_id)
            await r.publish(
                channel,
                json.dumps({"broadcast": True, "type": "peer.left", "peer_id": peer_id, "from_peer_id": peer_id}),
            )
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()
            await r.aclose()
        except Exception as exc:
            logger.warning("Redis room teardown error: %s", exc)


@router.get("/api/events/stream")
async def workspace_sse_stream(
    request: Request,
    actor_id: str | None = Query(default=None),
    ticket: str | None = Query(default=None),
):
    access_cookie = request.cookies.get(ACCESS_COOKIE_NAME)
    auth_header = request.headers.get("authorization")

    async with app_database.AsyncSessionLocal() as db:
        actor = await _authenticate_realtime(
            db,
            expected_scope="workspace",
            ticket=ticket,
            actor_id=actor_id,
            authorization=auth_header,
            access_cookie=access_cookie,
            origin=request.headers.get("origin"),
        )
        if actor is None:
            raise HTTPException(status_code=401, detail="Unauthorized realtime stream")
        resolved_id = actor.id

    sub = await realtime_manager.connect_sse(resolved_id)

    async def event_generator():
        try:
            yield f"data: {{\"type\": \"connected\", \"actor_id\": \"{resolved_id}\"}}\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(sub.sse_queue.get(), timeout=20.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            await realtime_manager.disconnect(sub)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
