from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.llm_provider import openrouter_client
from app.core.diffing import generate_unified_diff
from app.core.embeddings import compute_embedding
from app.core.wording import first_sentence, shorten
from app.models import (
    Attachment,
    ExecutionTask,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    new_id,
)


async def _find_agent_id(db: AsyncSession, workspace_id: str, handle: str) -> str | None:
    res = await db.execute(
        select(Participant.id).where(
            Participant.workspace_id == workspace_id,
            Participant.kind == "agent",
            Participant.handle == handle,
        )
    )
    found = res.scalar_one_or_none()
    if found:
        return found
    any_agent = await db.execute(
        select(Participant.id)
        .where(Participant.workspace_id == workspace_id, Participant.kind == "agent")
        .limit(1)
    )
    return any_agent.scalar_one_or_none()


async def execute_worker_task(
    db: AsyncSession,
    task: ExecutionTask,
    node: WorkNode,
    actor: Participant,
    integrations: dict[str, Any] | None = None,
) -> tuple[ExecutionTask, StreamEvent, bool, str | None]:
    integ = integrations or {}
    att_res = await db.execute(
        select(Attachment)
        .where(Attachment.work_node_id == node.id)
        .order_by(Attachment.created_at.desc())
        .limit(5)
    )
    attachments = list(att_res.scalars().all())
    att_context = "\n".join(
        f"[Attachment: {a.filename}]\n{a.extracted_text[:800]}"
        for a in attachments
        if a.extracted_text.strip()
    )

    system_prompt = (
        "You are Atlas, an autonomous engineering and operations execution agent in DecisionContext. "
        "Produce a crisp, actionable deliverable for the assigned task based strictly on the WorkNode Living Spec, "
        "State Summary, and attached context. Include concrete implementation steps, validation criteria, and "
        "code/config/checklist snippets where relevant."
    )
    user_prompt = (
        f"WorkNode: {node.title} ({node.node_type})\n"
        f"State Summary: {node.state_summary}\n\n"
        f"Living Spec:\n{node.living_spec[:2400]}\n\n"
        + (f"Attached Context:\n{att_context}\n\n" if att_context else "")
        + f"Task Title: {task.title}\n"
        + f"Task Description: {task.description}\n"
        + f"Priority: {task.priority.upper()} | Risk: {task.risk_level}"
    )

    llm_output = await openrouter_client.generate_text(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=0.25,
        max_tokens=900,
        connection=openrouter_client.connection(integ),
    )
    used_openrouter = bool(llm_output)
    err_note = openrouter_client.error_for(openrouter_client.connection(integ)) if not used_openrouter else None

    if not llm_output:
        llm_output = (
            f"### Execution Deliverable: {task.title}\n\n"
            f"**Context Baseline:** {node.state_summary}\n\n"
            f"**Implementation Plan:**\n"
            f"1. Align changes with `{node.title}` (Spec v{node.spec_version}).\n"
            f"2. Implement core deliverable: {task.description or task.title}.\n"
            f"3. Validate telemetry/tests and verify zero regression before sign-off.\n\n"
            + (
                f"**Referenced Attachments:** {', '.join(a.filename for a in attachments)}\n\n"
                if attachments
                else ""
            )
            + ("*Set up an AI provider in Workspace Settings to have this written by a model.*" if not openrouter_client.connection(integ).usable else "")
        ).strip()

    now = datetime.now(timezone.utc)
    prev_status = task.status
    task.agent_output = llm_output
    task.status = "awaiting_approval" if task.approval_required else "done"
    task.updated_at = now

    worker_id = await _find_agent_id(db, node.workspace_id, "atlas") or actor.id

    ev = StreamEvent(
        id=new_id("se"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=worker_id,
        event_type="agent_response",
        content=f"**Completed AI Execution for task `{task.title}`**\n\n{llm_output}",
        summary=f"Agent executed task '{task.title[:100]}' -> {task.status}",
        metadata_json={"task_id": task.id, "used_openrouter": used_openrouter},
        requires_human_attention=task.approval_required,
        attention_status="open" if task.approval_required else "none",
        attention_reason="approval_request" if task.approval_required else None,
    )
    db.add(ev)

    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="execution_task",
            target_id=task.id,
            mutation_type="task_update",
            actor_id=worker_id,
            source_event_id=ev.id,
            title=f"AI executed task '{task.title[:100]}'",
            rationale=f"Triggered by {actor.name}; AI live={used_openrouter}",
            before_state={"status": prev_status},
            after_state={"status": task.status, "has_agent_output": True},
            diff_unified=f"- status: {prev_status}\n+ status: {task.status}\n+ attached AI execution deliverable",
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    await db.commit()
    await db.refresh(task)
    await db.refresh(ev)
    return task, ev, used_openrouter, err_note


async def draft_node_spec(
    db: AsyncSession,
    node: WorkNode,
    brief: str,
    actor: Participant,
    integrations: dict[str, Any] | None = None,
) -> tuple[WorkNode, bool]:
    integ = integrations or {}
    system_prompt = (
        "You are DecisionContext's Context Synthesizer Agent. Draft a crisp, executive-grade markdown Living Specification "
        "with clear sections: # Title, ## Overview, ## Goals & Requirements, ## Architecture / Plan, ## Risks & Open Questions."
    )
    user_prompt = (
        f"WorkNode Title: {node.title}\n"
        f"Type: {node.node_type}\n"
        f"Existing Spec:\n{node.living_spec}\n\n"
        f"User Brief:\n{brief.strip()}"
    )

    drafted = await openrouter_client.generate_text(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=0.25,
        max_tokens=1100,
        connection=openrouter_client.connection(integ),
    )
    used_openrouter = bool(drafted)

    if not drafted:
        drafted = (
            f"# {node.title}\n\n"
            f"## Overview\n{brief.strip()}\n\n"
            f"## Goals & Requirements\n"
            f"- Deliver measurable outcomes aligned with `{node.title}`\n"
            f"- Maintain full auditability and clear human/agent ownership\n\n"
            f"## Execution Plan\n"
            f"- Phase 1: Technical alignment & baseline validation\n"
            f"- Phase 2: Implementation & telemetry verification\n"
            f"- Phase 3: Rollout & stakeholder sign-off\n"
        )

    before_spec = node.living_spec
    before_ver = node.spec_version
    node.living_spec = drafted
    node.spec_version += 1
    node.state_summary = first_sentence(drafted) or shorten(brief.strip(), 300)
    node.embedding = compute_embedding(f"{node.title}\n{node.state_summary}\n{drafted}")
    node.updated_at = datetime.now(timezone.utc)

    synth_id = await _find_agent_id(db, node.workspace_id, "synthesizer") or actor.id
    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="living_spec",
            target_id=node.id,
            mutation_type="spec_patch",
            actor_id=synth_id,
            title="AI drafted the document",
            rationale=f"Drafted from brief by {actor.name}: {brief.strip()[:120]}",
            before_state={"living_spec": before_spec, "spec_version": before_ver},
            after_state={"living_spec": drafted, "spec_version": node.spec_version},
            diff_unified=generate_unified_diff(before_spec, drafted),
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    await db.commit()
    await db.refresh(node)
    return node, used_openrouter
