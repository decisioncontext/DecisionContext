"""Meeting Summarizer: one LLM call per summary, never one per spoken sentence.

- On demand ("summarize so far"): only the lines since the previous summary are sent,
  together with that previous summary, so repeated summaries stay cheap.
- At the end of a call: the same incremental input, and the result also drives one
  combined Living Spec proposal and the action-item task proposals.

Without an LLM key it falls back to a deterministic summary built from the
transcript and the canvas notes.
"""
from __future__ import annotations

import re
from typing import Any

from app.agents.llm_provider import openrouter_client
from app.agents.planner import _choose_assignee_and_risk
from app.agents.tools import CORE_AGENT_TOOLS
from app.core.cues import sounds_decided, takes_on_work
from app.core.wording import shorten
from app.models import LiveRoomSession, WorkNode

SUMMARY_SEGMENT_KIND = "summary"
MAX_TRANSCRIPT_CHARS = 12_000
MAX_LINE_CHARS = 600
MAX_FALLBACK_HIGHLIGHTS = 8


def _is_summary(seg: dict[str, Any]) -> bool:
    return seg.get("kind") == SUMMARY_SEGMENT_KIND


def transcript_window(room: LiveRoomSession) -> tuple[str | None, list[dict[str, Any]], int]:
    """Return (previous summary text, segments since it, total segment count)."""
    segments = list(room.transcript_segments or [])
    prior_summary: str | None = None
    start = 0
    for idx in range(len(segments) - 1, -1, -1):
        if _is_summary(segments[idx]):
            prior_summary = str(segments[idx].get("summary") or segments[idx].get("text") or "")
            start = idx + 1
            break
    new_lines = [s for s in segments[start:] if not _is_summary(s) and str(s.get("text") or "").strip()]
    return prior_summary, new_lines, len(segments)


def _format_lines(lines: list[dict[str, Any]]) -> str:
    rendered = [
        f"{s.get('speaker_name') or s.get('speaker_id') or 'Speaker'}: {str(s.get('text') or '').strip()[:MAX_LINE_CHARS]}"
        for s in lines
    ]
    text = "\n".join(rendered)
    if len(text) > MAX_TRANSCRIPT_CHARS:
        text = "(earlier lines omitted)\n" + text[-MAX_TRANSCRIPT_CHARS:]
    return text


def _spec_outline(node: WorkNode | None) -> str:
    if node is None:
        return ""
    headings = [ln.strip() for ln in (node.living_spec or "").splitlines() if ln.strip().startswith("#")]
    return "\n".join(headings[:30])


def _without_label(text: str) -> str:
    return re.sub(r"^(decision:\s*)", "", text, flags=re.IGNORECASE)


def _local_summary(
    prior_summary: str | None,
    lines: list[dict[str, Any]],
    canvas_notes: list[dict[str, Any]],
    default_owner: str | None,
) -> dict[str, Any]:
    human_lines = [s for s in lines if s.get("speaker_name") != "Active Room Agent"]
    speakers = sorted({str(s.get("speaker_name") or "") for s in human_lines if s.get("speaker_name")})

    decisions: list[str] = []
    actions: list[str] = []
    said_by: dict[str, str | None] = {}
    for note in canvas_notes:
        txt = str(note.get("text") or "").strip()
        if not txt:
            continue
        (actions if note.get("kind") in {"action", "action_item"} else decisions).append(txt)
    for s in human_lines:
        txt = str(s.get("text") or "").strip()
        if takes_on_work(txt) and txt not in actions:
            actions.append(txt)
            said_by[txt] = s.get("speaker_id")
        elif sounds_decided(txt) and txt not in decisions:
            decisions.append(txt)

    # Without an LLM, keep the substance: the most recent lines with real content
    # (4+ words), so facts like owners or codenames still reach later queries.
    captured = set(decisions) | set(actions)
    highlights = [
        str(s.get("text") or "").strip()[:200]
        for s in human_lines
        if len(str(s.get("text") or "").split()) >= 4 and str(s.get("text") or "").strip() not in captured
    ][-MAX_FALLBACK_HIGHLIGHTS:]

    parts = []
    if prior_summary:
        parts.append(prior_summary.strip())
    if decisions:
        parts.append("Decided: " + "; ".join(_without_label(d).rstrip(".") for d in decisions[:3]) + ".")
    if human_lines:
        parts.append(f"{', '.join(speakers) or 'People'} talked.")
    if highlights:
        parts.append("Discussed: " + " | ".join(highlights))
    summary = " ".join(parts) or "No discussion recorded yet."

    action_items = []
    for a in actions[:3]:
        assignee, risk, approval = _choose_assignee_and_risk(a, default_owner)
        action_items.append(
            {
                "title": shorten(a, 200),
                "assignee_id": assignee,
                "risk_level": risk,
                "approval_required": approval,
                "said": a,
                "speaker_id": said_by.get(a),
            }
        )

    return {
        "summary": summary,
        "decisions": decisions[:8],
        "action_items": action_items,
        "spec_addition_lines": [f"- {_without_label(d)[:200]}" for d in decisions[:5]],
    }


async def summarize_live_room(
    room: LiveRoomSession,
    node: WorkNode | None,
    integrations: dict[str, Any] | None = None,
    *,
    final: bool = False,
) -> dict[str, Any]:
    """Summarize the room incrementally. Exactly one LLM call when a key is configured."""
    integ = integrations or {}
    prior_summary, lines, total = transcript_window(room)
    canvas_notes = list(room.canvas_notes or [])

    result: dict[str, Any] | None = None
    if lines or (final and canvas_notes):
        tool_def = next(t for t in CORE_AGENT_TOOLS if t.name == "summarize_meeting")
        notes_text = "\n".join(
            f"- [{n.get('kind', 'note')}] {str(n.get('text') or '')[:300]}" for n in canvas_notes[-20:]
        )
        user_prompt = (
            (f"WorkNode: {node.title}\nCurrent state: {node.state_summary}\nSpec sections:\n{_spec_outline(node)}\n\n" if node else "")
            + f"Meeting: {room.title}\n"
            + (f"Summary of earlier discussion:\n{prior_summary}\n\n" if prior_summary else "")
            + f"New transcript lines:\n{_format_lines(lines) or '(none)'}\n"
            + (f"\nShared canvas notes:\n{notes_text}\n" if notes_text else "")
        )
        llm_args = await openrouter_client.invoke_tool(
            system_prompt=(
                "You are DecisionContext's Meeting Summarizer Agent. Merge the earlier summary with the new lines into one "
                "concise summary (max 6 sentences). List only real decisions and concrete action items. "
                + (
                    "Propose spec_addition_lines only for decisions that change requirements, targets or plans."
                    if final
                    else "This is a mid-meeting summary: spec_addition_lines may be empty."
                )
            ),
            user_prompt=user_prompt,
            tool=tool_def,
            connection=openrouter_client.connection(integ),
        )
        if isinstance(llm_args, dict) and str(llm_args.get("summary") or "").strip():
            result = {
                "summary": str(llm_args.get("summary") or "").strip(),
                "decisions": [str(d) for d in (llm_args.get("decisions") or []) if str(d).strip()][:8],
                "action_items": [a for a in (llm_args.get("action_items") or []) if isinstance(a, dict) and a.get("title")][:3],
                "spec_addition_lines": [str(x) for x in (llm_args.get("spec_addition_lines") or []) if str(x).strip()][:8],
                "used_llm": True,
            }

    if result is None:
        result = _local_summary(prior_summary, lines, canvas_notes, node.owner_id if node else None)
        result["used_llm"] = False

    result["covered_until"] = total
    result["new_line_count"] = len(lines)
    return result


def render_summary_markdown(title: str, result: dict[str, Any]) -> str:
    out = [f"**{title}**", "", result.get("summary") or ""]
    if result.get("decisions"):
        out += ["", "Decisions:"] + [f"• {d}" for d in result["decisions"]]
    if result.get("action_items"):
        out += ["", "Action items:"] + [f"• {a.get('title')}" for a in result["action_items"]]
    return "\n".join(out).strip()
