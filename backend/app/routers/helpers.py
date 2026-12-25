from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ACCESS_COOKIE_NAME
from app.core.crypto import decrypt_integrations
from app.core.diffing import add_reviewer_note, generate_unified_diff, merge_spec_change
from app.core.embeddings import compute_embedding
from app.core.rbac import can_access_node, resolve_actor
from app.database import get_db
from app.models import (
    ExecutionTask,
    LiveRoomSession,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    Workspace,
)
from app.schemas import WorkNodeSummaryOut

_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# POST routes that only read, so a read-only agent key may call them.
_READ_ONLY_POST_PATHS = {"/api/query", "/api/auth/ws-ticket"}


async def get_actor_from_header(
    db: AsyncSession,
    x_actor_id: str | None,
    authorization: str | None = None,
    access_cookie: str | None = None,
) -> Participant:
    return await resolve_actor(
        db,
        x_actor_id,
        authorization=authorization,
        access_cookie=access_cookie,
    )


async def get_current_actor(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_actor_id: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> Participant:
    access_cookie = request.cookies.get(ACCESS_COOKIE_NAME)
    if (
        not authorization
        and access_cookie
        and request.method.upper() in _STATE_CHANGING_METHODS
        and (request.headers.get("x-requested-with") or "") != "DecisionContext"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF protection: missing X-Requested-With header",
        )
    actor = await resolve_actor(
        db,
        x_actor_id,
        authorization=authorization,
        access_cookie=access_cookie,
    )
    # MCP checks scopes per tool; this is the same rule for agent keys on REST routes.
    if (
        getattr(actor, "_auth_method", None) == "agent_key"
        and request.method.upper() in _STATE_CHANGING_METHODS
        and request.url.path.rstrip("/") not in _READ_ONLY_POST_PATHS
        and "write" not in (getattr(actor, "_agent_scopes", None) or [])
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent API key missing required 'write' scope",
        )
    return actor


async def get_workspace_integrations(
    db: AsyncSession, workspace_id: str
) -> dict[str, Any]:
    res = await db.execute(select(Workspace).where(Workspace.id == workspace_id))
    ws = res.scalar_one_or_none()
    if ws is None:
        return {}
    return decrypt_integrations((ws.settings or {}).get("integrations") or {})


async def resolve_workspace_agent_id(
    db: AsyncSession,
    workspace_id: str,
    handle: str,
    fallback: str | None = None,
) -> str | None:
    res = await db.execute(
        select(Participant.id).where(
            Participant.workspace_id == workspace_id,
            Participant.kind == "agent",
            Participant.handle == handle,
        )
    )
    found = res.scalar_one_or_none()
    return found or fallback


async def lock_node(db: AsyncSession, node: WorkNode) -> None:
    """Take the write lock on a node and re-read it, so two spec changes cannot both start from the same text."""
    await db.execute(
        update(WorkNode)
        .where(WorkNode.id == node.id)
        .values(spec_version=WorkNode.spec_version)
        .execution_options(synchronize_session=False)
    )
    await db.refresh(node)


async def get_authorized_node(
    db: AsyncSession, actor: Participant, node_id: str
) -> WorkNode:
    res = await db.execute(select(WorkNode).where(WorkNode.id == node_id))
    node = res.scalar_one_or_none()
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"WorkNode '{node_id}' not found",
        )
    allowed, reason = can_access_node(actor, node)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Zero-Trust Policy Blocked Access: {reason}",
        )
    return node


async def build_node_summaries(
    db: AsyncSession, nodes: list[WorkNode]
) -> list[WorkNodeSummaryOut]:
    """Summaries for many nodes in a fixed number of queries, whatever the node count."""
    if not nodes:
        return []
    ids = [n.id for n in nodes]
    # One id is the common detail/realtime path; otherwise filter by workspace, which keeps
    # the statement small instead of binding thousands of ids.
    def scope(model):
        if len(ids) == 1:
            return model.work_node_id == ids[0]
        return model.workspace_id.in_({n.workspace_id for n in nodes})

    pending_res = await db.execute(
        select(StateMutationLog.work_node_id, func.count())
        .where(scope(StateMutationLog), StateMutationLog.approval_status == "pending_approval")
        .group_by(StateMutationLog.work_node_id)
    )
    pending = dict(pending_res.all())

    open_tasks: dict[str, int] = {}
    awaiting: dict[str, int] = {}
    task_res = await db.execute(
        select(ExecutionTask.work_node_id, ExecutionTask.status, func.count())
        .where(scope(ExecutionTask), ExecutionTask.status.not_in(["done", "rejected"]))
        .group_by(ExecutionTask.work_node_id, ExecutionTask.status)
    )
    for node_id, task_status, count in task_res.all():
        open_tasks[node_id] = open_tasks.get(node_id, 0) + count
        if task_status == "awaiting_approval":
            awaiting[node_id] = count

    room_res = await db.execute(
        select(LiveRoomSession.work_node_id, LiveRoomSession.id)
        .where(scope(LiveRoomSession), LiveRoomSession.status == "active")
        .order_by(LiveRoomSession.started_at.asc())
    )
    active_rooms = dict(room_res.all())  # latest started wins

    return [
        WorkNodeSummaryOut(
            id=node.id,
            workspace_id=node.workspace_id,
            parent_id=node.parent_id,
            node_type=node.node_type,
            title=node.title,
            slug=node.slug,
            status=node.status,
            priority=node.priority,
            owner_id=node.owner_id,
            access_policy=node.access_policy or {},
            spec_version=node.spec_version,
            state_summary=node.state_summary,
            key_decisions=node.key_decisions or [],
            created_at=node.created_at,
            updated_at=node.updated_at,
            pending_mutations_count=pending.get(node.id, 0),
            open_tasks_count=open_tasks.get(node.id, 0),
            awaiting_approval_tasks_count=awaiting.get(node.id, 0),
            active_live_room_id=active_rooms.get(node.id),
        )
        for node in nodes
    ]


async def build_node_summary(db: AsyncSession, node: WorkNode) -> WorkNodeSummaryOut:
    return (await build_node_summaries(db, [node]))[0]


async def count_focus_items(db: AsyncSession, actor: Participant) -> int:
    nodes_res = await db.execute(
        select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id)
    )
    auth_ids = {
        n.id for n in nodes_res.scalars().all() if can_access_node(actor, n)[0]
    }
    if not auth_ids:
        return 0

    ev_res = await db.execute(
        select(StreamEvent).where(
            StreamEvent.work_node_id.in_(auth_ids),
            StreamEvent.requires_human_attention.is_(True),
            StreamEvent.attention_status == "open",
        )
    )
    open_events = list(ev_res.scalars().all())
    grouped_mut_ids: set[str] = set()
    for ev in open_events:
        for mid in (ev.metadata_json or {}).get("mutation_ids", []):
            grouped_mut_ids.add(mid)

    mut_res = await db.execute(
        select(StateMutationLog).where(
            StateMutationLog.work_node_id.in_(auth_ids),
            StateMutationLog.approval_status == "pending_approval",
        )
    )
    orphan_muts = [m for m in mut_res.scalars().all() if m.id not in grouped_mut_ids]

    task_res = await db.execute(
        select(ExecutionTask.id).where(
            ExecutionTask.work_node_id.in_(auth_ids),
            ExecutionTask.status == "awaiting_approval",
        )
    )
    awaiting_tasks = list(task_res.scalars().all())
    return len(open_events) + len(orphan_muts) + len(awaiting_tasks)


async def sync_parent_proposal_event_status(
    db: AsyncSession, mutation: StateMutationLog
) -> None:
    """Resolve parent StreamEvent when all linked mutations have been handled."""
    ev_res = await db.execute(
        select(StreamEvent).where(
            StreamEvent.work_node_id == mutation.work_node_id,
            StreamEvent.event_type == "agent_proposal",
            StreamEvent.attention_status == "open",
        )
    )
    for ev in ev_res.scalars().all():
        mids = (ev.metadata_json or {}).get("mutation_ids") or []
        if mutation.id in mids:
            rem_res = await db.execute(
                select(StateMutationLog.id).where(
                    StateMutationLog.id.in_(mids),
                    StateMutationLog.approval_status == "pending_approval",
                )
            )
            if not rem_res.scalars().all():
                ev.attention_status = "resolved"


async def apply_mutation_to_graph(
    db: AsyncSession,
    mutation: StateMutationLog,
    node: WorkNode,
    reviewer_id: str,
    edited_after_state: dict[str, Any] | None = None,
    review_note: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    addition = ""
    if review_note:
        reviewer = await db.get(Participant, reviewer_id)
        addition = f"{reviewer.name if reviewer else 'Reviewer'} added: {' '.join(review_note.split())}"
    final_after = dict(mutation.after_state or {})
    if edited_after_state:
        final_after.update(edited_after_state)

    if mutation.target_type == "living_spec":
        new_spec = str(final_after.get("living_spec") or node.living_spec)
        base_spec = (mutation.before_state or {}).get("living_spec")
        if isinstance(base_spec, str) and base_spec != node.living_spec:
            # The spec moved on since this was proposed (e.g. another approval):
            # replay this proposal's edits on top instead of overwriting them.
            merged = merge_spec_change(base_spec, new_spec, node.living_spec)
            if merged is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "The Living Spec changed since this proposal was made and the edits overlap. "
                        "Steer or reject it and propose again."
                    ),
                )
            new_spec = merged
        if addition:
            new_spec = add_reviewer_note(node.living_spec, new_spec, addition)
        new_summary = str(final_after.get("state_summary") or node.state_summary)
        mutation.before_state = {
            "living_spec": node.living_spec,
            "spec_version": node.spec_version,
        }
        mutation.after_state = {
            "living_spec": new_spec,
            "state_summary": new_summary,
            "spec_version": node.spec_version + 1,
        }
        mutation.diff_unified = generate_unified_diff(node.living_spec, new_spec)
        node.living_spec = new_spec
        node.state_summary = new_summary
        node.spec_version += 1
        node.embedding = compute_embedding(f"{node.title}\n{new_summary}\n{new_spec}")
        node.updated_at = now

    elif mutation.target_type == "execution_task":
        t_res = await db.execute(
            select(ExecutionTask).where(ExecutionTask.id == mutation.target_id)
        )
        task = t_res.scalar_one_or_none()
        if task is not None:
            if edited_after_state:
                if "title" in edited_after_state:
                    task.title = str(edited_after_state["title"])
                if "description" in edited_after_state:
                    task.description = str(edited_after_state["description"])
                if "assignee_id" in edited_after_state:
                    assignee_id = edited_after_state["assignee_id"] or None
                    if assignee_id and assignee_id != task.assignee_id:
                        person = await db.get(Participant, str(assignee_id))
                        if person is None or person.workspace_id != node.workspace_id or not person.is_active:
                            raise HTTPException(
                                status_code=400, detail="The assignee is not an active member of this workspace"
                            )
                    task.assignee_id = assignee_id
            if addition:
                task.description = f"{task.description or ''}\n\n{addition}".strip()
            task.status = "awaiting_approval" if task.approval_required else "todo"
            task.updated_at = now
            if not task.approval_required:
                task.approved_by_id = reviewer_id
                task.approved_at = now

    mutation.approval_status = "approved"
    mutation.reviewed_by_id = reviewer_id
    mutation.reviewed_at = now
    if review_note:
        mutation.review_note = review_note

    await db.flush()
    await sync_parent_proposal_event_status(db, mutation)
