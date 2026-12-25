from __future__ import annotations

from datetime import datetime, timezone
import hmac
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.auth import AGENT_KEY_PREFIX, decode_access_token, hash_token
from app.models import (
    AgentApiKey,
    ChatChannel,
    ChatChannelMember,
    LiveRoomSession,
    Participant,
    ScheduledMeeting,
    WorkNode,
)


def is_device_agent_actor(actor: Participant) -> bool:
    """Return True if the caller is an AI agent or using a device agent API key."""
    return actor.kind != "human" or getattr(actor, "_auth_method", None) == "agent_key"


def require_human_actor(actor: Participant, action: str = "perform this privileged action") -> None:
    """Enforce human-only safety gates on privileged workspace mutations."""
    if is_device_agent_actor(actor):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Human approval required: AI agents cannot {action}",
        )


def require_workspace_admin(actor: Participant) -> None:
    """Enforce human admin/owner role or L4 executive clearance for privileged actions."""
    require_human_actor(actor, "perform workspace admin actions")
    if actor.role not in {"admin", "owner"} and actor.clearance_level < 4:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace admin or L4 clearance required for this action",
        )


def can_access_node(actor: Participant, node: WorkNode) -> tuple[bool, str]:
    """Evaluate Zero-Trust WorkNode.access_policy against the requesting principal."""
    if actor.workspace_id != node.workspace_id:
        return False, "Workspace boundary mismatch"

    policy = node.access_policy or {}
    explicit_deny = policy.get("explicit_deny_ids") or []
    explicit_allow = policy.get("explicit_allow_ids") or []
    min_clearance = int(policy.get("min_clearance", 1))
    allowed_roles = policy.get("allowed_roles") or []
    required_scopes = policy.get("required_scopes") or []

    if actor.id in explicit_deny:
        return False, "Explicitly denied by WorkNode access policy"

    if actor.id in explicit_allow:
        return True, "Explicit allow override"

    if actor.clearance_level < min_clearance:
        return (
            False,
            f"Clearance level L{actor.clearance_level} below required L{min_clearance}",
        )

    if allowed_roles and actor.role not in allowed_roles:
        return False, f"Role '{actor.role}' not in allowed roles {allowed_roles}"

    actor_scopes = set(actor.scopes or [])
    missing_scopes = [s for s in required_scopes if s not in actor_scopes]
    if missing_scopes:
        return False, f"Missing required scopes: {', '.join(missing_scopes)}"

    return True, "Authorized"


def filter_accessible_nodes(actor: Participant, nodes: list[WorkNode]) -> list[WorkNode]:
    return [n for n in nodes if can_access_node(actor, n)[0]]


def require_node_access(actor: Participant, node: WorkNode) -> None:
    allowed, reason = can_access_node(actor, node)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Zero-Trust Policy Blocked Access: {reason}",
        )


async def resolve_actor(
    db: AsyncSession,
    actor_id: str | None,
    authorization: str | None = None,
    access_cookie: str | None = None,
    client_ip: str = "",
    user_agent: str = "",
) -> Participant:
    settings = get_settings()
    raw_token: str | None = None

    if authorization and authorization.strip():
        if not authorization.strip().lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Authorization scheme; Bearer token required",
            )
        raw_token = authorization.strip()[7:].strip()
    elif access_cookie and access_cookie.strip():
        raw_token = access_cookie.strip()

    if raw_token:
        if raw_token.startswith(AGENT_KEY_PREFIX):
            if not (authorization and authorization.strip()):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Agent API keys must be sent in the Authorization Bearer header",
                )
            key_hash = hash_token(raw_token)
            key_res = await db.execute(select(AgentApiKey).where(AgentApiKey.key_hash == key_hash))
            key_row = key_res.scalar_one_or_none()
            if key_row is None or not hmac.compare_digest(key_row.key_hash, key_hash):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid agent API key",
                )
            if key_row.revoked_at is not None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Agent API key has been revoked",
                )
            now = datetime.now(timezone.utc)
            if key_row.expires_at is not None:
                exp = key_row.expires_at
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp <= now:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Agent API key has expired",
                    )

            actor_res = await db.execute(
                select(Participant).where(
                    Participant.id == key_row.participant_id,
                    Participant.workspace_id == key_row.workspace_id,
                )
            )
            actor = actor_res.scalar_one_or_none()
            if actor is None or not actor.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Agent participant inactive or missing",
                )

            effective_clearance = min(actor.clearance_level, key_row.clearance_level)
            effective_scopes = list(key_row.scopes or actor.scopes or [])
            if key_row.owner_participant_id:
                owner_res = await db.execute(
                    select(Participant).where(
                        Participant.id == key_row.owner_participant_id,
                        Participant.workspace_id == key_row.workspace_id,
                    )
                )
                owner = owner_res.scalar_one_or_none()
                if owner is None or not owner.is_active:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Device agent owner account is inactive or missing",
                    )
                effective_clearance = min(effective_clearance, owner.clearance_level)
                if owner.role not in {"admin", "owner"} and owner.clearance_level < 4:
                    owner_scopes = set(owner.scopes or [])
                    action_scopes = {"read", "write", "propose", "mcp"}
                    effective_scopes = [
                        s for s in effective_scopes if s in action_scopes or s in owner_scopes
                    ]

            last_used = key_row.last_used_at
            if last_used is not None and last_used.tzinfo is None:
                last_used = last_used.replace(tzinfo=timezone.utc)
            if last_used is None or (now - last_used).total_seconds() >= 60:
                vals: dict[str, Any] = {"last_used_at": now}
                if client_ip:
                    vals["last_client_ip"] = client_ip[:64]
                if user_agent:
                    vals["last_user_agent"] = user_agent[:256]
                await db.execute(
                    update(AgentApiKey).where(AgentApiKey.id == key_row.id).values(**vals)
                )
                await db.commit()

            # Detach before applying dynamic runtime caps so later handler commits
            # never persist ephemeral clearance/scope reductions back to Participant.
            db.expunge(actor)
            actor.clearance_level = effective_clearance
            if effective_scopes:
                actor.scopes = list(effective_scopes)
            setattr(actor, "_auth_method", "agent_key")
            setattr(actor, "_agent_key_id", key_row.id)
            setattr(actor, "_agent_client_type", key_row.client_type)
            setattr(actor, "_agent_scopes", list(effective_scopes))
            return actor

        payload = decode_access_token(raw_token)
        if not payload or not payload.get("sub"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session token",
            )
        res = await db.execute(select(Participant).where(Participant.id == payload["sub"]))
        actor = res.scalar_one_or_none()
        if actor is None or not actor.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session principal no longer exists",
            )
        if actor_id and actor_id.strip() and actor_id.strip() != actor.id:
            if not settings.enable_sample_workspace or actor.workspace_id != "ws-vektor":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cross-principal impersonation is disabled",
                )
            override_res = await db.execute(
                select(Participant).where(
                    Participant.id == actor_id.strip(),
                    Participant.workspace_id == "ws-vektor",
                )
            )
            override_actor = override_res.scalar_one_or_none()
            if override_actor is None or not override_actor.is_active:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Invalid sample preview principal",
                )
            return override_actor
        return actor

    if not settings.enable_sample_workspace:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )

    lookup_id = (actor_id or settings.default_actor_id).strip()
    result = await db.execute(select(Participant).where(Participant.id == lookup_id))
    actor = result.scalar_one_or_none()
    if actor is None and not actor_id:
        fallback_result = await db.execute(
            select(Participant).where(Participant.id == settings.default_actor_id)
        )
        actor = fallback_result.scalar_one_or_none()
    if actor is None or not actor.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Unknown principal '{lookup_id}'",
        )
    if actor.workspace_id != "ws-vektor":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required for customer workspaces",
        )
    return actor


async def can_access_live_room(db: AsyncSession, actor: Participant, room: "LiveRoomSession") -> bool:
    """Whether actor may join a live room's call: via its work node, an explicit invite,
    its chat channel (public or member) or its meeting. Single source for every room check."""
    if room.workspace_id != actor.workspace_id:
        return False
    if room.work_node_id:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id == room.work_node_id))
        node = n_res.scalar_one_or_none()
        return node is not None and can_access_node(actor, node)[0]
    if actor.id in (room.participant_ids or []):
        return True
    if room.chat_channel_id:
        c_res = await db.execute(select(ChatChannel).where(ChatChannel.id == room.chat_channel_id))
        channel = c_res.scalar_one_or_none()
        if channel and channel.workspace_id == actor.workspace_id:
            if channel.kind == "public":
                return True
            m_res = await db.execute(
                select(ChatChannelMember.id).where(
                    ChatChannelMember.channel_id == channel.id,
                    ChatChannelMember.participant_id == actor.id,
                )
            )
            if m_res.scalar_one_or_none() is not None:
                return True
    if room.meeting_id:
        mt_res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == room.meeting_id))
        meeting = mt_res.scalar_one_or_none()
        if meeting and meeting.workspace_id == actor.workspace_id:
            attendee_ids = {str(a.get("participant_id")) for a in (meeting.attendees or []) if a.get("participant_id")}
            if (
                meeting.organizer_id == actor.id
                or actor.id in attendee_ids
                or actor.role in {"admin", "owner"}
                or actor.clearance_level >= 4
            ):
                return True
    return False
