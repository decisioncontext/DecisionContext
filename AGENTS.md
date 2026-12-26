# AGENTS.md — DecisionContext Engineering & Agent Integration Guide

DecisionContext is a self-hosted **living spec and decision graph** for teams and their AI coding agents. Humans and agents share one real-time graph of **Work Nodes**, which also carries the chat, tasks, calls and email behind each decision instead of leaving them in separate apps.

---

## 1. Repository Map

- `backend/` — FastAPI async application, SQLAlchemy ORM (`app/models.py`), Pydantic schemas (`app/schemas.py`), Zero-Trust RBAC & token auth (`app/core/auth.py`, `app/core/rbac.py`), WebSocket realtime (`app/core/realtime.py`), routers (`app/routers/`), built-in agent definitions (`app/agents/`), Alembic migrations (`alembic/`), Postgres DDL & RLS (`db/schema.postgres.sql`), and tests (`tests/`).
- `frontend/` — Next.js + TypeScript UI (`src/lib/types.ts`, `src/lib/api.ts`, `src/components/`).
- `mcp/` — Zero-dependency stdio MCP bridge (`mcp/decisioncontext_mcp.py`) for local device agents, `mcp/decisioncontext_connect.py` (connects every coding agent on a computer), `mcp/decisioncontext_capture.py`, Claude Code, Codex and Gemini CLI hooks that send session decisions for approval, `mcp/decisioncontext_scan.py` (decisions in git history) and `mcp/decisioncontext_check.py` (a change against decisions).
- `benchmark/` — Measures whether coding agents keep to a team's decisions.
- `start.sh` — One command for new users: runs `scripts/dev.sh`, also in the background (`--background`, `--status`, `--stop`).
- `scripts/dev.sh` — Local development runner (Frontend on `:3001`, Backend API on `:8001`).

---

## 2. Build, Migration & Test Commands

Run commands inside the workspace without deleting or mutating `backend/.venv/` or `frontend/.next/`:

```bash
# Start full local dev environment (Frontend :3001, Backend :8001)
./scripts/dev.sh

# Backend database migrations
cd backend && .venv/bin/alembic upgrade head

# Backend test suite
cd backend && .venv/bin/pytest -v tests/

# Frontend TypeScript check
cd frontend && npx tsc --noEmit

# Isolated frontend production build verification (keeps live .next intact)
cd frontend && NEXT_DIST_DIR=.next-verify npm run build
```

---

## 3. Architectural & Security Conventions

1. **Unified WorkNode Graph (No App Silos):** Communication (`StreamEvent`), specifications (`living_spec`, `state_summary`), actionable work (`ExecutionTask`), live rooms (`LiveRoomSession`), and external email (`ExternalBridgeMessage`) are all anchored directly to a `WorkNode`.
2. **Audit Provenance (`StateMutationLog`):** Every change to `living_spec` or `ExecutionTask`—whether made by a human or a local/cloud agent—must record provenance (`who/which agent`, timestamp, source event, unified diff).
3. **Zero-Trust Context & Per-Node RBAC:**
   - Access checks (`can_access_node`, `require_node_access`) evaluate clearance levels (`L1`–`L4`), explicit allow/block lists, and node `access_policy` on every read, write, query, realtime broadcast, and MCP tool invocation.
   - Local device agents authenticate via revocable Bearer keys (`ctx_agt_...`) backed by SHA-256 hashes in `agent_api_keys` and capped at `clearance_level <= owner.clearance_level`.
4. **Human-Only Safety Gates (Strictly Enforced for Agent Tokens):**
   Device agent keys (`ctx_agt_...`) are blocked (`403 Forbidden`) from:
   - Workspace admin operations (`require_workspace_admin`, workspace settings/AI/SMTP edits).
   - Clearing high-risk or `approval_required` task gates (`POST /api/tasks/{task_id}/approve`).
   - Creating workspace invitations (`POST /api/auth/invites`).
   - Modifying `WorkNode.access_policy` or deleting `WorkNode` records.
   - Sending email or meeting invitations to people outside the workspace, and deleting files other people added.
5. **Auth & Secrets:**
   - Never hardcode fallback signing secrets or re-introduce wildcard CORS with credentials.
   - Store agent/user secrets hashed (`hash_token` / PBKDF2); always return plaintext `ctx_agt_...` tokens only once at creation or rotation.
   - Normalize datetimes from SQLite before UTC comparisons (SQLite drops `tzinfo` on `DateTime(timezone=True)` round-trips).

---

## 4. Connecting Local Device Agents (Claude Code, Codex, Antigravity, Cursor and others)

Users can register a local agent and generate a scoped `ctx_agt_...` token in **Workspace Settings → Device Agents** (or via `/api/device-agents`). `python3 mcp/decisioncontext_connect.py` finds the coding agents on a computer and connects them all. `docs/agents-mcp.md` has the settings for each. By hand, agents connect using MCP in either of two modes:

### Option A: Native Streamable HTTP MCP (Recommended)
- Endpoint: `http://localhost:8001/mcp` (alias: `http://localhost:8001/api/mcp/rpc`, or via the frontend proxy at `http://localhost:3001/api/mcp/rpc`)
- Header: `Authorization: Bearer ctx_agt_<token>`

Example **Claude Code** / **Cursor** configuration (`mcpServers`):
```json
{
  "mcpServers": {
    "decisioncontext": {
      "type": "http",
      "url": "http://localhost:8001/mcp",
      "headers": {
        "Authorization": "Bearer ctx_agt_YOUR_TOKEN"
      }
    }
  }
}
```

Example **OpenAI Codex** configuration (`~/.codex/config.toml`):
```toml
[mcp_servers.decisioncontext]
url = "http://localhost:8001/mcp"
bearer_token_env_var = "DECISIONCONTEXT_AGENT_TOKEN"
```

### Option B: Stdio MCP Bridge (Universal Fallback)
Any stdio-only MCP client can invoke the zero-dependency Python 3 bridge:
```bash
DECISIONCONTEXT_URL=http://localhost:8001 \
DECISIONCONTEXT_AGENT_TOKEN=ctx_agt_YOUR_TOKEN \
python3 mcp/decisioncontext_mcp.py
```
Pass `--check` to verify connectivity and agent authentication before running in an IDE or CLI harness.

### Exposed MCP Tools & Resources
- **Tools:** `get_workspace_overview`, `list_accessible_nodes`, `get_node_context`, `get_decision_history`, `get_node_catch_up`, `search_work_graph` (Zero-Trust guardrail retrieval), `post_node_stream_event`, `create_execution_task`, `update_execution_task`, `propose_spec_update` (creates an approval-gated `StreamEvent` / mutation proposal rather than bypassing human review), `record_decisions` (one approval-gated proposal per decision; repeats are ignored).
- **Resources:** `decisioncontext://nodes/{node_id}` returning the structured spec, compressed `state_summary`, and open execution tasks within the agent's RBAC clearance.
