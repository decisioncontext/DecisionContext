"""Remember which meetings were emailed, and reopen repeating ones closed by their first call

Revision ID: 0006_meeting_invites
Revises: 0005_deferred_foreign_keys
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0006_meeting_invites"
down_revision: Union[str, None] = "0005_deferred_foreign_keys"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("scheduled_meetings") as batch:
        batch.add_column(sa.Column("invites_sent", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(
        "UPDATE scheduled_meetings SET status = 'scheduled', live_room_id = NULL "
        "WHERE status = 'completed' AND recurrence_rule <> 'none'"
    )


def downgrade() -> None:
    with op.batch_alter_table("scheduled_meetings") as batch:
        batch.drop_column("invites_sent")
