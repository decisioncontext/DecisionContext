"""Add node_views for per-participant catch-up briefs

Revision ID: 0004_node_views
Revises: 0003_meetings_and_chat
Create Date: 2026-11-24 09:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0004_node_views"
down_revision: Union[str, Sequence[str], None] = "0003_meetings_and_chat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Dev databases with AUTO_CREATE_TABLES=true may already have this table
    # (Base.metadata.create_all runs at startup), so only create what's missing.
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("node_views"):
        op.create_table(
            "node_views",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("workspace_id", sa.String(length=64), nullable=False),
            sa.Column("work_node_id", sa.String(length=64), nullable=False),
            sa.Column("participant_id", sa.String(length=64), nullable=False),
            sa.Column("last_viewed_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["work_node_id"], ["work_nodes.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("work_node_id", "participant_id", name="uq_node_view"),
        )
    existing = {ix["name"] for ix in sa.inspect(op.get_bind()).get_indexes("node_views")}
    for column in ("workspace_id", "work_node_id", "participant_id"):
        name = f"ix_node_views_{column}"
        if name not in existing:
            op.create_index(name, "node_views", [column])


def downgrade() -> None:
    op.drop_index("ix_node_views_participant_id", table_name="node_views")
    op.drop_index("ix_node_views_work_node_id", table_name="node_views")
    op.drop_index("ix_node_views_workspace_id", table_name="node_views")
    op.drop_table("node_views")
