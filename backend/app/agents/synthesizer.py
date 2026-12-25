from __future__ import annotations

import re
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.llm_provider import openrouter_client
from app.agents.tools import CORE_AGENT_TOOLS
from app.core.cues import has_term, replaced_line, sounds_decided
from app.core.diffing import apply_spec_section_patch, generate_unified_diff
from app.core.wording import shorten
from app.models import Participant, StateMutationLog, WorkNode, new_id
from sqlalchemy import select

# Explicit asks always synthesize. Otherwise it takes words that settle something (see core/cues.py),
# or a technical term next to a number or an obligation. A term alone also turns up in small talk,
# and every message that passes costs two AI calls.
EXPLICIT_SYNTHESIS_CUES = ("@agent", "@synthesizer", "@planner", "decision:", "requirement:", "spec:")
TECHNICAL_TERMS = (
    "living spec", "slo", "latency", "ttft", "p99", "p95", "requirement", "rollback", "failover", "sla", "uptime",
    "soc2", "security", "circuit breaker", "rate limit", "rate limiter", "budget", "hotfix", "deploy", "canary",
)
_FIRM = re.compile(
    r"\d|\b(?:must|need|needs|require|requires|required|should|tighten|mitigate|raise|lower|add|enable|update|change|ship)\b",
    re.IGNORECASE,
)
MIN_SYNTHESIS_WORDS = 4


def should_synthesize(content: str, force: bool = False) -> bool:
    if force:
        return True
    lower = (content or "").lower()
    if any(cue in lower for cue in EXPLICIT_SYNTHESIS_CUES):
        return True
    if len(lower.split()) < MIN_SYNTHESIS_WORDS:
        return False
    return sounds_decided(content) or (has_term(content, TECHNICAL_TERMS) and bool(_FIRM.search(content)))


def _extract_local_patch(node: WorkNode, trigger_text: str, steer_instruction: str | None = None) -> dict[str, Any]:
    combined = f"{trigger_text}\n{steer_instruction or ''}".strip()
    lower = combined.lower()

    replacements: list[tuple[str, str]] = []
    additions: list[str] = []
    section = "## Decisions & Updates"

    # Detect TTFT / latency target changes e.g. "80ms", "75ms P99", "60ms"
    ms_matches = re.findall(r"(\d{2,4})\s*ms", lower)
    if ms_matches and any(k in lower for k in ("ttft", "latency", "p99", "slo", "target")):
        target_ms = ms_matches[-1]
        if re.search(r"<\s*\d+\s*ms\s*P99", node.living_spec, flags=re.IGNORECASE):
            replacements.append((r"<\s*\d+\s*ms\s*P99", f"< {target_ms}ms P99"))
            section = "## Latency & Reliability SLOs"
        else:
            section = "## Latency & Reliability SLOs"
            additions.append(f"- Latency SLO updated: **< {target_ms}ms P99** target")

    # Detect uptime SLA percentage changes e.g. "99.99%"
    pct_matches = re.findall(r"(99\.\d{1,3}%)", combined)
    if pct_matches:
        pct = pct_matches[-1]
        if re.search(r"99\.\d{1,3}%", node.living_spec):
            replacements.append((r"99\.\d{1,3}%", pct))
            section = "## SLA Terms" if "SLA" in node.living_spec else "## Latency & Reliability SLOs"
        else:
            additions.append(f"- Availability commitment updated to **{pct}**")

    # Detect protocol / architecture / security / mitigation directives
    if any(k in lower for k in ("webtransport", "http/3", "grpc", "redis", "kafka", "rate limit", "circuit breaker", "cache", "ring buffer", "backpressure", "fallback")):
        if "## Streaming Protocol" in node.living_spec:
            section = "## Streaming Protocol"
        elif "## Mitigation & Safeguards" in node.living_spec:
            section = "## Mitigation & Safeguards"
        elif "## Architecture" in node.living_spec:
            section = "## Architecture"

    if any(k in lower for k in ("soc2", "zero retention", "encryption", "audit", "gdpr", "rbac")):
        if "## Compliance & Security Requirements" in node.living_spec:
            section = "## Compliance & Security Requirements"

    if any(k in lower for k in ("canary", "rollout", "rollback", "stage", "deploy")):
        if "## Rollout Plan" in node.living_spec and not ms_matches:
            section = "## Rollout Plan"

    # Extract concise imperative bullet from message
    cleaned = re.sub(r"@(agent|synthesizer|planner|atlas|guardrail|maya|marcus|elena)\b", "", combined, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .:-")
    if len(cleaned) > 180:
        cleaned = cleaned[:177].rstrip() + "..."

    if steer_instruction:
        steer_clean = re.sub(r"\s+", " ", steer_instruction).strip()
        additions.append(f"- {steer_clean}")
        title = f"Changed as asked: {shorten(steer_clean, 90)}"
        rationale = f"Suggested again after this feedback: '{steer_clean[:120]}'"
    else:
        if not replacements or len(cleaned) > 20:
            additions.append(f"- {cleaned}")
        title_snippet = shorten(cleaned, 90) if cleaned else "keep it current"
        title = title_snippet if section == "## Decisions & Updates" else f"{section.lstrip('# ').strip()}: {title_snippet}"
        rationale = f"Based on this message: '{cleaned[:140]}'"

    summary_note = shorten(cleaned, 140)
    updated_summary = f"{node.state_summary.rstrip('. ')}. Latest: {summary_note}."
    if len(updated_summary) > 360:
        updated_summary = updated_summary[:357] + "..."

    return {
        "title": title[:220],
        "rationale": rationale,
        "section_heading": section,
        "addition_lines": additions,
        "replacements": replacements,
        "updated_summary": updated_summary,
    }


async def run_context_synthesizer(
    db: AsyncSession,
    node: WorkNode,
    trigger_text: str,
    source_event_id: str | None = None,
    source_live_room_id: str | None = None,
    steer_instruction: str | None = None,
    force: bool = False,
    integrations: dict[str, Any] | None = None,
) -> StateMutationLog | None:
    if not should_synthesize(trigger_text, force=force) and not steer_instruction:
        return None

    integ = integrations or {}
    tool_def = next(t for t in CORE_AGENT_TOOLS if t.name == "propose_spec_mutation")
    llm_args = await openrouter_client.invoke_tool(
        system_prompt=(
            "You are DecisionContext's Context Synthesizer Agent. Given a WorkNode's living_spec and a new stream event "
            "or meeting decision, propose a minimal, accurate markdown update via propose_spec_mutation."
        ),
        user_prompt=(
            f"WorkNode Title: {node.title}\n"
            f"Current Living Spec:\n{node.living_spec}\n\n"
            f"Trigger Event:\n{trigger_text}\n"
            + (f"\nHuman Steering Instruction:\n{steer_instruction}" if steer_instruction else "")
        ),
        tool=tool_def,
        connection=openrouter_client.connection(integ),
    )

    patch_data = llm_args if llm_args else _extract_local_patch(node, trigger_text, steer_instruction)
    return await build_spec_mutation(
        db,
        node=node,
        patch_data=patch_data,
        trigger_text=trigger_text,
        source_event_id=source_event_id,
        source_live_room_id=source_live_room_id,
    )


async def build_spec_mutation(
    db: AsyncSession,
    node: WorkNode,
    patch_data: dict[str, Any],
    trigger_text: str,
    source_event_id: str | None = None,
    source_live_room_id: str | None = None,
    actor_id: str | None = None,
) -> StateMutationLog | None:
    """Turn a structured patch into a pending Living Spec proposal (no LLM call)."""

    replaced: list[str] = []
    full_override = str(patch_data.get("proposed_living_spec") or "").strip()
    if full_override and full_override != node.living_spec.strip():
        proposed_spec = full_override if full_override.endswith("\n") else full_override + "\n"
    else:
        replacements_raw = patch_data.get("replacements") or []
        replacements = [(str(r[0]), str(r[1])) for r in replacements_raw if isinstance(r, (list, tuple)) and len(r) == 2]
        addition_lines = [str(line) for line in (patch_data.get("addition_lines") or [])]

        # A changed mind takes the place of the old decision: two rules side by side mislead everyone.
        spec = node.living_spec
        for line in addition_lines:
            old = replaced_line(line, spec)
            if old and old.strip() != line.strip():
                spec = spec.replace(old, line, 1)
                replaced.append(old.strip(" -*"))
                addition_lines = [other for other in addition_lines if other is not line]

        proposed_spec = apply_spec_section_patch(
            spec,
            section_heading=str(patch_data.get("section_heading") or "## Decisions & Updates"),
            addition_lines=addition_lines,
            replacements=replacements,
        )

    if proposed_spec.strip() == node.living_spec.strip():
        # Ensure meaningful delta even if exact phrasing was already similar
        fallback_line = f"- {trigger_text.strip()[:150]}"
        proposed_spec = apply_spec_section_patch(
            node.living_spec,
            section_heading="## Decisions & Updates",
            addition_lines=[fallback_line],
        )

    # End as the current spec does, or the last line shows up as changed.
    ending = node.living_spec[len(node.living_spec.rstrip("\n")):]
    proposed_spec = proposed_spec.rstrip("\n") + ending
    diff_unified = generate_unified_diff(node.living_spec, proposed_spec)
    if not diff_unified.strip():
        return None

    if actor_id is None:
        synth_res = await db.execute(
            select(Participant.id).where(
                Participant.workspace_id == node.workspace_id,
                Participant.kind == "agent",
                Participant.handle == "synthesizer",
            )
        )
        actor_id = synth_res.scalar_one_or_none() or "agent-synthesizer"

    mutation = StateMutationLog(
        id=new_id("mut"),
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        target_type="living_spec",
        target_id=node.id,
        mutation_type="spec_patch",
        actor_id=actor_id,
        source_event_id=source_event_id,
        source_live_room_id=source_live_room_id,
        title=shorten(str(patch_data.get("title") or "Update the document"), 235),
        rationale=str(patch_data.get("rationale") or "Based on what was said in the conversation")
        + "".join(f" This replaces: “{shorten(old, 160)}”" for old in replaced),
        before_state={"living_spec": node.living_spec, "spec_version": node.spec_version},
        after_state={
            "living_spec": proposed_spec,
            # Left out when unchanged, so approving later does not bring back an old summary.
            **({"state_summary": str(patch_data["updated_summary"])} if patch_data.get("updated_summary") else {}),
        },
        diff_unified=diff_unified,
        approval_status="pending_approval",
    )
    db.add(mutation)
    await db.flush()
    return mutation
