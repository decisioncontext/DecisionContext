from __future__ import annotations

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.worker_agent import execute_worker_task
from app.core.rbac import can_access_node, is_device_agent_actor, require_human_actor
from app.core.realtime import realtime_manager
from app.database import get_db
from app.models import ExecutionTask, Participant, StateMutationLog, WorkNode, new_id
from app.routers.helpers import (
    get_authorized_node,
    get_current_actor,
    get_workspace_integrations,
)
from app.schemas import ExecutionTaskOut, StreamEventOut, TaskCreateIn, TaskGateApproveIn, TaskPatchIn

router = APIRouter(prefix="/api", tags=["tasks"])


@router.get("/tasks", response_model=list[ExecutionTaskOut])
async def list_workspace_tasks(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    nodes_res = await db.execute(
        select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id)
    )
    auth_ids = {n.id for n in nodes_res.scalars().all() if can_access_node(actor, n)[0]}
    if not auth_ids:
        return []
    t_res = await db.execute(
        select(ExecutionTask)
        .where(
            ExecutionTask.work_node_id.in_(auth_ids),
            ExecutionTask.status != "rejected",
        )
        .order_by(ExecutionTask.created_at.desc())
    )
    return [ExecutionTaskOut.model_validate(t) for t in t_res.scalars().all()]


def _require_gate_approver(actor: Participant) -> None:
    if (
        actor.clearance_level < 3
        and actor.role not in {"admin", "owner"}
        and "approve_high_risk" not in (actor.capabilities or [])
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="L3+ clearance, admin role, or approve_high_risk capability required to clear approval gate",
        )


async def _check_assignee(db: AsyncSession, workspace_id: str, assignee_id: str | None) -> None:
    if not assignee_id:
        return
    person = await db.get(Participant, assignee_id)
    if person is None or person.workspace_id != workspace_id or not person.is_active:
        raise HTTPException(status_code=400, detail="The assignee is not an active member of this workspace")


@router.post("/nodes/{node_id}/tasks", response_model=ExecutionTaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(
    node_id: str,
    body: TaskCreateIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)
    await _check_assignee(db, node.workspace_id, body.assignee_id)

    if body.dependencies:
        known = await db.execute(
            select(ExecutionTask.id).where(
                ExecutionTask.id.in_(body.dependencies), ExecutionTask.work_node_id == node.id
            )
        )
        if set(body.dependencies) - set(known.scalars().all()):
            raise HTTPException(status_code=400, detail="A task can only depend on tasks in the same project")

    task_id = new_id("task")
    # Agents cannot opt a high-risk task out of the human gate (same rule as MCP).
    approval_required = body.approval_required or (
        body.risk_level == "high" and is_device_agent_actor(actor)
    )
    initial_status = "awaiting_approval" if approval_required else "todo"
    task = ExecutionTask(
        id=task_id,
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        title=body.title.strip(),
        description=body.description.strip(),
        assignee_id=body.assignee_id,
        status=initial_status,
        priority=body.priority,
        dependencies=body.dependencies,
        approval_required=approval_required,
        risk_level=body.risk_level,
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
            title=f"Created task: {task.title[:160]}",
            rationale="Direct task creation in WorkNode execution graph",
            before_state={},
            after_state={"title": task.title, "assignee_id": task.assignee_id, "status": initial_status},
            diff_unified=f"+ Task: {task.title}",
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    await db.commit()
    await db.refresh(task)

    await realtime_manager.broadcast_event(
        "task.created",
        {"work_node_id": node.id, "task_id": task.id},
        work_node=node,
    )
    return ExecutionTaskOut.model_validate(task)


@router.patch("/tasks/{task_id}", response_model=ExecutionTaskOut)
async def patch_task(
    task_id: str,
    body: TaskPatchIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ExecutionTask).where(ExecutionTask.id == task_id))
    task = res.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="ExecutionTask not found")
    node = await get_authorized_node(db, actor, task.work_node_id)

    if is_device_agent_actor(actor) and (
        task.approval_required or body.approval_required is not None or body.risk_level is not None
    ):
        require_human_actor(actor, "change approval-gated tasks or approval settings")

    loosens_gate = (task.approval_required and body.approval_required is False) or (
        task.risk_level == "high" and body.risk_level not in {None, "high"}
    )
    if loosens_gate and not task.approved_at:
        _require_gate_approver(actor)  # otherwise anyone could skip the approval by switching it off

    before = {"status": task.status, "assignee_id": task.assignee_id, "title": task.title}
    if body.title is not None:
        task.title = body.title.strip()
    if body.description is not None:
        task.description = body.description
    if body.assignee_id is not None:
        if body.assignee_id != task.assignee_id:
            await _check_assignee(db, node.workspace_id, body.assignee_id)
        task.assignee_id = body.assignee_id or None
    if body.status is not None:
        if task.approval_required and body.status in {"in_progress", "done"} and not task.approved_at:
            raise HTTPException(
                status_code=400,
                detail="High-risk task requires approval gate sign-off before execution",
            )
        task.status = body.status
    if body.priority is not None:
        task.priority = body.priority
    if body.approval_required is not None:
        task.approval_required = body.approval_required
    if body.risk_level is not None:
        task.risk_level = body.risk_level
    if body.due_date is not None:
        task.due_date = body.due_date

    after = {"status": task.status, "assignee_id": task.assignee_id, "title": task.title}
    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="execution_task",
            target_id=task.id,
            mutation_type="task_update",
            actor_id=actor.id,
            title=f"Updated task '{task.title[:100]}' ({before['status']} -> {after['status']})",
            rationale="Execution graph task state transition",
            before_state=before,
            after_state=after,
            diff_unified=f"- {before}\n+ {after}",
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    await db.commit()
    await db.refresh(task)

    await realtime_manager.broadcast_event(
        "task.updated",
        {"work_node_id": node.id, "task_id": task.id, "status": task.status},
        work_node=node,
    )
    return ExecutionTaskOut.model_validate(task)


@router.post("/tasks/{task_id}/approve", response_model=ExecutionTaskOut)
async def approve_task_gate(
    task_id: str,
    body: TaskGateApproveIn | None = None,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ExecutionTask).where(ExecutionTask.id == task_id))
    task = res.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="ExecutionTask not found")
    node = await get_authorized_node(db, actor, task.work_node_id)

    if task.risk_level == "high" or task.approval_required:
        require_human_actor(actor, "clear task approval gates")
        _require_gate_approver(actor)

    now = datetime.now(timezone.utc)
    prev_status = task.status
    task.approved_by_id = actor.id
    task.approved_at = now
    task.status = "in_progress"
    task.updated_at = now
    note = body.review_note if body else None
    if note:
        task.description = f"{task.description or ''}\n\n{actor.name} added: {' '.join(note.split())}".strip()

    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="execution_task",
            target_id=task.id,
            review_note=note,
            mutation_type="task_approve",
            actor_id=actor.id,
            title=f"Approved high-risk gate: {task.title[:140]}",
            rationale=f"Approved by {actor.name} ({actor.role}, L{actor.clearance_level})",
            before_state={"status": prev_status, "approved_by_id": None},
            after_state={"status": "in_progress", "approved_by_id": actor.id},
            diff_unified=f"- status: {prev_status}\n+ status: in_progress (approved by @{actor.handle})",
            approval_status="approved",
            reviewed_by_id=actor.id,
            reviewed_at=now,
        )
    )
    await db.commit()
    await db.refresh(task)

    await realtime_manager.broadcast_event(
        "task.approved",
        {"work_node_id": node.id, "task_id": task.id},
        work_node=node,
    )
    return ExecutionTaskOut.model_validate(task)


@router.post("/tasks/{task_id}/run-agent")
async def run_task_with_ai_agent(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ExecutionTask).where(ExecutionTask.id == task_id))
    task = res.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="ExecutionTask not found")
    node = await get_authorized_node(db, actor, task.work_node_id)
    if (task.approval_required and not task.approved_at) or task.status == "awaiting_approval":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="High-risk task requires human approval gate sign-off before execution",
        )
    integ = await get_workspace_integrations(db, node.workspace_id)

    updated_task, ev, used_openrouter, err_note = await execute_worker_task(
        db, task=task, node=node, actor=actor, integrations=integ
    )

    await realtime_manager.broadcast_event(
        "task.executed",
        {"work_node_id": node.id, "task_id": task.id, "status": updated_task.status},
        work_node=node,
    )
    return {
        "task": ExecutionTaskOut.model_validate(updated_task),
        "stream_event": StreamEventOut.model_validate(ev),
        "used_openrouter": used_openrouter,
        "error": err_note,
    }


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(ExecutionTask).where(ExecutionTask.id == task_id))
    task = res.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="ExecutionTask not found")
    node = await get_authorized_node(db, actor, task.work_node_id)

    if task.approval_required:
        require_human_actor(actor, "delete approval-gated tasks")

    title = task.title
    await db.delete(task)
    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="execution_task",
            target_id=task_id,
            mutation_type="task_update",
            actor_id=actor.id,
            title=f"Removed task '{title[:120]}'",
            rationale="Deleted from execution graph",
            before_state={"task_id": task_id, "title": title},
            after_state={},
            diff_unified=f"- Task: {title}",
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    await db.commit()

    await realtime_manager.broadcast_event(
        "task.deleted",
        {"work_node_id": node.id, "task_id": task_id},
        work_node=node,
    )
    return {"status": "deleted", "task_id": task_id}
