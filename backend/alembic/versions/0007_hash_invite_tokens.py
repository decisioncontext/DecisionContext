"""Keep only the hash of invite links, like every other secret. Links already sent keep working.

Revision ID: 0007_hash_invite_tokens
Revises: 0006_meeting_invites
"""
import hashlib
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0007_hash_invite_tokens"
down_revision: Union[str, None] = "0006_meeting_invites"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    invites = sa.table("workspace_invites", sa.column("id", sa.String), sa.column("token", sa.String))
    db = op.get_bind()
    for invite_id, token in db.execute(sa.select(invites.c.id, invites.c.token)).all():
        hashed = hashlib.sha256(token.encode("utf-8")).hexdigest()
        db.execute(invites.update().where(invites.c.id == invite_id).values(token=hashed))


def downgrade() -> None:
    pass  # a hash cannot be turned back into the link; pending invites have to be sent again
