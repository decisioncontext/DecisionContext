from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import logging
import re
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.mail import smtp_connection
from app.core.rbac import can_access_node, require_human_actor
from app.core.realtime import realtime_manager
from app.core.recurrence import next_occurrence, occurrences, zone
from app.database import get_db
from app.models import (
    ChatChannel,
    ChatMessage,
    LiveRoomSession,
    Participant,
    ScheduledMeeting,
    StreamEvent,
    WorkNode,
    new_id,
)
from app.routers.bridge import _resolve_smtp_cfg
from app.routers.chat import ensure_channel_access
from app.routers.helpers import (
    get_authorized_node,
    get_current_actor,
    get_workspace_integrations,
    resolve_workspace_agent_id,
)
from app.schemas import (
    AvailabilitySlotOut,
    LiveRoomSessionOut,
    MeetingAttendeeOut,
    MeetingAvailabilityOut,
    MeetingCreateIn,
    MeetingOccurrenceOut,
    MeetingPatchIn,
    MeetingRsvpIn,
    ScheduledMeetingOut,
)

router = APIRouter(prefix="/api/meetings", tags=["meetings"])
logger = logging.getLogger("decisioncontext.meetings")

RRULE_MAP = {
    "daily": "FREQ=DAILY",
    "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
    "weekly": "FREQ=WEEKLY",
    "biweekly": "FREQ=WEEKLY;INTERVAL=2",
    "monthly": "FREQ=MONTHLY",
}

WINDOW_BACK = timedelta(days=28)
WINDOW_AHEAD = timedelta(days=63)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _ics_escape(val: str) -> str:
    return (
        (val or "")
        .replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def _ics_name(val: str) -> str:
    """A quoted parameter value, which cannot hold quotes or control characters."""
    return '"' + re.sub(r'["\x00-\x1f\x7f]', " ", val or "") + '"'


def _ics_fold(line: str) -> str:
    """Lines may be 75 bytes long; longer ones continue after a line break and a space."""
    parts, current = [], ""
    for ch in line:
        if len((current + ch).encode()) > (75 if not parts else 74):
            parts.append(current)
            current = ""
        current += ch
    return "\r\n ".join([*parts, current])


def _vtimezone(name: str, start: datetime) -> list[str]:
    """The clock changes from the meeting's start to ten years on."""
    tz = zone(name)

    def fmt(delta: timedelta) -> str:
        minutes = int(delta.total_seconds() // 60)
        return f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}{abs(minutes) % 60:02d}"

    def block(at: datetime, before: timedelta, after: timedelta) -> list[str]:
        kind = "DAYLIGHT" if at.astimezone(tz).dst() else "STANDARD"
        local = (at + before).strftime("%Y%m%dT%H%M%S")
        return [f"BEGIN:{kind}", f"DTSTART:{local}", f"TZOFFSETFROM:{fmt(before)}", f"TZOFFSETTO:{fmt(after)}", f"END:{kind}"]

    at = _as_utc(start) - timedelta(days=1)
    offset = at.astimezone(tz).utcoffset() or timedelta()
    lines = ["BEGIN:VTIMEZONE", f"TZID:{name}", *block(at, offset, offset)]
    for _ in range(3660):
        following = at + timedelta(days=1)
        new = following.astimezone(tz).utcoffset() or timedelta()
        if new != offset:
            lo, hi = at, following
            while hi - lo > timedelta(minutes=1):
                mid = lo + (hi - lo) / 2
                if mid.astimezone(tz).utcoffset() == offset:
                    lo = mid
                else:
                    hi = mid
            change = (lo + timedelta(minutes=1)).replace(second=0, microsecond=0)
            lines += block(change, offset, new)
            offset = new
        at = following
    return [*lines, "END:VTIMEZONE"]


def _generate_ics(
    meeting: ScheduledMeeting,
    organizer: Participant | None,
    attendee_participants: dict[str, Participant],
    cancelled: bool = False,
) -> str:
    start, end = _as_utc(meeting.starts_at), _as_utc(meeting.ends_at)
    tz = zone(meeting.timezone)
    zone_lines: list[str] = []
    if meeting.recurrence_rule in RRULE_MAP and tz is not timezone.utc and meeting.timezone != "UTC":
        # A series in UTC would move by an hour when the clocks change.
        zone_lines = _vtimezone(meeting.timezone, start)
        when = [
            f"DTSTART;TZID={meeting.timezone}:{start.astimezone(tz).strftime('%Y%m%dT%H%M%S')}",
            f"DTEND;TZID={meeting.timezone}:{end.astimezone(tz).strftime('%Y%m%dT%H%M%S')}",
        ]
    else:
        when = [f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}", f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}"]
    stamp_s = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//DecisionContext//Unified Workspace//EN",
        "CALSCALE:GREGORIAN",
        f"METHOD:{'CANCEL' if cancelled else 'REQUEST'}",
        *zone_lines,
        "BEGIN:VEVENT",
        f"UID:{meeting.id}@decisioncontext.local",
        f"DTSTAMP:{stamp_s}",
        # Calendars apply the version with the highest number.
        f"SEQUENCE:{max(0, int((_as_utc(meeting.updated_at) - _as_utc(meeting.created_at)).total_seconds())) + cancelled}",
        *when,
        f"SUMMARY:{_ics_escape(meeting.title)}",
    ]
    if meeting.agenda:
        lines.append(f"DESCRIPTION:{_ics_escape(meeting.agenda)}")
    if meeting.recurrence_rule in RRULE_MAP:
        lines.append(f"RRULE:{RRULE_MAP[meeting.recurrence_rule]}")
    if organizer and organizer.email:
        lines.append(f"ORGANIZER;CN={_ics_name(organizer.name)}:mailto:{organizer.email}")
    for att in meeting.attendees or []:
        p = attendee_participants.get(str(att.get("participant_id")))
        if p and p.email:
            partstat = {
                "accepted": "ACCEPTED",
                "tentative": "TENTATIVE",
                "declined": "DECLINED",
            }.get(str(att.get("rsvp")), "NEEDS-ACTION")
            lines.append(f"ATTENDEE;CN={_ics_name(p.name)};PARTSTAT={partstat}:mailto:{p.email}")
    for ext in meeting.external_emails or []:
        if ext and "@" in str(ext):
            lines.append(f"ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:{str(ext).strip()}")
    lines.extend([f"STATUS:{'CANCELLED' if cancelled else 'CONFIRMED'}", "END:VEVENT", "END:VCALENDAR"])
    return "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"


def _send_ics_email_sync(
    host: str,
    port: int,
    user: str,
    password: str,
    mail_from: str,
    recipients: list[str],
    subject: str,
    body_text: str,
    ics_payload: str,
    meeting_id: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = mail_from
    msg["To"] = ", ".join(recipients)
    msg.set_content(body_text)
    msg.add_attachment(
        ics_payload.encode("utf-8"),
        maintype="text",
        subtype="calendar",
        filename=f"meeting-{meeting_id}.ics",
        params={"method": "CANCEL" if "METHOD:CANCEL" in ics_payload else "REQUEST"},
    )
    with smtp_connection(host, port, user, password) as server:
        server.send_message(msg)


def _meeting_attendee_ids(meeting: ScheduledMeeting) -> set[str]:
    return {
        str(att.get("participant_id"))
        for att in (meeting.attendees or [])
        if att.get("participant_id")
    }


def _can_view_meeting(
    actor: Participant,
    meeting: ScheduledMeeting,
    node_map: dict[str, WorkNode],
) -> bool:
    if meeting.workspace_id != actor.workspace_id:
        return False
    if meeting.organizer_id == actor.id or actor.id in _meeting_attendee_ids(meeting):
        return True
    if actor.role in {"admin", "owner"} or actor.clearance_level >= 4:
        return True
    if meeting.work_node_id and meeting.work_node_id in node_map:
        return can_access_node(actor, node_map[meeting.work_node_id])[0]
    return False


def _actor_participates_for_conflict(actor_id: str, meeting: ScheduledMeeting) -> bool:
    if meeting.status in {"cancelled", "completed"}:
        return False
    if meeting.organizer_id == actor_id:
        return True
    for att in meeting.attendees or []:
        if att.get("participant_id") == actor_id:
            return att.get("rsvp") != "declined"
    return False


def _spans(meeting: ScheduledMeeting, lo: datetime, hi: datetime) -> list[tuple[datetime, datetime]]:
    return occurrences(
        meeting.starts_at, meeting.ends_at, meeting.timezone, meeting.recurrence_rule, lo, hi
    )


def _compute_conflicts(
    meetings: list[ScheduledMeeting], actor_id: str
) -> dict[str, list[str]]:
    now = datetime.now(timezone.utc)
    conflicts: dict[str, set[str]] = {m.id: set() for m in meetings}
    spans = sorted(
        (start, end, m.id)
        for m in meetings
        if _actor_participates_for_conflict(actor_id, m)
        for start, end in _spans(m, now, now + WINDOW_AHEAD)
    )
    running: list[tuple[datetime, str]] = []
    for start, end, mid in spans:
        running = [(e, other) for e, other in running if e > start]
        for _, other in running:
            if other != mid:
                conflicts[mid].add(other)
                conflicts[other].add(mid)
        running.append((end, mid))
    return {mid: sorted(others) for mid, others in conflicts.items()}


def _require_attendee_access(node: WorkNode | None, people: list[Participant]) -> None:
    """Joining opens the work node's room, so someone without access could never get in."""
    if node is None:
        return
    blocked = [p.name for p in people if not can_access_node(p, node)[0]]
    if blocked:
        raise HTTPException(
            status_code=400,
            detail=f"{', '.join(blocked)} cannot open '{node.title}', so could not join. "
            "Give access first, or do not link the meeting to it.",
        )


async def _email_attendees(db: AsyncSession, meeting: ScheduledMeeting, kind: str) -> bool:
    """Send the calendar file for an invitation, update or cancellation. True if it went out."""
    integ = await get_workspace_integrations(db, meeting.workspace_id)
    host, port, user, password, mail_from = _resolve_smtp_cfg(integ)
    ids = _meeting_attendee_ids(meeting) | ({meeting.organizer_id} if meeting.organizer_id else set())
    p_res = await db.execute(select(Participant).where(Participant.id.in_(ids), Participant.is_active.is_(True)))
    people = {p.id: p for p in p_res.scalars().all()}
    recipients = [p.email for p in people.values() if p.email and p.id != meeting.organizer_id]
    recipients += [e for e in meeting.external_emails or [] if "@" in e]
    if not (host and mail_from and recipients):
        return False
    start, _ = next_occurrence(
        meeting.starts_at, meeting.ends_at, meeting.timezone, meeting.recurrence_rule, datetime.now(timezone.utc)
    )
    when = start.astimezone(zone(meeting.timezone)).strftime("%A %d %B %Y, %H:%M") + f" ({meeting.timezone})"
    repeats = "" if meeting.recurrence_rule == "none" else f"\nRepeats: {meeting.recurrence_rule}"
    opening = {
        "Invitation": "You are invited to",
        "Updated": "The details have changed for",
        "Cancelled": "This meeting has been cancelled:",
    }[kind]
    title = " ".join(meeting.title.split())
    try:
        await asyncio.to_thread(
            _send_ics_email_sync,
            host,
            port,
            user,
            password,
            mail_from,
            recipients,
            f"{kind}: {title}",
            f"{opening} {title}\n{when}{repeats}\n\n{meeting.agenda}".strip() + "\n",
            _generate_ics(meeting, people.get(meeting.organizer_id or ""), people, cancelled=kind == "Cancelled"),
            meeting.id,
        )
        return True
    except Exception as exc:
        logger.warning("Failed sending the %s email for meeting %s: %s", kind, meeting.id, exc)
        return False


def _to_meeting_out(
    meeting: ScheduledMeeting,
    node_map: dict[str, WorkNode],
    actor: Participant,
    conflicts: dict[str, list[str]] | None = None,
) -> ScheduledMeetingOut:
    c_ids = (conflicts or {}).get(meeting.id, [])
    # Being invited does not reveal a work node the person cannot open.
    node = node_map.get(meeting.work_node_id or "")
    if node is not None and not can_access_node(actor, node)[0]:
        node = None
    now = datetime.now(timezone.utc)
    next_start, next_end = next_occurrence(
        meeting.starts_at, meeting.ends_at, meeting.timezone, meeting.recurrence_rule, now
    )
    return ScheduledMeetingOut(
        id=meeting.id,
        workspace_id=meeting.workspace_id,
        work_node_id=node.id if node else None,
        work_node_title=node.title if node else None,
        chat_channel_id=meeting.chat_channel_id,
        live_room_id=meeting.live_room_id,
        organizer_id=meeting.organizer_id,
        title=meeting.title,
        agenda=meeting.agenda,
        starts_at=meeting.starts_at,
        ends_at=meeting.ends_at,
        timezone=meeting.timezone,
        recurrence_rule=meeting.recurrence_rule,
        status=meeting.status,
        attendees=[
            MeetingAttendeeOut(
                participant_id=str(a.get("participant_id")),
                rsvp=str(a.get("rsvp") or "pending"),
                responded_at=a.get("responded_at"),
            )
            for a in (meeting.attendees or [])
            if a.get("participant_id")
        ],
        external_emails=[str(e) for e in (meeting.external_emails or [])],
        auto_record_summary=meeting.auto_record_summary,
        next_starts_at=next_start,
        next_ends_at=next_end,
        occurrences=[
            MeetingOccurrenceOut(starts_at=s, ends_at=e)
            for s, e in _spans(meeting, now - WINDOW_BACK, now + WINDOW_AHEAD)
        ],
        invites_sent=meeting.invites_sent,
        has_conflict=bool(c_ids),
        conflicting_meeting_ids=c_ids,
        created_at=meeting.created_at,
        updated_at=meeting.updated_at,
    )


async def _meeting_broadcast_kwargs(
    db: AsyncSession, meeting: ScheduledMeeting
) -> dict[str, Any]:
    if meeting.work_node_id:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id == meeting.work_node_id))
        node = n_res.scalar_one_or_none()
        if node is not None:
            return {"work_node": node}
    targets = list(_meeting_attendee_ids(meeting) | ({meeting.organizer_id} if meeting.organizer_id else set()))
    return {"workspace_id": meeting.workspace_id, "target_participant_ids": targets}


@router.get("", response_model=list[ScheduledMeetingOut])
async def list_meetings(
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    work_node_id: str | None = Query(default=None),
    include_cancelled: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    stmt = select(ScheduledMeeting).where(ScheduledMeeting.workspace_id == actor.workspace_id)
    if not include_cancelled:
        stmt = stmt.where(ScheduledMeeting.status != "cancelled")
    if status_filter:
        stmt = stmt.where(ScheduledMeeting.status == status_filter)
    if work_node_id:
        await get_authorized_node(db, actor, work_node_id)
        stmt = stmt.where(ScheduledMeeting.work_node_id == work_node_id)

    res = await db.execute(stmt.order_by(ScheduledMeeting.starts_at.asc()))
    rows = list(res.scalars().all())

    node_ids = {m.work_node_id for m in rows if m.work_node_id}
    node_map: dict[str, WorkNode] = {}
    if node_ids:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id.in_(node_ids)))
        node_map = {n.id: n for n in n_res.scalars().all()}

    visible: list[ScheduledMeeting] = []
    f_utc = _as_utc(from_date) if from_date else None
    t_utc = _as_utc(to_date) if to_date else None
    for m in rows:
        if not _can_view_meeting(actor, m, node_map):
            continue
        if f_utc or t_utc:
            lo = f_utc or _as_utc(m.starts_at)
            if not _spans(m, lo, t_utc or max(lo, _as_utc(m.starts_at)) + WINDOW_AHEAD):
                continue
        visible.append(m)

    conflicts = _compute_conflicts(visible, actor.id)
    return [_to_meeting_out(m, node_map, actor, conflicts) for m in visible]


@router.get("/availability", response_model=MeetingAvailabilityOut)
async def get_meeting_availability(
    participant_ids: str = Query(default=""),
    date: str = Query(..., description="YYYY-MM-DD, in the caller's timezone"),
    utc_offset_minutes: int = Query(default=0, ge=-840, le=840, description="Caller's offset, e.g. 330 for India"),
    duration_minutes: int = Query(default=30, ge=15, le=240),
    work_start_hour: int = Query(default=9, ge=0, le=22),
    work_end_hour: int = Query(default=18, ge=1, le=24),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    if work_end_hour <= work_start_hour:
        raise HTTPException(status_code=400, detail="work_end_hour must exceed work_start_hour")
    try:
        day_dt = datetime.strptime(date.strip(), "%Y-%m-%d").replace(
            tzinfo=timezone(timedelta(minutes=utc_offset_minutes))
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD") from exc

    requested = [pid.strip() for pid in participant_ids.split(",") if pid.strip()]
    target_ids = set(requested) if requested else {actor.id}
    p_res = await db.execute(
        select(Participant.id).where(
            Participant.id.in_(target_ids),
            Participant.workspace_id == actor.workspace_id,
            Participant.is_active.is_(True),
        )
    )
    if len(set(p_res.scalars().all())) != len(target_ids):
        raise HTTPException(status_code=400, detail="Invalid or cross-workspace participant_id")

    day_start = day_dt.replace(hour=work_start_hour, minute=0, second=0, microsecond=0)
    day_end = (
        day_dt + timedelta(days=1)
        if work_end_hour == 24
        else day_dt.replace(hour=work_end_hour, minute=0, second=0, microsecond=0)
    )

    m_res = await db.execute(
        select(ScheduledMeeting).where(
            ScheduledMeeting.workspace_id == actor.workspace_id,
            ScheduledMeeting.status.in_(["scheduled", "live"]),
        )
    )
    busy: list[tuple[datetime, datetime]] = []
    for mt in m_res.scalars().all():
        relevant_ids = {
            str(a.get("participant_id"))
            for a in (mt.attendees or [])
            if a.get("participant_id") and a.get("rsvp") != "declined"
        }
        if mt.organizer_id:
            relevant_ids.add(mt.organizer_id)
        if not (relevant_ids & target_ids):
            continue
        for start, end in _spans(mt, day_start, day_end):
            busy.append((max(start, day_start), min(end, day_end)))

    busy.sort(key=lambda pair: pair[0])
    merged_busy: list[tuple[datetime, datetime]] = []
    for s, e in busy:
        if not merged_busy or s > merged_busy[-1][1]:
            merged_busy.append((s, e))
        else:
            merged_busy[-1] = (merged_busy[-1][0], max(merged_busy[-1][1], e))

    slot_delta = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=30)
    free_slots: list[AvailabilitySlotOut] = []
    cursor = day_start
    while cursor + slot_delta <= day_end and len(free_slots) < 16:
        cand_end = cursor + slot_delta
        overlaps = any(cursor < be and bs < cand_end for bs, be in merged_busy)
        if not overlaps:
            free_slots.append(AvailabilitySlotOut(starts_at=_as_utc(cursor), ends_at=_as_utc(cand_end)))
        cursor += step

    return MeetingAvailabilityOut(
        date=date,
        duration_minutes=duration_minutes,
        busy_intervals=[AvailabilitySlotOut(starts_at=_as_utc(s), ends_at=_as_utc(e)) for s, e in merged_busy],
        free_slots=free_slots,
    )


@router.post("", response_model=ScheduledMeetingOut, status_code=status.HTTP_201_CREATED)
async def create_meeting(
    body: MeetingCreateIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    starts_utc = _as_utc(body.starts_at)
    ends_utc = _as_utc(body.ends_at)
    if ends_utc <= starts_utc:
        raise HTTPException(status_code=400, detail="ends_at must be after starts_at")

    if any(e.strip() for e in body.external_emails):
        require_human_actor(actor, "invite people outside the workspace")

    linked_node: WorkNode | None = None
    if body.work_node_id:
        linked_node = await get_authorized_node(db, actor, body.work_node_id)

    linked_channel: ChatChannel | None = None
    channel_member_ids: list[str] = []
    if body.chat_channel_id:
        linked_channel, channel_member_ids = await ensure_channel_access(db, actor, body.chat_channel_id)

    requested_att = [pid.strip() for pid in body.attendee_ids if pid.strip()]
    p_res = await db.execute(
        select(Participant).where(
            Participant.id.in_(set(requested_att) | {actor.id}),
            Participant.workspace_id == actor.workspace_id,
            Participant.is_active.is_(True),
        )
    )
    valid_participants = {p.id: p for p in p_res.scalars().all()}
    if not set(requested_att).issubset(valid_participants.keys()):
        raise HTTPException(status_code=400, detail="Invalid or cross-workspace attendee_id")
    _require_attendee_access(linked_node, [valid_participants[pid] for pid in requested_att])

    now = datetime.now(timezone.utc)
    ordered_attendees = list(dict.fromkeys([actor.id, *requested_att]))
    attendee_payload = [
        {
            "participant_id": pid,
            "rsvp": "accepted" if pid == actor.id else "pending",
            "responded_at": now.isoformat() if pid == actor.id else None,
        }
        for pid in ordered_attendees
    ]

    meeting = ScheduledMeeting(
        id=new_id("mtg"),
        workspace_id=actor.workspace_id,
        work_node_id=linked_node.id if linked_node else None,
        chat_channel_id=linked_channel.id if linked_channel else None,
        organizer_id=actor.id,
        title=body.title.strip(),
        agenda=body.agenda.strip(),
        starts_at=starts_utc,
        ends_at=ends_utc,
        timezone=body.timezone.strip() or "UTC",
        recurrence_rule=body.recurrence_rule,
        status="scheduled",
        attendees=attendee_payload,
        external_emails=[e.strip() for e in body.external_emails if e.strip()],
        auto_record_summary=body.auto_record_summary,
    )
    db.add(meeting)
    await db.flush()
    when_text = starts_utc.astimezone(zone(meeting.timezone)).strftime("%a %d %b %Y, %H:%M") + f" ({meeting.timezone})"
    if meeting.recurrence_rule != "none":
        when_text += f", repeats {meeting.recurrence_rule}"

    if linked_node is not None:
        db.add(
            StreamEvent(
                id=new_id("se"),
                workspace_id=linked_node.workspace_id,
                work_node_id=linked_node.id,
                author_id=actor.id,
                event_type="meeting_scheduled",
                content=(
                    f"Scheduled meeting **{meeting.title}** for "
                    f"{when_text}"
                    + (f"\n\nAgenda: {meeting.agenda}" if meeting.agenda else "")
                ),
                summary=f"Meeting scheduled: {meeting.title}",
                metadata_json={"meeting_id": meeting.id, "starts_at": starts_utc.isoformat()},
                requires_human_attention=False,
                attention_status="none",
            )
        )

    chat_msg: ChatMessage | None = None
    if linked_channel is not None:
        chat_msg = ChatMessage(
            id=new_id("cmsg"),
            workspace_id=linked_channel.workspace_id,
            channel_id=linked_channel.id,
            author_id=actor.id,
            body=(
                f"Scheduled meeting **{meeting.title}** at "
                f"{when_text}"
            ),
            message_type="meeting_scheduled",
            metadata_json={"meeting_id": meeting.id, "starts_at": starts_utc.isoformat()},
        )
        db.add(chat_msg)
        linked_channel.last_message_at = now

    await db.commit()
    await db.refresh(meeting)

    if body.send_invites and await _email_attendees(db, meeting, "Invitation"):
        meeting.invites_sent = True
        await db.commit()
        await db.refresh(meeting)

    bcast = await _meeting_broadcast_kwargs(db, meeting)
    await realtime_manager.broadcast_event(
        "meeting.created",
        {"meeting_id": meeting.id, "work_node_id": meeting.work_node_id},
        **bcast,
    )
    if chat_msg is not None and linked_channel is not None:
        ch_bcast = (
            {"workspace_id": linked_channel.workspace_id}
            if linked_channel.kind == "public"
            else {"workspace_id": linked_channel.workspace_id, "target_participant_ids": channel_member_ids}
        )
        await realtime_manager.broadcast_event(
            "chat.message",
            {"channel_id": linked_channel.id, "message_id": chat_msg.id},
            **ch_bcast,
        )

    node_map = {linked_node.id: linked_node} if linked_node else {}
    return _to_meeting_out(meeting, node_map, actor)


@router.get("/{meeting_id}", response_model=ScheduledMeetingOut)
async def get_meeting_detail(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == meeting_id))
    meeting = res.scalar_one_or_none()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    node_map: dict[str, WorkNode] = {}
    if meeting.work_node_id:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id == meeting.work_node_id))
        node = n_res.scalar_one_or_none()
        if node:
            node_map[node.id] = node
    if not _can_view_meeting(actor, meeting, node_map):
        raise HTTPException(status_code=403, detail="Not authorized to view this meeting")
    return _to_meeting_out(meeting, node_map, actor)


@router.patch("/{meeting_id}", response_model=ScheduledMeetingOut)
async def update_meeting(
    meeting_id: str,
    body: MeetingPatchIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == meeting_id))
    meeting = res.scalar_one_or_none()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting.workspace_id != actor.workspace_id:
        raise HTTPException(status_code=403, detail="Cross-workspace access denied")
    is_admin = actor.role in {"admin", "owner"} or actor.clearance_level >= 4
    if meeting.organizer_id != actor.id and not is_admin:
        raise HTTPException(status_code=403, detail="Only organizer or admin can update this meeting")

    before = (meeting.title, meeting.agenda, _as_utc(meeting.starts_at), _as_utc(meeting.ends_at), meeting.recurrence_rule)
    new_start = _as_utc(body.starts_at) if body.starts_at is not None else _as_utc(meeting.starts_at)
    new_end = _as_utc(body.ends_at) if body.ends_at is not None else _as_utc(meeting.ends_at)
    if new_end <= new_start:
        raise HTTPException(status_code=400, detail="ends_at must be after starts_at")

    if body.title is not None:
        meeting.title = body.title.strip()
    if body.agenda is not None:
        meeting.agenda = body.agenda.strip()
    meeting.starts_at = new_start
    meeting.ends_at = new_end
    if body.timezone is not None:
        meeting.timezone = body.timezone.strip() or "UTC"
    if body.recurrence_rule is not None:
        meeting.recurrence_rule = body.recurrence_rule
    if body.status is not None:
        meeting.status = body.status
    if body.auto_record_summary is not None:
        meeting.auto_record_summary = body.auto_record_summary
    if body.external_emails is not None:
        require_human_actor(actor, "invite people outside the workspace")
        meeting.external_emails = [e.strip() for e in body.external_emails if e.strip()]
    if body.work_node_id is not None:
        if body.work_node_id:
            await get_authorized_node(db, actor, body.work_node_id)
            meeting.work_node_id = body.work_node_id
        else:
            meeting.work_node_id = None
    if body.attendee_ids is not None:
        p_res = await db.execute(
            select(Participant).where(
                Participant.id.in_(set(body.attendee_ids)),
                Participant.workspace_id == actor.workspace_id,
            )
        )
        people = list(p_res.scalars().all())
        if len(people) != len(set(body.attendee_ids)):
            raise HTTPException(status_code=400, detail="Invalid attendee_id")
        if meeting.work_node_id:
            _require_attendee_access(await db.get(WorkNode, meeting.work_node_id), people)
        prev_map = {str(a.get("participant_id")): a for a in (meeting.attendees or [])}
        next_ids = list(dict.fromkeys([*([meeting.organizer_id] if meeting.organizer_id else []), *body.attendee_ids]))
        meeting.attendees = [
            prev_map.get(pid)
            or {"participant_id": pid, "rsvp": "pending", "responded_at": None}
            for pid in next_ids
        ]
    after = (meeting.title, meeting.agenda, new_start, new_end, meeting.recurrence_rule)
    if after[2:] != before[2:]:
        # People agreed to the old time.
        meeting.attendees = [
            a if a.get("participant_id") == meeting.organizer_id else {**a, "rsvp": "pending", "responded_at": None}
            for a in (meeting.attendees or [])
        ]

    await db.commit()
    await db.refresh(meeting)
    if meeting.invites_sent and body.status == "cancelled":
        await _email_attendees(db, meeting, "Cancelled")
    elif meeting.invites_sent and after != before:
        await _email_attendees(db, meeting, "Updated")
    bcast = await _meeting_broadcast_kwargs(db, meeting)
    await realtime_manager.broadcast_event(
        "meeting.updated", {"meeting_id": meeting.id, "status": meeting.status}, **bcast
    )
    node_map: dict[str, WorkNode] = {}
    if meeting.work_node_id:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id == meeting.work_node_id))
        node = n_res.scalar_one_or_none()
        if node:
            node_map[node.id] = node
    return _to_meeting_out(meeting, node_map, actor)


@router.post("/{meeting_id}/rsvp", response_model=ScheduledMeetingOut)
async def rsvp_meeting(
    meeting_id: str,
    body: MeetingRsvpIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == meeting_id))
    meeting = res.scalar_one_or_none()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    node_map: dict[str, WorkNode] = {}
    if meeting.work_node_id:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id == meeting.work_node_id))
        node = n_res.scalar_one_or_none()
        if node:
            node_map[node.id] = node
    if not _can_view_meeting(actor, meeting, node_map):
        raise HTTPException(status_code=403, detail="Not authorized to RSVP to this meeting")

    now_iso = datetime.now(timezone.utc).isoformat()
    attendees = [dict(a) for a in (meeting.attendees or [])]
    updated = False
    for att in attendees:
        if att.get("participant_id") == actor.id:
            att["rsvp"] = body.rsvp
            att["responded_at"] = now_iso
            updated = True
    if not updated:
        attendees.append({"participant_id": actor.id, "rsvp": body.rsvp, "responded_at": now_iso})
    meeting.attendees = attendees
    await db.commit()
    await db.refresh(meeting)

    bcast = await _meeting_broadcast_kwargs(db, meeting)
    await realtime_manager.broadcast_event(
        "meeting.updated",
        {"meeting_id": meeting.id, "actor_id": actor.id, "rsvp": body.rsvp},
        **bcast,
    )
    return _to_meeting_out(meeting, node_map, actor)


@router.post("/{meeting_id}/join", response_model=LiveRoomSessionOut)
async def join_meeting_live_room(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == meeting_id))
    meeting = res.scalar_one_or_none()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting.status == "cancelled":
        raise HTTPException(status_code=400, detail="Cancelled meetings cannot be joined")

    node_map: dict[str, WorkNode] = {}
    if meeting.work_node_id:
        node = await get_authorized_node(db, actor, meeting.work_node_id)
        node_map[node.id] = node
    if not _can_view_meeting(actor, meeting, node_map):
        raise HTTPException(status_code=403, detail="Not authorized to join this meeting")

    if meeting.live_room_id:
        r_res = await db.execute(
            select(LiveRoomSession).where(LiveRoomSession.id == meeting.live_room_id)
        )
        existing_room = r_res.scalar_one_or_none()
        if existing_room is not None and existing_room.status == "active":
            pids = list(existing_room.participant_ids or [])
            if actor.id not in pids:
                pids.append(actor.id)
                existing_room.participant_ids = pids
            meeting.status = "live"
            await db.commit()
            await db.refresh(existing_room)
            return LiveRoomSessionOut.model_validate(existing_room)

    guard_id = await resolve_workspace_agent_id(db, meeting.workspace_id, "guardrail", "agent-guardrail")
    room_id = new_id("room")
    initial_pids = list(
        dict.fromkeys(
            [
                actor.id,
                *([meeting.organizer_id] if meeting.organizer_id else []),
                *_meeting_attendee_ids(meeting),
                *([guard_id] if guard_id else []),
            ]
        )
    )
    now = datetime.now(timezone.utc)
    canvas_notes = []
    if meeting.agenda:
        canvas_notes.append(
            {
                "id": new_id("note"),
                "kind": "decision",
                "text": f"Agenda: {meeting.agenda}",
                "author_id": meeting.organizer_id or actor.id,
                "resolved": False,
                "created_at": now.isoformat(),
            }
        )

    room = LiveRoomSession(
        id=room_id,
        workspace_id=meeting.workspace_id,
        work_node_id=meeting.work_node_id,
        chat_channel_id=meeting.chat_channel_id,
        meeting_id=meeting.id,
        title=meeting.title,
        status="active",
        started_by_id=actor.id,
        participant_ids=initial_pids,
        transcript_segments=[
            {
                "id": new_id("seg"),
                "speaker_id": guard_id or "agent-guardrail",
                "speaker_name": "Active Room Agent",
                "text": (
                    f"Joined scheduled meeting '{meeting.title}'. Live transcript and canvas notes are active."
                ),
                "timestamp": now.isoformat(),
            }
        ],
        canvas_notes=canvas_notes,
        webrtc_room_token=f"rtc-{room_id}",
    )
    db.add(room)
    meeting.live_room_id = room.id
    meeting.status = "live"
    await db.commit()
    await db.refresh(room)

    bcast = await _meeting_broadcast_kwargs(db, meeting)
    await realtime_manager.broadcast_event(
        "meeting.live",
        {"meeting_id": meeting.id, "room_id": room.id, "work_node_id": meeting.work_node_id},
        **bcast,
    )
    await realtime_manager.broadcast_event(
        "live_room.started",
        {"room_id": room.id, "meeting_id": meeting.id, "work_node_id": meeting.work_node_id, "started_by": actor.id, "title": room.title},
        **bcast,
    )
    return LiveRoomSessionOut.model_validate(room)


@router.get("/{meeting_id}/ics")
async def download_meeting_ics(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == meeting_id))
    meeting = res.scalar_one_or_none()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    node_map: dict[str, WorkNode] = {}
    if meeting.work_node_id:
        n_res = await db.execute(select(WorkNode).where(WorkNode.id == meeting.work_node_id))
        node = n_res.scalar_one_or_none()
        if node:
            node_map[node.id] = node
    if not _can_view_meeting(actor, meeting, node_map):
        raise HTTPException(status_code=403, detail="Not authorized to export this meeting")

    p_ids = _meeting_attendee_ids(meeting) | ({meeting.organizer_id} if meeting.organizer_id else set())
    p_map: dict[str, Participant] = {}
    if p_ids:
        p_res = await db.execute(select(Participant).where(Participant.id.in_(p_ids)))
        p_map = {p.id: p for p in p_res.scalars().all()}
    organizer = p_map.get(meeting.organizer_id or "")
    ics = _generate_ics(meeting, organizer, p_map)
    return Response(
        content=ics,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="meeting-{meeting.id}.ics"'},
    )


@router.delete("/{meeting_id}")
async def delete_meeting(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "delete scheduled meetings")
    res = await db.execute(select(ScheduledMeeting).where(ScheduledMeeting.id == meeting_id))
    meeting = res.scalar_one_or_none()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting.workspace_id != actor.workspace_id:
        raise HTTPException(status_code=403, detail="Cross-workspace access denied")
    is_admin = actor.role in {"admin", "owner"} or actor.clearance_level >= 4
    if meeting.organizer_id != actor.id and not is_admin:
        raise HTTPException(status_code=403, detail="Only organizer or workspace admin can delete meeting")

    bcast = await _meeting_broadcast_kwargs(db, meeting)
    if meeting.invites_sent and next_occurrence(
        meeting.starts_at, meeting.ends_at, meeting.timezone, meeting.recurrence_rule, datetime.now(timezone.utc)
    )[1] > datetime.now(timezone.utc):
        await _email_attendees(db, meeting, "Cancelled")
    await db.delete(meeting)
    await db.commit()
    await realtime_manager.broadcast_event("meeting.deleted", {"meeting_id": meeting_id}, **bcast)
    return {"ok": True, "deleted_id": meeting_id}
