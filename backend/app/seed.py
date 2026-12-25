from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import secrets
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password
from app.core.diffing import generate_unified_diff
from app.core.embeddings import compute_embedding
from app.models import (
    ExecutionTask,
    ExternalBridgeMessage,
    LiveRoomSession,
    NodeEdge,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    Workspace,
)


def _ago(hours: float = 0, minutes: float = 0) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours, minutes=minutes)


SPEC_INFERENCE_BEFORE = """# Realtime Inference Engine v2

## Overview
Next-generation streaming inference gateway powering sub-second token delivery and deterministic tool-call orchestration across Vektor Labs edge regions.

## Latency & Reliability SLOs
- End-to-end streaming TTFT: **< 120ms P99**
- Inter-token jitter budget: **< 18ms P95**
- Regional availability target: **99.95%**

## Streaming Protocol
- Primary ingress: WebSocket binary frame multiplex (`v2-mux`) with adaptive windowing.
- Keepalive heartbeat every 15s with stateless session resume tokens.

## Rollout Plan
- Stage 1: Shadow traffic replay (10% prod mirror)
- Stage 2: Canary deployment across `us-west-2` edge PoPs
- Stage 3: Full traffic cutover after 48h zero-error soak
"""

SPEC_INFERENCE_PROPOSED = """# Realtime Inference Engine v2

## Overview
Next-generation streaming inference gateway powering sub-second token delivery and deterministic tool-call orchestration across Vektor Labs edge regions.

## Latency & Reliability SLOs
- End-to-end streaming TTFT: **< 95ms P99** (tightened for enterprise SLA)
- Inter-token jitter budget: **< 18ms P95**
- Regional availability target: **99.95%**

## Streaming Protocol
- Primary ingress: WebSocket binary frame multiplex (`v2-mux`) with adaptive windowing.
- Keepalive heartbeat every 15s with stateless session resume tokens.
- Backpressure circuit breaker: shed non-priority batch frames when queue depth > 512.

## Rollout Plan
- Stage 1: Shadow traffic replay (10% prod mirror)
- Stage 2: Canary deployment across `us-west-2` edge PoPs
- Stage 3: Full traffic cutover after 48h zero-error soak
"""

SPEC_INCIDENT_BASE = """# P0 Incident: WebSocket Backpressure Spike

## Impact Summary
- Elevated P99 frame delay (420ms spikes) observed on `us-east-1` edge gateway during burst fan-out.
- Blocks Stage 2 rollout of **Realtime Inference Engine v2**.

## Root Cause Analysis (Active)
- Outbound ring-buffer lock contention when slow mobile clients fail to ACK `v2-mux` frames within 250ms.

## Mitigation & Safeguards
- Isolate slow-consumer queues per socket with bounded 64KB drop-oldest ring buffer.
- Add Prometheus/OpenTelemetry saturation alert at 70% buffer occupancy.
"""

SPEC_ACME_BEFORE = """# Enterprise Deal: Acme FinTech — Custom SLA & SOC2

## Commercial Scope
- Contract Value: **$480k ARR** (3-year enterprise commitment, Q4 close target)
- Deployment topology: Dedicated single-tenant inference VPC + private link

## Compliance & Security Requirements
- Annual SOC2 Type II attestation + continuous audit export
- Zero data retention on inference edge nodes

## SLA Terms (Draft v1)
- Uptime commitment: **99.95%** monthly availability
- Priority P0 incident response: **30 minutes**
"""

SPEC_ACME_PROPOSED = """# Enterprise Deal: Acme FinTech — Custom SLA & SOC2

## Commercial Scope
- Contract Value: **$480k ARR** (3-year enterprise commitment, Q4 close target)
- Deployment topology: Dedicated single-tenant inference VPC + private link

## Compliance & Security Requirements
- Annual SOC2 Type II attestation + continuous audit export
- Zero data retention on inference edge nodes

## SLA Terms (Draft v2 — Legal Redline)
- Uptime commitment: **99.99%** monthly availability (requires multi-region active-active failover)
- Latency guarantee: **< 95ms P99** TTFT on dedicated VPC
- Priority P0 incident response: **15 minutes** with automated executive bridge
"""


async def seed_database(db: AsyncSession, force_reset: bool = False) -> None:
    sample_password = (os.environ.get("SAMPLE_USER_PASSWORD") or "").strip() or secrets.token_urlsafe(24)

    existing = await db.execute(select(Workspace).where(Workspace.id == "ws-vektor"))
    ws = existing.scalar_one_or_none()
    if ws is not None and not force_reset:
        # Backfill password_hash on pre-existing seeded accounts if needed
        p_res = await db.execute(
            select(Participant).where(
                Participant.workspace_id == "ws-vektor",
                Participant.kind == "human",
            )
        )
        missing = [p for p in p_res.scalars().all() if not p.password_hash]
        if missing:
            # One hash for all: hashing is deliberately slow and these share one password.
            shared_hash = hash_password(sample_password)
            for p in missing:
                p.password_hash = shared_hash
            await db.commit()
        return

    if ws is not None and force_reset:
        await db.delete(ws)
        await db.commit()

    workspace = Workspace(
        id="ws-vektor",
        name="Vektor Labs",
        slug="vektor-labs",
        settings={
            "zero_trust_default": True,
            "auto_synthesize": True,
            "bridge_address": "ops@vektorlabs.ai",
        },
        created_at=_ago(hours=72),
    )
    db.add(workspace)

    participants = [
        # 3 Humans
        Participant(
            id="user-maya",
            workspace_id="ws-vektor",
            kind="human",
            name="Maya Chen",
            handle="maya",
            email="maya@vektorlabs.ai",
            password_hash=hash_password(sample_password),
            role="admin",
            title="Head of Product & Co-founder",
            avatar_color="#6366f1",
            clearance_level=4,
            scopes=["product", "engineering", "executive", "security", "external_comms"],
            capabilities=["approve_high_risk", "manage_policies", "external_reply"],
            agent_config={},
            created_at=_ago(hours=72),
        ),
        Participant(
            id="user-marcus",
            workspace_id="ws-vektor",
            kind="human",
            name="Marcus Vance",
            handle="marcus",
            email="marcus@vektorlabs.ai",
            password_hash=hash_password(sample_password),
            role="member",
            title="Principal Systems Engineer",
            avatar_color="#0ea5e9",
            clearance_level=3,
            scopes=["engineering", "product", "security"],
            capabilities=["approve_deploy", "architecture_signoff"],
            agent_config={},
            created_at=_ago(hours=72),
        ),
        Participant(
            id="user-elena",
            workspace_id="ws-vektor",
            kind="human",
            name="Elena Rostova",
            handle="elena",
            email="elena@designstudio.io",
            password_hash=hash_password(sample_password),
            role="contractor",
            title="Product Design & UX Contractor",
            avatar_color="#ec4899",
            clearance_level=1,
            scopes=["design", "product"],
            capabilities=["edit_specs", "review_ux"],
            agent_config={},
            created_at=_ago(hours=70),
        ),
        # 4 AI Agents
        Participant(
            id="agent-synthesizer",
            workspace_id="ws-vektor",
            kind="agent",
            name="Context Synthesizer",
            handle="synthesizer",
            email="synthesizer@agents.vektorlabs.ai",
            role="system_agent",
            title="Autonomous Living Spec & State Maintainer",
            avatar_color="#8b5cf6",
            clearance_level=4,
            scopes=["product", "engineering", "executive", "security", "design"],
            capabilities=["propose_spec_mutation", "refresh_state_summary", "compute_diff"],
            agent_config={"mode": "reactive+background", "requires_approval_for_spec": True},
            created_at=_ago(hours=72),
        ),
        Participant(
            id="agent-planner",
            workspace_id="ws-vektor",
            kind="agent",
            name="Execution Planner",
            handle="planner",
            email="planner@agents.vektorlabs.ai",
            role="system_agent",
            title="Task Graph & Risk Gate Orchestrator",
            avatar_color="#10b981",
            clearance_level=4,
            scopes=["product", "engineering", "executive", "security", "design"],
            capabilities=["propose_execution_tasks", "assign_workers", "flag_high_risk"],
            agent_config={"auto_flag_risk_levels": ["high"]},
            created_at=_ago(hours=72),
        ),
        Participant(
            id="agent-guardrail",
            workspace_id="ws-vektor",
            kind="agent",
            name="Guardrail & Query",
            handle="guardrail",
            email="guardrail@agents.vektorlabs.ai",
            role="system_agent",
            title="Zero-Trust Graph Query & Room Copilot",
            avatar_color="#f59e0b",
            clearance_level=4,
            scopes=["product", "engineering", "executive", "security", "design"],
            capabilities=["answer_with_provenance", "enforce_rbac_filter", "live_room_copilot"],
            agent_config={"strict_caller_rbac": True},
            created_at=_ago(hours=72),
        ),
        Participant(
            id="agent-atlas",
            workspace_id="ws-vektor",
            kind="agent",
            name="Atlas Code Agent",
            handle="atlas",
            email="atlas@agents.vektorlabs.ai",
            role="worker_agent",
            title="Autonomous Systems & Benchmark Worker",
            avatar_color="#06b6d4",
            clearance_level=3,
            scopes=["engineering", "product"],
            capabilities=["write_code", "run_benchmarks", "open_pr"],
            agent_config={"sandbox": "ephemeral-container", "mcp_tools": ["github.create_pr"]},
            created_at=_ago(hours=72),
        ),
    ]
    db.add_all(participants)

    # 3 Interconnected WorkNodes with tiered Zero-Trust Access Policies
    wn_inference = WorkNode(
        id="wn-inference-v2",
        workspace_id="ws-vektor",
        parent_id=None,
        node_type="project",
        title="Realtime Inference Engine v2",
        slug="realtime-inference-engine-v2",
        status="active",
        priority="p1",
        owner_id="user-marcus",
        access_policy={
            "min_clearance": 1,
            "allowed_roles": [],
            "required_scopes": [],
            "explicit_allow_ids": [],
            "explicit_deny_ids": [],
        },
        living_spec=SPEC_INFERENCE_BEFORE,
        spec_version=4,
        state_summary=(
            "Streaming inference v2 targets <120ms P99 TTFT over v2-mux WebSockets; "
            "Stage 1 shadow replay complete; Stage 2 canary pending backpressure fix and SLO tightening to 95ms."
        ),
        key_decisions=[
            "Use v2-mux binary WebSocket frames with 15s stateless resume heartbeats",
            "Gate Stage 2 us-west-2 canary behind human approval",
        ],
        embedding=compute_embedding(f"Realtime Inference Engine v2 {SPEC_INFERENCE_BEFORE}"),
        created_at=_ago(hours=48),
        updated_at=_ago(minutes=18),
    )

    wn_incident = WorkNode(
        id="wn-incident-ws",
        workspace_id="ws-vektor",
        parent_id="wn-inference-v2",
        node_type="incident",
        title="P0 Incident: WebSocket Backpressure Spike",
        slug="p0-websocket-backpressure-spike",
        status="blocked",
        priority="p0",
        owner_id="user-marcus",
        access_policy={
            "min_clearance": 2,
            "allowed_roles": ["admin", "member", "system_agent", "worker_agent"],
            "required_scopes": ["engineering"],
            "explicit_allow_ids": [],
            "explicit_deny_ids": [],
        },
        living_spec=SPEC_INCIDENT_BASE,
        spec_version=2,
        state_summary=(
            "P0 420ms frame delay on us-east-1 caused by slow-consumer ring-buffer lock contention; "
            "blocks Inference Engine v2 canary; per-socket 64KB bounded ring-buffer hotfix awaiting rollout."
        ),
        key_decisions=[
            "Isolate slow-consumer queues with 64KB drop-oldest bounded ring buffer",
        ],
        embedding=compute_embedding(f"P0 Incident WebSocket Backpressure Spike {SPEC_INCIDENT_BASE}"),
        created_at=_ago(hours=14),
        updated_at=_ago(minutes=25),
    )

    wn_acme = WorkNode(
        id="wn-client-acme",
        workspace_id="ws-vektor",
        parent_id=None,
        node_type="client",
        title="Enterprise Deal: Acme FinTech — Custom SLA & SOC2",
        slug="enterprise-deal-acme-fintech",
        status="review",
        priority="p0",
        owner_id="user-maya",
        access_policy={
            "min_clearance": 4,
            "allowed_roles": ["admin", "system_agent"],
            "required_scopes": ["executive"],
            "explicit_allow_ids": [],
            "explicit_deny_ids": [],
        },
        living_spec=SPEC_ACME_BEFORE,
        spec_version=3,
        state_summary=(
            "$480k ARR 3-year Acme FinTech deal in legal redline; legal@acmefintech.io requests 99.99% SLA, "
            "<95ms P99 latency guarantee, and 15m P0 response."
        ),
        key_decisions=[
            "Committed to dedicated single-tenant VPC + zero edge data retention",
        ],
        embedding=compute_embedding(f"Enterprise Deal Acme FinTech Custom SLA SOC2 $480k ARR {SPEC_ACME_BEFORE}"),
        created_at=_ago(hours=36),
        updated_at=_ago(minutes=12),
    )

    db.add_all([wn_inference, wn_incident, wn_acme])

    edges = [
        NodeEdge(
            id="edge-inc-blocks-inf",
            workspace_id="ws-vektor",
            source_node_id="wn-incident-ws",
            target_node_id="wn-inference-v2",
            relation_type="blocks",
            created_by_id="agent-planner",
            created_at=_ago(hours=13),
        ),
        NodeEdge(
            id="edge-acme-dep-inf",
            workspace_id="ws-vektor",
            source_node_id="wn-client-acme",
            target_node_id="wn-inference-v2",
            relation_type="depends_on",
            created_by_id="user-maya",
            created_at=_ago(hours=24),
        ),
        NodeEdge(
            id="edge-inc-informs-acme",
            workspace_id="ws-vektor",
            source_node_id="wn-incident-ws",
            target_node_id="wn-client-acme",
            relation_type="informs",
            created_by_id="agent-synthesizer",
            created_at=_ago(hours=4),
        ),
    ]
    db.add_all(edges)

    # Stream Events
    ev_inf_1 = StreamEvent(
        id="se-inf-1",
        workspace_id="ws-vektor",
        work_node_id="wn-inference-v2",
        author_id="user-marcus",
        event_type="message",
        content="Stage 1 shadow traffic replay finished with 0.00% schema mismatches across 2.4M tokens. @atlas is benchmarking ring-buffer isolation before we greenlight us-west-2 canary.",
        summary="Stage 1 shadow replay completed cleanly; ring-buffer benchmark underway.",
        requires_human_attention=False,
        attention_status="none",
        created_at=_ago(hours=5),
    )
    ev_inf_2 = StreamEvent(
        id="se-inf-2",
        workspace_id="ws-vektor",
        work_node_id="wn-inference-v2",
        author_id="user-maya",
        event_type="message",
        content="@synthesizer Customer security & enterprise tier needs tighter TTFT — let's tighten our streaming TTFT SLO to <95ms P99 and add a backpressure circuit breaker shedding batch frames above queue depth 512.",
        summary="Maya requested tightening TTFT SLO to <95ms P99 and adding a backpressure circuit breaker.",
        requires_human_attention=False,
        attention_status="none",
        created_at=_ago(minutes=22),
    )
    ev_inf_prop = StreamEvent(
        id="se-inf-prop",
        workspace_id="ws-vektor",
        work_node_id="wn-inference-v2",
        author_id="agent-synthesizer",
        event_type="agent_proposal",
        content=(
            "Suggested 2 changes:\n"
            "• Tightens TTFT SLO from `< 120ms P99` to `< 95ms P99`\n"
            "• Adds backpressure circuit breaker at queue depth > 512\n"
            "• Adds a task for `@atlas` to build it"
        ),
        summary="Tighten TTFT to <95ms and add a circuit breaker, and add 1 task",
        metadata_json={"mutation_ids": ["mut-inf-prop-spec", "mut-inf-prop-task"]},
        requires_human_attention=True,
        attention_status="open",
        attention_reason="approval_request",
        parent_event_id="se-inf-2",
        created_at=_ago(minutes=20),
    )

    ev_inc_1 = StreamEvent(
        id="se-inc-1",
        workspace_id="ws-vektor",
        work_node_id="wn-incident-ws",
        author_id="agent-atlas",
        event_type="agent_response",
        content="Reproduced lock contention under 1,200 slow-consumer sockets in load harness. Per-socket 64KB drop-oldest ring buffer reduces P99 frame delay from 420ms to 31ms.",
        summary="Atlas verified 64KB per-socket ring buffer drops P99 delay from 420ms to 31ms.",
        requires_human_attention=False,
        attention_status="none",
        created_at=_ago(hours=3),
    )
    ev_inc_bridge = StreamEvent(
        id="se-inc-bridge",
        workspace_id="ws-vektor",
        work_node_id="wn-incident-ws",
        author_id="agent-guardrail",
        event_type="external_email_in",
        content=(
            "**Inbound Email from `cto@acmefintech.io`** — *Subject: Latency spikes on staging stream endpoint*\n\n"
            "We noticed 400ms+ jitter spikes during our staging load test at 14:10 UTC. Can Vektor confirm whether the WebSocket backpressure patch will land before tomorrow's architecture sign-off?"
        ),
        summary="External CTO escalation from cto@acmefintech.io regarding 400ms+ WebSocket jitter spikes",
        metadata_json={
            "external_from": "cto@acmefintech.io",
            "external_to": "ops@vektorlabs.ai",
            "subject": "Latency spikes on staging stream endpoint",
            "bridge_message_id": "ebm-inc-1",
            "routing_confidence": 0.96,
        },
        requires_human_attention=True,
        attention_status="open",
        attention_reason="external_bridge",
        created_at=_ago(minutes=28),
    )

    ev_acme_bridge = StreamEvent(
        id="se-acme-bridge",
        workspace_id="ws-vektor",
        work_node_id="wn-client-acme",
        author_id="agent-guardrail",
        event_type="external_email_in",
        content=(
            "**Inbound Email from `legal@acmefintech.io`** — *Subject: Redline v2: 99.99% SLA & 15-min P0 response*\n\n"
            "Attached is our final redline for the $480k ARR MSA. We require 99.99% monthly uptime, <95ms P99 TTFT commitment, and a 15-minute P0 incident SLA before Friday signature."
        ),
        summary="Acme Legal redline demands 99.99% uptime, <95ms P99 TTFT, and 15-min P0 response",
        metadata_json={
            "external_from": "legal@acmefintech.io",
            "external_to": "ops@vektorlabs.ai",
            "subject": "Redline v2: 99.99% SLA & 15-min P0 response",
            "bridge_message_id": "ebm-acme-1",
            "routing_confidence": 0.98,
        },
        requires_human_attention=True,
        attention_status="open",
        attention_reason="external_bridge",
        created_at=_ago(minutes=16),
    )
    ev_acme_prop = StreamEvent(
        id="se-acme-prop",
        workspace_id="ws-vektor",
        work_node_id="wn-client-acme",
        author_id="agent-synthesizer",
        event_type="agent_proposal",
        content=(
            "Suggested 2 changes from Acme's email:\n"
            "• Updates uptime SLA from `99.95%` to `99.99%`\n"
            "• Adds `< 95ms P99` TTFT commitment & `15 minutes` P0 response\n"
            "• Adds a high-risk sign-off task for `@maya`"
        ),
        summary="Accept Acme's SLA terms (99.99%, <95ms P99), and add 1 sign-off task",
        metadata_json={"mutation_ids": ["mut-acme-prop-spec", "mut-acme-prop-task"]},
        requires_human_attention=True,
        attention_status="open",
        attention_reason="approval_request",
        parent_event_id="se-acme-bridge",
        created_at=_ago(minutes=12),
    )
    db.add_all([ev_inf_1, ev_inf_2, ev_inf_prop, ev_inc_1, ev_inc_bridge, ev_acme_bridge, ev_acme_prop])

    # Execution Tasks
    tasks = [
        ExecutionTask(
            id="task-inf-1",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            title="Implement v2-mux binary frame adaptive windowing",
            description="Complete WebSocket frame multiplexer with stateless 15s resume tokens.",
            assignee_id="agent-atlas",
            status="done",
            priority="p1",
            dependencies=[],
            approval_required=False,
            risk_level="low",
            created_by_id="user-marcus",
            created_at=_ago(hours=36),
            updated_at=_ago(hours=12),
        ),
        ExecutionTask(
            id="task-inf-2",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            title="Benchmark ring-buffer backpressure under 2k concurrent streams",
            description="Run synthetic slow-consumer chaos suite and attach P99 latency percentile chart.",
            assignee_id="agent-atlas",
            status="in_progress",
            priority="p1",
            dependencies=["task-inf-1"],
            approval_required=False,
            risk_level="medium",
            created_by_id="agent-planner",
            created_at=_ago(hours=6),
            updated_at=_ago(minutes=45),
        ),
        ExecutionTask(
            id="task-inf-3",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            title="Design streaming connection health & jitter telemetry panel",
            description="Create clean latency percentile & reconnect indicator tokens for dashboard UI.",
            assignee_id="user-elena",
            status="todo",
            priority="p2",
            dependencies=[],
            approval_required=False,
            risk_level="low",
            created_by_id="user-maya",
            created_at=_ago(hours=20),
            updated_at=_ago(hours=20),
        ),
        ExecutionTask(
            id="task-inf-4",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            title="Promote us-west-2 Stage 2 canary deployment (15% live traffic)",
            description="High-risk production canary rollout gated on P0 backpressure fix.",
            assignee_id="user-marcus",
            status="awaiting_approval",
            priority="p0",
            dependencies=["task-inf-2", "task-inc-1"],
            approval_required=True,
            risk_level="high",
            created_by_id="agent-planner",
            created_at=_ago(hours=2),
            updated_at=_ago(minutes=30),
        ),
        ExecutionTask(
            id="task-inf-proposed",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            title="Implement backpressure circuit breaker (queue depth > 512)",
            description="Shed non-priority batch frames when per-edge queue depth exceeds 512 to preserve <95ms P99 TTFT.",
            assignee_id="agent-atlas",
            status="proposed",
            priority="p1",
            dependencies=["task-inf-2"],
            approval_required=False,
            risk_level="medium",
            source_event_id="se-inf-2",
            source_mutation_id="mut-inf-prop-task",
            created_by_id="agent-planner",
            created_at=_ago(minutes=20),
            updated_at=_ago(minutes=20),
        ),
        ExecutionTask(
            id="task-inc-1",
            workspace_id="ws-vektor",
            work_node_id="wn-incident-ws",
            title="Deploy 64KB drop-oldest ring-buffer hotfix to us-east-1",
            description="Production hotfix mitigating 420ms WebSocket backpressure spikes.",
            assignee_id="user-marcus",
            status="awaiting_approval",
            priority="p0",
            dependencies=[],
            approval_required=True,
            risk_level="high",
            source_event_id="se-inc-1",
            created_by_id="agent-planner",
            created_at=_ago(hours=2),
            updated_at=_ago(minutes=35),
        ),
        ExecutionTask(
            id="task-acme-1",
            workspace_id="ws-vektor",
            work_node_id="wn-client-acme",
            title="Executive sign-off on 99.99% uptime SLA & 15m P0 commitment",
            description="High-risk contractual SLA upgrade tied to $480k ARR Acme FinTech MSA.",
            assignee_id="user-maya",
            status="proposed",
            priority="p0",
            dependencies=["task-inf-4"],
            approval_required=True,
            risk_level="high",
            source_event_id="se-acme-bridge",
            source_mutation_id="mut-acme-prop-task",
            created_by_id="agent-planner",
            created_at=_ago(minutes=12),
            updated_at=_ago(minutes=12),
        ),
    ]
    db.add_all(tasks)

    # State Mutation Logs (Immutable Provenance Ledger)
    mutations = [
        StateMutationLog(
            id="mut-inf-init",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            target_type="living_spec",
            target_id="wn-inference-v2",
            mutation_type="spec_patch",
            actor_id="user-marcus",
            title="Established Realtime Inference v2 baseline spec (v4)",
            rationale="Baseline architecture & 120ms P99 TTFT target approved after Stage 1 replay",
            before_state={"spec_version": 3},
            after_state={"spec_version": 4, "living_spec": SPEC_INFERENCE_BEFORE},
            diff_unified="--- a/living_spec.md\n+++ b/living_spec.md\n@@ -1 +1 @@\n+Baseline v4 locked after Stage 1 replay",
            approval_status="approved",
            reviewed_by_id="user-maya",
            reviewed_at=_ago(hours=10),
            review_note="LGTM for Stage 1 milestone",
            created_at=_ago(hours=10),
        ),
        StateMutationLog(
            id="mut-inf-prop-spec",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            target_type="living_spec",
            target_id="wn-inference-v2",
            mutation_type="spec_patch",
            actor_id="agent-synthesizer",
            source_event_id="se-inf-2",
            title="Tighten TTFT SLO to <95ms P99 & add queue > 512 circuit breaker",
            rationale="Maya asked for this in the conversation",
            before_state={"living_spec": SPEC_INFERENCE_BEFORE, "spec_version": 4},
            after_state={
                "living_spec": SPEC_INFERENCE_PROPOSED,
                "state_summary": (
                    "Streaming inference v2 targets <95ms P99 TTFT over v2-mux WebSockets with "
                    "queue>512 backpressure circuit breaker; Stage 2 canary awaits backpressure hotfix."
                ),
            },
            diff_unified=generate_unified_diff(SPEC_INFERENCE_BEFORE, SPEC_INFERENCE_PROPOSED),
            approval_status="pending_approval",
            created_at=_ago(minutes=20),
        ),
        StateMutationLog(
            id="mut-inf-prop-task",
            workspace_id="ws-vektor",
            work_node_id="wn-inference-v2",
            target_type="execution_task",
            target_id="task-inf-proposed",
            mutation_type="task_create",
            actor_id="agent-planner",
            source_event_id="se-inf-2",
            title="Add task: Implement backpressure circuit breaker (@atlas)",
            rationale="The circuit breaker has to be built",
            before_state={},
            after_state={
                "task_id": "task-inf-proposed",
                "title": "Implement backpressure circuit breaker (queue depth > 512)",
                "assignee_id": "agent-atlas",
                "risk_level": "medium",
            },
            diff_unified="+ Task: Implement backpressure circuit breaker (queue depth > 512) -> @atlas",
            approval_status="pending_approval",
            created_at=_ago(minutes=20),
        ),
        StateMutationLog(
            id="mut-acme-prop-spec",
            workspace_id="ws-vektor",
            work_node_id="wn-client-acme",
            target_type="living_spec",
            target_id="wn-client-acme",
            mutation_type="spec_patch",
            actor_id="agent-synthesizer",
            source_event_id="se-acme-bridge",
            title="Update Acme SLA redline to 99.99% uptime, <95ms P99, 15m P0 response",
            rationale="Acme's legal team asked for this by email",
            before_state={"living_spec": SPEC_ACME_BEFORE, "spec_version": 3},
            after_state={
                "living_spec": SPEC_ACME_PROPOSED,
                "state_summary": (
                    "$480k ARR Acme FinTech deal pending executive approval of 99.99% uptime SLA, "
                    "<95ms P99 TTFT guarantee, and 15-minute P0 response."
                ),
            },
            diff_unified=generate_unified_diff(SPEC_ACME_BEFORE, SPEC_ACME_PROPOSED),
            approval_status="pending_approval",
            created_at=_ago(minutes=12),
        ),
        StateMutationLog(
            id="mut-acme-prop-task",
            workspace_id="ws-vektor",
            work_node_id="wn-client-acme",
            target_type="execution_task",
            target_id="task-acme-1",
            mutation_type="task_create",
            actor_id="agent-planner",
            source_event_id="se-acme-bridge",
            title="Add task: [HIGH RISK] Executive SLA sign-off (@maya)",
            rationale="A 99.99% uptime promise in a contract needs a leader's sign-off",
            before_state={},
            after_state={
                "task_id": "task-acme-1",
                "title": "Executive sign-off on 99.99% uptime SLA & 15m P0 commitment",
                "assignee_id": "user-maya",
                "risk_level": "high",
                "approval_required": True,
            },
            diff_unified="+ Task: [HIGH RISK] Executive sign-off on 99.99% uptime SLA -> @maya",
            approval_status="pending_approval",
            created_at=_ago(minutes=12),
        ),
    ]
    db.add_all(mutations)

    # External Bridge Messages
    bridge_msgs = [
        ExternalBridgeMessage(
            id="ebm-inc-1",
            workspace_id="ws-vektor",
            direction="inbound",
            channel="email",
            external_from="cto@acmefintech.io",
            external_to="ops@vektorlabs.ai",
            subject="Latency spikes on staging stream endpoint",
            raw_body=(
                "Hi Vektor team — we noticed 400ms+ jitter spikes during our staging load test at 14:10 UTC. "
                "Can you confirm whether the WebSocket backpressure patch will land before tomorrow's architecture sign-off?"
            ),
            classified_intent="incident_escalation",
            urgency="high",
            routed_work_node_id="wn-incident-ws",
            stream_event_id="se-inc-bridge",
            routing_confidence=0.96,
            routing_rationale="Matched WebSocket backpressure & 400ms latency keywords to active P0 incident node.",
            status="routed",
            created_at=_ago(minutes=28),
        ),
        ExternalBridgeMessage(
            id="ebm-acme-1",
            workspace_id="ws-vektor",
            direction="inbound",
            channel="email",
            external_from="legal@acmefintech.io",
            external_to="ops@vektorlabs.ai",
            subject="Redline v2: 99.99% SLA & 15-min P0 response",
            raw_body=(
                "Attached is our final redline for the $480k ARR MSA. We require 99.99% monthly uptime, "
                "<95ms P99 TTFT commitment, and a 15-minute P0 incident SLA before Friday signature."
            ),
            classified_intent="contract_sla_redline",
            urgency="critical",
            routed_work_node_id="wn-client-acme",
            stream_event_id="se-acme-bridge",
            routing_confidence=0.98,
            routing_rationale="Matched Acme FinTech MSA, $480k ARR, and SLA redline to restricted Acme client node.",
            status="routed",
            created_at=_ago(minutes=16),
        ),
    ]
    db.add_all(bridge_msgs)

    # Pre-seeded past LiveRoomSession example (ended) so provenance history is rich
    past_room = LiveRoomSession(
        id="room-inf-arch",
        workspace_id="ws-vektor",
        work_node_id="wn-inference-v2",
        title="v2-mux Protocol & Shadow Replay Review",
        status="ended",
        started_by_id="user-marcus",
        participant_ids=["user-marcus", "user-maya", "agent-guardrail"],
        transcript_segments=[
            {
                "id": "seg-1",
                "speaker_id": "user-marcus",
                "speaker_name": "Marcus Vance",
                "text": "Shadow replay hit 2.4M tokens cleanly. Ready to gate Stage 2 canary behind backpressure fix.",
                "timestamp": _ago(hours=6).isoformat(),
            },
            {
                "id": "seg-2",
                "speaker_id": "agent-guardrail",
                "speaker_name": "Active Room Agent",
                "text": "Logged decision: Stage 2 canary requires P0 backpressure task completion and human approval.",
                "timestamp": _ago(hours=6).isoformat(),
            },
        ],
        canvas_notes=[
            {
                "id": "note-1",
                "kind": "decision",
                "text": "Gate Stage 2 canary deployment on P0 WebSocket backpressure verification",
                "author_id": "agent-guardrail",
                "resolved": True,
                "created_at": _ago(hours=6).isoformat(),
            }
        ],
        webrtc_room_token="rtc-vektor-inf-arch-ended",
        started_at=_ago(hours=6, minutes=30),
        ended_at=_ago(hours=6),
    )
    db.add(past_room)

    await db.commit()
