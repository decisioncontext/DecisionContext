from __future__ import annotations

import re
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cues import has_term, named_person, sounds_like_work
from app.core.wording import shorten
from app.agents.llm_provider import openrouter_client
from app.agents.tools import CORE_AGENT_TOOLS
from app.models import ExecutionTask, Participant, StateMutationLog, StreamEvent, WorkNode, new_id

HIGH_RISK_TERMS = (
    "production",
    "prod",
    "deploy",
    "canary",
    "rollback",
    "sla",
    "legal",
    "contract",
    "soc2",
    "security",
    "failover",
    "hotfix",
    "pricing",
    "cutover",
    "delete",
)


def _choose_assignee_and_risk(text: str, default_owner: str | None = None) -> tuple[str, str, bool]:
    is_high_risk = has_term(text, HIGH_RISK_TERMS)

    # The user-... ids exist only in the sample workspace; elsewhere the project's owner gets the task.
    if has_term(text, ("design", "ui", "ux", "figma", "dashboard", "panel", "visual")):
        assignee = "user-elena"
    elif has_term(text, ("legal", "sla", "contract", "customer", "approve", "sign-off", "pricing", "exec")):
        assignee = "user-maya"
    elif has_term(text, ("deploy", "canary", "rollout", "architecture", "security", "audit", "hotfix", "review")):
        assignee = "user-marcus"
    elif has_term(text, ("implement", "benchmark", "code", "script", "websocket", "webtransport", "circuit breaker", "buffer",
                         "telemetry", "rate limit", "rate limiter", "redis", "cache", "sdk", "pr", "unit test", "load test")):
        assignee = "agent-atlas"
    else:
        assignee = default_owner or "agent-atlas"

    risk_level = "high" if is_high_risk else ("medium" if assignee == "agent-atlas" else "low")
    return assignee, risk_level, is_high_risk


def _derive_local_tasks(node: WorkNode, trigger_text: str) -> list[dict[str, Any]]:
    lower = trigger_text.lower()
    tasks: list[dict[str, Any]] = []

    cleaned = re.sub(r"@(agent|synthesizer|planner|atlas|guardrail)\b", "", trigger_text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .:-")

    needs_check = bool(re.search(r"\d+\s*ms|slo\b|ttft|99\.\d+%", lower))
    if not sounds_like_work(cleaned) and not needs_check:
        return []

    # Split multi-part directives by "and" or ";" if clearly two distinct actions
    segments = [s.strip() for s in re.split(r";|\band\s+(?=(?:add|implement|benchmark|update|deploy|create|verify|test|ship|run))", cleaned, flags=re.IGNORECASE) if len(s.strip()) > 8]
    if not segments:
        segments = [cleaned] if cleaned else []

    for seg in segments[:2]:
        assignee, risk_level, approval_req = _choose_assignee_and_risk(seg, node.owner_id)
        # "We decided to add X" is a decision; the task is "Add X".
        action = re.sub(
            r"^(?:we|i)\s+(?:have\s+)?(?:decided|agreed|need|want|have|must|should)\s+(?:to\s+)?|^let['’]?s\s+",
            "",
            seg.strip(),
            flags=re.IGNORECASE,
        )
        title = shorten(action if len(action.split()) > 2 else seg.strip(), 110)
        if title:
            title = title[0].upper() + title[1:]
        else:
            title = f"Follow up on {node.title}"

        tasks.append(
            {
                "title": title,
                "description": f"From the conversation in {node.title}: {seg}",
                "assignee_id": assignee,
                "priority": "p0" if risk_level == "high" else "p1",
                "risk_level": risk_level,
                "approval_required": approval_req,
            }
        )

    # Always add a benchmark/verification follow-up if latency/SLO was tightened
    if needs_check and len(tasks) < 2:
        tasks.append(
            {
                "title": f"Verify SLO telemetry against updated target on {node.title}",
                "description": "Run a load test and check that the numbers meet the new target in the document.",
                "assignee_id": "agent-atlas",
                "priority": "p1",
                "risk_level": "medium",
                "approval_required": False,
            }
        )

    return tasks


async def run_execution_planner(
    db: AsyncSession,
    node: WorkNode,
    trigger_text: str,
    source_event_id: str | None = None,
    source_live_room_id: str | None = None,
    integrations: dict[str, Any] | None = None,
) -> tuple[list[ExecutionTask], list[StateMutationLog]]:
    integ = integrations or {}
    part_res = await db.execute(
        select(Participant).where(
            Participant.workspace_id == node.workspace_id, Participant.is_active.is_(True)
        )
    )
    ws_parts = list(part_res.scalars().all())
    by_handle = {p.handle: p.id for p in ws_parts}

    tool_def = next(t for t in CORE_AGENT_TOOLS if t.name == "propose_execution_tasks")
    llm_args = await openrouter_client.invoke_tool(
        system_prompt=(
            "You are DecisionContext's Execution Planner Agent. Break requirements into 1-2 concrete ExecutionTasks. "
            "Return an empty list when the message only records a decision and leaves nothing to do. "
            "Assign the person the message names. "
            f"Valid participant handles/IDs in workspace: {', '.join(f'@{h} ({pid})' for h, pid in by_handle.items())}. "
            "Flag production/SLA/security tasks approval_required=true."
        ),
        user_prompt=f"WorkNode: {node.title}\nTrigger:\n{trigger_text}",
        tool=tool_def,
        connection=openrouter_client.connection(integ),
    )

    answered = (llm_args or {}).get("tasks")
    if isinstance(answered, list):
        task_specs = answered
    else:
        task_specs = _derive_local_tasks(node, trigger_text)
        speaker = await db.scalar(select(StreamEvent.author_id).where(StreamEvent.id == source_event_id))
        task_specs = [{**spec, "said": trigger_text, "speaker_id": speaker} for spec in task_specs]

    return await create_planned_tasks(
        db,
        node=node,
        task_specs=task_specs,
        source_event_id=source_event_id,
        source_live_room_id=source_live_room_id,
    )


async def create_planned_tasks(
    db: AsyncSession,
    node: WorkNode,
    task_specs: list[dict[str, Any]],
    source_event_id: str | None = None,
    source_live_room_id: str | None = None,
) -> tuple[list[ExecutionTask], list[StateMutationLog]]:
    """Create up to 3 proposed tasks (each with a pending mutation). No LLM call."""
    part_res = await db.execute(
        select(Participant).where(
            Participant.workspace_id == node.workspace_id, Participant.is_active.is_(True)
        )
    )
    ws_parts = list(part_res.scalars().all())
    by_handle = {p.handle: p.id for p in ws_parts}
    planner_id = by_handle.get("planner") or "agent-planner"
    valid_ids = {p.id for p in ws_parts}

    created_tasks: list[ExecutionTask] = []
    created_mutations: list[StateMutationLog] = []

    fallback_id = node.owner_id or by_handle.get("atlas") or next(iter(valid_ids), None)
    people = [(p.id, p.handle, p.name) for p in ws_parts if p.kind == "human"]
    for item in task_specs[:3]:
        task_id = new_id("task")
        mut_id = new_id("mut")
        raw_assignee = str(item.get("assignee_id") or "")
        # Without AI, the person comes from the words: this task's first, then the whole message.
        who = item.get("said") and (
            named_person(str(item["title"]), people, item.get("speaker_id"))
            or named_person(str(item["said"]), people, item.get("speaker_id"))
        )
        if who:
            assignee_id = who
        elif raw_assignee in valid_ids:
            assignee_id = raw_assignee
        else:
            # Map legacy/sample handle names to this workspace's participants
            handle_guess = raw_assignee.replace("user-", "").replace("agent-", "")
            assignee_id = by_handle.get(handle_guess) or fallback_id
        risk_level = str(item.get("risk_level") or "low")
        if risk_level not in {"low", "medium", "high"}:
            risk_level = "medium"
        approval_req = bool(item.get("approval_required", risk_level == "high"))
        # Models answer "high" or "P1" as often as "p1".
        said = str(item.get("priority") or "").strip().lower()
        said = {"critical": "p0", "urgent": "p0", "high": "p1", "medium": "p2", "low": "p3"}.get(said, said)
        priority = said if said in {"p0", "p1", "p2", "p3"} else ("p0" if risk_level == "high" else "p1")
        title = str(item.get("title") or "Follow-up execution task")[:230]
        # Models write "Trigger: <UNKNOWN>." where they have nothing to say.
        description = re.sub(r"[^.\n]*<UNKNOWN>[^.\n]*\.?[ ]*", "", str(item.get("description") or "")).strip()

        task = ExecutionTask(
            id=task_id,
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            title=title,
            description=description,
            assignee_id=assignee_id,
            status="proposed",
            priority=priority,
            dependencies=[],
            approval_required=approval_req,
            risk_level=risk_level,
            source_event_id=source_event_id,
            source_mutation_id=mut_id,
            created_by_id=planner_id,
        )
        db.add(task)

        assignee_name = await db.scalar(select(Participant.name).where(Participant.id == assignee_id))
        assignee_label = f"for {assignee_name}" if assignee_name else "nobody assigned yet"
        risk_prefix = "[HIGH RISK] " if risk_level == "high" else ""
        mut = StateMutationLog(
            id=mut_id,
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="execution_task",
            target_id=task_id,
            mutation_type="task_create",
            actor_id=planner_id,
            source_event_id=source_event_id,
            source_live_room_id=source_live_room_id,
            title=f"Add task: {risk_prefix}{title[:180]}",
            rationale="This has to be done to make the change real",
            before_state={},
            after_state={
                "task_id": task_id,
                "title": title,
                "description": description,
                "assignee_id": assignee_id,
                "risk_level": risk_level,
                "approval_required": approval_req,
            },
            diff_unified=f"+ Task: {risk_prefix}{title} ({assignee_label})",
            approval_status="pending_approval",
        )
        db.add(mut)
        created_tasks.append(task)
        created_mutations.append(mut)

    await db.flush()
    return created_tasks, created_mutations
