"""Add chat channels, messages, scheduled meetings, and standalone live room links

Revision ID: 0003_meetings_and_chat
Revises: 0002_agent_api_keys
Create Date: 2026-11-23 09:35:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0003_meetings_and_chat"
down_revision: Union[str, Sequence[str], None] = "0002_agent_api_keys"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chat_channels",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=140), nullable=False),
        sa.Column("topic", sa.String(length=300), nullable=False),
        sa.Column("dm_key", sa.String(length=160), nullable=True),
        sa.Column("linked_work_node_id", sa.String(length=64), nullable=True),
        sa.Column("created_by_id", sa.String(length=64), nullable=True),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_id"], ["participants.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["linked_work_node_id"], ["work_nodes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_channels_workspace_id", "chat_channels", ["workspace_id"])
    op.create_index("ix_chat_channels_dm_key", "chat_channels", ["dm_key"])
    op.create_index("ix_chat_channels_linked_work_node_id", "chat_channels", ["linked_work_node_id"])
    op.create_index("ix_chat_channels_last_message_at", "chat_channels", ["last_message_at"])

    op.create_table(
        "chat_channel_members",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("channel_id", sa.String(length=64), nullable=False),
        sa.Column("participant_id", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=24), nullable=False),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("muted", sa.Boolean(), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["channel_id"], ["chat_channels.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("channel_id", "participant_id", name="uq_chat_channel_member"),
    )
    op.create_index("ix_chat_channel_members_channel_id", "chat_channel_members", ["channel_id"])
    op.create_index("ix_chat_channel_members_participant_id", "chat_channel_members", ["participant_id"])

    op.create_table(
        "chat_messages",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("channel_id", sa.String(length=64), nullable=False),
        sa.Column("author_id", sa.String(length=64), nullable=True),
        sa.Column("parent_message_id", sa.String(length=64), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("message_type", sa.String(length=32), nullable=False),
        sa.Column("reactions", sa.JSON(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["participants.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["channel_id"], ["chat_channels.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_message_id"], ["chat_messages.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_messages_workspace_id", "chat_messages", ["workspace_id"])
    op.create_index("ix_chat_messages_channel_id", "chat_messages", ["channel_id"])
    op.create_index("ix_chat_messages_author_id", "chat_messages", ["author_id"])
    op.create_index("ix_chat_messages_parent_message_id", "chat_messages", ["parent_message_id"])
    op.create_index("ix_chat_messages_created_at", "chat_messages", ["created_at"])

    op.create_table(
        "scheduled_meetings",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("work_node_id", sa.String(length=64), nullable=True),
        sa.Column("chat_channel_id", sa.String(length=64), nullable=True),
        sa.Column("live_room_id", sa.String(length=64), nullable=True),
        sa.Column("organizer_id", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("agenda", sa.Text(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("recurrence_rule", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attendees", sa.JSON(), nullable=False),
        sa.Column("external_emails", sa.JSON(), nullable=False),
        sa.Column("auto_record_summary", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["chat_channel_id"], ["chat_channels.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["live_room_id"], ["live_room_sessions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["organizer_id"], ["participants.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["work_node_id"], ["work_nodes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scheduled_meetings_workspace_id", "scheduled_meetings", ["workspace_id"])
    op.create_index("ix_scheduled_meetings_work_node_id", "scheduled_meetings", ["work_node_id"])
    op.create_index("ix_scheduled_meetings_chat_channel_id", "scheduled_meetings", ["chat_channel_id"])
    op.create_index("ix_scheduled_meetings_live_room_id", "scheduled_meetings", ["live_room_id"])
    op.create_index("ix_scheduled_meetings_organizer_id", "scheduled_meetings", ["organizer_id"])
    op.create_index("ix_scheduled_meetings_starts_at", "scheduled_meetings", ["starts_at"])
    op.create_index("ix_scheduled_meetings_status", "scheduled_meetings", ["status"])

    with op.batch_alter_table("live_room_sessions") as batch_op:
        batch_op.alter_column(
            "work_node_id",
            existing_type=sa.String(length=64),
            nullable=True,
            existing_nullable=False,
        )
        batch_op.add_column(sa.Column("chat_channel_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("meeting_id", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_live_room_sessions_chat_channel_id", ["chat_channel_id"])
        batch_op.create_index("ix_live_room_sessions_meeting_id", ["meeting_id"])


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM live_room_sessions WHERE work_node_id IS NULL"))
    with op.batch_alter_table("live_room_sessions") as batch_op:
        batch_op.drop_index("ix_live_room_sessions_meeting_id")
        batch_op.drop_index("ix_live_room_sessions_chat_channel_id")
        batch_op.drop_column("meeting_id")
        batch_op.drop_column("chat_channel_id")
        batch_op.alter_column(
            "work_node_id",
            existing_type=sa.String(length=64),
            nullable=False,
            existing_nullable=True,
        )

    op.drop_table("scheduled_meetings")
    op.drop_table("chat_messages")
    op.drop_table("chat_channel_members")
    op.drop_table("chat_channels")
