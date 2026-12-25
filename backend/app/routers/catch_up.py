"""Catch-up brief endpoints: what changed on a WorkNode since you last looked."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.llm_provider import openrouter_client
from app.core.catch_up import brief_as_text, build_catch_up, get_last_view, mark_node_seen
from app.database import get_db
from app.models import Participant
from app.routers.helpers import get_authorized_node, get_current_actor, get_workspace_integrations
from app.schemas import CatchUpSummaryIn, CatchUpSummaryOut, NodeCatchUpOut

router = APIRouter(prefix="/api/nodes", tags=["catch_up"])


@router.get("/{node_id}/catch-up", response_model=NodeCatchUpOut)
async def get_node_catch_up(
    node_id: str,
    since: datetime | None = Query(default=None, description="Override the stored last-view time"),
    mark_seen: bool = Query(default=True, description="Record this as the actor's latest view"),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Brief of everything that changed since the actor last opened the node. No LLM call.

    By default the view is marked as seen right after the brief is built, so the next
    brief starts from now (the client keeps showing this one until dismissed).
    """
    node = await get_authorized_node(db, actor, node_id)
    effective_since = since or await get_last_view(db, actor, node.id)
    brief = await build_catch_up(db, actor, node, effective_since)
    if mark_seen:
        await mark_node_seen(db, actor, node, at=brief.generated_at)
    return brief


@router.post("/{node_id}/seen", status_code=204)
async def mark_node_viewed(
    node_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Record that the actor has caught up (e.g. when leaving the node)."""
    node = await get_authorized_node(db, actor, node_id)
    await mark_node_seen(db, actor, node)


@router.post("/{node_id}/catch-up/summary", response_model=CatchUpSummaryOut)
async def summarize_node_catch_up(
    node_id: str,
    body: CatchUpSummaryIn | None = None,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Optional prose summary of a catch-up brief: one capped LLM call, on request only."""
    node = await get_authorized_node(db, actor, node_id)
    since = (body.since if body else None) or await get_last_view(db, actor, node.id)
    brief = await build_catch_up(db, actor, node, since)
    if brief.total_changes == 0 and not brief.needs_you:
        return CatchUpSummaryOut(work_node_id=node.id, since=brief.since, summary=brief.headline, used_llm=False)

    integ = await get_workspace_integrations(db, node.workspace_id)
    text = await openrouter_client.generate_text(
        system_prompt=(
            "You are DecisionContext's Catch-Up Agent. In at most 5 short bullet points, tell a busy teammate (often a "
            "product owner) what changed and what they must act on. Lead with what needs them. Use only the facts given."
        ),
        user_prompt=brief_as_text(node, brief),
        temperature=0.2,
        max_tokens=300,
        connection=openrouter_client.connection(integ),
    )
    return CatchUpSummaryOut(
        work_node_id=node.id,
        since=brief.since,
        summary=(text or brief.headline).strip(),
        used_llm=bool(text),
    )
