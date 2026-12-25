from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from typing import Any
from fastapi import WebSocket
import redis.asyncio as aioredis
from sqlalchemy import select

from app.config import get_settings
from app.core.observability import metrics
from app.core.rbac import can_access_node
import app.database as app_database
from app.models import Participant, WorkNode

logger = logging.getLogger("decisioncontext.realtime")
WORKSPACE_EVENTS_CHANNEL = "decisioncontext:workspace_events"
# A client that cannot take an event within this time is dropped; it reconnects and resyncs.
SEND_TIMEOUT_SECONDS = 5.0


@dataclass
class Subscriber:
    actor_id: str
    websocket: WebSocket | None = None
    sse_queue: asyncio.Queue[str] | None = None


class ConnectionManager:
    """Manages WebSocket & SSE connections with optional Redis pub/sub fan-out and Zero-Trust RBAC."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []
        self._lock = asyncio.Lock()
        self._redis: aioredis.Redis | None = None
        self._pubsub = None
        self._listener_task: asyncio.Task[None] | None = None
        self._redis_loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        redis_url = (get_settings().redis_url or "").strip()
        if not redis_url:
            return
        try:
            self._redis_loop = asyncio.get_running_loop()
            self._redis = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=5.0)
            await self._redis.ping()
            self._pubsub = self._redis.pubsub()
            await self._pubsub.subscribe(WORKSPACE_EVENTS_CHANNEL)
            self._listener_task = asyncio.create_task(self._listen_redis())
            logger.info("Realtime ConnectionManager connected to Redis pub/sub")
        except Exception as exc:
            logger.warning("Redis pub/sub unavailable; falling back to local broadcast: %s", exc)
            await self.stop()

    async def stop(self) -> None:
        task = self._listener_task
        self._listener_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.warning("Error stopping Redis listener task: %s", exc)
        if self._pubsub is not None:
            try:
                await self._pubsub.unsubscribe(WORKSPACE_EVENTS_CHANNEL)
                await self._pubsub.aclose()
            except Exception as exc:
                logger.warning("Error closing Redis pubsub: %s", exc)
            self._pubsub = None
        if self._redis is not None:
            try:
                await self._redis.aclose()
            except Exception as exc:
                logger.warning("Error closing Redis connection: %s", exc)
            self._redis = None
        self._redis_loop = None

    async def _listen_redis(self) -> None:
        assert self._pubsub is not None
        try:
            async for message in self._pubsub.listen():
                if not message or message.get("type") != "message":
                    continue
                raw = message.get("data")
                if not isinstance(raw, str):
                    continue
                try:
                    data = json.loads(raw)
                except Exception as exc:
                    logger.warning("Invalid JSON payload on Redis realtime channel: %s", exc)
                    continue
                await self._dispatch_local(
                    event_type=str(data.get("event_type") or "unknown"),
                    payload=dict(data.get("payload") or {}),
                    work_node_id=data.get("work_node_id"),
                    workspace_id=data.get("workspace_id"),
                    target_participant_ids=data.get("target_participant_ids"),
                    envelope_ts=data.get("timestamp"),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Redis pub/sub listener terminated unexpectedly: %s", exc)

    async def connect_ws(self, websocket: WebSocket, actor_id: str) -> Subscriber:
        await websocket.accept()
        sub = Subscriber(actor_id=actor_id, websocket=websocket)
        async with self._lock:
            self._subscribers.append(sub)
            metrics.inc_realtime(1)
        return sub

    async def connect_sse(self, actor_id: str) -> Subscriber:
        sub = Subscriber(actor_id=actor_id, sse_queue=asyncio.Queue(maxsize=100))
        async with self._lock:
            self._subscribers.append(sub)
            metrics.inc_realtime(1)
        return sub

    def get_online_actor_ids(self) -> list[str]:
        return sorted({sub.actor_id for sub in list(self._subscribers)})

    def has_actor(self, actor_id: str) -> bool:
        return any(sub.actor_id == actor_id for sub in list(self._subscribers))

    async def disconnect(self, sub: Subscriber) -> None:
        async with self._lock:
            if sub in self._subscribers:
                self._subscribers.remove(sub)
                metrics.inc_realtime(-1)

    async def broadcast_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        work_node: WorkNode | None = None,
        workspace_id: str | None = None,
        target_participant_ids: list[str] | None = None,
    ) -> None:
        effective_ws_id = work_node.workspace_id if work_node is not None else workspace_id
        work_node_id = work_node.id if work_node is not None else None
        now_iso = datetime.now(timezone.utc).isoformat()

        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if (
            self._redis is not None
            and self._redis_loop is not None
            and running_loop is self._redis_loop
        ):
            try:
                msg = json.dumps(
                    {
                        "event_type": event_type,
                        "payload": payload,
                        "work_node_id": work_node_id,
                        "workspace_id": effective_ws_id,
                        "target_participant_ids": target_participant_ids,
                        "timestamp": now_iso,
                    },
                    default=str,
                )
                await self._redis.publish(WORKSPACE_EVENTS_CHANNEL, msg)
                return
            except Exception as exc:
                logger.warning("Redis publish failed; falling back to local dispatch: %s", exc)

        await self._dispatch_local(
            event_type=event_type,
            payload=payload,
            work_node=work_node,
            work_node_id=work_node_id,
            workspace_id=effective_ws_id,
            target_participant_ids=target_participant_ids,
            envelope_ts=now_iso,
        )

    async def announce_joined(self, person: Participant) -> None:
        """Pages that are already open load the people list again, so a new person or agent has a name."""
        await self.broadcast_event(
            "participant.joined", {"participant_id": person.id}, workspace_id=person.workspace_id
        )

    async def _dispatch_local(
        self,
        event_type: str,
        payload: dict[str, Any],
        work_node: WorkNode | None = None,
        work_node_id: str | None = None,
        workspace_id: str | None = None,
        target_participant_ids: list[str] | None = None,
        envelope_ts: str | None = None,
    ) -> None:
        async with self._lock:
            targets = list(self._subscribers)

        if not targets:
            return

        effective_ws_id = work_node.workspace_id if work_node is not None else workspace_id
        actor_map: dict[str, Participant] = {}
        resolved_node = work_node

        if effective_ws_id is not None or resolved_node is not None or work_node_id is not None:
            actor_ids = list({s.actor_id for s in targets})
            async with app_database.AsyncSessionLocal() as session:
                res = await session.execute(
                    select(Participant).where(Participant.id.in_(actor_ids))
                )
                for p in res.scalars().all():
                    actor_map[p.id] = p
                if resolved_node is None and work_node_id:
                    n_res = await session.execute(select(WorkNode).where(WorkNode.id == work_node_id))
                    resolved_node = n_res.scalar_one_or_none()

        if resolved_node is not None and effective_ws_id is None:
            effective_ws_id = resolved_node.workspace_id

        envelope = json.dumps(
            {
                "type": event_type,
                "payload": payload,
                "timestamp": envelope_ts or datetime.now(timezone.utc).isoformat(),
            },
            default=str,
        )

        allowed_targets = set(target_participant_ids) if target_participant_ids is not None else None
        recipients: list[Subscriber] = []
        access_by_actor: dict[str, bool] = {}
        for sub in targets:
            if allowed_targets is not None and sub.actor_id not in allowed_targets:
                continue
            if effective_ws_id is not None or resolved_node is not None:
                actor = actor_map.get(sub.actor_id)
                if actor is None or not actor.is_active:
                    continue
                if effective_ws_id is not None and actor.workspace_id != effective_ws_id:
                    continue
                if resolved_node is not None:
                    if sub.actor_id not in access_by_actor:
                        access_by_actor[sub.actor_id] = can_access_node(actor, resolved_node)[0]
                    if not access_by_actor[sub.actor_id]:
                        continue
            recipients.append(sub)

        async def deliver(sub: Subscriber) -> Subscriber | None:
            try:
                if sub.websocket is not None:
                    await asyncio.wait_for(sub.websocket.send_text(envelope), SEND_TIMEOUT_SECONDS)
                elif sub.sse_queue is not None:
                    if sub.sse_queue.full():
                        _ = sub.sse_queue.get_nowait()
                    await sub.sse_queue.put(envelope)
            except Exception as exc:
                logger.warning("Failed sending realtime event to %s: %r", sub.actor_id, exc)
                if sub.websocket is not None:
                    # Close it, or the browser would sit connected but never hear anything again.
                    try:
                        await asyncio.wait_for(sub.websocket.close(code=1013), 1.0)
                    except Exception as close_exc:
                        logger.debug("Closing stale socket failed: %r", close_exc)
                return sub
            return None

        # Concurrent, so one slow browser cannot delay everyone else (or the request that broadcast).
        stale = [s for s in await asyncio.gather(*(deliver(r) for r in recipients)) if s is not None]

        if stale:
            async with self._lock:
                for sub in stale:
                    if sub in self._subscribers:
                        self._subscribers.remove(sub)
                        metrics.inc_realtime(-1)


realtime_manager = ConnectionManager()
