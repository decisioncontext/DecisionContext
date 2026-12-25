from __future__ import annotations

import logging
import re
from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.guardrail import run_guardrail_query
from app.agents.planner import run_execution_planner
from app.core.cues import assigns_work
from app.agents.synthesizer import run_context_synthesizer, should_synthesize
from app.core.mentions import mentioned_ids
from app.core.wording import count, proposal_summary
from app.core.rbac import can_access_node
from app.core.realtime import realtime_manager
import app.database as app_database
from app.database import get_db
from app.models import ExecutionTask, Participant, StateMutationLog, StreamEvent, WorkNode, new_id
from app.routers.helpers import (
    get_authorized_node,
    get_current_actor,
    get_workspace_integrations,
    resolve_workspace_agent_id,
)
from app.schemas import (
    StreamEventOut,
    StreamPostIn,
    StreamPostOut,
)

logger = logging.getLogger("decisioncontext.stream")
router = APIRouter(prefix="/api/nodes", tags=["stream"])


@router.get("/{node_id}/stream", response_model=list[StreamEventOut])
async def get_node_stream(
    node_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)

    res = await db.execute(
        select(StreamEvent)
        .where(StreamEvent.work_node_id == node.id)
        .order_by(StreamEvent.created_at.asc())
    )
    return [StreamEventOut.model_validate(e) for e in res.scalars().all()]


_AGENT_MENTION_RE = re.compile(r"@(agent|guardrail)\b", re.IGNORECASE)
_QUESTION_START_RE = re.compile(
    r"^(what|whats|what's|who|whom|whose|when|where|why|how|which|is|are|was|were|do|does|did|can|could|should|will|would|has|have)\b",
    re.IGNORECASE,
)
_SYNTHESIS_ONLY_MENTION_RE = re.compile(r"@(synthesizer|planner)\b|\b(decision|requirement|spec):", re.IGNORECASE)


def _is_agent_question(content: str) -> bool:
    """An explicit @agent/@guardrail question. Unaddressed questions cost nothing."""
    if not _AGENT_MENTION_RE.search(content or ""):
        return False
    stripped = _AGENT_MENTION_RE.sub("", content).strip(" ,:")
    return "?" in stripped or bool(_QUESTION_START_RE.match(stripped))


def _agent_work_kind(content: str, trigger_agents: bool) -> str | None:
    """Which agent pass a stream message triggers: "synthesize", "plan", "guardrail", or None.

    An explicit question to @agent gets an answer (1 call) rather than spec and task
    proposals; explicit decision/spec markers still win over question detection.
    """
    if not trigger_agents:
        return None
    if _is_agent_question(content) and not _SYNTHESIS_ONLY_MENTION_RE.search(content or ""):
        return "guardrail"
    stripped = _AGENT_MENTION_RE.sub("", content or "").strip(" ,:")
    looks_like_question = stripped.endswith("?") or bool(_QUESTION_START_RE.match(stripped))
    if looks_like_question and not _SYNTHESIS_ONLY_MENTION_RE.search(content or ""):
        return None  # a question to humans is not a spec change
    if should_synthesize(content):
        return "synthesize"
    if assigns_work(content):
        return "plan"  # something to do, nothing to change in the document
    return None


@router.post("/{node_id}/stream", response_model=StreamPostOut, status_code=status.HTTP_201_CREATED)
async def post_stream_message(
    node_id: str,
    body: StreamPostIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Persist and broadcast the message immediately; agents run after the response.

    Agent passes (synthesizer + planner, or guardrail) can take seconds with a live
    LLM, so they run in a background task with their own DB session and announce
    their results via the `stream.agents_completed` realtime event.
    """
    node = await get_authorized_node(db, actor, node_id)

    human_res = await db.execute(
        select(Participant).where(
            Participant.workspace_id == node.workspace_id,
            Participant.kind == "human",
        )
    )
    mention_ids = mentioned_ids(body.content, human_res.scalars().all())
    human_mention = bool(mention_ids)

    human_event = StreamEvent(
        id=new_id("se"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=actor.id,
        event_type="message",
        content=body.content.strip(),
        summary=body.content.strip()[:140],
        requires_human_attention=human_mention,
        attention_status="open" if human_mention else "none",
        attention_reason="mention" if human_mention else None,
        metadata_json={"mention_ids": mention_ids} if human_mention else {},
        parent_event_id=body.parent_event_id,
    )
    db.add(human_event)
    await db.commit()
    await db.refresh(human_event)

    agent_kind = _agent_work_kind(body.content, body.trigger_agents)

    await realtime_manager.broadcast_event(
        "stream_event.created",
        {
            "work_node_id": node.id,
            "event_id": human_event.id,
            "agents_status": "queued" if agent_kind else "none",
        },
        work_node=node,
    )

    if agent_kind:
        background_tasks.add_task(
            run_stream_agents,
            agent_kind=agent_kind,
            node_id=node.id,
            human_event_id=human_event.id,
            content=body.content,
            actor=actor,
        )

    return StreamPostOut(
        human_event=StreamEventOut.model_validate(human_event),
        agents_status="queued" if agent_kind else "none",
    )


async def run_stream_agents(
    *,
    agent_kind: str,
    node_id: str,
    human_event_id: str,
    content: str,
    actor: Participant,
) -> None:
    """Background agent pass for a stream message. Never raises; failures are broadcast."""
    node: WorkNode | None = None
    try:
        async with app_database.AsyncSessionLocal() as db:
            node = await db.get(WorkNode, node_id)
            if node is None:
                return
            # Zero-Trust: re-check access, since it may have changed since the request.
            allowed, _reason = can_access_node(actor, node)
            if not allowed:
                logger.info("Skipping stream agents for %s: actor %s lost access", node_id, actor.id)
                return

            integ = await get_workspace_integrations(db, node.workspace_id)
            agent_events: list[StreamEvent] = []
            proposed_mutations: list[StateMutationLog] = []
            proposed_tasks: list[ExecutionTask] = []

            if agent_kind in {"synthesize", "plan"}:
                spec_mut = None
                if agent_kind == "synthesize":
                    spec_mut = await run_context_synthesizer(
                        db,
                        node=node,
                        trigger_text=content,
                        source_event_id=human_event_id,
                        integrations=integ,
                    )
                if spec_mut is not None:
                    proposed_mutations.append(spec_mut)

                tasks, task_muts = await run_execution_planner(
                    db,
                    node=node,
                    trigger_text=content,
                    source_event_id=human_event_id,
                    integrations=integ,
                )
                proposed_tasks.extend(tasks)
                proposed_mutations.extend(task_muts)

                if proposed_mutations:
                    synth_id = await resolve_workspace_agent_id(db, node.workspace_id, "synthesizer", "agent-synthesizer")
                    bullet_lines = [f"• **{m.title}**" for m in proposed_mutations[:4]]
                    proposal_event = StreamEvent(
                        id=new_id("se"),
                        workspace_id=node.workspace_id,
                        work_node_id=node.id,
                        author_id=synth_id,
                        event_type="agent_proposal",
                        content=(
                            f"Suggested {count(len(proposed_mutations), 'change')}:\n" + "\n".join(bullet_lines)
                        ),
                        summary=proposal_summary(proposed_mutations),
                        metadata_json={"mutation_ids": [m.id for m in proposed_mutations]},
                        requires_human_attention=True,
                        attention_status="open",
                        attention_reason="approval_request",
                        parent_event_id=human_event_id,
                    )
                    db.add(proposal_event)
                    agent_events.append(proposal_event)
            elif agent_kind == "guardrail":
                guard_id = await resolve_workspace_agent_id(db, node.workspace_id, "guardrail", "agent-guardrail")
                clean_q = re.sub(r"@(guardrail|agent)\b", "", content, flags=re.IGNORECASE).strip()
                q_res = await run_guardrail_query(db, actor=actor, query_text=clean_q or content, work_node_id=node.id)
                resp_event = StreamEvent(
                    id=new_id("se"),
                    workspace_id=node.workspace_id,
                    work_node_id=node.id,
                    author_id=guard_id,
                    event_type="agent_response",
                    content=q_res.answer,
                    summary="Guardrail & Query Agent answered stream question with provenance",
                    metadata_json={"citations": [c.model_dump() for c in q_res.citations]},
                    requires_human_attention=False,
                    attention_status="none",
                    parent_event_id=human_event_id,
                )
                db.add(resp_event)
                agent_events.append(resp_event)

            await db.commit()

        await realtime_manager.broadcast_event(
            "stream.agents_completed",
            {
                "work_node_id": node_id,
                "event_id": human_event_id,
                "triggered_by": actor.id,
                "agent_event_ids": [e.id for e in agent_events],
                "proposed_mutations": len(proposed_mutations),
                "proposed_tasks": len(proposed_tasks),
            },
            work_node=node,
        )
    except Exception:
        logger.exception("Stream agents failed for node %s event %s", node_id, human_event_id)
        if node is not None:
            try:
                await realtime_manager.broadcast_event(
                    "stream.agents_failed",
                    {"work_node_id": node_id, "event_id": human_event_id, "triggered_by": actor.id},
                    work_node=node,
                )
            except Exception:
                logger.exception("Failed to broadcast stream.agents_failed")
