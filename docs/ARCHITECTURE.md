# DecisionContext System Architecture

**DecisionContext** is a self-hosted **living spec and decision graph** for teams and their AI coding agents. Agents read why past decisions were made and propose changes; people approve them. Chat, tasks, calls and email hang off the same graph, so the context behind a decision stays with it instead of scattering across separate tools.

---

## 1. Core Architectural Philosophy

1. **No App Silos:** Conversations (`StreamEvent`), specifications (`WorkNode.living_spec`), actionable work (`ExecutionTask`), external emails (`ExternalBridgeMessage`), and synchronous meetings (`LiveRoomSession`) are anchored directly onto a single graph of `WorkNode` entities.
2. **Self-Updating State:** Stream messages, emails and meeting recaps trigger background agents (`Context Synthesizer`, `Execution Planner`, `Meeting Summarizer`) that propose atomic, diffed mutations to `living_spec`, `state_summary`, and `ExecutionTasks`. AI work never blocks the human action that triggered it.
3. **Provenance & Zero-Trust Context:** Every mutation is recorded in an immutable `StateMutationLog` linking `actor_id`, `source_event_id` or `source_live_room_id`, `before_state`, `after_state`, and `diff_unified`. Every read, Graph Query, and WebSocket broadcast enforces `WorkNode.access_policy` against the requesting principal's clearance level and scopes.

---

## 2. System Flow & Living State Graph

```mermaid
flowchart LR
    subgraph Inputs["Live Inputs (Human, External, Synchronous)"]
        H["Human Stream Message (@agent)"]
        E["External Comms Bridge (Email / Webhook)"]
        L["In-Context Live Room (Transcript + Canvas)"]
    end

    subgraph Agents["Agentic Runtime (OpenRouter, Bedrock or OpenAI-compatible)"]
        BR["Bridge Router Agent"]
        SYN["Context Synthesizer Agent"]
        PLN["Execution Planner Agent"]
        ARM["Active Room Agent"]
        GRD["Context Guardrail & Query Agent"]
    end

    subgraph Graph["Single Source of Truth (PostgreSQL + pgvector + RLS)"]
        WN["WorkNode (living_spec, state_summary, access_policy)"]
        SE["StreamEvent (Anchored Stream)"]
        ET["ExecutionTask (Human / Agent Assignees)"]
        SML["StateMutationLog (Immutable Provenance Ledger)"]
    end

    subgraph Views["3 Seamless Views + Overlay"]
        FF["1. Focus Feed (Approval & Triage Inbox)"]
        WS["2. Work Node Split-Screen (Spec + Tasks | Stream)"]
        LR["3. Live Room Overlay (Voice/Video + Canvas)"]
    end

    H --> SYN
    E --> BR --> SE --> SYN
    L --> ARM --> SYN
    SYN --> SML
    SYN --> PLN --> ET
    PLN --> SML
    SML -->|pending_approval| FF
    FF -->|Approve / Edit & Apply| WN
    FF -->|Approve| ET
    WN --- WS
    SE --- WS
    ET --- WS
    L --- LR
    GRD -->|RBAC Filtered Query| WN
    GRD -->|Provenance Citations| SML
```

---

## 3. Unified Data Model Overview

| Entity | Role in Graph | Key Fields |
|---|---|---|
| `workspaces` | Tenant boundary | `id`, `name`, `slug`, `settings` |
| `participants` | Unified Humans & AI Agents | `kind` (`human`/`agent`), `role`, `clearance_level` (1–4), `scopes`, `capabilities` |
| `work_nodes` | Core Living State unit | `parent_id`, `node_type`, `status`, `access_policy`, `living_spec`, `spec_version`, `state_summary`, `embedding` (`vector(384)`) |
| `node_edges` | Typed cross-node graph links | `source_node_id`, `target_node_id`, `relation_type` (`blocks`, `depends_on`, `informs`, `escalated_from`, `relates_to`) |
| `stream_events` | Anchored comms & proposals | `work_node_id`, `author_id`, `event_type`, `content`, `requires_human_attention`, `attention_status`, `attention_reason` |
| `execution_tasks` | Work items for Humans/Agents | `work_node_id`, `assignee_id`, `status`, `dependencies`, `approval_required`, `risk_level`, `source_mutation_id` |
| `live_room_sessions` | Co-execution rooms | `work_node_id`, `status`, `participant_ids`, `transcript_segments`, `canvas_notes`, `webrtc_room_token` |
| `state_mutation_logs` | Immutable provenance ledger | `target_type`, `target_id`, `actor_id`, `source_event_id`, `source_live_room_id`, `diff_unified`, `approval_status` |
| `external_bridge_messages` | Email/webhook gateway | `direction`, `external_from`, `external_to`, `classified_intent`, `routed_work_node_id`, `routing_confidence` |

---

## 4. Zero-Trust RBAC & Row-Level Security

Every `WorkNode` carries an `access_policy` JSON object:

```json
{
  "min_clearance": 2,
  "allowed_roles": ["admin", "member"],
  "required_scopes": ["engineering"],
  "explicit_allow_ids": [],
  "explicit_deny_ids": []
}
```

Enforcement runs at three layers:
1. **Database Layer (PostgreSQL RLS):** Session variables `app.current_actor_id`, `app.current_actor_clearance`, `app.current_actor_role`, and `app.current_actor_scopes` enforce row filtering natively inside PostgreSQL (`backend/db/schema.postgres.sql`).
2. **Application Layer (`backend/app/core/rbac.py`):** Evaluates `can_access_node(actor, node)` across all REST endpoints (`403` on unauthorized direct access), Focus Feed triage items, External Bridge logs, and Guardrail Graph Queries (strictly redacting unauthorized nodes without leaking titles or facts).
3. **Real-Time Layer (`backend/app/core/realtime.py`):** Every WebSocket and SSE subscriber registers its `actor_id`. Broadcasts tied to a `WorkNode` are filtered per connection before emission.

---

## 5. Agentic Runtime & MCP Extensibility

- **Context Synthesizer Agent (`backend/app/agents/synthesizer.py`):** Converts unstructured stream chatter, external emails, and live room decisions into structured markdown spec patches, unified diffs, and compressed `state_summary` snapshots.
- **Execution Planner Agent (`backend/app/agents/planner.py`):** Decomposes spec changes into `ExecutionTasks`, assigns them to humans or worker agents (e.g., `@atlas`), and sets `approval_required=true` for high-risk actions (production deploys, legal SLAs, security changes).
- **Meeting Summarizer Agent (`backend/app/agents/meeting_summarizer.py`):** Live rooms make no LLM call per spoken sentence. Lines are appended atomically (`core/room_state.py`), explicit `Decision:` / `Action item:` markers become canvas notes locally, and only explicit `@agent` questions are answered (in the background). Summaries cost one call each: on demand (`POST /api/live-rooms/{id}/summary`, incremental since the last summary) and once after the call ends, which also yields one combined spec proposal and the action-item tasks.
- **Context Guardrail & Query Agent (`backend/app/agents/guardrail.py`):** Performs RBAC-partitioned semantic + lexical search across `WorkNodes`, `StreamEvents`, `ExecutionTasks`, and `StateMutationLogs`, citing exact provenance IDs. The LLM context also carries recent node activity (stream, email, meeting recaps), readable linked chat and an in-progress meeting's latest lines, each capped so a query stays around 1–2k tokens.
- **Catch-up briefs (`backend/app/core/catch_up.py`, `GET /api/nodes/{id}/catch-up`):** "Since you were here" per participant and node, built from approved mutations, tasks and stream events with no LLM call: what needs you (pending approvals, task gates, mentions, unanswered email), the spec diff since your last view, decisions, meeting recaps, email, finished/new tasks and discussion. `node_views` stores each participant's last view; the workspace bootstrap returns `changes_since_view` per node for the sidebar. An optional prose summary (`POST .../catch-up/summary`) is one capped LLM call, on request only.
- **Approvals merge, not overwrite:** a spec proposal records the spec it was written against; approving it after the spec moved on replays only its own edits (`core/diffing.py:merge_spec_change`) and returns `409` when edits overlap.
- **MCP Tool Registry (`backend/app/agents/tools.py` & `/api/mcp/tools`):** Modular tool descriptors ready to bind real Model Context Protocol servers (GitHub PRs, SMTP outbound mail, PagerDuty, Linear import) into agent execution loops.
