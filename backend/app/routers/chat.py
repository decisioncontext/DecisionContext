from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
from typing import Any
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.guardrail import run_guardrail_query
from app.core.diffing import generate_unified_diff
from app.core.embeddings import compute_embedding
from app.core.rbac import can_access_node, is_device_agent_actor
from app.core.realtime import realtime_manager
import app.database as app_database
from app.database import get_db
from app.models import (
    ChatChannel,
    ChatChannelMember,
    ChatMessage,
    ExecutionTask,
    LiveRoomSession,
    Participant,
    StateMutationLog,
    WorkNode,
    new_id,
)
from app.routers.helpers import (
    build_node_summary,
    get_authorized_node,
    get_current_actor,
    resolve_workspace_agent_id,
)
from app.schemas import (
    ChatChannelCreateIn,
    ChatChannelOut,
    ChatMessageCreateIn,
    ChatMessageOut,
    ChatMessagePatchIn,
    ChatMessagePromoteIn,
    ChatMessagePromoteOut,
    ChatPresenceOut,
    ChatReactionToggleIn,
    ExecutionTaskOut,
    LiveRoomSessionOut,
)

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = logging.getLogger("decisioncontext.chat")

MENTION_RE = re.compile(r"@([a-zA-Z0-9_-]+)")


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _slug_channel_name(raw: str) -> str:
    cleaned = re.sub(r"[^\w-]+", "-", raw.strip().lower()).strip("-")
    return cleaned[:64] or "channel"


async def ensure_channel_access(
    db: AsyncSession, actor: Participant, channel_id: str
) -> tuple[ChatChannel, list[str]]:
    res = await db.execute(select(ChatChannel).where(ChatChannel.id == channel_id))
    channel = res.scalar_one_or_none()
    if channel is None or channel.is_archived:
        raise HTTPException(status_code=404, detail="Chat channel not found")
    if channel.workspace_id != actor.workspace_id:
        raise HTTPException(status_code=403, detail="Cross-workspace access denied")

    m_res = await db.execute(
        select(ChatChannelMember.participant_id).where(ChatChannelMember.channel_id == channel.id)
    )
    member_ids = [row[0] for row in m_res.all()]
    if channel.kind != "public" and actor.id not in member_ids:
        raise HTTPException(status_code=403, detail="Channel membership required")
    return channel, member_ids


def _broadcast_kwargs(channel: ChatChannel, member_ids: list[str]) -> dict[str, Any]:
    if channel.kind == "public":
        return {"workspace_id": channel.workspace_id}
    return {"workspace_id": channel.workspace_id, "target_participant_ids": member_ids}


def _to_message_out(msg: ChatMessage, reply_count: int = 0) -> ChatMessageOut:
    is_deleted = msg.deleted_at is not None
    return ChatMessageOut(
        id=msg.id,
        workspace_id=msg.workspace_id,
        channel_id=msg.channel_id,
        author_id=msg.author_id,
        parent_message_id=msg.parent_message_id,
        body="" if is_deleted else msg.body,
        message_type=msg.message_type,
        reactions={} if is_deleted else dict(msg.reactions or {}),
        metadata_json={} if is_deleted else dict(msg.metadata_json or {}),
        edited_at=msg.edited_at,
        deleted_at=msg.deleted_at,
        created_at=msg.created_at,
        reply_count=reply_count,
    )


async def _build_channels_out(
    db: AsyncSession,
    actor: Participant,
    channels: list[tuple[ChatChannel, list[ChatChannelMember]]],
) -> list[ChatChannelOut]:
    """Channel rows for the actor in a fixed number of queries, whatever the channel count."""
    if not channels:
        return []
    ids = [ch.id for ch, _ in channels]

    unread_res = await db.execute(
        select(ChatMessage.channel_id, func.count(ChatMessage.id))
        .outerjoin(
            ChatChannelMember,
            and_(
                ChatChannelMember.channel_id == ChatMessage.channel_id,
                ChatChannelMember.participant_id == actor.id,
            ),
        )
        .where(
            ChatMessage.channel_id.in_(ids),
            ChatMessage.parent_message_id.is_(None),
            ChatMessage.deleted_at.is_(None),
            ChatMessage.author_id != actor.id,
            or_(
                ChatChannelMember.last_read_at.is_(None),
                ChatMessage.created_at > ChatChannelMember.last_read_at,
            ),
        )
        .group_by(ChatMessage.channel_id)
    )
    unread = dict(unread_res.all())

    latest_id = (
        select(ChatMessage.id)
        .where(
            ChatMessage.channel_id == ChatChannel.id,
            ChatMessage.parent_message_id.is_(None),
            ChatMessage.deleted_at.is_(None),
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(1)
        .correlate(ChatChannel)
        .scalar_subquery()
    )
    last_res = await db.execute(
        select(ChatMessage).where(
            ChatMessage.id.in_(select(latest_id).select_from(ChatChannel).where(ChatChannel.id.in_(ids)))
        )
    )
    last_by_channel = {m.channel_id: m for m in last_res.scalars().all()}

    huddle_res = await db.execute(
        select(LiveRoomSession.chat_channel_id, LiveRoomSession.id).where(
            LiveRoomSession.chat_channel_id.in_(ids),
            LiveRoomSession.status == "active",
        )
    )
    huddles = dict(huddle_res.all())

    node_titles: dict[str, str] = {}
    linked_ids = {ch.linked_work_node_id for ch, _ in channels if ch.linked_work_node_id}
    if linked_ids:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id.in_(linked_ids)))
        node_titles = {n.id: n.title for n in n_res.scalars().all() if can_access_node(actor, n)[0]}

    out: list[ChatChannelOut] = []
    for channel, member_rows in channels:
        last_msg = last_by_channel.get(channel.id)
        preview = (last_msg.body or "")[:96].replace("\n", " ") if last_msg else ""
        out.append(ChatChannelOut(
            id=channel.id,
            workspace_id=channel.workspace_id,
            kind=channel.kind,
            name=channel.name,
            topic=channel.topic,
            dm_key=channel.dm_key,
            linked_work_node_id=channel.linked_work_node_id,
            linked_work_node_title=node_titles.get(channel.linked_work_node_id or ""),
            created_by_id=channel.created_by_id,
            is_archived=channel.is_archived,
            last_message_at=channel.last_message_at,
            created_at=channel.created_at,
            member_ids=[m.participant_id for m in member_rows],
            unread_count=unread.get(channel.id, 0),
            last_message_preview=preview,
            last_message_author_id=last_msg.author_id if last_msg else None,
            active_huddle_room_id=huddles.get(channel.id),
        ))
    return out


async def _build_channel_out(
    db: AsyncSession,
    actor: Participant,
    channel: ChatChannel,
    member_rows: list[ChatChannelMember],
) -> ChatChannelOut:
    return (await _build_channels_out(db, actor, [(channel, member_rows)]))[0]


@router.get("/channels", response_model=list[ChatChannelOut])
async def list_chat_channels(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    ch_res = await db.execute(
        select(ChatChannel).where(
            ChatChannel.workspace_id == actor.workspace_id,
            ChatChannel.is_archived.is_(False),
        )
    )
    channels = list(ch_res.scalars().all())

    # Auto-provision default #general channel on first access
    if not any(c.kind == "public" for c in channels):
        general = ChatChannel(
            id=new_id("ch"),
            workspace_id=actor.workspace_id,
            kind="public",
            name="general",
            topic="Team coordination, quick updates & direct triage",
            created_by_id=actor.id,
        )
        db.add(general)
        db.add(
            ChatChannelMember(
                id=new_id("chm"),
                channel_id=general.id,
                participant_id=actor.id,
                role="owner",
                last_read_at=datetime.now(timezone.utc),
            )
        )
        await db.commit()
        await db.refresh(general)
        channels.insert(0, general)

    if not channels:
        return []

    ch_ids = [c.id for c in channels]
    m_res = await db.execute(select(ChatChannelMember).where(ChatChannelMember.channel_id.in_(ch_ids)))
    members_by_ch: dict[str, list[ChatChannelMember]] = {cid: [] for cid in ch_ids}
    for m in m_res.scalars().all():
        members_by_ch.setdefault(m.channel_id, []).append(m)

    mine: list[tuple[ChatChannel, list[ChatChannelMember]]] = []
    for ch in channels:
        m_rows = members_by_ch.get(ch.id, [])
        if ch.kind != "public" and actor.id not in {m.participant_id for m in m_rows}:
            continue
        mine.append((ch, m_rows))
    visible = await _build_channels_out(db, actor, mine)

    visible.sort(
        key=lambda c: (
            0 if c.kind == "public" else (1 if c.kind == "group" else 2),
            -(_as_utc(c.last_message_at or c.created_at) or datetime.now(timezone.utc)).timestamp(),
        )
    )
    return visible


@router.post("/channels", response_model=ChatChannelOut, status_code=status.HTTP_201_CREATED)
async def create_chat_channel(
    body: ChatChannelCreateIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    requested_ids = [pid.strip() for pid in body.member_ids if pid.strip()]
    if requested_ids:
        p_res = await db.execute(
            select(Participant).where(
                Participant.id.in_(requested_ids),
                Participant.workspace_id == actor.workspace_id,
                Participant.is_active.is_(True),
            )
        )
        valid_ids = {p.id for p in p_res.scalars().all()}
        if len(valid_ids) != len(set(requested_ids)):
            raise HTTPException(status_code=400, detail="Invalid or cross-workspace participant in member_ids")
    else:
        valid_ids = set()

    if body.linked_work_node_id:
        await get_authorized_node(db, actor, body.linked_work_node_id)

    now = datetime.now(timezone.utc)
    if body.kind == "dm":
        peers = [pid for pid in requested_ids if pid != actor.id]
        if len(set(peers)) != 1:
            raise HTTPException(status_code=400, detail="Direct messages require exactly one recipient")
        other_id = peers[0]
        lo, hi = sorted([actor.id, other_id])
        dm_key = f"{actor.workspace_id}:{lo}:{hi}"
        existing_res = await db.execute(
            select(ChatChannel).where(
                ChatChannel.workspace_id == actor.workspace_id,
                ChatChannel.dm_key == dm_key,
                ChatChannel.is_archived.is_(False),
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing is not None:
            m_res = await db.execute(
                select(ChatChannelMember).where(ChatChannelMember.channel_id == existing.id)
            )
            return await _build_channel_out(db, actor, existing, list(m_res.scalars().all()))

        other_res = await db.execute(select(Participant).where(Participant.id == other_id))
        other_p = other_res.scalar_one()
        ch = ChatChannel(
            id=new_id("ch"),
            workspace_id=actor.workspace_id,
            kind="dm",
            name=f"{actor.name} & {other_p.name}",
            topic="Direct conversation",
            dm_key=dm_key,
            linked_work_node_id=body.linked_work_node_id,
            created_by_id=actor.id,
        )
        db.add(ch)
        m1 = ChatChannelMember(
            id=new_id("chm"), channel_id=ch.id, participant_id=actor.id, role="owner", last_read_at=now
        )
        m2 = ChatChannelMember(
            id=new_id("chm"), channel_id=ch.id, participant_id=other_id, role="member"
        )
        db.add_all([m1, m2])
        await db.commit()
        await db.refresh(ch)
        await realtime_manager.broadcast_event(
            "chat.channel_created",
            {"channel_id": ch.id, "kind": ch.kind},
            workspace_id=ch.workspace_id,
            target_participant_ids=[actor.id, other_id],
        )
        return await _build_channel_out(db, actor, ch, [m1, m2])

    clean_name = body.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Channel name is required")
    if body.kind == "public":
        clean_name = _slug_channel_name(clean_name)

    all_members = list(dict.fromkeys([actor.id, *valid_ids]))
    ch = ChatChannel(
        id=new_id("ch"),
        workspace_id=actor.workspace_id,
        kind=body.kind,
        name=clean_name[:140],
        topic=body.topic.strip()[:300],
        linked_work_node_id=body.linked_work_node_id,
        created_by_id=actor.id,
    )
    db.add(ch)
    member_rows = []
    for pid in all_members:
        row = ChatChannelMember(
            id=new_id("chm"),
            channel_id=ch.id,
            participant_id=pid,
            role="owner" if pid == actor.id else "member",
            last_read_at=now if pid == actor.id else None,
        )
        db.add(row)
        member_rows.append(row)
    await db.commit()
    await db.refresh(ch)

    bcast = (
        {"workspace_id": ch.workspace_id}
        if ch.kind == "public"
        else {"workspace_id": ch.workspace_id, "target_participant_ids": all_members}
    )
    await realtime_manager.broadcast_event(
        "chat.channel_created",
        {"channel_id": ch.id, "kind": ch.kind},
        **bcast,
    )
    return await _build_channel_out(db, actor, ch, member_rows)


@router.get("/channels/{channel_id}/messages", response_model=list[ChatMessageOut])
async def list_channel_messages(
    channel_id: str,
    parent_message_id: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    channel, _ = await ensure_channel_access(db, actor, channel_id)

    if parent_message_id:
        p_res = await db.execute(
            select(ChatMessage).where(
                ChatMessage.id == parent_message_id,
                ChatMessage.channel_id == channel.id,
            )
        )
        if p_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Parent message not found")
        res = await db.execute(
            select(ChatMessage)
            .where(
                ChatMessage.channel_id == channel.id,
                ChatMessage.parent_message_id == parent_message_id,
            )
            .order_by(ChatMessage.created_at.asc())
            .limit(limit)
        )
        return [_to_message_out(m, 0) for m in res.scalars().all()]

    res = await db.execute(
        select(ChatMessage)
        .where(
            ChatMessage.channel_id == channel.id,
            ChatMessage.parent_message_id.is_(None),
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
    )
    top_msgs = list(reversed(list(res.scalars().all())))
    if not top_msgs:
        return []

    top_ids = [m.id for m in top_msgs]
    rep_res = await db.execute(
        select(ChatMessage.parent_message_id, func.count(ChatMessage.id))
        .where(
            ChatMessage.channel_id == channel.id,
            ChatMessage.parent_message_id.in_(top_ids),
            ChatMessage.deleted_at.is_(None),
        )
        .group_by(ChatMessage.parent_message_id)
    )
    reply_counts = {row[0]: int(row[1]) for row in rep_res.all()}
    return [_to_message_out(m, reply_counts.get(m.id, 0)) for m in top_msgs]


@router.post(
    "/channels/{channel_id}/messages",
    response_model=ChatMessageOut,
    status_code=status.HTTP_201_CREATED,
)
async def post_chat_message(
    channel_id: str,
    body: ChatMessageCreateIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    channel, member_ids = await ensure_channel_access(db, actor, channel_id)
    text = body.body.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message body cannot be blank")

    if body.parent_message_id:
        p_res = await db.execute(
            select(ChatMessage).where(
                ChatMessage.id == body.parent_message_id,
                ChatMessage.channel_id == channel.id,
            )
        )
        if p_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Parent message not found")

    now = datetime.now(timezone.utc)
    m_res = await db.execute(
        select(ChatChannelMember).where(
            ChatChannelMember.channel_id == channel.id,
            ChatChannelMember.participant_id == actor.id,
        )
    )
    my_member = m_res.scalar_one_or_none()
    if my_member is None:
        my_member = ChatChannelMember(
            id=new_id("chm"),
            channel_id=channel.id,
            participant_id=actor.id,
            role="member",
            last_read_at=now,
        )
        db.add(my_member)
        member_ids = [*member_ids, actor.id]
    else:
        my_member.last_read_at = now

    mentions = [m.lower() for m in MENTION_RE.findall(text)]
    msg = ChatMessage(
        id=new_id("cmsg"),
        workspace_id=channel.workspace_id,
        channel_id=channel.id,
        author_id=actor.id,
        parent_message_id=body.parent_message_id,
        body=text,
        message_type="text",
        metadata_json={"mentions": mentions} if mentions else {},
    )
    db.add(msg)
    channel.last_message_at = now

    # A DM to a workspace AI agent, or an explicit @agent/@guardrail mention, gets an
    # answer. It is generated after the response so the sender never waits on the LLM.
    dm_agent_id: str | None = None
    wants_agent = False
    if actor.kind == "human":
        if channel.kind == "dm":
            peers = [pid for pid in member_ids if pid != actor.id]
            if peers:
                pr = await db.execute(select(Participant).where(Participant.id == peers[0]))
                peer_p = pr.scalar_one_or_none()
                if peer_p and peer_p.kind == "agent" and peer_p.is_active:
                    dm_agent_id = peer_p.id
        wants_agent = bool(dm_agent_id or "agent" in mentions or "guardrail" in mentions)

    await db.commit()
    await db.refresh(msg)

    bcast = _broadcast_kwargs(channel, member_ids)
    await realtime_manager.broadcast_event(
        "chat.message",
        {
            "channel_id": channel.id,
            "message_id": msg.id,
            "parent_message_id": msg.parent_message_id,
            "author_id": msg.author_id,
            "agent_reply_status": "queued" if wants_agent else "none",
        },
        **bcast,
    )
    if wants_agent:
        background_tasks.add_task(
            answer_chat_message,
            channel_id=channel.id,
            message_id=msg.id,
            actor=actor,
            dm_agent_id=dm_agent_id,
        )
    return _to_message_out(msg, 0)


async def answer_chat_message(
    *,
    channel_id: str,
    message_id: str,
    actor: Participant,
    dm_agent_id: str | None,
) -> None:
    """Background: post the agent's answer to a chat message. Never raises."""
    try:
        async with app_database.AsyncSessionLocal() as db:
            channel, member_ids = await ensure_channel_access(db, actor, channel_id)
            msg = await db.get(ChatMessage, message_id)
            if msg is None:
                return
            guard_id = dm_agent_id or await resolve_workspace_agent_id(
                db, channel.workspace_id, "guardrail", "agent-guardrail"
            )
            if not guard_id:
                return
            linked_node_id = channel.linked_work_node_id
            if linked_node_id:
                node = await db.get(WorkNode, linked_node_id)
                if node is None or not can_access_node(actor, node)[0]:
                    linked_node_id = None
            q_out = await run_guardrail_query(
                db,
                actor=actor,
                query_text=msg.body,
                work_node_id=linked_node_id,
            )
            reply = ChatMessage(
                id=new_id("cmsg"),
                workspace_id=channel.workspace_id,
                channel_id=channel.id,
                author_id=guard_id,
                parent_message_id=msg.parent_message_id,
                body=q_out.answer,
                message_type="text",
                metadata_json={
                    "citations": [c.model_dump(mode="json") for c in q_out.citations],
                    "reply_to_message_id": msg.id,
                },
            )
            db.add(reply)
            channel.last_message_at = datetime.now(timezone.utc)
            await db.commit()
            bcast = _broadcast_kwargs(channel, member_ids)
        await realtime_manager.broadcast_event(
            "chat.message",
            {
                "channel_id": channel_id,
                "message_id": reply.id,
                "parent_message_id": reply.parent_message_id,
                "author_id": reply.author_id,
            },
            **bcast,
        )
    except Exception:
        logger.exception("Chat agent reply failed for message %s", message_id)


@router.patch("/messages/{message_id}", response_model=ChatMessageOut)
async def edit_chat_message(
    message_id: str,
    body: ChatMessagePatchIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ChatMessage).where(ChatMessage.id == message_id))
    msg = res.scalar_one_or_none()
    if msg is None:
        raise HTTPException(status_code=404, detail="Chat message not found")
    channel, member_ids = await ensure_channel_access(db, actor, msg.channel_id)
    if msg.author_id != actor.id:
        raise HTTPException(status_code=403, detail="Only the author can edit this message")
    if msg.deleted_at is not None:
        raise HTTPException(status_code=400, detail="Cannot edit a deleted message")

    cleaned = body.body.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Message body cannot be blank")

    msg.body = cleaned
    msg.edited_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(msg)

    await realtime_manager.broadcast_event(
        "chat.message_updated",
        {"channel_id": channel.id, "message_id": msg.id},
        **_broadcast_kwargs(channel, member_ids),
    )
    return _to_message_out(msg)


@router.delete("/messages/{message_id}", response_model=ChatMessageOut)
async def delete_chat_message(
    message_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ChatMessage).where(ChatMessage.id == message_id))
    msg = res.scalar_one_or_none()
    if msg is None:
        raise HTTPException(status_code=404, detail="Chat message not found")
    channel, member_ids = await ensure_channel_access(db, actor, msg.channel_id)

    is_human_admin = (
        not is_device_agent_actor(actor)
        and (actor.role in {"admin", "owner"} or actor.clearance_level >= 4)
    )
    if msg.author_id != actor.id and not is_human_admin:
        raise HTTPException(status_code=403, detail="Not permitted to delete this message")

    msg.deleted_at = datetime.now(timezone.utc)
    msg.body = ""
    await db.commit()
    await db.refresh(msg)

    await realtime_manager.broadcast_event(
        "chat.message_deleted",
        {"channel_id": channel.id, "message_id": msg.id},
        **_broadcast_kwargs(channel, member_ids),
    )
    return _to_message_out(msg)


@router.post("/messages/{message_id}/reactions", response_model=ChatMessageOut)
async def toggle_chat_reaction(
    message_id: str,
    body: ChatReactionToggleIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ChatMessage).where(ChatMessage.id == message_id))
    msg = res.scalar_one_or_none()
    if msg is None:
        raise HTTPException(status_code=404, detail="Chat message not found")
    if msg.deleted_at is not None:
        raise HTTPException(status_code=400, detail="Cannot react to deleted message")
    channel, member_ids = await ensure_channel_access(db, actor, msg.channel_id)

    emoji = body.emoji.strip()
    reactions = {k: list(v) for k, v in (msg.reactions or {}).items()}
    current = reactions.get(emoji, [])
    if actor.id in current:
        current = [uid for uid in current if uid != actor.id]
    else:
        current.append(actor.id)
    if current:
        reactions[emoji] = current
    else:
        reactions.pop(emoji, None)
    msg.reactions = reactions
    await db.commit()
    await db.refresh(msg)

    await realtime_manager.broadcast_event(
        "chat.reaction",
        {"channel_id": channel.id, "message_id": msg.id, "reactions": msg.reactions},
        **_broadcast_kwargs(channel, member_ids),
    )
    return _to_message_out(msg)


@router.post("/channels/{channel_id}/read")
async def mark_channel_read(
    channel_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    channel, _ = await ensure_channel_access(db, actor, channel_id)
    now = datetime.now(timezone.utc)
    m_res = await db.execute(
        select(ChatChannelMember).where(
            ChatChannelMember.channel_id == channel.id,
            ChatChannelMember.participant_id == actor.id,
        )
    )
    row = m_res.scalar_one_or_none()
    if row is None:
        row = ChatChannelMember(
            id=new_id("chm"),
            channel_id=channel.id,
            participant_id=actor.id,
            role="member",
            last_read_at=now,
        )
        db.add(row)
    else:
        row.last_read_at = now
    try:
        await db.commit()
    except IntegrityError:
        # Concurrent mark-read requests both tried to create the membership row.
        await db.rollback()
        await db.execute(
            update(ChatChannelMember)
            .where(
                ChatChannelMember.channel_id == channel.id,
                ChatChannelMember.participant_id == actor.id,
            )
            .values(last_read_at=now)
        )
        await db.commit()

    await realtime_manager.broadcast_event(
        "chat.read",
        {"channel_id": channel.id, "actor_id": actor.id},
        workspace_id=channel.workspace_id,
        target_participant_ids=[actor.id],
    )
    return {"ok": True, "channel_id": channel.id, "unread_count": 0}


@router.post("/channels/{channel_id}/huddle", response_model=LiveRoomSessionOut)
async def start_or_join_channel_huddle(
    channel_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    channel, member_ids = await ensure_channel_access(db, actor, channel_id)
    if channel.linked_work_node_id:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id == channel.linked_work_node_id))
        linked_node = n_res.scalar_one_or_none()
        if linked_node and not can_access_node(actor, linked_node)[0]:
            linked_node_id = None
        else:
            linked_node_id = channel.linked_work_node_id
    else:
        linked_node_id = None

    room_res = await db.execute(
        select(LiveRoomSession).where(
            LiveRoomSession.chat_channel_id == channel.id,
            LiveRoomSession.status == "active",
        )
    )
    room = room_res.scalar_one_or_none()
    if room is not None:
        pids = list(room.participant_ids or [])
        if actor.id not in pids:
            pids.append(actor.id)
            room.participant_ids = pids
            await db.commit()
            await db.refresh(room)
        return LiveRoomSessionOut.model_validate(room)

    guard_id = await resolve_workspace_agent_id(db, channel.workspace_id, "guardrail", "agent-guardrail")
    room_id = new_id("room")
    initial_pids = list(dict.fromkeys([actor.id, *member_ids, *([guard_id] if guard_id else [])]))
    now = datetime.now(timezone.utc)
    label = channel.name if channel.kind == "dm" else f"#{channel.name}"
    room = LiveRoomSession(
        id=room_id,
        workspace_id=channel.workspace_id,
        work_node_id=linked_node_id,
        chat_channel_id=channel.id,
        title=f"Huddle: {label}",
        status="active",
        started_by_id=actor.id,
        participant_ids=initial_pids,
        transcript_segments=[
            {
                "id": new_id("seg"),
                "speaker_id": guard_id or "agent-guardrail",
                "speaker_name": "Active Room Agent",
                "text": f"Huddle started in {label}. Say '@agent' or capture canvas decisions anytime.",
                "timestamp": now.isoformat(),
            }
        ],
        canvas_notes=[],
        webrtc_room_token=f"rtc-{room_id}",
    )
    db.add(room)

    sys_msg = ChatMessage(
        id=new_id("cmsg"),
        workspace_id=channel.workspace_id,
        channel_id=channel.id,
        author_id=actor.id,
        body=f"Started a Live Huddle in {label}",
        message_type="huddle_started",
        metadata_json={"live_room_id": room.id, "title": room.title},
    )
    db.add(sys_msg)
    channel.last_message_at = now
    await db.commit()
    await db.refresh(room)
    await db.refresh(sys_msg)

    bcast = _broadcast_kwargs(channel, member_ids)
    await realtime_manager.broadcast_event(
        "live_room.started",
        {"room_id": room.id, "chat_channel_id": channel.id, "work_node_id": room.work_node_id, "started_by": actor.id, "title": room.title},
        **bcast,
    )
    await realtime_manager.broadcast_event(
        "chat.message",
        {"channel_id": channel.id, "message_id": sys_msg.id},
        **bcast,
    )
    return LiveRoomSessionOut.model_validate(room)


@router.post("/messages/{message_id}/promote", response_model=ChatMessagePromoteOut)
async def promote_chat_message(
    message_id: str,
    body: ChatMessagePromoteIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ChatMessage).where(ChatMessage.id == message_id))
    msg = res.scalar_one_or_none()
    if msg is None or msg.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Chat message not found")
    channel, member_ids = await ensure_channel_access(db, actor, msg.channel_id)

    thread_texts = [msg.body]
    if body.include_thread:
        t_res = await db.execute(
            select(ChatMessage)
            .where(
                ChatMessage.parent_message_id == msg.id,
                ChatMessage.deleted_at.is_(None),
            )
            .order_by(ChatMessage.created_at.asc())
        )
        for rep in t_res.scalars().all():
            thread_texts.append(f"- {rep.body}")
    combined_body = "\n".join(thread_texts)
    title = (body.title or msg.body.splitlines()[0][:90] or "Promoted from Chat").strip()
    now = datetime.now(timezone.utc)

    if body.mode == "task":
        if not body.target_work_node_id:
            raise HTTPException(status_code=400, detail="target_work_node_id is required when promoting to a task")
        node = await get_authorized_node(db, actor, body.target_work_node_id)
        task_id = new_id("task")
        task = ExecutionTask(
            id=task_id,
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            title=title[:220],
            description=combined_body,
            assignee_id=actor.id,
            status="todo",
            priority=body.priority,
            dependencies=[],
            approval_required=False,
            risk_level="low",
            created_by_id=actor.id,
        )
        db.add(task)
        db.add(
            StateMutationLog(
                id=new_id("mut"),
                workspace_id=node.workspace_id,
                work_node_id=node.id,
                target_type="execution_task",
                target_id=task_id,
                mutation_type="task_create",
                actor_id=actor.id,
                title=f"Promoted chat message to task '{task.title}'",
                rationale=f"Promoted from channel {channel.name} ({msg.id})",
                before_state={},
                after_state={"title": task.title, "chat_message_id": msg.id},
                diff_unified=f"+ Task: {task.title}",
                approval_status="auto_applied",
                reviewed_by_id=actor.id,
            )
        )
        sys_msg = ChatMessage(
            id=new_id("cmsg"),
            workspace_id=channel.workspace_id,
            channel_id=channel.id,
            author_id=actor.id,
            parent_message_id=msg.parent_message_id,
            body=f"Promoted message into ExecutionTask **{task.title}** on **{node.title}**",
            message_type="promoted_node",
            metadata_json={"mode": "task", "work_node_id": node.id, "task_id": task.id},
        )
        db.add(sys_msg)
        channel.last_message_at = now
        await db.commit()
        await db.refresh(task)
        await db.refresh(sys_msg)

        await realtime_manager.broadcast_event(
            "task.created", {"work_node_id": node.id, "task_id": task.id}, work_node=node
        )
        await realtime_manager.broadcast_event(
            "chat.message", {"channel_id": channel.id, "message_id": sys_msg.id}, **_broadcast_kwargs(channel, member_ids)
        )
        return ChatMessagePromoteOut(
            mode="task",
            task=ExecutionTaskOut.model_validate(task),
            system_message=_to_message_out(sys_msg),
        )

    # Promote to a new WorkNode
    node_id = new_id("wn")
    summary_text = f"{title}: {msg.body[:160]}"
    living_spec = (
        f"# {title}\n\n"
        f"_Promoted from #{channel.name} by @{actor.handle}_\n\n"
        f"## Context\n{combined_body}\n\n"
        "## Decisions & Next Steps\n- Define acceptance criteria and owners.\n"
    )
    policy: dict[str, Any] = {
        "min_clearance": 1,
        "required_scopes": [],
        "allowed_roles": [],
        "explicit_allow_ids": [],
        "explicit_deny_ids": [],
    }
    if channel.kind != "public":
        policy["min_clearance"] = 4
        policy["explicit_allow_ids"] = list(dict.fromkeys([actor.id, *member_ids]))
    node = WorkNode(
        id=node_id,
        workspace_id=actor.workspace_id,
        title=title[:200],
        slug=f"{_slug_channel_name(title)[:60]}-{node_id.split('-')[-1]}",
        node_type=body.node_type,
        status="active",
        parent_id=channel.linked_work_node_id,
        owner_id=actor.id,
        priority=body.priority,
        access_policy=policy,
        living_spec=living_spec,
        state_summary=summary_text,
        key_decisions=[],
        embedding=compute_embedding(f"{title}\n{summary_text}\n{living_spec}"),
    )
    db.add(node)
    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=actor.workspace_id,
            work_node_id=node_id,
            target_type="work_node_meta",
            target_id=node_id,
            mutation_type="node_create",
            actor_id=actor.id,
            title=f"Promoted chat message to WorkNode '{node.title}'",
            rationale=f"Promoted from channel {channel.name} ({msg.id})",
            before_state={},
            after_state={"title": node.title, "chat_message_id": msg.id},
            diff_unified=f"+ Project: {node.title}",
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    if channel.linked_work_node_id is None:
        channel.linked_work_node_id = node.id
    sys_msg = ChatMessage(
        id=new_id("cmsg"),
        workspace_id=channel.workspace_id,
        channel_id=channel.id,
        author_id=actor.id,
        parent_message_id=msg.parent_message_id,
        body=f"Promoted thread into WorkNode **{node.title}**",
        message_type="promoted_node",
        metadata_json={"mode": "work_node", "work_node_id": node.id},
    )
    db.add(sys_msg)
    channel.last_message_at = now
    await db.commit()
    await db.refresh(node)
    await db.refresh(sys_msg)

    node_summary = await build_node_summary(db, node)
    await realtime_manager.broadcast_event("work_node.created", {"work_node_id": node.id}, work_node=node)
    await realtime_manager.broadcast_event(
        "chat.message",
        {"channel_id": channel.id, "message_id": sys_msg.id},
        **_broadcast_kwargs(channel, member_ids),
    )
    return ChatMessagePromoteOut(
        mode="work_node",
        work_node=node_summary,
        system_message=_to_message_out(sys_msg),
    )


@router.get("/presence", response_model=ChatPresenceOut)
async def get_workspace_presence(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    p_res = await db.execute(
        select(Participant.id).where(
            Participant.workspace_id == actor.workspace_id,
            Participant.is_active.is_(True),
        )
    )
    ws_ids = {row[0] for row in p_res.all()}
    online = [pid for pid in realtime_manager.get_online_actor_ids() if pid in ws_ids]
    return ChatPresenceOut(online_participant_ids=online)
