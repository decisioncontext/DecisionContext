from __future__ import annotations

import re
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.llm_provider import openrouter_client
from app.core.agent_view import WITHHELD, outside_event_ids, shown_mutations, shown_tasks
from app.core.crypto import decrypt_integrations
from app.core.embeddings import compute_embedding, cosine_similarity
from app.core.rbac import can_access_node, require_node_access
from app.models import (
    ChatChannel,
    ChatChannelMember,
    ChatMessage,
    ExecutionTask,
    LiveRoomSession,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    Workspace,
)
from app.schemas import GuardrailQueryOut, ProvenanceCitationOut, SecurityAuditOut

STOPWORDS = {
    "what", "is", "the", "a", "an", "of", "for", "to", "in", "on", "with",
    "are", "who", "how", "why", "when", "where", "tell", "me", "about", "our",
    "and", "or", "can", "you", "show", "status", "latest", "current",
}
TOKEN_RE = re.compile(r"[a-z0-9_$%]+")

# Recent-activity budget per WorkNode sent to the LLM (keeps a query at ~1-2k tokens).
MAX_ACTIVITY_ITEMS = 8
MAX_CHAT_ITEMS = 5
MAX_LIVE_LINES = 6
SNIPPET_CHARS = 240
# Agent output is left out so answers never feed on earlier answers.
SKIP_EVENT_TYPES = {"agent_proposal", "agent_response"}


def _keywords(text: str) -> set[str]:
    return {t for t in TOKEN_RE.findall((text or "").lower()) if len(t) > 1 and t not in STOPWORDS}


def _snippet(text: str, limit: int = SNIPPET_CHARS) -> str:
    flat = re.sub(r"\s+", " ", text or "").strip()
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def _pick_relevant(items: list, text_of, query_kw: set[str], limit: int) -> list:
    """Half the budget for the newest items, the rest for older keyword matches.

    `items` is newest-first; the result stays newest-first.
    """
    recent_n = max(1, limit // 2)
    picked = list(items[:recent_n])
    older = items[recent_n:]
    matched = [it for it in older if query_kw & _keywords(text_of(it))]
    for it in matched + [it for it in older if it not in matched]:
        if len(picked) >= limit:
            break
        picked.append(it)
    order = {id(it): i for i, it in enumerate(items)}
    return sorted(picked, key=lambda it: order[id(it)])


async def _accessible_linked_chat(
    db: AsyncSession, actor: Participant, node: WorkNode, agent_ids: set[str]
) -> list[ChatMessage]:
    """Recent human chat messages from channels linked to the node that the actor may read."""
    ch_res = await db.execute(
        select(ChatChannel).where(
            ChatChannel.workspace_id == node.workspace_id,
            ChatChannel.linked_work_node_id == node.id,
            ChatChannel.is_archived.is_(False),
        )
    )
    channels = list(ch_res.scalars().all())
    if not channels:
        return []
    member_res = await db.execute(
        select(ChatChannelMember.channel_id).where(
            ChatChannelMember.participant_id == actor.id,
            ChatChannelMember.channel_id.in_([c.id for c in channels]),
        )
    )
    member_of = {row[0] for row in member_res.all()}
    readable = [c.id for c in channels if c.kind == "public" or c.id in member_of]
    if not readable:
        return []
    msg_res = await db.execute(
        select(ChatMessage)
        .where(
            ChatMessage.channel_id.in_(readable),
            ChatMessage.deleted_at.is_(None),
            ChatMessage.message_type == "text",
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(30)
    )
    return [m for m in msg_res.scalars().all() if m.author_id not in agent_ids]


async def _active_room_lines(db: AsyncSession, node: WorkNode) -> list[dict]:
    room_res = await db.execute(
        select(LiveRoomSession).where(
            LiveRoomSession.work_node_id == node.id,
            LiveRoomSession.status == "active",
        )
    )
    room = room_res.scalars().first()
    if room is None:
        return []
    segs = [s for s in (room.transcript_segments or []) if s.get("kind") not in {"agent_reply"}]
    summaries = [s for s in segs if s.get("kind") == "summary"]
    tail = [s for s in segs if s.get("kind") != "summary" and s.get("speaker_name") != "Active Room Agent"]
    return (summaries[-1:] if summaries else []) + tail[-MAX_LIVE_LINES:]


async def run_guardrail_query(
    db: AsyncSession,
    actor: Participant,
    query_text: str,
    work_node_id: str | None = None,
) -> GuardrailQueryOut:
    all_nodes_res = await db.execute(
        select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id)
    )
    all_nodes = list(all_nodes_res.scalars().all())

    if work_node_id:
        target = next((n for n in all_nodes if n.id == work_node_id), None)
        if target is not None:
            require_node_access(actor, target)

    authorized_nodes: list[WorkNode] = []
    redacted_count = 0
    for node in all_nodes:
        allowed, _ = can_access_node(actor, node)
        if allowed:
            if work_node_id is None or node.id == work_node_id:
                authorized_nodes.append(node)
        else:
            redacted_count += 1

    query_kw = _keywords(query_text)
    query_emb = compute_embedding(query_text)

    agent_res = await db.execute(
        select(Participant.id).where(
            Participant.workspace_id == actor.workspace_id,
            Participant.kind == "agent",
        )
    )
    agent_ids = {row[0] for row in agent_res.all()}

    scored_nodes: list[tuple] = []
    for node in authorized_nodes:
        muts_res = await db.execute(
            select(StateMutationLog)
            .where(StateMutationLog.work_node_id == node.id)
            .order_by(StateMutationLog.created_at.desc())
            .limit(8)
        )
        muts = list(muts_res.scalars().all())

        ev_res = await db.execute(
            select(StreamEvent)
            .where(StreamEvent.work_node_id == node.id)
            .order_by(StreamEvent.created_at.desc())
            .limit(25)
        )
        events = list(ev_res.scalars().all())
        outside: set[str] = set()
        if actor.kind == "agent":
            outside = await outside_event_ids(db, node.id)
            events = [e for e in events if e.id not in outside and e.event_type not in WITHHELD]
            muts = shown_mutations(muts, outside)
        chat_msgs = await _accessible_linked_chat(db, actor, node, agent_ids)

        task_res = await db.execute(
            select(ExecutionTask).where(ExecutionTask.work_node_id == node.id)
        )
        tasks = shown_tasks(list(task_res.scalars().all()), outside)

        base_corpus = " ".join(
            [
                node.title,
                node.node_type,
                node.status,
                node.state_summary,
                node.living_spec,
                " ".join(e.content for e in events),
                " ".join(m.body for m in chat_msgs),
                " ".join(t.title for t in tasks),
            ]
        )
        mut_corpus = " ".join(
            f"{m.title} {m.approval_status} {m.rationale} {m.review_note or ''} {(m.diff_unified or '')[:400]}"
            for m in muts
        )
        base_overlap = len(query_kw & _keywords(base_corpus))
        mut_overlap = len(query_kw & _keywords(mut_corpus))
        # Avoid letting a single generic word inside mutation diffs/rationales trigger unrelated multi-term queries.
        effective_mut_overlap = (
            mut_overlap
            if (base_overlap > 0 or len(query_kw) < 3 or mut_overlap >= 2)
            else 0
        )
        overlap = base_overlap + effective_mut_overlap
        sim = cosine_similarity(query_emb, node.embedding or compute_embedding(base_corpus))
        score = overlap * 2.5 + max(sim, 0.0) * 5.0
        scored_nodes.append((score, node, muts, events, tasks, chat_msgs))

    scored_nodes.sort(key=lambda item: item[0], reverse=True)
    relevant = [item for item in scored_nodes if item[0] >= 1.2]

    audit = SecurityAuditOut(
        actor_id=actor.id,
        actor_name=actor.name,
        actor_role=actor.role,
        clearance_level=actor.clearance_level,
        evaluated_nodes=len(all_nodes),
        authorized_nodes=len(authorized_nodes),
        redacted_count=redacted_count,
        policy_enforced=True,
    )

    if not relevant:
        # Strict Zero-Trust response: never leak existence or titles of redacted nodes
        if redacted_count > 0:
            answer = (
                f"No matching information was found across the {len(authorized_nodes)} Work Node(s) "
                f"authorized for **{actor.name}** (Clearance L{actor.clearance_level}, role `{actor.role}`). "
                f"**Zero-Trust Guardrail:** {redacted_count} higher-clearance or scope-restricted Work Node(s) "
                f"were excluded from retrieval."
            )
        else:
            answer = (
                f"No matching records found in your {len(authorized_nodes)} authorized Work Node(s) "
                f"for query: \"{query_text}\"."
            )
        return GuardrailQueryOut(
            query=query_text,
            answer=answer,
            citations=[],
            security_audit=audit,
        )

    citations: list[ProvenanceCitationOut] = []
    answer_sections: list[str] = []
    llm_context_blocks: list[str] = []

    for _score, node, muts, events, tasks, chat_msgs in relevant[:3]:
        spec_lines = [ln.strip() for ln in node.living_spec.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        matched_lines = [ln for ln in spec_lines if query_kw & _keywords(ln)]
        snippet_lines = matched_lines[:3] if matched_lines else spec_lines[:3]
        open_tasks = [t for t in tasks if t.status != "done"]
        latest_mut = muts[0] if muts else None
        latest_ev = events[0] if events else None

        matched_muts = [
            m for m in muts if query_kw & _keywords(f"{m.title} {m.rationale} {m.diff_unified or ''}")
        ]
        recent_muts = matched_muts[:3] if matched_muts else muts[:2]

        block = f"**{node.title}** (`{node.id}` · `{node.status.upper()}` · Spec v{node.spec_version})\n"
        block += f"- State Summary: {node.state_summary}\n"
        if snippet_lines:
            block += "".join(f"- Spec detail: {ln}\n" for ln in snippet_lines)
        for m in recent_muts:
            block += (
                f"- Decision `{m.id}` [{m.approval_status}]: {m.title} — "
                f"Rationale: {_snippet(m.rationale, 200)}\n"
            )
        if open_tasks:
            block += f"- Active/Pending Tasks ({len(open_tasks)}): " + "; ".join(
                f"{t.title} [{t.status}]" for t in open_tasks[:3]
            )
        answer_sections.append(block.strip())

        activity = _pick_relevant(
            [e for e in events if e.event_type not in SKIP_EVENT_TYPES],
            lambda e: e.content,
            query_kw,
            MAX_ACTIVITY_ITEMS,
        )
        chat_pick = _pick_relevant(chat_msgs, lambda m: m.body, query_kw, MAX_CHAT_ITEMS)
        live_lines = await _active_room_lines(db, node)

        mut_block = (
            "\nDecision History (StateMutationLog):\n"
            + "\n".join(
                f"- [{m.id}] [{m.approval_status}] {m.title}: {_snippet(m.rationale, 260)}"
                for m in _pick_relevant(
                    muts,
                    lambda m: f"{m.title} {m.rationale}",
                    query_kw,
                    5,
                )
            )
            if muts
            else ""
        )

        context = (
            f"[WorkNode id={node.id} title=\"{node.title}\" type={node.node_type} status={node.status} spec_v={node.spec_version}]\n"
            f"Summary: {node.state_summary}\n"
            f"Spec:\n{node.living_spec[:1400]}\n"
            + mut_block
            + ("\nOpen Tasks:\n" + "\n".join(f"- {t.title} ({t.status}, assignee={t.assignee_id})" for t in open_tasks[:5]) if open_tasks else "")
            + (f"\nLatest Mutation: {latest_mut.id} ({latest_mut.title})" if latest_mut else "")
        )
        if activity:
            context += "\nRecent activity (stream, email, meeting recaps; not yet in the spec):\n" + "\n".join(
                f"- [{e.event_type} {e.id} {e.created_at:%Y-%m-%d}] {_snippet(e.content)}" for e in activity
            )
        if chat_pick:
            context += "\nLinked chat:\n" + "\n".join(
                f"- [chat {m.created_at:%Y-%m-%d}] {_snippet(m.body, 200)}" for m in chat_pick
            )
        if live_lines:
            context += "\nLive meeting in progress:\n" + "\n".join(
                f"- {s.get('speaker_name', 'Speaker')}: {_snippet(str(s.get('summary') or s.get('text') or ''), 200)}"
                for s in live_lines
            )
        llm_context_blocks.append(context)

        citations.append(
            ProvenanceCitationOut(
                work_node_id=node.id,
                work_node_title=node.title,
                node_type=node.node_type,
                mutation_id=latest_mut.id if latest_mut else None,
                event_id=latest_ev.id if latest_ev else None,
                excerpt="; ".join(snippet_lines) if snippet_lines else node.state_summary[:180],
                timestamp=(latest_mut.created_at if latest_mut else node.updated_at).isoformat(),
            )
        )

    # Only authorized context ever reaches the AI provider
    ws_res = await db.execute(select(Workspace).where(Workspace.id == actor.workspace_id))
    ws = ws_res.scalar_one_or_none()
    integ = decrypt_integrations((ws.settings or {}).get("integrations")) if ws else {}

    llm_answer = None
    if openrouter_client.connection(integ).usable:
        llm_answer = await openrouter_client.generate_text(
            system_prompt=(
                "You are DecisionContext's Zero-Trust Context Guardrail & Query Agent. "
                "Answer concisely in crisp markdown using ONLY facts from the authorized WorkNode context provided. "
                "Cite exact WorkNode IDs and mutation IDs when referencing facts. Never invent facts."
            ),
            user_prompt=(
                f"Authorized Context for {actor.name} (L{actor.clearance_level}):\n\n"
                + "\n\n---\n\n".join(llm_context_blocks)
                + f"\n\nQuestion: {query_text}"
            ),
            temperature=0.2,
            max_tokens=450,
            connection=openrouter_client.connection(integ),
        )

    guardrail_footer = (
        f"\n\n---\n*Zero-Trust Context Audit: Verified against {len(authorized_nodes)} authorized node(s) "
        f"for {actor.name} (L{actor.clearance_level}); {redacted_count} restricted node(s) excluded.*"
    )

    final_answer = (llm_answer if llm_answer else "\n\n".join(answer_sections)) + guardrail_footer

    return GuardrailQueryOut(
        query=query_text,
        answer=final_answer,
        citations=citations,
        security_audit=audit,
    )
