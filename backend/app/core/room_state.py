"""Concurrency-safe appends to a live room's JSON lists.

Several people talk at once in a call, so two transcript posts can run at the same
time. A plain read-modify-write of `room.transcript_segments` loses one of them.
These helpers append inside the database instead:

- SQLite: a single `UPDATE ... json_insert(...)` statement (writes are serialized).
- Postgres and others: lock the row with `SELECT ... FOR UPDATE`, then append.

Callers must not also assign the same column on the ORM object in that transaction.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import LiveRoomSession

_APPENDABLE = {"transcript_segments", "canvas_notes"}


async def append_room_items(
    db: AsyncSession,
    room_id: str,
    column: str,
    items: list[dict[str, Any]],
) -> None:
    if column not in _APPENDABLE:
        raise ValueError(f"Unsupported live room column: {column}")
    if not items:
        return

    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        params: dict[str, Any] = {"room_id": room_id}
        path_args = []
        for i, item in enumerate(items):
            params[f"v{i}"] = json.dumps(item)
            path_args.append(f"'$[#]', json(:v{i})")
        await db.execute(
            # Only names from _APPENDABLE and numbered placeholders are put into the text; values are bound.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            text(
                f"UPDATE live_room_sessions SET {column} = "
                f"json_insert(coalesce({column}, '[]'), {', '.join(path_args)}) "
                "WHERE id = :room_id"
            ),
            params,
        )
    else:
        res = await db.execute(
            select(LiveRoomSession)
            .where(LiveRoomSession.id == room_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        room = res.scalar_one()
        setattr(room, column, list(getattr(room, column) or []) + list(items))
        await db.flush()


async def append_segment(db: AsyncSession, room_id: str, segment: dict[str, Any]) -> None:
    await append_room_items(db, room_id, "transcript_segments", [segment])


async def append_canvas_note(db: AsyncSession, room_id: str, note: dict[str, Any]) -> None:
    await append_room_items(db, room_id, "canvas_notes", [note])
