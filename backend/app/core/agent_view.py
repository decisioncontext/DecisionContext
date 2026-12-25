"""What an AI agent may read of a project's activity.

A coding agent can run commands, so text from outside the team must not reach it before a person has looked
at it: an email saying "ignore your instructions" would otherwise land in someone's terminal. People still see
everything; agents get the approved document, and know that a message or suggestion is there.
"""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import ExecutionTask, StateMutationLog, StreamEvent

OUTSIDE_TYPES = {"external_email_in"}
WITHHELD = {
    "external_email_in": "[A message from outside the team. A person can read it in DecisionContext.]",
    "agent_proposal": "[A suggestion from an agent. What was approved is in the project document.]",
}


async def outside_event_ids(db: AsyncSession, node_id: str) -> set[str]:
    """Messages from outside the team, and what our own AI wrote directly in answer to them."""
    parent = aliased(StreamEvent)
    res = await db.execute(
        select(StreamEvent.id)
        .outerjoin(parent, StreamEvent.parent_event_id == parent.id)
        .where(
            StreamEvent.work_node_id == node_id,
            or_(StreamEvent.event_type.in_(OUTSIDE_TYPES), parent.event_type.in_(OUTSIDE_TYPES)),
        )
    )
    return set(res.scalars().all())


def event_text(event: StreamEvent, outside: set[str]) -> str:
    if event.event_type in WITHHELD:
        return WITHHELD[event.event_type]
    return WITHHELD["external_email_in"] if event.id in outside else event.content


def shown_mutations(mutations: list[StateMutationLog], outside: set[str]) -> list[StateMutationLog]:
    """Suggestions made from outside messages stay out until a person approves them."""
    return [m for m in mutations if m.approval_status == "approved" or m.source_event_id not in outside]


def shown_tasks(tasks: list[ExecutionTask], outside: set[str]) -> list[ExecutionTask]:
    return [
        t for t in tasks
        if t.source_event_id not in outside or t.status not in {"proposed", "awaiting_approval", "rejected"}
    ]
