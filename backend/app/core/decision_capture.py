"""Decisions made in a coding agent session, queued for a person to approve.

The agent's computer sends only the decision and its reason, never the session itself.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.synthesizer import build_spec_mutation
from app.core.cues import replaced_line
from app.core.wording import shorten
from app.models import Participant, StateMutationLog, StreamEvent, WorkNode, new_id
from app.routers.helpers import lock_node

MAX_DECISIONS = 5
MAX_DECISION_CHARS = 300
MAX_REASON_CHARS = 500


def _one_line(value: Any, limit: int) -> str:
    return shorten(re.sub(r"\s+", " ", str(value or "")).strip(), limit)


def _key(text: str) -> str:
    """Same decision, whatever the capitals, punctuation or Markdown."""
    return " ".join(re.findall(r"\w+", text.lower()))


async def record_decisions(
    db: AsyncSession, actor: Participant, node: WorkNode, raw: Any, session_id: str = ""
) -> tuple[StreamEvent | None, list[StateMutationLog], list[str]]:
    """Queue each new decision as its own proposal. Returns (event, proposals, already known).

    A decision is known if the document has it or it was captured before, also when someone
    declined it: a later session must not keep asking. Commits.
    """
    if not isinstance(raw, list) or not raw:
        raise ValueError("decisions must be a non-empty list")
    if len(raw) > MAX_DECISIONS:
        raise ValueError(f"At most {MAX_DECISIONS} decisions per call")

    await lock_node(db, node)  # two sessions may report the same decision at once
    past = await db.execute(
        select(StreamEvent.metadata_json).where(
            StreamEvent.work_node_id == node.id, StreamEvent.event_type == "agent_proposal"
        )
    )
    known = {
        _key(d)
        for meta in past.scalars().all()
        for d in ((meta or {}).get("capture") or {}).get("decisions") or []
    }
    document = f" {_key(node.living_spec)} "

    fresh: list[tuple[str, str]] = []
    repeated: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each decision must be an object with 'decision' and optional 'reason'")
        decision = _one_line(item.get("decision"), MAX_DECISION_CHARS)
        key = _key(decision)
        if not key:
            raise ValueError("A decision cannot be blank")
        if key in known or f" {key} " in document:
            repeated.append(decision)
            continue
        known.add(key)
        fresh.append((decision, _one_line(item.get("reason"), MAX_REASON_CHARS)))
    if not fresh:
        await db.commit()
        return None, [], repeated

    owner_id = (actor.agent_config or {}).get("owner_id")
    owner = await db.get(Participant, owner_id) if owner_id else None
    where = f"a coding session with {owner.name}" if owner else "a coding session"

    session_id = str(session_id or "")[:100]
    said = [f"- {d}" + (f" (why: {r})" if r else "") for d, r in fresh]
    event = await _open_event(db, actor, node, session_id)
    if event is not None:
        event.content += "\n" + "\n".join(said)
        mutations = await _propose(db, actor, node, event, fresh, where)
        return event, mutations, repeated

    event = StreamEvent(
        id=new_id("se"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=actor.id,
        event_type="agent_proposal",
        content=f"Decided in {where}:\n" + "\n".join(said),
        requires_human_attention=True,
        attention_status="open",
        attention_reason="approval_request",
        metadata_json={
            "mutation_ids": [],
            "capture": {"session_id": session_id, "with": owner.name if owner else None, "decisions": []},
        },
    )
    db.add(event)
    await db.flush()
    mutations = await _propose(db, actor, node, event, fresh, where)
    return event, mutations, repeated


async def _open_event(db: AsyncSession, actor: Participant, node: WorkNode, session_id: str) -> StreamEvent | None:
    """This session's item that still waits for someone: one session should not fill the list."""
    if not session_id:
        return None
    res = await db.execute(
        select(StreamEvent)
        .where(
            StreamEvent.work_node_id == node.id,
            StreamEvent.author_id == actor.id,
            StreamEvent.event_type == "agent_proposal",
            StreamEvent.attention_status == "open",
        )
        .order_by(StreamEvent.created_at.desc())
    )
    for event in res.scalars().all():
        if ((event.metadata_json or {}).get("capture") or {}).get("session_id") == session_id:
            return event
    return None


async def _propose(
    db: AsyncSession, actor: Participant, node: WorkNode, event: StreamEvent, fresh: list[tuple[str, str]], where: str
) -> list[StateMutationLog]:
    mutations: list[StateMutationLog] = []
    waiting = {
        f"- {m.title}": m
        for m in (
            await db.execute(
                select(StateMutationLog).where(
                    StateMutationLog.id.in_(event.metadata_json["mutation_ids"]),
                    StateMutationLog.approval_status == "pending_approval",
                )
            )
        ).scalars()
    }
    for decision, reason in fresh:
        # They changed their mind before anyone approved the first version: ask only about the last one.
        old = replaced_line(f"- {decision}", "\n".join(waiting))
        if old:
            earlier = waiting.pop(old)
            earlier.approval_status = "rejected"
            earlier.reviewed_at = datetime.now(timezone.utc)
            earlier.review_note = f"Superseded by a later decision in the same session: {decision}"
        mutation = await build_spec_mutation(
            db,
            node=node,
            patch_data={
                "title": decision,
                "rationale": reason or f"Decided in {where}. No reason was given.",
                "section_heading": "## Decisions & Updates",
                "addition_lines": [f"- {decision}" + (f" (why: {reason})" if reason else "")],
            },
            trigger_text=decision,
            source_event_id=event.id,
            actor_id=actor.id,
        )
        if mutation is not None:
            mutations.append(mutation)
            waiting[f"- {mutation.title}"] = mutation
    meta = dict(event.metadata_json or {})
    decisions = [*meta["capture"]["decisions"], *(d for d, _ in fresh)]
    event.metadata_json = {
        **meta,
        "mutation_ids": [*meta["mutation_ids"], *(m.id for m in mutations)],
        "capture": {**meta["capture"], "decisions": decisions},
    }
    event.summary = shorten(decisions[0], 140) if len(decisions) == 1 else f"{len(decisions)} decisions from {where}"
    await db.commit()
    return mutations
