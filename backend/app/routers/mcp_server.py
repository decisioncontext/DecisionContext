from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.guardrail import run_guardrail_query
from app.config import get_settings
from app.core.agent_view import event_text, outside_event_ids, shown_mutations, shown_tasks
from app.core.auth import ACCESS_COOKIE_NAME, hash_token
from app.core.catch_up import build_catch_up, get_last_view, mark_node_seen
from app.core.decision_capture import record_decisions
from app.core.diffing import generate_unified_diff
from app.core.rate_limit import check_rate_limit
from app.core.rbac import (
    can_access_node,
    filter_accessible_nodes,
    is_device_agent_actor,
    resolve_actor,
)
from app.core.realtime import realtime_manager
from app.core.requests import client_ip, is_trusted_origin
from app.database import get_db
from app.models import (
    ExecutionTask,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    Workspace,
    new_id,
)
from app.routers.helpers import build_node_summaries, build_node_summary, count_focus_items, get_authorized_node

router = APIRouter(tags=["mcp-server"])

SUPPORTED_PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
LATEST_PROTOCOL_VERSION = "2025-11-25"

_READ_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_WRITE_ANNOTATIONS = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": False,
}

MCP_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "get_workspace_overview",
        "description": (
            "Return workspace metadata, caller identity/clearance/scopes, "
            "accessible WorkNode count, and open Focus Feed queue count."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": _READ_ANNOTATIONS,
    },
    {
        "name": "list_accessible_nodes",
        "description": "List WorkNodes in the workspace accessible under the caller's Zero-Trust RBAC policy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "Optional status filter (e.g. active, blocked, done)."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 30},
            },
        },
        "annotations": _READ_ANNOTATIONS,
    },
    {
        "name": "get_node_context",
        "description": (
            "Fetch full Living Spec, compressed state_summary, tasks, recent stream events, "
            "and decision provenance history (rationales + diffs) for one WorkNode."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "ID of the WorkNode to inspect."},
                "include_stream": {"type": "boolean", "default": True},
                "include_tasks": {"type": "boolean", "default": True},
                "include_mutations": {"type": "boolean", "default": True},
            },
            "required": ["node_id"],
        },
        "annotations": _READ_ANNOTATIONS,
    },
    {
        "name": "get_decision_history",
        "description": (
            "Fetch chronological decision and spec-mutation provenance (rationales, unified diffs, "
            "approval status, reviewers, and originating events/rooms) for one WorkNode."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "ID of the WorkNode to inspect."},
                "approval_status": {
                    "type": "string",
                    "enum": ["all", "approved", "rejected", "pending_approval", "auto_applied"],
                    "default": "all",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "required": ["node_id"],
        },
        "annotations": _READ_ANNOTATIONS,
    },
    {
        "name": "get_node_catch_up",
        "description": (
            "Return a deterministic, zero-LLM catch-up brief of approved spec diffs, decisions, "
            "tasks, meetings, emails, and discussion on a WorkNode since your last check."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "ID of the WorkNode to inspect."},
                "since": {"type": "string", "description": "Optional ISO-8601 UTC timestamp cutoff."},
                "mark_seen": {"type": "boolean", "default": False},
            },
            "required": ["node_id"],
        },
        "annotations": _READ_ANNOTATIONS,
    },
    {
        "name": "search_work_graph",
        "description": (
            "Run Zero-Trust provenance-backed retrieval across accessible WorkNodes, "
            "including Living Specs, decision rationales, tasks, and stream events."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Question or search topic."},
                "work_node_id": {"type": "string", "description": "Optional WorkNode ID to scope retrieval."},
            },
            "required": ["query"],
        },
        "annotations": _READ_ANNOTATIONS,
    },
    {
        "name": "post_node_stream_event",
        "description": "Post a message or status update into a WorkNode stream anchored to the graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "content": {"type": "string"},
                "event_type": {
                    "type": "string",
                    "enum": ["message", "agent_note", "decision"],
                    "default": "message",
                },
                "requires_human_attention": {"type": "boolean", "default": False},
            },
            "required": ["node_id", "content"],
        },
        "annotations": _WRITE_ANNOTATIONS,
    },
    {
        "name": "create_execution_task",
        "description": "Create a new ExecutionTask anchored to an accessible WorkNode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string", "default": ""},
                "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"], "default": "P1"},
                "assignee_id": {"type": "string"},
                "dependencies": {"type": "array", "items": {"type": "string"}, "default": []},
                "risk_level": {"type": "string", "enum": ["low", "medium", "high"], "default": "low"},
            },
            "required": ["node_id", "title"],
        },
        "annotations": _WRITE_ANNOTATIONS,
    },
    {
        "name": "update_execution_task",
        "description": "Update an existing ExecutionTask (agents cannot bypass human approval gates).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "status": {"type": "string", "enum": ["todo", "in_progress", "blocked", "done"]},
                "description": {"type": "string"},
                "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
                "assignee_id": {"type": "string"},
            },
            "required": ["task_id"],
        },
        "annotations": _WRITE_ANNOTATIONS,
    },
    {
        "name": "propose_spec_update",
        "description": (
            "Submit an approval-gated Living Spec update proposal to Focus Feed instead of overwriting state unreviewed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "proposed_spec": {"type": "string"},
                "title": {"type": "string", "default": "Update the document"},
                "rationale": {"type": "string", "default": "Proposed by local device agent via MCP"},
                "updated_summary": {"type": "string"},
            },
            "required": ["node_id", "proposed_spec"],
        },
        "annotations": _WRITE_ANNOTATIONS,
    },
    {
        "name": "record_decisions",
        "description": (
            "Record decisions the person and you settled while working, each with its reason. "
            "They wait for a person's approval before they enter the project document. "
            "Repeats are ignored. Never include code, secrets or personal data."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "decisions": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 5,
                    "items": {
                        "type": "object",
                        "properties": {
                            "decision": {"type": "string", "description": "What was decided, in one sentence."},
                            "reason": {"type": "string", "description": "Why, in one sentence."},
                        },
                        "required": ["decision"],
                    },
                },
                "session_id": {"type": "string"},
            },
            "required": ["node_id", "decisions"],
        },
        "annotations": {**_WRITE_ANNOTATIONS, "idempotentHint": True},
    },
]


def _jsonrpc_ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _tool_result(data: Any, *, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(data, default=str, indent=2)}],
        "structuredContent": data if isinstance(data, dict) else {"result": data},
        "isError": is_error,
    }


def _check_scope(actor: Participant, required_scope: str) -> None:
    if getattr(actor, "_auth_method", None) != "agent_key":
        return
    scopes = set(getattr(actor, "_agent_scopes", None) or actor.scopes or [])
    if required_scope not in scopes:
        raise PermissionError(f"Agent API key missing required '{required_scope}' scope")


async def _validate_workspace_assignee(
    db: AsyncSession, workspace_id: str, assignee_id: str
) -> str:
    cleaned = assignee_id.strip()
    if not cleaned:
        raise ValueError("Invalid assignee_id for this workspace")
    res = await db.execute(
        select(Participant.id).where(
            Participant.id == cleaned,
            Participant.workspace_id == workspace_id,
            Participant.is_active.is_(True),
        )
    )
    if res.scalar_one_or_none() is None:
        raise ValueError("Invalid assignee_id for this workspace")
    return cleaned


async def _handle_tool_call(
    db: AsyncSession,
    actor: Participant,
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    if name == "get_workspace_overview":
        _check_scope(actor, "read")
        ws_res = await db.execute(select(Workspace).where(Workspace.id == actor.workspace_id))
        ws = ws_res.scalar_one_or_none()
        nodes_res = await db.execute(select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id))
        accessible = filter_accessible_nodes(actor, list(nodes_res.scalars().all()))
        focus_count = await count_focus_items(db, actor)
        return {
            "workspace_id": actor.workspace_id,
            "workspace_name": ws.name if ws else actor.workspace_id,
            "actor": {
                "id": actor.id,
                "name": actor.name,
                "handle": actor.handle,
                "kind": actor.kind,
                "clearance_level": actor.clearance_level,
                "scopes": list(actor.scopes or []),
                "auth_method": getattr(actor, "_auth_method", "session"),
            },
            "accessible_nodes_count": len(accessible),
            "open_focus_count": focus_count,
        }

    if name == "list_accessible_nodes":
        _check_scope(actor, "read")
        status_filter = args.get("status")
        limit = max(1, min(int(args.get("limit", 30)), 100))
        nodes_res = await db.execute(
            select(WorkNode)
            .where(WorkNode.workspace_id == actor.workspace_id)
            .order_by(WorkNode.updated_at.desc())
        )
        accessible = filter_accessible_nodes(actor, list(nodes_res.scalars().all()))
        if status_filter:
            accessible = [n for n in accessible if n.status == str(status_filter)]
        summaries = [
            s.model_dump(mode="json")
            for s in await build_node_summaries(db, accessible[:limit])
        ]
        return {"nodes": summaries, "count": len(summaries)}

    if name == "get_node_context":
        _check_scope(actor, "read")
        node_id = str(args.get("node_id") or "").strip()
        if not node_id:
            raise ValueError("Missing required parameter: node_id")
        node = await get_authorized_node(db, actor, node_id)
        summary = await build_node_summary(db, node)
        out: dict[str, Any] = {
            "node": {
                **summary.model_dump(mode="json"),
                "living_spec": node.living_spec,
            }
        }
        outside = await outside_event_ids(db, node.id)
        if args.get("include_tasks", True):
            t_res = await db.execute(
                select(ExecutionTask)
                .where(ExecutionTask.work_node_id == node.id)
                .order_by(ExecutionTask.created_at.desc())
                .limit(30)
            )
            out["tasks"] = [
                {
                    "id": t.id,
                    "title": t.title,
                    "description": t.description,
                    "status": t.status,
                    "priority": t.priority,
                    "assignee_id": t.assignee_id,
                    "risk_level": t.risk_level,
                    "approval_required": t.approval_required,
                }
                for t in shown_tasks(list(t_res.scalars().all()), outside)
            ]
        if args.get("include_stream", True):
            s_res = await db.execute(
                select(StreamEvent)
                .where(StreamEvent.work_node_id == node.id)
                .order_by(StreamEvent.created_at.desc())
                .limit(25)
            )
            out["stream_events"] = [
                {
                    "id": ev.id,
                    "author_id": ev.author_id,
                    "event_type": ev.event_type,
                    "content": event_text(ev, outside),
                    "created_at": ev.created_at.isoformat() if ev.created_at else None,
                }
                for ev in reversed(list(s_res.scalars().all()))
            ]
        if args.get("include_mutations", True):
            m_res = await db.execute(
                select(StateMutationLog)
                .where(StateMutationLog.work_node_id == node.id)
                .order_by(StateMutationLog.created_at.desc())
                .limit(20)
            )
            out["mutations"] = [
                {
                    "id": m.id,
                    "title": m.title,
                    "mutation_type": m.mutation_type,
                    "approval_status": m.approval_status,
                    "rationale": m.rationale if m.approval_status == "approved" else None,
                    "diff_unified": m.diff_unified if m.approval_status == "approved" else None,
                    "actor_id": m.actor_id,
                    "reviewed_by_id": m.reviewed_by_id,
                    "review_note": m.review_note,
                    "source_event_id": m.source_event_id,
                    "source_live_room_id": m.source_live_room_id,
                    "created_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in shown_mutations(list(m_res.scalars().all()), outside)
            ]
        return out

    if name == "get_decision_history":
        _check_scope(actor, "read")
        node_id = str(args.get("node_id") or "").strip()
        if not node_id:
            raise ValueError("Missing required parameter: node_id")
        node = await get_authorized_node(db, actor, node_id)
        approval_filter = str(args.get("approval_status") or "all").strip()
        limit = max(1, min(int(args.get("limit", 20)), 50))
        stmt = select(StateMutationLog).where(StateMutationLog.work_node_id == node.id)
        if approval_filter and approval_filter != "all":
            stmt = stmt.where(StateMutationLog.approval_status == approval_filter)
        m_res = await db.execute(stmt.order_by(StateMutationLog.created_at.desc()).limit(limit))
        decisions = [
            {
                "id": m.id,
                "target_type": m.target_type,
                "mutation_type": m.mutation_type,
                "title": m.title,
                "rationale": m.rationale,
                "diff_unified": m.diff_unified,
                "approval_status": m.approval_status,
                "actor_id": m.actor_id,
                "reviewed_by_id": m.reviewed_by_id,
                "reviewed_at": m.reviewed_at.isoformat() if m.reviewed_at else None,
                "review_note": m.review_note,
                "source_event_id": m.source_event_id,
                "source_live_room_id": m.source_live_room_id,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in shown_mutations(list(m_res.scalars().all()), await outside_event_ids(db, node.id))
        ]
        return {"work_node_id": node.id, "title": node.title, "spec_version": node.spec_version, "decisions": decisions}

    if name == "get_node_catch_up":
        _check_scope(actor, "read")
        node_id = str(args.get("node_id") or "").strip()
        if not node_id:
            raise ValueError("Missing required parameter: node_id")
        node = await get_authorized_node(db, actor, node_id)
        raw_since = args.get("since")
        parsed_since: datetime | None = None
        if isinstance(raw_since, str) and raw_since.strip():
            iso_text = raw_since.strip()
            if iso_text.endswith("Z"):
                iso_text = iso_text[:-1] + "+00:00"
            parsed_since = datetime.fromisoformat(iso_text)
            if parsed_since.tzinfo is None:
                parsed_since = parsed_since.replace(tzinfo=timezone.utc)
        effective_since = parsed_since or await get_last_view(db, actor, node.id)
        brief = await build_catch_up(db, actor, node, effective_since)
        if bool(args.get("mark_seen", False)):
            await mark_node_seen(db, actor, node, at=brief.generated_at)
        return brief.model_dump(mode="json")

    if name == "search_work_graph":
        _check_scope(actor, "read")
        query_text = str(args.get("query") or "").strip()
        if not query_text:
            raise ValueError("Missing required parameter: query")
        work_node_id = args.get("work_node_id")
        res = await run_guardrail_query(
            db,
            actor=actor,
            query_text=query_text,
            work_node_id=str(work_node_id) if work_node_id else None,
        )
        return res.model_dump(mode="json")

    if name == "post_node_stream_event":
        _check_scope(actor, "write")
        node_id = str(args.get("node_id") or "").strip()
        content = str(args.get("content") or "").strip()
        if not node_id or not content:
            raise ValueError("Both node_id and content are required")
        node = await get_authorized_node(db, actor, node_id)
        event_type = str(args.get("event_type") or "message")
        if event_type not in {"message", "agent_note", "decision"}:
            event_type = "message"
        requires_human = bool(args.get("requires_human_attention", False))
        ev = StreamEvent(
            id=new_id("se"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            author_id=actor.id,
            event_type=event_type,
            content=content,
            summary=content[:140],
            requires_human_attention=requires_human,
            attention_status="open" if requires_human else "none",
            attention_reason="agent_flag" if requires_human else None,
        )
        db.add(ev)
        await db.commit()
        await db.refresh(ev)
        await realtime_manager.broadcast_event(
            "stream.created",
            {"work_node_id": node.id, "stream_event_id": ev.id},
            work_node=node,
        )
        return {"stream_event_id": ev.id, "work_node_id": node.id, "event_type": ev.event_type}

    if name == "create_execution_task":
        _check_scope(actor, "write")
        node_id = str(args.get("node_id") or "").strip()
        title = str(args.get("title") or "").strip()
        if not node_id or not title:
            raise ValueError("Both node_id and title are required")
        node = await get_authorized_node(db, actor, node_id)
        risk_level = str(args.get("risk_level") or "low")
        if risk_level not in {"low", "medium", "high"}:
            risk_level = "low"
        priority = str(args.get("priority") or "P1")
        if priority not in {"P0", "P1", "P2", "P3"}:
            priority = "P1"
        approval_required = risk_level == "high"
        initial_status = "proposed" if approval_required else "todo"
        raw_assignee = args.get("assignee_id")
        assignee_id = (
            await _validate_workspace_assignee(db, node.workspace_id, str(raw_assignee))
            if raw_assignee
            else actor.id
        )
        task_id = new_id("task")
        task = ExecutionTask(
            id=task_id,
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            title=title[:220],
            description=str(args.get("description") or "").strip(),
            assignee_id=assignee_id,
            status=initial_status,
            priority=priority.lower(),
            dependencies=[str(d) for d in (args.get("dependencies") or [])],
            approval_required=approval_required,
            risk_level=risk_level,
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
                title=f"MCP created task '{task.title}'",
                rationale="Created via local device agent MCP tool",
                before_state={},
                after_state={"title": task.title, "status": initial_status, "risk_level": risk_level},
                diff_unified=f"+ Task: {task.title}",
                approval_status="pending_approval" if approval_required else "auto_applied",
                reviewed_by_id=None if approval_required else actor.id,
            )
        )
        await db.commit()
        await db.refresh(task)
        await realtime_manager.broadcast_event(
            "task.created",
            {"work_node_id": node.id, "task_id": task.id},
            work_node=node,
        )
        return {
            "task_id": task.id,
            "work_node_id": node.id,
            "status": task.status,
            "approval_required": task.approval_required,
        }

    if name == "update_execution_task":
        _check_scope(actor, "write")
        task_id = str(args.get("task_id") or "").strip()
        if not task_id:
            raise ValueError("Missing required parameter: task_id")
        t_res = await db.execute(select(ExecutionTask).where(ExecutionTask.id == task_id))
        task = t_res.scalar_one_or_none()
        if task is None:
            raise HTTPException(status_code=404, detail="ExecutionTask not found")
        node = await get_authorized_node(db, actor, task.work_node_id)
        if is_device_agent_actor(actor) and task.approval_required:
            raise PermissionError("Human approval required before agents can advance an approval-gated task")

        before = {"status": task.status, "priority": task.priority, "assignee_id": task.assignee_id}
        if "status" in args and args["status"]:
            new_st = str(args["status"])
            if new_st not in {"todo", "in_progress", "blocked", "done"}:
                raise ValueError(f"Unsupported task status: {new_st}")
            task.status = new_st
        if "description" in args and args["description"] is not None:
            task.description = str(args["description"]).strip()
        if "priority" in args and args["priority"] in {"P0", "P1", "P2", "P3"}:
            task.priority = str(args["priority"]).lower()
        if "assignee_id" in args:
            raw_assignee = args["assignee_id"]
            if raw_assignee is None or raw_assignee == "":
                task.assignee_id = None
            else:
                task.assignee_id = await _validate_workspace_assignee(
                    db, node.workspace_id, str(raw_assignee)
                )

        db.add(
            StateMutationLog(
                id=new_id("mut"),
                workspace_id=node.workspace_id,
                work_node_id=node.id,
                target_type="execution_task",
                target_id=task.id,
                mutation_type="task_update",
                actor_id=actor.id,
                title=f"MCP updated task '{task.title}'",
                rationale="Updated via local device agent MCP tool",
                before_state=before,
                after_state={"status": task.status, "priority": task.priority, "assignee_id": task.assignee_id},
                diff_unified=f"- status: {before['status']}\n+ status: {task.status}",
                approval_status="auto_applied",
                reviewed_by_id=actor.id,
            )
        )
        await db.commit()
        await db.refresh(task)
        await realtime_manager.broadcast_event(
            "task.updated",
            {"work_node_id": node.id, "task_id": task.id},
            work_node=node,
        )
        return {"task_id": task.id, "work_node_id": node.id, "status": task.status}

    if name == "propose_spec_update":
        _check_scope(actor, "propose")
        node_id = str(args.get("node_id") or "").strip()
        proposed_spec = str(args.get("proposed_spec") or "")
        if not node_id or not proposed_spec.strip():
            raise ValueError("Both node_id and proposed_spec are required")
        node = await get_authorized_node(db, actor, node_id)

        title = str(args.get("title") or "Update the document")[:235]
        rationale = str(args.get("rationale") or "Proposed by local device agent via MCP")
        diff_unified = generate_unified_diff(node.living_spec, proposed_spec)

        mut_id = new_id("mut")
        proposal_event = StreamEvent(
            id=new_id("se"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            author_id=actor.id,
            event_type="agent_proposal",
            content=f"**{title}**\n\n{rationale}",
            summary=title[:140],
            requires_human_attention=True,
            attention_status="open",
            attention_reason="approval_required",
            metadata_json={"mutation_ids": [mut_id]},
        )
        db.add(proposal_event)
        await db.flush()

        mutation = StateMutationLog(
            id=mut_id,
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="living_spec",
            target_id=node.id,
            mutation_type="spec_patch",
            actor_id=actor.id,
            source_event_id=proposal_event.id,
            title=title,
            rationale=rationale,
            before_state={"living_spec": node.living_spec, "spec_version": node.spec_version},
            after_state={"living_spec": proposed_spec, **({"state_summary": str(args["updated_summary"])} if args.get("updated_summary") else {})},
            diff_unified=diff_unified,
            approval_status="pending_approval",
        )
        db.add(mutation)
        await db.commit()
        await db.refresh(mutation)

        await realtime_manager.broadcast_event(
            "mutation.proposed",
            {"work_node_id": node.id, "mutation_id": mutation.id, "stream_event_id": proposal_event.id},
            work_node=node,
        )
        return {
            "mutation_id": mutation.id,
            "stream_event_id": proposal_event.id,
            "work_node_id": node.id,
            "approval_status": mutation.approval_status,
            "diff_unified": diff_unified,
        }

    if name == "record_decisions":
        _check_scope(actor, "propose")
        node_id = str(args.get("node_id") or "").strip()
        if not node_id:
            raise ValueError("Missing required parameter: node_id")
        node = await get_authorized_node(db, actor, node_id)
        event, mutations, repeated = await record_decisions(
            db, actor, node, args.get("decisions"), str(args.get("session_id") or "")
        )
        if event is not None:
            await realtime_manager.broadcast_event(
                "mutation.proposed",
                {"work_node_id": node.id, "stream_event_id": event.id},
                work_node=node,
            )
        return {
            "work_node_id": node.id,
            "waiting_for_approval": [{"mutation_id": m.id, "decision": m.title} for m in mutations],
            "already_known": repeated,
        }

    raise KeyError(f"Unknown tool: {name}")


async def _dispatch_rpc(db: AsyncSession, actor: Participant, msg: dict[str, Any]) -> dict[str, Any] | None:
    if msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _jsonrpc_error(msg.get("id"), -32600, "Invalid JSON-RPC 2.0 request")

    has_id = "id" in msg and msg["id"] is not None
    req_id = msg.get("id")
    method = msg["method"]
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, -32602, "params must be an object")

    # Notifications do not expect a JSON-RPC response body.
    if method.startswith("notifications/") and not has_id:
        return None

    if method == "initialize":
        requested_ver = str(params.get("protocolVersion") or LATEST_PROTOCOL_VERSION)
        negotiated = requested_ver if requested_ver in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": "decisioncontext-mcp", "version": "1.0.0"},
                "instructions": (
                    "DecisionContext holds the project's decisions, with who decided what and why. Before you plan or "
                    "change anything, read the project with get_node_context. Use the project ID that "
                    "the repository's instructions name, for reading and for recording; only without one, look "
                    "for it with list_accessible_nodes and ask if it isn't clear. If a request goes against a "
                    "decision in it, do it in a way that keeps the decision and say so. If that can't be done, "
                    "don't build that part yet, also when the request is clear: the person may not know the "
                    "decision. Name it with its reason and ask; only their answer changes it. When the person "
                    "settles something the team must know (a technology, a trade-off, a rule, a limit, a promise to customers), call record_decisions before you end your reply, "
                    "also when they only want a short answer or a confirmation: one entry for each, with the "
                    "reason they gave. Don't record your own suggestions until "
                    "they agree, routine edits or how one bug was fixed. A person approves every entry. "
                    "Never send code, secrets or personal data."
                ),
            },
        )

    if method == "ping":
        return _jsonrpc_ok(req_id, {})

    if method == "tools/list":
        return _jsonrpc_ok(req_id, {"tools": MCP_TOOL_SCHEMAS})

    if method == "tools/call":
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name:
            return _jsonrpc_error(req_id, -32602, "Missing tool name")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_args, dict):
            return _jsonrpc_error(req_id, -32602, "Tool arguments must be an object")
        try:
            res = await _handle_tool_call(db, actor, tool_name, tool_args)
            return _jsonrpc_ok(req_id, _tool_result(res))
        except KeyError as exc:
            return _jsonrpc_error(req_id, -32601, str(exc))
        except ValueError as exc:
            return _jsonrpc_error(req_id, -32602, str(exc))
        except PermissionError as exc:
            return _jsonrpc_ok(req_id, _tool_result({"error": str(exc)}, is_error=True))
        except HTTPException as exc:
            return _jsonrpc_ok(
                req_id,
                _tool_result({"error": exc.detail, "status_code": exc.status_code}, is_error=True),
            )

    if method == "resources/list":
        try:
            _check_scope(actor, "read")
        except PermissionError as exc:
            return _jsonrpc_error(req_id, -32003, str(exc))
        res = await db.execute(
            select(WorkNode)
            .where(WorkNode.workspace_id == actor.workspace_id)
            .order_by(WorkNode.updated_at.desc())
        )
        accessible = filter_accessible_nodes(actor, list(res.scalars().all()))
        return _jsonrpc_ok(
            req_id,
            {
                "resources": [
                    {
                        "uri": f"decisioncontext://nodes/{n.id}",
                        "name": n.title,
                        "description": n.state_summary[:180],
                        "mimeType": "application/json",
                    }
                    for n in accessible[:50]
                ]
            },
        )

    if method == "resources/read":
        try:
            _check_scope(actor, "read")
        except PermissionError as exc:
            return _jsonrpc_error(req_id, -32003, str(exc))
        uri = str(params.get("uri") or "").strip()
        prefix = "decisioncontext://nodes/"
        if not uri.startswith(prefix) or not uri[len(prefix):]:
            return _jsonrpc_error(req_id, -32602, "Resource URI must match decisioncontext://nodes/{node_id}")
        node_id = uri[len(prefix):]
        try:
            node_ctx = await _handle_tool_call(
                db,
                actor,
                "get_node_context",
                {"node_id": node_id, "include_stream": True, "include_tasks": True, "include_mutations": True},
            )
            return _jsonrpc_ok(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(node_ctx, default=str, indent=2),
                        }
                    ]
                },
            )
        except HTTPException as exc:
            return _jsonrpc_error(req_id, -32003 if exc.status_code == 403 else -32004, str(exc.detail))

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def _validate_mcp_origin(request: Request) -> None:
    """Reject untrusted browser Origin headers (DNS rebinding protection per MCP HTTP spec)."""
    if is_trusted_origin(request.headers.get("origin")):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Untrusted Origin header for MCP endpoint",
    )


async def _mcp_endpoint_impl(
    request: Request,
    db: AsyncSession,
    x_actor_id: str | None,
    authorization: str | None,
    access_cookie: str | None,
) -> Response:
    _validate_mcp_origin(request)
    settings = get_settings()

    if (
        not (authorization and authorization.strip())
        and access_cookie
        and (request.headers.get("x-requested-with") or "") != "DecisionContext"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF protection: missing X-Requested-With header",
        )

    address = client_ip(request)
    # Per key: a whole team behind one office address must not use up each other's requests.
    # The wider limit per address still stops someone trying many keys.
    caller = hash_token(authorization.strip()) if authorization and authorization.strip() else address
    allowed_rl, retry_after = await check_rate_limit(f"mcp:{caller}", settings.rate_limit_mcp_per_minute, 60)
    if allowed_rl:
        allowed_rl, retry_after = await check_rate_limit(
            f"mcp-address:{address}", settings.rate_limit_mcp_per_minute * 10, 60
        )
    if not allowed_rl:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="MCP rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )

    user_agent = request.headers.get("user-agent", "")
    actor = await resolve_actor(
        db,
        x_actor_id,
        authorization,
        access_cookie=access_cookie,
        client_ip=address,
        user_agent=user_agent,
    )

    raw_bytes = await request.body()
    if len(raw_bytes) > settings.mcp_max_body_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="MCP request body exceeds maximum allowed size",
        )

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return Response(
            content=json.dumps(_jsonrpc_error(None, -32700, "Parse error: invalid JSON")),
            media_type="application/json",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(payload, list):
        if not payload:
            return Response(
                content=json.dumps(_jsonrpc_error(None, -32600, "Empty batch request")),
                media_type="application/json",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        if len(payload) > settings.mcp_max_batch:  # a batch counts as one request for the rate limit
            return Response(
                content=json.dumps(_jsonrpc_error(None, -32600, f"At most {settings.mcp_max_batch} calls per batch")),
                media_type="application/json",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        responses = []
        for item in payload:
            if isinstance(item, dict):
                r = await _dispatch_rpc(db, actor, item)
                if r is not None:
                    responses.append(r)
        if not responses:
            return Response(status_code=status.HTTP_202_ACCEPTED)
        return Response(content=json.dumps(responses, default=str), media_type="application/json")

    if not isinstance(payload, dict):
        return Response(
            content=json.dumps(_jsonrpc_error(None, -32600, "Invalid Request")),
            media_type="application/json",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    resp = await _dispatch_rpc(db, actor, payload)
    if resp is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)
    return Response(content=json.dumps(resp, default=str), media_type="application/json")


@router.get("/mcp")
@router.get("/api/mcp/rpc")
async def mcp_info(request: Request):
    _validate_mcp_origin(request)
    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept and "application/json" not in accept:
        return Response(status_code=status.HTTP_405_METHOD_NOT_ALLOWED, headers={"Allow": "POST, DELETE"})
    return {
        "name": "decisioncontext-mcp",
        "transport": "streamable-http",
        "protocolVersion": LATEST_PROTOCOL_VERSION,
        "tools_count": len(MCP_TOOL_SCHEMAS),
        "auth": "Authorization: Bearer ctx_agt_<token>",
    }


@router.delete("/mcp")
@router.delete("/api/mcp/rpc")
async def mcp_close_session(request: Request):
    _validate_mcp_origin(request)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/mcp")
@router.post("/api/mcp/rpc")
async def mcp_rpc_endpoint(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_actor_id: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    access_cookie: str | None = Cookie(default=None, alias=ACCESS_COOKIE_NAME),
):
    return await _mcp_endpoint_impl(request, db, x_actor_id, authorization, access_cookie)
