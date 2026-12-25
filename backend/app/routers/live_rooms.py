from __future__ import annotations

import logging
from typing import Any
from datetime import datetime, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.guardrail import run_guardrail_query
from app.agents.live_room_agent import record_live_room_utterance
from app.agents.meeting_summarizer import (
    SUMMARY_SEGMENT_KIND,
    render_summary_markdown,
    summarize_live_room,
    transcript_window,
)
from app.agents.planner import create_planned_tasks
from app.agents.synthesizer import build_spec_mutation
from app.config import get_settings
from app.core.media import close_livekit_room, ice_servers_for, livekit_join_token
from app.core.wording import count, proposal_summary, shorten
from app.core.rbac import can_access_node, require_human_actor
from app.core.realtime import realtime_manager
from app.core.room_state import append_canvas_note, append_segment
import app.database as app_database
from app.database import get_db
from app.models import (
    ChatChannel,
    ChatChannelMember,
    ChatMessage,
    LiveRoomSession,
    Participant,
    ScheduledMeeting,
    StreamEvent,
    WorkNode,
    new_id,
)
from app.routers.helpers import (
    get_authorized_node,
    get_current_actor,
    get_workspace_integrations,
    resolve_workspace_agent_id,
)
from app.schemas import (
    LiveRoomCanvasIn,
    LiveRoomParticipantAddIn,
    LiveRoomSessionOut,
    LiveRoomStartIn,
    LiveRoomSummaryOut,
    LiveRoomTranscriptIn,
    LiveRoomTranscriptOut,
    MediaTokenOut,
    StreamEventOut,
)

router = APIRouter(prefix="/api", tags=["live_rooms"])
logger = logging.getLogger("decisioncontext.live_rooms")


@router.post("/nodes/{node_id}/live-room", response_model=LiveRoomSessionOut)
async def start_or_join_live_room(
    node_id: str,
    body: LiveRoomStartIn | None = None,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)

    res = await db.execute(
        select(LiveRoomSession).where(
            LiveRoomSession.work_node_id == node.id,
            LiveRoomSession.status == "active",
        )
    )
    room = res.scalar_one_or_none()
    if room is not None:
        pids = list(room.participant_ids or [])
        if actor.id not in pids:
            pids.append(actor.id)
            room.participant_ids = pids
            await db.commit()
            await db.refresh(room)
        return LiveRoomSessionOut.model_validate(room)

    guard_id = await resolve_workspace_agent_id(db, node.workspace_id, "guardrail", "agent-guardrail")
    room_id = new_id("room")
    participants = list({actor.id, *( [guard_id] if guard_id else [] ), *(body.participant_ids if body else [])})
    canvas_notes = []
    if body and body.initial_topic:
        canvas_notes.append(
            {
                "id": new_id("note"),
                "kind": "decision",
                "text": body.initial_topic,
                "author_id": actor.id,
                "resolved": False,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    room = LiveRoomSession(
        id=room_id,
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        title=(body.title if body and body.title else f"Call about {node.title}"),
        status="active",
        started_by_id=actor.id,
        participant_ids=participants,
        transcript_segments=[
            {
                "id": new_id("seg"),
                "speaker_id": guard_id or "agent-guardrail",
                "speaker_name": "Active Room Agent",
                "text": (
                    f"Connected to WorkNode '{node.title}' (Spec v{node.spec_version}). "
                    f"Listening for questions, decisions, and action items."
                ),
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        ],
        canvas_notes=canvas_notes,
        webrtc_room_token=f"rtc-{room_id}",
    )
    db.add(room)
    await db.commit()
    await db.refresh(room)

    await realtime_manager.broadcast_event(
        "live_room.started",
        {"work_node_id": node.id, "room_id": room.id, "started_by": actor.id, "title": room.title},
        work_node=node,
    )
    return LiveRoomSessionOut.model_validate(room)


async def _authorize_live_room(
    db: AsyncSession, actor: Participant, room: LiveRoomSession
) -> WorkNode | None:
    if room.work_node_id:
        return await get_authorized_node(db, actor, room.work_node_id)
    if room.workspace_id != actor.workspace_id:
        raise HTTPException(status_code=403, detail="Cross-workspace access denied")
    if actor.id in (room.participant_ids or []):
        return None
    if room.chat_channel_id:
        ch_res = await db.execute(select(ChatChannel).where(ChatChannel.id == room.chat_channel_id))
        channel = ch_res.scalar_one_or_none()
        if channel and channel.workspace_id == actor.workspace_id:
            if channel.kind == "public":
                return None
            m_res = await db.execute(
                select(ChatChannelMember.id).where(
                    ChatChannelMember.channel_id == channel.id,
                    ChatChannelMember.participant_id == actor.id,
                )
            )
            if m_res.scalar_one_or_none() is not None:
                return None
    if room.meeting_id:
        mt_res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == room.meeting_id))
        meeting = mt_res.scalar_one_or_none()
        if meeting and meeting.workspace_id == actor.workspace_id:
            attendee_ids = {
                str(a.get("participant_id"))
                for a in (meeting.attendees or [])
                if a.get("participant_id")
            }
            if (
                meeting.organizer_id == actor.id
                or actor.id in attendee_ids
                or actor.role in {"admin", "owner"}
                or actor.clearance_level >= 4
            ):
                return None
    raise HTTPException(status_code=403, detail="Not authorized for this LiveRoomSession")


async def _room_broadcast_kwargs(
    db: AsyncSession, room: LiveRoomSession, node: WorkNode | None
) -> dict[str, Any]:
    if node is not None:
        return {"work_node": node}
    if room.chat_channel_id:
        ch_res = await db.execute(select(ChatChannel).where(ChatChannel.id == room.chat_channel_id))
        channel = ch_res.scalar_one_or_none()
        if channel and channel.kind == "public":
            return {"workspace_id": room.workspace_id}
        if channel:
            m_res = await db.execute(
                select(ChatChannelMember.participant_id).where(ChatChannelMember.channel_id == channel.id)
            )
            member_ids = [row[0] for row in m_res.all()]
            if member_ids:
                return {"workspace_id": room.workspace_id, "target_participant_ids": member_ids}
    return {
        "workspace_id": room.workspace_id,
        "target_participant_ids": list(room.participant_ids or []),
    }


@router.get("/live-rooms/{room_id}", response_model=LiveRoomSessionOut)
async def get_live_room(
    room_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
    room = res.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=404, detail="LiveRoomSession not found")
    await _authorize_live_room(db, actor, room)
    return LiveRoomSessionOut.model_validate(room)


@router.post("/live-rooms/{room_id}/transcript", response_model=LiveRoomTranscriptOut)
async def post_live_room_transcript(
    room_id: str,
    body: LiveRoomTranscriptIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Append a spoken/typed line. Never waits on an LLM.

    Explicit `@agent` / `@room` questions are answered in the background and the
    reply arrives through the `live_room.transcript` realtime event.
    """
    res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
    room = res.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=404, detail="LiveRoomSession not found")
    if room.status != "active":
        raise HTTPException(status_code=400, detail="LiveRoomSession has already ended")
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="Transcript text is required")

    node = await _authorize_live_room(db, actor, room)

    speaker = actor
    if body.speaker_id and actor.role in {"admin", "owner"}:
        p_res = await db.execute(select(Participant).where(Participant.id == body.speaker_id))
        found = p_res.scalar_one_or_none()
        if found and found.workspace_id == room.workspace_id:
            speaker = found

    added_seg, added_notes, question = await record_live_room_utterance(db, room, speaker, body.text)
    await db.commit()
    await db.refresh(room)

    if question:
        background_tasks.add_task(
            answer_live_room_question,
            room_id=room.id,
            actor=actor,
            question=question,
        )

    bcast = await _room_broadcast_kwargs(db, room, node)
    await realtime_manager.broadcast_event(
        "live_room.transcript",
        {
            "work_node_id": room.work_node_id,
            "chat_channel_id": room.chat_channel_id,
            "meeting_id": room.meeting_id,
            "room_id": room.id,
            "agent_reply_status": "queued" if question else "none",
        },
        **bcast,
    )

    return LiveRoomTranscriptOut(
        room=LiveRoomSessionOut.model_validate(room),
        added_segment=added_seg,
        agent_reply_segment=None,
        agent_reply_status="queued" if question else "none",
        added_canvas_notes=added_notes,
    )


async def answer_live_room_question(*, room_id: str, actor: Participant, question: str) -> None:
    """Background: answer an explicit @agent question and append the reply. Never raises."""
    try:
        async with app_database.AsyncSessionLocal() as db:
            room = await db.get(LiveRoomSession, room_id)
            if room is None:
                return
            node = await db.get(WorkNode, room.work_node_id) if room.work_node_id else None
            if node is not None and not can_access_node(actor, node)[0]:
                return
            guard_id = await resolve_workspace_agent_id(db, room.workspace_id, "guardrail", "agent-guardrail")
            q_res = await run_guardrail_query(
                db, actor=actor, query_text=question, work_node_id=node.id if node else None
            )
            concise = q_res.answer.split("\n\n---\n")[0].strip()
            if len(concise) > 600:
                concise = concise[:597] + "..."
            reply = {
                "id": new_id("seg"),
                "speaker_id": guard_id or "agent-guardrail",
                "speaker_name": "Active Room Agent",
                "kind": "agent_reply",
                "text": concise,
                "citations": [c.model_dump(mode="json") for c in q_res.citations],
                "reply_to": actor.id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            await append_segment(db, room.id, reply)
            await db.commit()
            await db.refresh(room)
            bcast = await _room_broadcast_kwargs(db, room, node)
        await realtime_manager.broadcast_event(
            "live_room.transcript",
            {
                "work_node_id": room.work_node_id,
                "chat_channel_id": room.chat_channel_id,
                "meeting_id": room.meeting_id,
                "room_id": room.id,
                "agent_reply_segment_id": reply["id"],
            },
            **bcast,
        )
    except Exception:
        logger.exception("Live room agent reply failed for room %s", room_id)


@router.post("/live-rooms/{room_id}/summary", response_model=LiveRoomSummaryOut)
async def summarize_live_room_now(
    room_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """On-demand "summary so far": one LLM call over the lines since the last summary."""
    res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
    room = res.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=404, detail="LiveRoomSession not found")
    node = await _authorize_live_room(db, actor, room)

    prior, new_lines, _total = transcript_window(room)
    if not new_lines and prior is not None:
        # Nothing new since the last summary: reuse it instead of paying for another call.
        last = next(s for s in reversed(room.transcript_segments or []) if s.get("kind") == SUMMARY_SEGMENT_KIND)
        return LiveRoomSummaryOut(room=LiveRoomSessionOut.model_validate(room), summary_segment=last, reused=True)

    integ = await get_workspace_integrations(db, room.workspace_id)
    result = await summarize_live_room(room, node, integ, final=False)
    guard_id = await resolve_workspace_agent_id(db, room.workspace_id, "guardrail", "agent-guardrail")
    segment = {
        "id": new_id("seg"),
        "speaker_id": guard_id or "agent-guardrail",
        "speaker_name": "Active Room Agent",
        "kind": SUMMARY_SEGMENT_KIND,
        "text": render_summary_markdown("Summary so far", result),
        "summary": result["summary"],
        "decisions": result["decisions"],
        "action_items": [a.get("title") for a in result["action_items"]],
        "covered_until": result["covered_until"],
        "requested_by": actor.id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    await append_segment(db, room.id, segment)
    await db.commit()
    await db.refresh(room)

    bcast = await _room_broadcast_kwargs(db, room, node)
    await realtime_manager.broadcast_event(
        "live_room.transcript",
        {
            "work_node_id": room.work_node_id,
            "chat_channel_id": room.chat_channel_id,
            "meeting_id": room.meeting_id,
            "room_id": room.id,
            "summary_segment_id": segment["id"],
        },
        **bcast,
    )
    return LiveRoomSummaryOut(room=LiveRoomSessionOut.model_validate(room), summary_segment=segment, reused=False)


@router.post("/live-rooms/{room_id}/canvas", response_model=LiveRoomSessionOut)
async def update_live_room_canvas(
    room_id: str,
    body: LiveRoomCanvasIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
    room = res.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=404, detail="LiveRoomSession not found")
    node = await _authorize_live_room(db, actor, room)

    if body.action == "toggle" and body.note_id:
        notes = [dict(n) for n in (room.canvas_notes or [])]
        for n in notes:
            if n.get("id") == body.note_id:
                n["resolved"] = not bool(n.get("resolved"))
        room.canvas_notes = notes
    elif body.text.strip():
        await append_canvas_note(
            db,
            room.id,
            {
                "id": new_id("note"),
                "kind": body.kind,
                "text": body.text.strip(),
                "author_id": actor.id,
                "resolved": False,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    await db.commit()
    await db.refresh(room)

    bcast = await _room_broadcast_kwargs(db, room, node)
    await realtime_manager.broadcast_event(
        "live_room.canvas_updated",
        {
            "work_node_id": room.work_node_id,
            "chat_channel_id": room.chat_channel_id,
            "meeting_id": room.meeting_id,
            "room_id": room.id,
        },
        **bcast,
    )
    return LiveRoomSessionOut.model_validate(room)


@router.post("/live-rooms/{room_id}/end")
async def end_live_room(
    room_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
    room = res.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=404, detail="LiveRoomSession not found")
    node = await _authorize_live_room(db, actor, room)
    guard_id = await resolve_workspace_agent_id(db, room.workspace_id, "guardrail", "agent-guardrail")

    now = datetime.now(timezone.utc)
    room.status = "ended"
    room.ended_at = now

    decisions = [n.get("text", "") for n in (room.canvas_notes or []) if n.get("text")]
    spoken = sum(1 for seg in room.transcript_segments or [] if seg.get("speaker_id") not in {guard_id, "agent-guardrail"})
    recap_body = f"**Call ended: {room.title}**"
    if spoken:
        recap_body += f" ({count(spoken, 'line')} said)"
    if decisions:
        recap_body += "\n\nNotes:\n" + "\n".join(f"• {d}" for d in decisions)
    else:
        recap_body += "\n\nNo notes were taken." + (" The transcript is saved." if spoken else "")

    summary_event: StreamEvent | None = None
    if node is not None:
        summary_event = StreamEvent(
            id=new_id("se"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            author_id=guard_id,
            event_type="live_room_summary",
            content=recap_body,
            summary=f"Live Room '{room.title}' ended with {len(decisions)} canvas item(s)",
            metadata_json={"live_room_id": room.id, "decisions_count": len(decisions)},
            requires_human_attention=False,
            attention_status="none",
        )
        db.add(summary_event)

    chat_recap_msg: ChatMessage | None = None
    if room.chat_channel_id:
        ch_res = await db.execute(select(ChatChannel).where(ChatChannel.id == room.chat_channel_id))
        ch = ch_res.scalar_one_or_none()
        if ch is not None:
            chat_recap_msg = ChatMessage(
                id=new_id("cmsg"),
                workspace_id=room.workspace_id,
                channel_id=ch.id,
                author_id=guard_id,
                body=recap_body,
                message_type="system",
                metadata_json={"live_room_id": room.id, "decisions_count": len(decisions)},
            )
            ch.last_message_at = now
            db.add(chat_recap_msg)

    linked_meeting: ScheduledMeeting | None = None
    if room.meeting_id:
        mt_res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == room.meeting_id))
        linked_meeting = mt_res.scalar_one_or_none()
        if linked_meeting is not None and linked_meeting.status != "cancelled":
            if linked_meeting.recurrence_rule == "none":
                linked_meeting.status = "completed"
            else:  # only this occurrence is over
                linked_meeting.status = "scheduled"
                linked_meeting.live_room_id = None

    await db.commit()
    await db.refresh(room)
    if summary_event is not None:
        await db.refresh(summary_event)

    bcast = await _room_broadcast_kwargs(db, room, node)
    await realtime_manager.broadcast_event(
        "live_room.ended",
        {
            "work_node_id": room.work_node_id,
            "chat_channel_id": room.chat_channel_id,
            "meeting_id": room.meeting_id,
            "room_id": room.id,
            "summary_event_id": summary_event.id if summary_event else None,
        },
        **bcast,
    )
    if chat_recap_msg is not None:
        await realtime_manager.broadcast_event(
            "chat.message",
            {"channel_id": room.chat_channel_id, "message_id": chat_recap_msg.id},
            **bcast,
        )
    if linked_meeting is not None:
        await realtime_manager.broadcast_event(
            "meeting.updated",
            {"meeting_id": linked_meeting.id, "status": linked_meeting.status},
            workspace_id=room.workspace_id,
        )
    await close_livekit_room(get_settings(), room.id)

    # The instant recap above lists the canvas notes. The AI recap (one LLM call),
    # one combined spec proposal and the action-item tasks follow in the background.
    if (summary_event is not None or chat_recap_msg is not None) and (
        linked_meeting is None or linked_meeting.auto_record_summary
    ):
        background_tasks.add_task(
            finalize_live_room_summary,
            room_id=room.id,
            summary_event_id=summary_event.id if summary_event else None,
            chat_message_id=chat_recap_msg.id if chat_recap_msg else None,
            actor=actor,
        )
    return {
        "room": LiveRoomSessionOut.model_validate(room),
        "summary_event": StreamEventOut.model_validate(summary_event) if summary_event else None,
    }


@router.post("/live-rooms/{room_id}/participants", response_model=LiveRoomSessionOut)
async def add_live_room_participant(
    room_id: str,
    body: LiveRoomParticipantAddIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
    room = res.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=404, detail="LiveRoomSession not found")
    node = await _authorize_live_room(db, actor, room)

    p_res = await db.execute(
        select(Participant).where(
            Participant.id == body.participant_id,
            Participant.workspace_id == room.workspace_id,
        )
    )
    target = p_res.scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="Participant not found")

    pids = list(room.participant_ids or [])
    if target.id not in pids:
        pids.append(target.id)
        room.participant_ids = pids
        await db.commit()
        await db.refresh(room)

    bcast = await _room_broadcast_kwargs(db, room, node)
    await realtime_manager.broadcast_event(
        "live_room.updated",
        {
            "work_node_id": room.work_node_id,
            "chat_channel_id": room.chat_channel_id,
            "meeting_id": room.meeting_id,
            "room_id": room.id,
        },
        **bcast,
    )
    return LiveRoomSessionOut.model_validate(room)


@router.post("/live-rooms/{room_id}/media-token", response_model=MediaTokenOut)
async def get_live_room_media_token(
    room_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """How this client should carry call audio/video for the room.

    Returns a LiveKit SFU join token when a media server is configured, otherwise
    tells the client to use the peer-to-peer mesh over `/ws/room/{room_id}`.
    Access follows the same rules as the room itself; device agent keys are refused.
    """
    res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
    room = res.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=404, detail="LiveRoomSession not found")
    await _authorize_live_room(db, actor, room)
    require_human_actor(actor, "join live call media")
    if room.status != "active":
        raise HTTPException(status_code=409, detail="Live room has ended")

    settings = get_settings()
    if not settings.livekit_enabled:
        return MediaTokenOut(provider="mesh", room_name=room.id, ice_servers=ice_servers_for(settings, actor.id))
    return MediaTokenOut(
        provider="livekit",
        room_name=room.id,
        url=settings.livekit_url.strip(),
        token=livekit_join_token(
            settings,
            room_name=room.id,
            identity=actor.id,
            display_name=actor.name,
        ),
    )


async def finalize_live_room_summary(
    *,
    room_id: str,
    summary_event_id: str | None,
    chat_message_id: str | None,
    actor: Participant,
) -> None:
    """Background end-of-call pass: 1 LLM call, then 1 spec proposal + action-item tasks.

    Never raises; the instant canvas-note recap stays in place if this fails.
    """
    node: WorkNode | None = None
    try:
        async with app_database.AsyncSessionLocal() as db:
            room = await db.get(LiveRoomSession, room_id)
            if room is None:
                return
            node = await db.get(WorkNode, room.work_node_id) if room.work_node_id else None
            if node is not None and not can_access_node(actor, node)[0]:
                node = None

            _prior, new_lines, _total = transcript_window(room)
            human_lines = [s for s in new_lines if s.get("speaker_name") != "Active Room Agent"]
            has_prior_summary = any(s.get("kind") == SUMMARY_SEGMENT_KIND for s in (room.transcript_segments or []))
            if not human_lines and not room.canvas_notes and not has_prior_summary:
                return  # nothing was discussed; keep the instant recap

            integ = await get_workspace_integrations(db, room.workspace_id)
            result = await summarize_live_room(room, node, integ, final=True)
            recap = render_summary_markdown(f"Call ended: {room.title}", result)

            summary_event = await db.get(StreamEvent, summary_event_id) if summary_event_id else None
            if summary_event is not None:
                summary_event.content = recap
                summary_event.summary = (result["summary"] or summary_event.summary)[:140]
                summary_event.metadata_json = {
                    **(summary_event.metadata_json or {}),
                    "ai_summary": result.get("used_llm", False),
                    "decisions": result["decisions"],
                }
            chat_msg = await db.get(ChatMessage, chat_message_id) if chat_message_id else None
            if chat_msg is not None:
                chat_msg.body = recap

            proposed_mutations = []
            proposed_tasks = []
            if node is not None:
                spec_lines = result["spec_addition_lines"]
                if spec_lines:
                    spec_mut = await build_spec_mutation(
                        db,
                        node=node,
                        patch_data={
                            "title": (
                                f"From the call: {shorten(result['spec_addition_lines'][0].lstrip('- '), 90)}"
                                if result["spec_addition_lines"]
                                else f"Notes from {room.title}"
                            ),
                            "rationale": f"Decisions from live room '{room.title}'. {result['summary'][:300]}",
                            "section_heading": "## Decisions & Updates",
                            "addition_lines": spec_lines,
                            "updated_summary": node.state_summary,
                        },
                        trigger_text=f"Live room '{room.title}' decisions",
                        source_event_id=summary_event_id,
                        source_live_room_id=room.id,
                    )
                    if spec_mut is not None:
                        proposed_mutations.append(spec_mut)
                if result["action_items"]:
                    tasks, task_muts = await create_planned_tasks(
                        db,
                        node=node,
                        task_specs=result["action_items"],
                        source_event_id=summary_event_id,
                        source_live_room_id=room.id,
                    )
                    proposed_tasks.extend(tasks)
                    proposed_mutations.extend(task_muts)

                if proposed_mutations:
                    synth_id = await resolve_workspace_agent_id(db, node.workspace_id, "synthesizer", "agent-synthesizer")
                    db.add(
                        StreamEvent(
                            id=new_id("se"),
                            workspace_id=node.workspace_id,
                            work_node_id=node.id,
                            author_id=synth_id,
                            event_type="agent_proposal",
                            content=(
                                f"From the meeting '{room.title}': suggested {count(len(proposed_mutations), 'change')}:\n"
                                + "\n".join(f"• **{m.title}**" for m in proposed_mutations[:4])
                            ),
                            summary=proposal_summary(proposed_mutations),
                            metadata_json={"mutation_ids": [m.id for m in proposed_mutations], "live_room_id": room.id},
                            requires_human_attention=True,
                            attention_status="open",
                            attention_reason="approval_request",
                            parent_event_id=summary_event_id,
                        )
                    )
            await db.commit()
            bcast = await _room_broadcast_kwargs(db, room, node)

        await realtime_manager.broadcast_event(
            "live_room.summary_ready",
            {
                "work_node_id": room.work_node_id,
                "chat_channel_id": room.chat_channel_id,
                "meeting_id": room.meeting_id,
                "room_id": room.id,
                "summary_event_id": summary_event_id,
            },
            **bcast,
        )
        if node is not None:
            await realtime_manager.broadcast_event(
                "stream.agents_completed",
                {
                    "work_node_id": node.id,
                    "event_id": summary_event_id,
                    "triggered_by": actor.id,
                    "proposed_mutations": len(proposed_mutations),
                    "proposed_tasks": len(proposed_tasks),
                },
                work_node=node,
            )
    except Exception:
        logger.exception("End-of-call summary failed for room %s", room_id)
