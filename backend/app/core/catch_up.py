"""Catch-up briefs: "what changed on this WorkNode since you last looked".

Built from the graph's own records (approved mutations, tasks, stream events), so the
brief itself costs no LLM call. Each participant's last view of a node is stored in
`node_views`. An optional one-call AI summary lives in the router.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.diffing import generate_unified_diff
from app.core.wording import count, plain_text
from app.models import (
    ExecutionTask,
    NodeView,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    new_id,
    utcnow,
)
from app.schemas import CatchUpItemOut, CatchUpSpecChangeOut, NodeCatchUpOut

MAX_ITEMS = 8
MAX_NEEDS = 50  # decisions are made from this list, so it must not hide any in practice
MAX_DIFF_CHARS = 4000
SNIPPET = 180
DISCUSSION_TYPES = {"message", "decision", "agent_note"}
# Agent bookkeeping is reflected through mutations/tasks; it is not "activity".
NOISE_TYPES = {"agent_proposal", "agent_response"}
TASK_STATUS_WORDS = {
    "todo": "Not started",
    "in_progress": "In progress",
    "blocked": "Blocked",
    "awaiting_approval": "Waiting for approval",
    "done": "Done",
}


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _snip(text: str, limit: int = SNIPPET) -> str:
    flat = re.sub(r"\s+", " ", re.sub(r"[#>]", "", plain_text(text or ""))).strip()
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


async def get_last_view(db: AsyncSession, actor: Participant, node_id: str) -> datetime | None:
    res = await db.execute(
        select(NodeView.last_viewed_at).where(
            NodeView.work_node_id == node_id,
            NodeView.participant_id == actor.id,
        )
    )
    return as_utc(res.scalar_one_or_none())


async def mark_node_seen(db: AsyncSession, actor: Participant, node: WorkNode, at: datetime | None = None) -> datetime:
    """Upsert the actor's last view of the node. Commits."""
    when = at or utcnow()
    res = await db.execute(
        select(NodeView).where(NodeView.work_node_id == node.id, NodeView.participant_id == actor.id)
    )
    view = res.scalar_one_or_none()
    if view is None:
        db.add(
            NodeView(
                id=new_id("nv"),
                workspace_id=node.workspace_id,
                work_node_id=node.id,
                participant_id=actor.id,
                last_viewed_at=when,
            )
        )
        try:
            await db.commit()
        except IntegrityError:  # two tabs opened the node at once
            await db.rollback()
            res = await db.execute(
                select(NodeView).where(NodeView.work_node_id == node.id, NodeView.participant_id == actor.id)
            )
            view = res.scalar_one()
    if view is not None:
        if as_utc(view.last_viewed_at) is None or as_utc(view.last_viewed_at) < when:
            view.last_viewed_at = when
        await db.commit()
    return when


def default_since(actor: Participant) -> datetime | None:
    """Never opened: everything since the participant joined."""
    return as_utc(actor.created_at)


async def changes_since_view_counts(
    db: AsyncSession, actor: Participant, nodes: list[WorkNode]
) -> dict[str, int]:
    """Per-node count of others' activity since the actor's last view (sidebar badge)."""
    if not nodes:
        return {}
    ids = [n.id for n in nodes]
    view_res = await db.execute(
        select(NodeView.work_node_id, NodeView.last_viewed_at).where(
            NodeView.participant_id == actor.id,
            NodeView.work_node_id.in_(ids),
        )
    )
    last = {nid: as_utc(at) for nid, at in view_res.all()}
    fallback = default_since(actor)
    oldest = min([v for v in last.values() if v] + ([fallback] if fallback else []), default=None)

    ev_stmt = select(StreamEvent.work_node_id, StreamEvent.created_at).where(
        StreamEvent.work_node_id.in_(ids),
        StreamEvent.author_id != actor.id,
        StreamEvent.event_type.not_in(sorted(NOISE_TYPES)),
    )
    mut_stmt = select(StateMutationLog.work_node_id, StateMutationLog.reviewed_at).where(
        StateMutationLog.work_node_id.in_(ids),
        StateMutationLog.approval_status == "approved",
        StateMutationLog.target_type == "living_spec",
        func.coalesce(StateMutationLog.reviewed_by_id, "") != actor.id,
    )
    if oldest is not None:
        ev_stmt = ev_stmt.where(StreamEvent.created_at > oldest)
        mut_stmt = mut_stmt.where(StateMutationLog.reviewed_at > oldest)

    counts = {nid: 0 for nid in ids}
    rows = [(nid, at) for nid, at in (await db.execute(ev_stmt)).all()]
    rows += [(nid, at) for nid, at in (await db.execute(mut_stmt)).all()]
    for nid, at in rows:
        since = last.get(nid) or fallback
        at_utc = as_utc(at)
        if at_utc is not None and (since is None or at_utc > since):
            counts[nid] += 1
    return counts


def _changes(brief: NodeCatchUpOut) -> str:
    """What happened, as one sentence: "1 decision, 2 new tasks, 1 message"."""
    parts: list[str] = []
    if brief.decisions:
        parts.append(count(len(brief.decisions), "decision"))
    elif brief.spec_change:
        parts.append("the document changed")
    if brief.tasks_done:
        parts.append(count(len(brief.tasks_done), "task") + " finished")
    if brief.tasks_new:
        parts.append(count(len(brief.tasks_new), "new task"))
    if brief.meetings:
        parts.append(count(len(brief.meetings), "meeting"))
    if brief.emails:
        parts.append(count(len(brief.emails), "email"))
    if brief.discussion_count:
        parts.append(count(brief.discussion_count, "message"))
    changed = ", ".join(parts) if parts else "nothing new"
    return changed[0].upper() + changed[1:]


def _headline(brief: NodeCatchUpOut) -> str:
    n = len(brief.needs_you)
    needs = f" · {count(n, 'thing')} {'needs' if n == 1 else 'need'} you" if n else ""
    return brief.changes + needs


async def build_catch_up(
    db: AsyncSession,
    actor: Participant,
    node: WorkNode,
    since: datetime | None,
) -> NodeCatchUpOut:
    since = as_utc(since)
    now = utcnow()
    first_visit = since is None
    if since is None:
        since = default_since(actor)

    people_res = await db.execute(
        select(Participant.id, Participant.name, Participant.kind).where(Participant.workspace_id == node.workspace_id)
    )
    people = {pid: (name, kind) for pid, name, kind in people_res.all()}

    def after(at: datetime | None) -> bool:
        a = as_utc(at)
        return a is not None and (since is None or a > since)

    # ---- spec changes & decisions (approved spec mutations) ----
    mut_res = await db.execute(
        select(StateMutationLog)
        .where(StateMutationLog.work_node_id == node.id)
        .order_by(StateMutationLog.created_at.asc())
    )
    mutations = list(mut_res.scalars().all())
    approved_spec = [
        m for m in mutations
        if m.target_type == "living_spec"
        and m.approval_status == "approved"
        and after(m.reviewed_at)
        and m.reviewed_by_id != actor.id  # your own approvals are not news to you
    ]
    approved_spec.sort(key=lambda m: as_utc(m.reviewed_at) or now)

    spec_change = None
    if approved_spec:
        before = str((approved_spec[0].before_state or {}).get("living_spec") or "")
        from_version = int((approved_spec[0].before_state or {}).get("spec_version") or max(node.spec_version - len(approved_spec), 1))
        diff = generate_unified_diff(before, node.living_spec) if before else ""
        spec_change = CatchUpSpecChangeOut(
            from_version=from_version,
            to_version=node.spec_version,
            change_titles=[m.title for m in approved_spec][:MAX_ITEMS],
            diff_unified=diff[:MAX_DIFF_CHARS],
            diff_truncated=len(diff) > MAX_DIFF_CHARS,
        )
    decisions = [
        CatchUpItemOut(
            kind="decision",
            title=m.title,
            detail=_snip(m.rationale),
            actor_id=m.reviewed_by_id,
            at=as_utc(m.reviewed_at) or now,
            ref_type="mutation",
            ref_id=m.id,
        )
        for m in reversed(approved_spec)
    ][:MAX_ITEMS]

    # ---- needs you ----
    needs_you: list[CatchUpItemOut] = []
    if actor.kind == "human":
        for m in mutations:
            if m.approval_status == "pending_approval":
                needs_you.append(
                    CatchUpItemOut(
                        kind="approval",
                        title=m.title,
                        detail=_snip(m.rationale),
                        actor_id=m.actor_id,
                        at=as_utc(m.created_at) or now,
                        ref_type="mutation",
                        ref_id=m.id,
                        diff_unified=m.diff_unified or "",
                    )
                )

    task_res = await db.execute(select(ExecutionTask).where(ExecutionTask.work_node_id == node.id))
    tasks = list(task_res.scalars().all())
    tasks_done: list[CatchUpItemOut] = []
    tasks_new: list[CatchUpItemOut] = []
    for t in tasks:
        assignee = people.get(t.assignee_id or "", ("unassigned", ""))[0]
        if actor.kind == "human" and t.status == "awaiting_approval":
            needs_you.append(
                CatchUpItemOut(kind="task_gate", title=t.title, detail=f"{t.risk_level.capitalize()} risk · {assignee} will do it" if t.assignee_id else f"{t.risk_level.capitalize()} risk · nobody assigned yet",
                               actor_id=t.created_by_id, at=as_utc(t.updated_at) or now, ref_type="task", ref_id=t.id,
                               description=t.description or "")
            )
        elif t.assignee_id == actor.id and t.status in {"todo", "in_progress", "blocked"} and after(t.updated_at):
            needs_you.append(
                CatchUpItemOut(kind="assigned", title=t.title, detail=TASK_STATUS_WORDS.get(t.status, t.status),
                               actor_id=t.created_by_id, at=as_utc(t.updated_at) or now, ref_type="task", ref_id=t.id)
            )
        if t.status == "done" and after(t.updated_at):
            tasks_done.append(
                CatchUpItemOut(kind="task_done", title=t.title, detail=assignee, actor_id=t.assignee_id,
                               at=as_utc(t.updated_at) or now, ref_type="task", ref_id=t.id)
            )
        elif after(t.created_at) and t.status not in {"rejected", "proposed"} and t.created_by_id != actor.id:
            tasks_new.append(
                CatchUpItemOut(kind="task_new", title=t.title, detail=f"{TASK_STATUS_WORDS.get(t.status, t.status)} · {assignee}",
                               actor_id=t.created_by_id, at=as_utc(t.created_at) or now, ref_type="task", ref_id=t.id)
            )

    # ---- stream: meetings, email, discussion, mentions ----
    ev_stmt = select(StreamEvent).where(StreamEvent.work_node_id == node.id)
    if since is not None:
        ev_stmt = ev_stmt.where(StreamEvent.created_at > since)
    ev_res = await db.execute(ev_stmt.order_by(StreamEvent.created_at.desc()).limit(300))
    events = list(ev_res.scalars().all())

    meetings: list[CatchUpItemOut] = []
    emails: list[CatchUpItemOut] = []
    discussion: list[StreamEvent] = []
    handle_re = re.compile(rf"@{re.escape(actor.handle)}\b", re.IGNORECASE) if actor.handle else None
    for e in events:
        at = as_utc(e.created_at) or now
        if e.event_type == "live_room_summary":
            meetings.append(CatchUpItemOut(kind="meeting", title=e.summary or "Meeting recap", detail=_snip(e.content, 400),
                                           actor_id=e.author_id, at=at, ref_type="event", ref_id=e.id))
        elif e.event_type in {"external_email_in", "external_email_out"}:
            meta = e.metadata_json or {}
            direction = "From" if e.event_type == "external_email_in" else "To"
            who = meta.get("external_from") if e.event_type == "external_email_in" else meta.get("external_to")
            emails.append(CatchUpItemOut(kind="email", title=(
                                             str(meta.get("subject") or e.summary or "Email")
                                             if actor.kind == "human" or e.event_type == "external_email_out"
                                             else "Email from outside the team"
                                         ),
                                         detail=f"{direction} {who if who and (actor.kind == 'human' or direction == 'To') else 'external'}",
                                         actor_id=e.author_id, at=at,
                                         ref_type="event", ref_id=e.id))
            if e.event_type == "external_email_in" and e.attention_status == "open" and actor.kind == "human":
                needs_you.append(CatchUpItemOut(kind="email", title=f"Reply needed: {meta.get('subject') or 'email'}",
                                                detail=f"From {who or 'external'}", actor_id=e.author_id, at=at,
                                                ref_type="event", ref_id=e.id))
        elif e.event_type in DISCUSSION_TYPES and e.author_id != actor.id:
            discussion.append(e)
            mention_ids = (e.metadata_json or {}).get("mention_ids")
            mentioned = (
                actor.id in mention_ids
                if mention_ids is not None
                else bool(handle_re and handle_re.search(e.content or ""))
            )
            if mentioned and e.attention_status == "open":
                needs_you.append(CatchUpItemOut(kind="mention", title=f"{people.get(e.author_id or '', ('Someone', ''))[0]} mentioned you",
                                                detail=_snip(e.content), actor_id=e.author_id, at=at,
                                                ref_type="event", ref_id=e.id))

    discussion_people = sorted({people.get(e.author_id or "", ("Unknown", ""))[0] for e in discussion})
    highlights = [
        CatchUpItemOut(kind="message", title=people.get(e.author_id or "", ("Unknown", ""))[0], detail=_snip(e.content),
                       actor_id=e.author_id, at=as_utc(e.created_at) or now, ref_type="event", ref_id=e.id)
        for e in discussion[:3]
    ]

    needs_you.sort(key=lambda i: i.at, reverse=True)
    brief = NodeCatchUpOut(
        work_node_id=node.id,
        since=since,
        first_visit=first_visit,
        generated_at=now,
        headline="",
        needs_you=needs_you[:MAX_NEEDS],
        spec_change=spec_change,
        decisions=decisions,
        tasks_done=tasks_done[:MAX_ITEMS],
        tasks_new=tasks_new[:MAX_ITEMS],
        meetings=meetings[:MAX_ITEMS],
        emails=emails[:MAX_ITEMS],
        discussion_count=len(discussion),
        discussion_people=discussion_people,
        discussion_highlights=highlights,
    )
    brief.total_changes = (
        len(approved_spec) + len(tasks_done) + len(tasks_new) + len(meetings) + len(emails) + len(discussion)
    )
    brief.changes = _changes(brief)
    brief.headline = _headline(brief)
    return brief


def brief_as_text(node: WorkNode, brief: NodeCatchUpOut) -> str:
    """Compact plain-text rendering used as the (capped) input for the AI summary."""
    lines = [f"WorkNode: {node.title}", f"Headline: {brief.headline}"]

    def block(label: str, items: list[CatchUpItemOut]) -> None:
        if items:
            lines.append(f"{label}:")
            lines.extend(f"- {i.title}" + (f" ({i.detail})" if i.detail else "") for i in items[:MAX_ITEMS])

    block("Needs the reader", brief.needs_you)
    block("Decisions applied to the spec", brief.decisions)
    block("Meeting recaps", brief.meetings)
    block("Emails", brief.emails)
    block("Tasks completed", brief.tasks_done)
    block("New tasks", brief.tasks_new)
    block("Recent discussion", brief.discussion_highlights)
    text = "\n".join(lines)
    return text[:6000]
