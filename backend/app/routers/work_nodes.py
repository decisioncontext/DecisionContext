from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.worker_agent import draft_node_spec
from app.core.wording import first_sentence, opening_summary, shorten
from app.core.catch_up import changes_since_view_counts
from app.core.diffing import generate_unified_diff, merge_spec_change
from app.core.embeddings import compute_embedding
from app.core.rbac import can_access_node, require_human_actor
from app.core.realtime import realtime_manager
from app.database import get_db
from app.models import (
    Attachment,
    ExecutionTask,
    ExternalBridgeMessage,
    LiveRoomSession,
    NodeEdge,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    new_id,
)
from app.routers.focus_feed import build_focus_items
from app.routers.helpers import (
    build_node_summaries,
    build_node_summary,
    get_authorized_node,
    lock_node,
    get_current_actor,
    get_workspace_integrations,
)
from app.schemas import (
    AttachmentOut,
    ExecutionTaskOut,
    LiveRoomSessionOut,
    NodeEdgeCreateIn,
    NodeEdgeOut,
    SpecDraftIn,
    StateMutationLogOut,
    StreamEventOut,
    WorkNodeCreateIn,
    WorkNodeDetailOut,
    WorkNodeLiveOut,
    WorkNodeOut,
    WorkNodePatchIn,
    WorkNodeSummaryOut,
)

router = APIRouter(prefix="/api/nodes", tags=["work_nodes"])


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:80] or "work-node"


@router.get("", response_model=list[WorkNodeSummaryOut])
async def list_work_nodes(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(
        select(WorkNode)
        .where(WorkNode.workspace_id == actor.workspace_id)
        .order_by(WorkNode.created_at.asc())
    )
    nodes = [n for n in res.scalars().all() if can_access_node(actor, n)[0]]
    return await build_node_summaries(db, nodes)


@router.post("", response_model=WorkNodeOut, status_code=status.HTTP_201_CREATED)
async def create_work_node(
    body: WorkNodeCreateIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    if body.parent_id:
        await get_authorized_node(db, actor, body.parent_id)

    node_id = new_id("wn")
    spec = body.living_spec.strip() or (
        f"# {body.title}\n\n## Overview\nCreated by {actor.name}.\n\n"
        "## Decisions & Updates\n- Project created.\n"
    )
    policy = (
        body.access_policy.model_dump()
        if body.access_policy
        else {
            "min_clearance": 1,
            "allowed_roles": [],
            "required_scopes": [],
            "explicit_allow_ids": [],
            "explicit_deny_ids": [],
        }
    )
    summary = opening_summary(spec, actor.name)

    node = WorkNode(
        id=node_id,
        workspace_id=actor.workspace_id,
        parent_id=body.parent_id,
        node_type=body.node_type,
        title=body.title.strip(),
        slug=_slugify(body.title),
        status="active",
        priority=body.priority,
        owner_id=actor.id,
        access_policy=policy,
        living_spec=spec,
        spec_version=1,
        state_summary=summary,
        key_decisions=[],
        embedding=compute_embedding(f"{body.title}\n{spec}"),
    )
    db.add(node)

    mut = StateMutationLog(
        id=new_id("mut"),
        workspace_id=actor.workspace_id,
        work_node_id=node_id,
        target_type="work_node_meta",
        target_id=node_id,
        mutation_type="node_create",
        actor_id=actor.id,
        title="Created the project",
        rationale="New project",
        before_state={},
        after_state={"title": node.title, "node_type": node.node_type, "spec_version": 1},
        diff_unified=f"+ Project: {node.title}",
        approval_status="auto_applied",
        reviewed_by_id=actor.id,
    )
    db.add(mut)
    await db.commit()
    await db.refresh(node)

    await realtime_manager.broadcast_event(
        "work_node.created",
        {"work_node_id": node.id, "title": node.title},
        work_node=node,
    )
    summary_out = await build_node_summary(db, node)
    return WorkNodeOut(**summary_out.model_dump(), living_spec=node.living_spec)


@router.get("/{node_id}", response_model=WorkNodeDetailOut)
async def get_work_node_detail(
    node_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)

    all_nodes_res = await db.execute(
        select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id)
    )
    auth_ids = {n.id for n in all_nodes_res.scalars().all() if can_access_node(actor, n)[0]}

    edges_res = await db.execute(
        select(NodeEdge).where(
            or_(NodeEdge.source_node_id == node.id, NodeEdge.target_node_id == node.id)
        )
    )
    visible_edges = [
        NodeEdgeOut.model_validate(e)
        for e in edges_res.scalars().all()
        if e.source_node_id in auth_ids and e.target_node_id in auth_ids
    ]

    tasks_res = await db.execute(
        select(ExecutionTask)
        .where(ExecutionTask.work_node_id == node.id)
        .order_by(ExecutionTask.created_at.desc())
    )
    tasks = [ExecutionTaskOut.model_validate(t) for t in tasks_res.scalars().all()]

    events_res = await db.execute(
        select(StreamEvent)
        .where(StreamEvent.work_node_id == node.id)
        .order_by(StreamEvent.created_at.asc())
    )
    events = [StreamEventOut.model_validate(e) for e in events_res.scalars().all()]

    muts_res = await db.execute(
        select(StateMutationLog)
        .where(StateMutationLog.work_node_id == node.id)
        .order_by(StateMutationLog.created_at.desc())
    )
    mutations = [StateMutationLogOut.model_validate(m) for m in muts_res.scalars().all()]

    att_res = await db.execute(
        select(Attachment)
        .where(Attachment.work_node_id == node.id)
        .order_by(Attachment.created_at.desc())
    )
    attachments = [AttachmentOut.model_validate(a) for a in att_res.scalars().all()]

    room_res = await db.execute(
        select(LiveRoomSession)
        .where(LiveRoomSession.work_node_id == node.id, LiveRoomSession.status == "active")
        .order_by(LiveRoomSession.started_at.desc())
        .limit(1)
    )
    room = room_res.scalar_one_or_none()

    summary_out = await build_node_summary(db, node)
    node_out = WorkNodeOut(**summary_out.model_dump(), living_spec=node.living_spec)

    return WorkNodeDetailOut(
        node=node_out,
        edges=visible_edges,
        tasks=tasks,
        stream_events=events,
        mutations=mutations,
        attachments=attachments,
        active_live_room=LiveRoomSessionOut.model_validate(room) if room else None,
    )


@router.get("/{node_id}/live", response_model=WorkNodeLiveOut)
async def get_work_node_live(
    node_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """The parts of one node a client refreshes after a realtime event, so it need not reload the workspace."""
    node = await get_authorized_node(db, actor, node_id)
    summary = await build_node_summary(db, node)
    summary.changes_since_view = (await changes_since_view_counts(db, actor, [node])).get(node.id, 0)
    t_res = await db.execute(
        select(ExecutionTask)
        .where(ExecutionTask.work_node_id == node.id, ExecutionTask.status != "rejected")
        .order_by(ExecutionTask.created_at.desc())
    )
    return WorkNodeLiveOut(
        node=summary,
        tasks=[ExecutionTaskOut.model_validate(t) for t in t_res.scalars().all()],
        focus_items=await build_focus_items(db, [node], actor),
    )


@router.patch("/{node_id}", response_model=WorkNodeOut)
async def patch_work_node(
    node_id: str,
    body: WorkNodePatchIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)
    new_spec = body.living_spec
    if new_spec is not None:
        await lock_node(db, node)
        if body.base_spec is not None and body.base_spec_version != node.spec_version:
            # Someone saved while this person was editing: keep both edits, or say so.
            new_spec = merge_spec_change(body.base_spec, new_spec, node.living_spec)
            if new_spec is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Someone else changed the same lines while you were editing. Your text is not saved yet.",
                )

    if new_spec is not None and new_spec != node.living_spec:
        require_human_actor(actor, "edit a Living Spec directly; use propose_spec_update")
        diff = generate_unified_diff(node.living_spec, new_spec)
        before_spec = node.living_spec
        before_ver = node.spec_version
        node.living_spec = new_spec
        node.spec_version += 1
        node.state_summary = first_sentence(new_spec) or node.state_summary
        node.embedding = compute_embedding(f"{node.title}\n{node.state_summary}\n{node.living_spec}")

        mut = StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="living_spec",
            target_id=node.id,
            mutation_type="spec_patch",
            actor_id=actor.id,
            title="Edited the document",
            rationale=body.rationale,
            before_state={"living_spec": before_spec, "spec_version": before_ver},
            after_state={"living_spec": node.living_spec, "spec_version": node.spec_version},
            diff_unified=diff,
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
        db.add(mut)

    if body.status is not None and body.status != node.status:
        old_status = node.status
        node.status = body.status
        db.add(
            StateMutationLog(
                id=new_id("mut"),
                workspace_id=node.workspace_id,
                work_node_id=node.id,
                target_type="work_node_meta",
                target_id=node.id,
                mutation_type="status_change",
                actor_id=actor.id,
                title=f"Status changed {old_status} -> {body.status}",
                rationale=body.rationale,
                before_state={"status": old_status},
                after_state={"status": body.status},
                diff_unified=f"- status: {old_status}\n+ status: {body.status}",
                approval_status="auto_applied",
                reviewed_by_id=actor.id,
            )
        )

    if body.title is not None:
        node.title = body.title.strip()
    if body.priority is not None:
        node.priority = body.priority
    if body.access_policy is not None:
        require_human_actor(actor, "modify node access policies")
        if actor.id != node.owner_id and actor.role not in {"admin", "owner"} and actor.clearance_level < 4:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only node owner or workspace admin can modify access policy",
            )
        node.access_policy = body.access_policy.model_dump()

    await db.commit()
    await db.refresh(node)

    await realtime_manager.broadcast_event(
        "work_node.updated",
        {"work_node_id": node.id, "spec_version": node.spec_version, "status": node.status},
        work_node=node,
    )
    summary_out = await build_node_summary(db, node)
    return WorkNodeOut(**summary_out.model_dump(), living_spec=node.living_spec)


@router.post("/{node_id}/draft-spec")
async def draft_work_node_spec(
    node_id: str,
    body: SpecDraftIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)
    integ = await get_workspace_integrations(db, node.workspace_id)
    updated_node, used_openrouter = await draft_node_spec(
        db, node=node, brief=body.brief, actor=actor, integrations=integ
    )

    await realtime_manager.broadcast_event(
        "work_node.updated",
        {"work_node_id": node.id, "spec_version": updated_node.spec_version},
        work_node=updated_node,
    )
    summary_out = await build_node_summary(db, updated_node)
    return {
        "node": WorkNodeOut(**summary_out.model_dump(), living_spec=updated_node.living_spec),
        "used_openrouter": used_openrouter,
    }


@router.post("/{node_id}/mutations/{mutation_id}/restore", response_model=WorkNodeOut)
async def restore_spec_version(
    node_id: str,
    mutation_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "restore Living Spec versions")
    node = await get_authorized_node(db, actor, node_id)
    res = await db.execute(
        select(StateMutationLog).where(
            StateMutationLog.id == mutation_id,
            StateMutationLog.work_node_id == node.id,
        )
    )
    mut = res.scalar_one_or_none()
    if mut is None or mut.target_type != "living_spec":
        raise HTTPException(status_code=404, detail="Spec mutation snapshot not found")

    await lock_node(db, node)
    restored_spec = (
        (mut.after_state or {}).get("living_spec")
        or (mut.before_state or {}).get("living_spec")
    )
    if not restored_spec:
        raise HTTPException(status_code=400, detail="Snapshot has no living_spec content")

    before_spec = node.living_spec
    before_ver = node.spec_version
    node.living_spec = str(restored_spec)
    node.spec_version += 1
    node.state_summary = first_sentence(node.living_spec) or node.state_summary
    node.embedding = compute_embedding(f"{node.title}\n{node.living_spec}")
    node.updated_at = datetime.now(timezone.utc)

    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="living_spec",
            target_id=node.id,
            mutation_type="spec_patch",
            actor_id=actor.id,
            title=shorten(f"Went back to an earlier version: {mut.title}", 235),
            rationale=f"{actor.name} restored it",
            before_state={"living_spec": before_spec, "spec_version": before_ver},
            after_state={"living_spec": node.living_spec, "spec_version": node.spec_version},
            diff_unified=generate_unified_diff(before_spec, node.living_spec),
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    await db.commit()
    await db.refresh(node)

    await realtime_manager.broadcast_event(
        "work_node.updated",
        {"work_node_id": node.id, "spec_version": node.spec_version},
        work_node=node,
    )
    summary_out = await build_node_summary(db, node)
    return WorkNodeOut(**summary_out.model_dump(), living_spec=node.living_spec)


@router.post("/{node_id}/edges", response_model=NodeEdgeOut, status_code=status.HTTP_201_CREATED)
async def create_node_edge(
    node_id: str,
    body: NodeEdgeCreateIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    src = await get_authorized_node(db, actor, node_id)
    tgt = await get_authorized_node(db, actor, body.target_node_id)

    if src.id == tgt.id:
        raise HTTPException(status_code=400, detail="Cannot link a WorkNode to itself")

    edge = NodeEdge(
        id=new_id("edge"),
        workspace_id=actor.workspace_id,
        source_node_id=src.id,
        target_node_id=tgt.id,
        relation_type=body.relation_type,
        created_by_id=actor.id,
    )
    db.add(edge)
    await db.commit()
    await db.refresh(edge)
    return NodeEdgeOut.model_validate(edge)


@router.delete("/{node_id}/edges/{edge_id}")
async def delete_node_edge(
    node_id: str,
    edge_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    await get_authorized_node(db, actor, node_id)

    res = await db.execute(select(NodeEdge).where(NodeEdge.id == edge_id))
    edge = res.scalar_one_or_none()
    if edge is None or (edge.source_node_id != node_id and edge.target_node_id != node_id):
        raise HTTPException(status_code=404, detail="Edge not found on this WorkNode")

    await db.delete(edge)
    await db.commit()
    return {"status": "deleted", "edge_id": edge_id}


@router.delete("/{node_id}")
async def delete_work_node(
    node_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)
    require_human_actor(actor, "delete WorkNodes")
    if actor.id != node.owner_id and actor.role not in {"admin", "owner"} and actor.clearance_level < 3:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient privileges to delete this WorkNode",
        )

    att_res = await db.execute(select(Attachment).where(Attachment.work_node_id == node.id))
    for att in att_res.scalars().all():
        Path(att.storage_path).unlink(missing_ok=True)

    await db.execute(
        update(WorkNode).where(WorkNode.parent_id == node.id).values(parent_id=None)
    )
    await db.execute(delete(Attachment).where(Attachment.work_node_id == node.id))
    await db.execute(
        delete(ExternalBridgeMessage).where(ExternalBridgeMessage.routed_work_node_id == node.id)
    )
    await db.execute(delete(StateMutationLog).where(StateMutationLog.work_node_id == node.id))
    await db.execute(delete(ExecutionTask).where(ExecutionTask.work_node_id == node.id))
    await db.execute(delete(LiveRoomSession).where(LiveRoomSession.work_node_id == node.id))
    await db.execute(delete(StreamEvent).where(StreamEvent.work_node_id == node.id))
    await db.execute(
        delete(NodeEdge).where(
            or_(NodeEdge.source_node_id == node.id, NodeEdge.target_node_id == node.id)
        )
    )
    await realtime_manager.broadcast_event(
        "work_node.deleted",
        {"work_node_id": node_id},
        work_node=node,
    )
    await db.delete(node)
    await db.commit()
    return {"status": "deleted", "work_node_id": node_id}
