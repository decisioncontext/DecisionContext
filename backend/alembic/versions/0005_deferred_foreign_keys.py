"""Check foreign keys at commit, so rows of one transaction can be inserted in any order

Revision ID: 0005_deferred_foreign_keys
Revises: 0004_node_views
Create Date: 2026-12-22 09:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union
from alembic import op

revision: str = "0005_deferred_foreign_keys"
down_revision: Union[str, Sequence[str], None] = "0004_node_views"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _alter_foreign_keys(mode: str) -> None:
    # SQLite cannot alter constraints, and the app does not enforce them there.
    if op.get_bind().dialect.name != "postgresql":
        return
    # mode is one of the two fixed values below.
    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    op.execute(
        f"""
        DO $$
        DECLARE fk record;
        BEGIN
            FOR fk IN
                SELECT conrelid::regclass AS tbl, conname
                FROM pg_constraint
                WHERE contype = 'f' AND connamespace = current_schema()::regnamespace
            LOOP
                EXECUTE format('ALTER TABLE %s ALTER CONSTRAINT %I {mode}', fk.tbl, fk.conname);
            END LOOP;
        END $$;
        """
    )


def upgrade() -> None:
    _alter_foreign_keys("DEFERRABLE INITIALLY DEFERRED")


def downgrade() -> None:
    _alter_foreign_keys("NOT DEFERRABLE")
