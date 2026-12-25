from __future__ import annotations

import re
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.llm_provider import openrouter_client
from app.agents.synthesizer import run_context_synthesizer
from app.agents.tools import CORE_AGENT_TOOLS
from app.core.cues import has_term, topic_words
from app.core.embeddings import compute_embedding, cosine_similarity
from app.models import ExternalBridgeMessage, Participant, StateMutationLog, StreamEvent, WorkNode, new_id

TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _classify_locally(subject: str, body: str, nodes: list[WorkNode], preferred_node_id: str | None) -> dict:
    text = f"{subject}\n{body}".lower()

    if has_term(text, ("outage", "incident", "spike", "400ms", "500", "p0", "down", "backpressure", "jitter", "latency")):
        intent = "incident_escalation"
        urgency = "critical" if has_term(text, ("p0", "down", "outage", "critical", "urgent")) else "high"
    elif has_term(text, ("redline", "sla", "legal", "msa", "contract", "soc2", "arr", "acme", "pricing")):
        intent = "contract_sla_redline"
        urgency = "high"
    elif has_term(text, ("feature", "request", "roadmap", "streaming", "ttft", "inference", "protocol")):
        intent = "feature_request"
        urgency = "normal"
    else:
        intent = "general_update"
        urgency = "normal"

    # Score best matching node across workspace
    target_node = None
    best_score = -1.0
    rationale = ""

    if preferred_node_id:
        target_node = next((n for n in nodes if n.id == preferred_node_id), None)
        if target_node:
            best_score = 0.99
            rationale = "Routed using explicit WorkNode destination override."

    if target_node is None and nodes:
        text_tokens = set(TOKEN_RE.findall(text))
        topics = topic_words(text)
        emb = compute_embedding(text)
        for node in nodes:
            node_text = f"{node.title} {node.node_type} {node.state_summary} {node.living_spec}".lower()
            node_tokens = set(TOKEN_RE.findall(node_text))
            overlap = len(text_tokens & node_tokens)
            about = topics & topic_words(f"{node.title}\n{node.state_summary}\n{node.living_spec}")
            sim = cosine_similarity(emb, node.embedding or compute_embedding(node_text))
            bonus = 0.0
            if intent == "incident_escalation" and node.node_type == "incident":
                bonus += 4.0
            if intent == "contract_sla_redline" and node.node_type == "client":
                bonus += 4.0
            if "acme" in text and "acme" in node_text:
                bonus += 5.0
            if has_term(text, ("websocket", "backpressure", "jitter", "400ms")) and "websocket" in node_text:
                bonus += 4.5
            # One shared word of the title, or two of the text. Otherwise this is a guess, and a guess can
            # put a stranger's email in front of the wrong people.
            if not (bonus or len(about) >= 2 or about & topic_words(node.title)):
                continue
            score = overlap * 0.8 + max(sim, 0.0) * 6.0 + bonus
            if score > best_score:
                best_score = score
                target_node = node
                rationale = (
                    f"Classified intent as '{intent}' ({urgency}); matched {overlap} domain tokens "
                    f"and node type '{node.node_type}' with high confidence."
                )

    if target_node is None:
        rationale = "No project matches this message."
    confidence = min(0.99, round(0.72 + min(best_score, 12.0) * 0.022, 2)) if target_node else 0.0
    first_sentence = re.split(r"(?<=[.!?])\s+", body.strip())[0] if body.strip() else subject
    summary = f"[{intent.replace('_', ' ').title()}] {subject}: {first_sentence[:160]}"

    return {
        "target_node_id": target_node.id if target_node else "",
        "classified_intent": intent,
        "urgency": urgency,
        "executive_summary": summary,
        "confidence": confidence,
        "rationale": rationale,
    }


async def process_inbound_bridge_message(
    db: AsyncSession,
    workspace_id: str,
    channel: str,
    external_from: str,
    external_to: str,
    subject: str,
    raw_body: str,
    preferred_node_id: str | None = None,
    integrations: dict | None = None,
) -> tuple[ExternalBridgeMessage, WorkNode | None, StreamEvent | None, list[StateMutationLog]]:
    integ = integrations or {}
    res = await db.execute(select(WorkNode).where(WorkNode.workspace_id == workspace_id))
    nodes = list(res.scalars().all())

    node_catalog = "\n".join(f"- {n.id}: {n.title} ({n.node_type}) — {n.state_summary[:120]}" for n in nodes)
    tool_def = next(t for t in CORE_AGENT_TOOLS if t.name == "route_external_message")
    llm_args = await openrouter_client.invoke_tool(
        system_prompt=(
            "You are DecisionContext's External Comms Bridge Router. Classify and route external messages into the single best WorkNode. "
            "Leave target_node_id empty when none of them is clearly about the message."
        ),
        user_prompt=f"Available WorkNodes:\n{node_catalog}\n\nFrom: {external_from}\nSubject: {subject}\nBody:\n{raw_body}",
        tool=tool_def,
        connection=openrouter_client.connection(integ),
    )

    local_eval = _classify_locally(subject, raw_body, nodes, preferred_node_id)
    by_id = {n.id: n for n in nodes}
    answered = (llm_args or {}).get("target_node_id")
    # An empty answer means "none fits"; an ID that does not exist is a mistake, so use the word match.
    if preferred_node_id in by_id:
        target_node = by_id[preferred_node_id]
    elif answered is not None and not str(answered).strip():
        target_node = None
    else:
        target_node = by_id.get(str(answered)) or by_id.get(local_eval["target_node_id"])

    classified_intent = str((llm_args or {}).get("classified_intent") or local_eval["classified_intent"])
    urgency = str((llm_args or {}).get("urgency") or local_eval["urgency"])
    exec_summary = str((llm_args or {}).get("executive_summary") or local_eval["executive_summary"])

    bridge_msg = ExternalBridgeMessage(
        id=new_id("ebm"),
        workspace_id=workspace_id,
        direction="inbound",
        channel=channel,
        external_from=external_from,
        external_to=external_to,
        subject=subject,
        raw_body=raw_body,
        classified_intent=classified_intent,
        urgency=urgency,
        routing_confidence=local_eval["confidence"] if target_node else 0.0,
        routing_rationale=local_eval["rationale"],
        status="routed" if target_node else "unmatched",
    )
    db.add(bridge_msg)
    stream_event = None
    if target_node is not None:
        stream_event = await attach_to_node(db, bridge_msg, target_node, exec_summary)
    await db.commit()
    await db.refresh(bridge_msg)
    # The Context Synthesizer runs after the response (see run_bridge_synthesis),
    # so routing an email never waits on a second LLM call.
    return bridge_msg, target_node, stream_event, []


async def attach_to_node(
    db: AsyncSession, bridge_msg: ExternalBridgeMessage, node: WorkNode, summary: str
) -> StreamEvent:
    """Show an inbound message in a project's conversation. The caller commits."""
    guard_id = await db.scalar(
        select(Participant.id).where(
            Participant.workspace_id == node.workspace_id,
            Participant.kind == "agent",
            Participant.handle == "guardrail",
        )
    )
    event = StreamEvent(
        id=new_id("se"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=guard_id or "agent-guardrail",
        event_type="external_email_in",
        content=(
            f"**Inbound {bridge_msg.channel.title()} from `{bridge_msg.external_from}`** — "
            f"*Subject: {bridge_msg.subject}*\n\n{bridge_msg.raw_body.strip()}"
        ),
        summary=summary,
        metadata_json={
            "external_from": bridge_msg.external_from,
            "external_to": bridge_msg.external_to,
            "subject": bridge_msg.subject,
            "bridge_message_id": bridge_msg.id,
            "classified_intent": bridge_msg.classified_intent,
            "urgency": bridge_msg.urgency,
            "routing_confidence": bridge_msg.routing_confidence,
        },
        requires_human_attention=True,
        attention_status="open",
        attention_reason="external_bridge",
    )
    db.add(event)
    await db.flush()
    bridge_msg.routed_work_node_id = node.id
    bridge_msg.stream_event_id = event.id
    bridge_msg.status = "routed"
    return event


async def run_bridge_synthesis(*, stream_event_id: str) -> None:
    """Background: propose a spec update from a routed inbound message. Never raises."""
    import logging

    import app.database as app_database
    from app.core.realtime import realtime_manager
    from app.routers.helpers import get_workspace_integrations

    logger = logging.getLogger("decisioncontext.bridge")
    try:
        async with app_database.AsyncSessionLocal() as db:
            event = await db.get(StreamEvent, stream_event_id)
            if event is None or not event.work_node_id:
                return
            node = await db.get(WorkNode, event.work_node_id)
            if node is None:
                return
            meta = event.metadata_json or {}
            bridge_msg = (
                await db.get(ExternalBridgeMessage, meta["bridge_message_id"]) if meta.get("bridge_message_id") else None
            )
            raw_body = bridge_msg.raw_body if bridge_msg is not None else event.content
            integ = await get_workspace_integrations(db, node.workspace_id)
            mut = await run_context_synthesizer(
                db,
                node=node,
                trigger_text=(
                    f"External email ({meta.get('external_from', 'external')}): "
                    f"{meta.get('subject', '')}. {raw_body[:4000]}"
                ),
                source_event_id=event.id,
                force=(meta.get("classified_intent") in {"contract_sla_redline", "incident_escalation", "feature_request"}),
                integrations=integ,
            )
            if mut is None:
                return
            event.metadata_json = {**meta, "mutation_ids": [mut.id]}
            await db.commit()
        await realtime_manager.broadcast_event(
            "stream.agents_completed",
            {"work_node_id": node.id, "event_id": stream_event_id, "proposed_mutations": 1, "proposed_tasks": 0},
            work_node=node,
        )
    except Exception:
        logger.exception("Bridge synthesis failed for event %s", stream_event_id)
