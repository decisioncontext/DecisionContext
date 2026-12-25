"""Add agent_api_keys table for local device AI agents

Revision ID: 0002_agent_api_keys
Revises: 0001_initial_schema
Create Date: 2026-11-23 09:10:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0002_agent_api_keys"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_api_keys",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("participant_id", sa.String(length=64), nullable=False),
        sa.Column("owner_participant_id", sa.String(length=64), nullable=True),
        sa.Column("client_type", sa.String(length=32), nullable=False),
        sa.Column("device_label", sa.String(length=120), nullable=False),
        sa.Column("key_prefix", sa.String(length=32), nullable=False),
        sa.Column("key_hash", sa.String(length=128), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("clearance_level", sa.Integer(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_client_ip", sa.String(length=64), nullable=False),
        sa.Column("last_user_agent", sa.String(length=256), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_participant_id"], ["participants.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash"),
    )
    op.create_index("ix_agent_api_keys_workspace_id", "agent_api_keys", ["workspace_id"])
    op.create_index("ix_agent_api_keys_participant_id", "agent_api_keys", ["participant_id"])
    op.create_index("ix_agent_api_keys_owner_participant_id", "agent_api_keys", ["owner_participant_id"])
    op.create_index("ix_agent_api_keys_key_hash", "agent_api_keys", ["key_hash"])
    op.create_index(
        "ix_agent_api_keys_workspace_revoked",
        "agent_api_keys",
        ["workspace_id", "revoked_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_api_keys_workspace_revoked", table_name="agent_api_keys")
    op.drop_index("ix_agent_api_keys_key_hash", table_name="agent_api_keys")
    op.drop_index("ix_agent_api_keys_owner_participant_id", table_name="agent_api_keys")
    op.drop_index("ix_agent_api_keys_participant_id", table_name="agent_api_keys")
    op.drop_index("ix_agent_api_keys_workspace_id", table_name="agent_api_keys")
    op.drop_table("agent_api_keys")
