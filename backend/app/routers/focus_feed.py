from __future__ import annotations

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.planner import run_execution_planner
from app.agents.synthesizer import run_context_synthesizer
from app.core.agent_view import outside_event_ids
from app.core.rbac import can_access_node, require_human_actor
from app.core.realtime import realtime_manager
from app.core.wording import shorten
from app.database import get_db
from app.models import (
    AgentApiKey,
    ExecutionTask,
    LiveRoomSession,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    new_id,
)
from app.routers.helpers import (
    apply_mutation_to_graph,
    get_authorized_node,
    lock_node,
    get_current_actor,
    get_workspace_integrations,
    resolve_workspace_agent_id,
    sync_parent_proposal_event_status,
)
from app.schemas import (
    ApproveAllIn,
    ExecutionTaskOut,
    FocusFeedItemOut,
    FocusFeedOut,
    FocusOriginOut,
    LiveRoomSessionOut,
    MutationApproveIn,
    MutationRejectIn,
    MutationSendBackIn,
    ParticipantOut,
    StateMutationLogOut,
    SteerRequestIn,
    StreamEventOut,
)

router = APIRouter(prefix="/api/focus-feed", tags=["focus_feed"])


def _still_mentioned(ev: StreamEvent) -> list[str] | None:
    """Who has yet to deal with a mention. None for messages from before this was recorded."""
    return (ev.metadata_json or {}).get("mention_ids")


async def _load_origins(
    db: AsyncSession, auth_ids: set[str], event_ids: set[str | None]
) -> dict[str, FocusOriginOut]:
    """The messages, emails and meetings behind open items, only from nodes the actor may access."""
    wanted = event_ids - {None}
    if not wanted:
        return {}
    res = await db.execute(
        select(StreamEvent, Participant.name)
        .outerjoin(Participant, Participant.id == StreamEvent.author_id)
        .where(StreamEvent.id.in_(wanted), StreamEvent.work_node_id.in_(auth_ids))
    )
    origins: dict[str, FocusOriginOut] = {}
    for ev, author_name in res.all():
        who, kind, text = author_name or "Someone", "message", ev.content
        if ev.event_type.startswith("external_email"):
            meta = ev.metadata_json or {}
            who, kind = str(meta.get("external_from") or "Someone outside"), "email"
            text = str(meta.get("subject") or ev.summary or ev.content)
        elif ev.event_type == "live_room_summary":
            kind = "meeting"
        elif ev.event_type == "agent_proposal":
            capture = (ev.metadata_json or {}).get("capture")
            if not capture:
                continue  # a proposal is not its own reason
            who, kind = str(capture.get("with") or "Someone"), "session"
            text = "; ".join(capture.get("decisions") or [])
        origins[ev.id] = FocusOriginOut(kind=kind, who=who, text=text[:600], at=ev.created_at)
    return origins


async def build_focus_items(
    db: AsyncSession, nodes: list[WorkNode], actor: Participant
) -> list[FocusFeedItemOut]:
    """Open Focus Feed items on `nodes`, which the caller has already checked the actor may access."""
    node_map = {n.id: n for n in nodes}
    auth_ids = set(node_map.keys())
    items: list[FocusFeedItemOut] = []
    if not auth_ids:
        return items

    mut_res = await db.execute(
        select(StateMutationLog).where(
            StateMutationLog.work_node_id.in_(auth_ids),
            StateMutationLog.approval_status == "pending_approval",
        )
    )
    pending_mut_map = {m.id: m for m in mut_res.scalars().all()}

    task_res = await db.execute(
        select(ExecutionTask).where(
            ExecutionTask.work_node_id.in_(auth_ids),
            or_(
                ExecutionTask.status == "awaiting_approval",
                ExecutionTask.id.in_([m.target_id for m in pending_mut_map.values()]),
            ),
        )
    )
    all_tasks = list(task_res.scalars().all())
    task_map = {t.id: t for t in all_tasks}

    ev_res = await db.execute(
        select(StreamEvent)
        .where(
            StreamEvent.work_node_id.in_(auth_ids),
            StreamEvent.requires_human_attention.is_(True),
            StreamEvent.attention_status == "open",
        )
        .order_by(StreamEvent.created_at.desc())
    )
    open_events = [
        ev
        for ev in ev_res.scalars().all()
        # A mention is for the person mentioned, not for everyone who can open the node.
        if ev.attention_reason != "mention" or _still_mentioned(ev) is None or actor.id in _still_mentioned(ev)
    ]
    grouped_mut_ids: set[str] = set()
    origins = await _load_origins(
        db,
        auth_ids,
        {ev.parent_event_id or ev.id for ev in open_events}
        | {m.source_event_id for m in pending_mut_map.values()}
        | {t.source_event_id for t in all_tasks},
    )

    author_ids = {ev.author_id for ev in open_events}
    author_ids |= {m.actor_id for m in pending_mut_map.values()}
    author_ids |= {t.assignee_id for t in all_tasks}
    part_res = await db.execute(select(Participant).where(Participant.id.in_(author_ids - {None})))
    part_map = {p.id: ParticipantOut.model_validate(p) for p in part_res.scalars().all()}

    for ev in open_events:
        node = node_map[ev.work_node_id]
        linked_mut_ids = (ev.metadata_json or {}).get("mutation_ids") or []
        linked_muts = [pending_mut_map[mid] for mid in linked_mut_ids if mid in pending_mut_map]
        for m in linked_muts:
            grouped_mut_ids.add(m.id)

        proposed_tasks = [
            ExecutionTaskOut.model_validate(task_map[m.target_id])
            for m in linked_muts
            if m.target_type == "execution_task" and m.target_id in task_map
        ]

        if ev.event_type == "external_email_in":
            kind = "external_bridge"
            urgency = str((ev.metadata_json or {}).get("urgency") or "high")
            title = str((ev.metadata_json or {}).get("subject") or "Email from outside")
        elif ev.attention_reason == "blocker":
            kind = "blocker"
            urgency = "critical"
            title = f"{node.title} is blocked"
        elif ev.attention_reason == "mention":
            kind = "mention"
            urgency = "normal"
            sent_back = (ev.metadata_json or {}).get("task_id")  # feedback that is now their task
            title = ev.summary if sent_back and ev.summary else f"You were mentioned in {node.title}"
        else:
            kind = "approval_proposal"
            urgency = "high" if any(t.risk_level == "high" for t in proposed_tasks) else "normal"
            title = ev.summary or f"Suggested update to {node.title}"

        items.append(
            FocusFeedItemOut(
                id=f"ff-ev-{ev.id}",
                item_kind=kind,
                work_node_id=node.id,
                work_node_title=node.title,
                work_node_type=node.node_type,
                urgency=urgency,
                title=title,
                summary=ev.summary or ev.content[:180],
                created_at=ev.created_at,
                stream_event=StreamEventOut.model_validate(ev),
                pending_mutations=[StateMutationLogOut.model_validate(m) for m in linked_muts],
                proposed_tasks=proposed_tasks,
                author=part_map.get(ev.author_id) if ev.author_id else None,
                origin=origins.get(ev.parent_event_id or ev.id) if kind == "approval_proposal" else None,
            )
        )

    # Surface standalone pending mutations (e.g., created from Live Room sessions)
    for mut in pending_mut_map.values():
        if mut.id in grouped_mut_ids:
            continue
        node = node_map[mut.work_node_id]
        p_tasks = (
            [ExecutionTaskOut.model_validate(task_map[mut.target_id])]
            if mut.target_type == "execution_task" and mut.target_id in task_map
            else []
        )
        items.append(
            FocusFeedItemOut(
                id=f"ff-mut-{mut.id}",
                item_kind="approval_proposal",
                work_node_id=node.id,
                work_node_title=node.title,
                work_node_type=node.node_type,
                urgency="high" if mut.source_live_room_id else "normal",
                title=mut.title,
                summary=mut.rationale or mut.title,
                created_at=mut.created_at,
                pending_mutations=[StateMutationLogOut.model_validate(mut)],
                proposed_tasks=p_tasks,
                author=part_map.get(mut.actor_id) if mut.actor_id else None,
                origin=origins.get(mut.source_event_id or ""),
            )
        )

    # Surface high-risk ExecutionTasks awaiting explicit approval gate
    for t in all_tasks:
        if t.status != "awaiting_approval":
            continue
        node = node_map[t.work_node_id]
        items.append(
            FocusFeedItemOut(
                id=f"ff-task-{t.id}",
                item_kind="approval_task",
                work_node_id=node.id,
                work_node_title=node.title,
                work_node_type=node.node_type,
                urgency="critical" if t.risk_level == "high" else "high",
                title=t.title,
                summary=t.description or "This task has no description.",
                created_at=t.updated_at,
                approval_task=ExecutionTaskOut.model_validate(t),
                author=part_map.get(t.assignee_id) if t.assignee_id else None,
                origin=origins.get(t.source_event_id or ""),
            )
        )

    urgency_rank = {"critical": 0, "high": 1, "normal": 2, "low": 3}
    items.sort(key=lambda i: (urgency_rank.get(i.urgency, 2), -i.created_at.timestamp()))
    return items


@router.get("", response_model=FocusFeedOut)
async def get_focus_feed(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    nodes_res = await db.execute(
        select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id)
    )
    items = await build_focus_items(
        db, [n for n in nodes_res.scalars().all() if can_access_node(actor, n)[0]], actor
    )
    return FocusFeedOut(
        items=items,
        total_open=len(items),
        actor=ParticipantOut.model_validate(actor),
    )


@router.post("/mutations/{mutation_id}/approve", response_model=StateMutationLogOut)
async def approve_mutation(
    mutation_id: str,
    body: MutationApproveIn | None = None,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "approve proposed state mutations")
    res = await db.execute(select(StateMutationLog).where(StateMutationLog.id == mutation_id))
    mutation = res.scalar_one_or_none()
    if mutation is None:
        raise HTTPException(status_code=404, detail="Mutation not found")

    node = await get_authorized_node(db, actor, mutation.work_node_id)
    await lock_node(db, node)
    await db.refresh(mutation)  # someone may have decided it while we waited for the lock
    if mutation.approval_status != "pending_approval":
        raise HTTPException(
            status_code=400,
            detail=f"Mutation already {mutation.approval_status}",
        )

    await apply_mutation_to_graph(
        db,
        mutation=mutation,
        node=node,
        reviewer_id=actor.id,
        edited_after_state=body.edited_after_state if body else None,
        review_note=body.review_note if body else None,
    )
    await db.commit()
    await db.refresh(mutation)

    await realtime_manager.broadcast_event(
        "mutation.approved",
        {"work_node_id": node.id, "mutation_id": mutation.id, "target_type": mutation.target_type},
        work_node=node,
    )
    return StateMutationLogOut.model_validate(mutation)


@router.post("/mutations/{mutation_id}/reject", response_model=StateMutationLogOut)
async def reject_mutation(
    mutation_id: str,
    body: MutationRejectIn | None = None,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "reject proposed state mutations")
    res = await db.execute(select(StateMutationLog).where(StateMutationLog.id == mutation_id))
    mutation = res.scalar_one_or_none()
    if mutation is None:
        raise HTTPException(status_code=404, detail="Mutation not found")

    node = await get_authorized_node(db, actor, mutation.work_node_id)
    if mutation.approval_status != "pending_approval":
        raise HTTPException(
            status_code=400,
            detail=f"Mutation already {mutation.approval_status}",
        )

    await _decline(db, mutation, actor, body.review_note if body and body.review_note else "Rejected by reviewer")
    await db.commit()
    await db.refresh(mutation)

    await realtime_manager.broadcast_event(
        "mutation.rejected",
        {"work_node_id": node.id, "mutation_id": mutation.id},
        work_node=node,
    )
    return StateMutationLogOut.model_validate(mutation)


async def _decline(db: AsyncSession, mutation: StateMutationLog, reviewer: Participant, note: str) -> None:
    now = datetime.now(timezone.utc)
    mutation.approval_status = "rejected"
    mutation.reviewed_by_id = reviewer.id
    mutation.reviewed_at = now
    mutation.review_note = note
    if mutation.target_type == "execution_task":
        task = await db.get(ExecutionTask, mutation.target_id)
        if task is not None:
            task.status = "rejected"
            task.updated_at = now
    await db.flush()
    await sync_parent_proposal_event_status(db, mutation)


async def _person_behind(db: AsyncSession, mutation: StateMutationLog, node: WorkNode, reviewer: Participant) -> Participant:
    """Who can put it right: the person who made it or whose agent did, else the project's owner, else the reviewer."""
    source = await db.get(StreamEvent, mutation.source_event_id) if mutation.source_event_id else None
    asked = await db.get(StreamEvent, source.parent_event_id) if source and source.parent_event_id else None
    candidates = [mutation.actor_id]
    if mutation.actor_id:
        owners = await db.execute(
            select(AgentApiKey.owner_participant_id).where(AgentApiKey.participant_id == mutation.actor_id)
        )
        candidates += owners.scalars().all()
    candidates += [e.author_id for e in (source, asked) if e] + [node.owner_id]
    for person_id in filter(None, candidates):
        person = await db.get(Participant, person_id)
        if (
            person is not None
            and person.kind == "human"
            and person.is_active
            and person.workspace_id == node.workspace_id
            and can_access_node(person, node)[0]
        ):
            return person
    return reviewer


@router.post("/mutations/{mutation_id}/send-back", response_model=ExecutionTaskOut)
async def send_back_mutation(
    mutation_id: str,
    body: MutationSendBackIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Something is wrong with a change: turn the reviewer's feedback into a task for the person behind it.

    A waiting suggestion is declined. One that was approved earlier stays in the document until its
    correction is approved, so nobody works without a rule in the meantime.
    """
    require_human_actor(actor, "send back changes")
    mutation = await db.get(StateMutationLog, mutation_id)
    if mutation is None:
        raise HTTPException(status_code=404, detail="Mutation not found")
    node = await get_authorized_node(db, actor, mutation.work_node_id)
    await lock_node(db, node)
    await db.refresh(mutation)  # someone may have decided it while we waited for the lock
    if mutation.approval_status == "rejected":
        raise HTTPException(status_code=400, detail="This was already declined")

    was_waiting = mutation.approval_status == "pending_approval"
    person = await _person_behind(db, mutation, node, actor)
    title = mutation.title
    if mutation.target_type == "execution_task":
        proposed = await db.get(ExecutionTask, mutation.target_id)
        title = proposed.title if proposed is not None else title
    if was_waiting:
        await _decline(db, mutation, actor, body.review_note)
        if mutation.source_event_id in await outside_event_ids(db, node.id):
            title = "a suggestion from an outside message"  # agents read task titles
    task = ExecutionTask(
        id=new_id("task"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        title=shorten(f"{'Rework' if was_waiting else 'Correct'}: {title}", 160),
        description=f"{actor.name}: {body.review_note}\n\n"
        + (
            "The suggestion was sent back. Suggest it again with this changed."
            if was_waiting
            else "It stays in the document until a correction is approved."
        ),
        assignee_id=person.id,
        status="todo",
        priority="p1",
        dependencies=[],
        approval_required=False,
        risk_level="low",
        source_event_id=mutation.source_event_id,
        source_mutation_id=mutation.id,
        created_by_id=actor.id,
    )
    db.add(task)
    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="execution_task",
            target_id=task.id,
            mutation_type="task_create",
            actor_id=actor.id,
            source_event_id=mutation.source_event_id,
            title=shorten(f"Created task: {task.title}", 200),
            rationale=body.review_note,
            before_state={},
            after_state={"title": task.title, "assignee_id": person.id, "status": "todo"},
            diff_unified=f"+ Task: {task.title}",
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    told = person.id != actor.id
    message = StreamEvent(
        id=new_id("se"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=actor.id,
        event_type="message",
        content=f"{'@' + person.handle + ' ' if told else ''}{task.title}\n\n{body.review_note}",
        summary=task.title[:140],
        requires_human_attention=told,
        attention_status="open" if told else "none",
        attention_reason="mention" if told else None,
        metadata_json={"mention_ids": [person.id], "task_id": task.id} if told else {"task_id": task.id},
    )
    db.add(message)
    await db.commit()
    await db.refresh(task)

    if was_waiting:
        await realtime_manager.broadcast_event(
            "mutation.rejected", {"work_node_id": node.id, "mutation_id": mutation.id}, work_node=node
        )
    await realtime_manager.broadcast_event(
        "task.created", {"work_node_id": node.id, "task_id": task.id}, work_node=node
    )
    await realtime_manager.broadcast_event(
        "stream_event.created",
        {"work_node_id": node.id, "event_id": message.id, "agents_status": "none"},
        work_node=node,
    )
    return ExecutionTaskOut.model_validate(task)


@router.post("/events/{event_id}/approve-all")
async def approve_all_for_event(
    event_id: str,
    body: ApproveAllIn | None = None,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "approve proposed state mutations")
    ev_res = await db.execute(select(StreamEvent).where(StreamEvent.id == event_id))
    ev = ev_res.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="StreamEvent not found")
    node = await get_authorized_node(db, actor, ev.work_node_id)
    await lock_node(db, node)
    await db.refresh(ev)

    mids = (ev.metadata_json or {}).get("mutation_ids") or []
    seen = set(mids if body is None or body.mutation_ids is None else body.mutation_ids)
    approved_ids: list[str] = []
    unseen = False
    if mids:
        m_res = await db.execute(
            select(StateMutationLog).where(
                StateMutationLog.id.in_(mids),
                StateMutationLog.approval_status == "pending_approval",
            )
            .order_by(StateMutationLog.created_at)
        )
        for mut in m_res.scalars().all():
            if mut.id not in seen:
                unseen = True
                continue
            await apply_mutation_to_graph(
                db,
                mutation=mut,
                node=node,
                reviewer_id=actor.id,
                review_note=body.review_notes.get(mut.id) if body else None,
            )
            approved_ids.append(mut.id)

    ev.attention_status = "open" if unseen else "resolved"
    await db.commit()

    await realtime_manager.broadcast_event(
        "focus_feed.approved_all",
        {"work_node_id": node.id, "event_id": ev.id, "approved_mutation_ids": approved_ids},
        work_node=node,
    )
    return {"status": "approved", "approved_mutation_ids": approved_ids}


@router.post("/events/{event_id}/resolve")
async def resolve_focus_event(
    event_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "resolve Focus Feed items")
    ev_res = await db.execute(select(StreamEvent).where(StreamEvent.id == event_id))
    ev = ev_res.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="StreamEvent not found")
    node = await get_authorized_node(db, actor, ev.work_node_id)

    waiting = _still_mentioned(ev) if ev.attention_reason == "mention" else None
    if waiting is not None:
        waiting = [pid for pid in waiting if pid != actor.id]
        ev.metadata_json = {**ev.metadata_json, "mention_ids": waiting}
    if not waiting:
        ev.attention_status = "resolved"
    await db.commit()

    await realtime_manager.broadcast_event(
        "focus_feed.resolved",
        {"work_node_id": node.id, "event_id": ev.id},
        work_node=node,
    )
    return {"status": "resolved", "event_id": ev.id}


@router.post("/events/{event_id}/steer")
async def steer_focus_event(
    event_id: str,
    body: SteerRequestIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "steer proposed state mutations")
    ev_res = await db.execute(select(StreamEvent).where(StreamEvent.id == event_id))
    ev = ev_res.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="StreamEvent not found")
    node = await get_authorized_node(db, actor, ev.work_node_id)
    integ = await get_workspace_integrations(db, node.workspace_id)

    # Mark superseded pending mutations on that event as rejected
    now = datetime.now(timezone.utc)
    mids = (ev.metadata_json or {}).get("mutation_ids") or []
    if mids:
        m_res = await db.execute(
            select(StateMutationLog).where(
                StateMutationLog.id.in_(mids),
                StateMutationLog.approval_status == "pending_approval",
            )
        )
        for old_mut in m_res.scalars().all():
            old_mut.approval_status = "rejected"
            old_mut.reviewed_by_id = actor.id
            old_mut.reviewed_at = now
            old_mut.review_note = f"Superseded by steering instruction: {body.instruction}"
            if old_mut.target_type == "execution_task":
                t_res = await db.execute(
                    select(ExecutionTask).where(ExecutionTask.id == old_mut.target_id)
                )
                t = t_res.scalar_one_or_none()
                if t:
                    t.status = "rejected"

    ev.attention_status = "resolved"

    steer_ev = StreamEvent(
        id=new_id("se"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=actor.id,
        event_type="message",
        content=f"**[Steer Reply]** {body.instruction}",
        summary=f"Steered by {actor.name}: {body.instruction[:120]}",
        requires_human_attention=False,
        attention_status="none",
        parent_event_id=ev.id,
    )
    db.add(steer_ev)
    await db.flush()

    new_muts: list[StateMutationLog] = []
    spec_mut = await run_context_synthesizer(
        db,
        node=node,
        trigger_text=ev.content,
        source_event_id=steer_ev.id,
        steer_instruction=body.instruction,
        force=True,
        integrations=integ,
    )
    if spec_mut:
        new_muts.append(spec_mut)
    tasks, task_muts = await run_execution_planner(
        db,
        node=node,
        trigger_text=body.instruction,
        source_event_id=steer_ev.id,
        integrations=integ,
    )
    new_muts.extend(task_muts)
    synth_id = await resolve_workspace_agent_id(db, node.workspace_id, "synthesizer", "agent-synthesizer")

    new_prop_ev = StreamEvent(
        id=new_id("se"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=synth_id,
        event_type="agent_proposal",
        content=(
            f"Revised proposal based on {actor.name}'s steering:\n"
            + "\n".join(f"• **{m.title}**" for m in new_muts)
        ),
        summary=f"Revised proposal after steering ({len(new_muts)} mutation(s))",
        metadata_json={"mutation_ids": [m.id for m in new_muts]},
        requires_human_attention=True,
        attention_status="open",
        attention_reason="approval_request",
        parent_event_id=steer_ev.id,
    )
    db.add(new_prop_ev)
    await db.commit()

    await realtime_manager.broadcast_event(
        "focus_feed.steered",
        {"work_node_id": node.id, "new_event_id": new_prop_ev.id},
        work_node=node,
    )
    return {
        "steer_event": StreamEventOut.model_validate(steer_ev),
        "new_proposal_event": StreamEventOut.model_validate(new_prop_ev),
        "proposed_mutations": [StateMutationLogOut.model_validate(m) for m in new_muts],
        "proposed_tasks": [ExecutionTaskOut.model_validate(t) for t in tasks],
    }


@router.post("/events/{event_id}/escalate", response_model=LiveRoomSessionOut)
async def escalate_event_to_live_room(
    event_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    ev_res = await db.execute(select(StreamEvent).where(StreamEvent.id == event_id))
    ev = ev_res.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="StreamEvent not found")
    node = await get_authorized_node(db, actor, ev.work_node_id)
    guard_id = await resolve_workspace_agent_id(db, node.workspace_id, "guardrail", "agent-guardrail")

    ev.attention_status = "escalated"

    room_res = await db.execute(
        select(LiveRoomSession).where(
            LiveRoomSession.work_node_id == node.id,
            LiveRoomSession.status == "active",
        )
    )
    room = room_res.scalar_one_or_none()
    topic_note = {
        "id": new_id("note"),
        "kind": "risk",
        "text": f"Escalated from Focus Feed: {ev.summary or ev.content[:140]}",
        "author_id": actor.id,
        "resolved": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    if room is None:
        room_id = new_id("room")
        room = LiveRoomSession(
            id=room_id,
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            title=f"Escalation Room: {node.title}",
            status="active",
            started_by_id=actor.id,
            participant_ids=[actor.id, guard_id or "agent-guardrail"],
            transcript_segments=[
                {
                    "id": new_id("seg"),
                    "speaker_id": guard_id or "agent-guardrail",
                    "speaker_name": "Active Room Agent",
                    "text": (
                        f"Live Room opened from Focus Feed escalation on '{node.title}'. "
                        f"Current state summary: {node.state_summary}"
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ],
            canvas_notes=[topic_note],
            webrtc_room_token=f"rtc-{room_id}",
        )
        db.add(room)
    else:
        notes = list(room.canvas_notes or [])
        notes.append(topic_note)
        room.canvas_notes = notes
        if actor.id not in (room.participant_ids or []):
            room.participant_ids = list(room.participant_ids or []) + [actor.id]

    await db.commit()
    await db.refresh(room)

    await realtime_manager.broadcast_event(
        "live_room.started",
        {"work_node_id": node.id, "room_id": room.id, "started_by": actor.id, "title": room.title},
        work_node=node,
    )
    return LiveRoomSessionOut.model_validate(room)
