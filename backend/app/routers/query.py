from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, case, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.guardrail import run_guardrail_query
from app.core.rbac import can_access_node
from app.database import get_db
from app.models import Participant, StateMutationLog, WorkNode
from app.routers.helpers import get_current_actor
from app.schemas import DecisionSearchHitOut, GuardrailQueryIn, GuardrailQueryOut

router = APIRouter(prefix="/api", tags=["query"])


@router.post("/query", response_model=GuardrailQueryOut)
async def guardrail_query(
    body: GuardrailQueryIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    return await run_guardrail_query(
        db,
        actor=actor,
        query_text=body.query,
        work_node_id=body.work_node_id,
    )


@router.get("/search/decisions", response_model=list[DecisionSearchHitOut])
async def search_decisions(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=8, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Reviewed proposals whose title, reason, review note or change contains every word of `q`.

    A change also shows the lines around it, so matches in the decision's own words come first.
    """
    nodes_res = await db.execute(select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id))
    titles = {n.id: n.title for n in nodes_res.scalars().all() if can_access_node(actor, n)[0]}
    if not titles:
        return []

    decided_at = func.coalesce(StateMutationLog.reviewed_at, StateMutationLog.created_at)
    stmt = (
        select(StateMutationLog, Participant.name)
        .outerjoin(Participant, Participant.id == StateMutationLog.reviewed_by_id)
        .where(
            StateMutationLog.work_node_id.in_(titles),
            StateMutationLog.approval_status.in_(("approved", "rejected")),
        )
    )
    own_words = (StateMutationLog.title, StateMutationLog.rationale, StateMutationLog.review_note)

    def has(word: str, *columns):
        return or_(*(func.coalesce(col, "").icontains(word, autoescape=True) for col in columns))

    words = q.split()
    for word in words:
        stmt = stmt.where(has(word, *own_words, StateMutationLog.diff_unified))
    in_own_words = case((and_(true(), *(has(word, *own_words) for word in words)), 0), else_=1)
    stmt = stmt.order_by(in_own_words, decided_at.desc()).limit(limit)
    return [
        DecisionSearchHitOut(
            mutation_id=m.id,
            work_node_id=m.work_node_id,
            work_node_title=titles[m.work_node_id],
            title=m.title,
            rationale=m.rationale,
            review_note=m.review_note,
            approval_status=m.approval_status,
            reviewed_by_name=reviewer,
            decided_at=m.reviewed_at or m.created_at,
        )
        for m, reviewer in (await db.execute(stmt)).all()
    ]
