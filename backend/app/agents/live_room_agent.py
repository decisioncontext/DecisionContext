"""Per-utterance handling for live rooms (meetings, huddles, node rooms).

Cheap by design: a spoken sentence never calls an LLM on its own. It is appended to
the transcript atomically, and explicit decision / action-item markers become canvas
notes locally. The only per-sentence AI work is an explicit `@agent` / `@room`
question, which the router answers in the background so the speaker never waits.
Summaries, spec proposals and tasks come from the Meeting Summarizer (on demand and
once at the end of the call).
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.room_state import append_canvas_note, append_segment
from app.models import LiveRoomSession, Participant, new_id

AGENT_MENTION_RE = re.compile(r"@(room|agent|guardrail)\b", re.IGNORECASE)
ACTION_MARKERS = ("action item", "todo:", "to-do:", "to do:")
DECISION_MARKERS = ("decision:", "we decided", "decided to", "we agreed", "agreed to", "agreed on")


def classify_utterance(text: str) -> tuple[str | None, str | None]:
    """Return (agent question or None, canvas note kind or None)."""
    lower = (text or "").lower()
    question = None
    if AGENT_MENTION_RE.search(text or ""):
        question = AGENT_MENTION_RE.sub("", text).strip() or text.strip()
    note_kind = None
    if any(m in lower for m in ACTION_MARKERS):
        note_kind = "action"
    elif any(m in lower for m in DECISION_MARKERS):
        note_kind = "decision"
    if note_kind and question and "?" not in text:
        question = None  # "@agent decision: ..." asks for capture, not an answer
    return question, note_kind


async def record_live_room_utterance(
    db: AsyncSession,
    room: LiveRoomSession,
    speaker: Participant,
    text: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], str | None]:
    """Append the utterance (and any canvas note). Returns (segment, notes, agent question).

    Does not commit; the caller commits once.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    clean = text.strip()
    segment = {
        "id": new_id("seg"),
        "speaker_id": speaker.id,
        "speaker_name": speaker.name,
        "text": clean,
        "timestamp": now_iso,
    }
    await append_segment(db, room.id, segment)

    question, note_kind = classify_utterance(clean)
    notes: list[dict[str, Any]] = []
    if note_kind:
        note = {
            "id": new_id("note"),
            "kind": note_kind,
            "text": AGENT_MENTION_RE.sub("", clean).strip() or clean,
            "author_id": speaker.id,
            "resolved": False,
            "created_at": now_iso,
        }
        await append_canvas_note(db, room.id, note)
        notes.append(note)
    return segment, notes, question
