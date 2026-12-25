# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

## Product Goal

DecisionContext aims to **replace** the separate chat, docs, ticket, email and meeting tools startups use with one place where humans and agents work, so context never scatters and people move faster. Context must stay **live**: a message, meeting or decision should update the spec, tasks and every connected viewer in real time, never through batch jobs or delayed syncs. It is not an aggregator of those tools. When choosing between designs, prefer the option that keeps context on the `WorkNode` and gets someone to a decision or action in fewer steps, over adding another separate surface. Outside parties who stay on email or webhooks are reached through the External Comms Bridge, not through integrations with the tools being replaced.

The imported AGENTS.md above is the canonical source for the repo map, the main commands and the security invariants. Everything below adds to it; it does not repeat it.

## Additional Commands

```bash
# Single test file / single test (run from backend/, pytest.ini sets pythonpath=. and asyncio_mode=auto)
cd backend && .venv/bin/pytest -v tests/test_device_agents_mcp.py
cd backend && .venv/bin/pytest -v tests/test_decisioncontext_api.py::test_seed_integrity_and_health
cd backend && .venv/bin/pytest -v -k "approve"

# Run backend / frontend individually
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
cd frontend && npm run dev -- --hostname 127.0.0.1 --port 3001

# New Alembic migration (versions are hand-numbered: 0001_, 0002_, ...)
cd backend && .venv/bin/alembic revision -m "describe_change"

# Postgres 16 + pgvector stack
docker compose up --build

# Local LiveKit media server for calls (writes LIVEKIT_* into backend/.env; restart backend after)
./scripts/livekit-dev.sh

# Verify the stdio MCP bridge against a running backend
DECISIONCONTEXT_URL=http://localhost:8001 DECISIONCONTEXT_AGENT_TOKEN=ctx_agt_... python3 mcp/decisioncontext_mcp.py --check
```

## Configuration & Environment Gotchas

- `app/config.py` `Settings` reads `backend/.env` and **fails closed by default** (`app_env=production`, sample workspace, auto-create-tables and server credential fallback all off). `validate_startup_config` rejects weak `AUTH_SECRET_KEY` values. `scripts/dev.sh` creates a dev `.env` with random secrets the first time it runs, if none exists.
- `get_settings()` uses `lru_cache`. Each test module sets `os.environ` (temp SQLite DB, `OPENROUTER_API_KEY=""`, `ENABLE_SAMPLE_WORKSPACE=true`, and so on) *before* importing `app.main`, then calls `get_settings.cache_clear()`. Follow the same pattern in new test modules.
- With no `OPENROUTER_API_KEY` set, the agents in `app/agents/` fall back to deterministic offline logic. Tests rely on this, so keep an offline path whenever you change agent code. `llm_provider.OpenRouterClient` is the only LLM entry point, for OpenRouter, Bedrock and OpenAI-compatible servers; pass it `connection=openrouter_client.connection(integ)`. Per-workspace AI/SMTP credentials stored in settings are used first; server env credentials are used only when `ALLOW_SERVER_CREDENTIAL_FALLBACK=true`.
- SQLite is the default (`backend/decisioncontext.db`). Alembic uses `render_as_batch` for SQLite. `db/schema.postgres.sql` is the canonical Postgres DDL, including RLS. Keep it in sync with `models.py` and the migrations.

## Architecture Big Picture

- **Actor resolution** (`core/rbac.py:resolve_actor`, wired through `routers/helpers.py:get_current_actor`) runs first for every request. The order is: Bearer `ctx_agt_` key → Bearer/cookie JWT session → sample-workspace fallback. A key-authenticated actor is detached from the session (`db.expunge`), and its clearance is capped at the minimum of the agent participant, the key and the owner, so handler commits never persist that cap. `X-Actor-Id` switches principals only inside the `ws-vektor` sample workspace when `ENABLE_SAMPLE_WORKSPACE` is on; this powers the demo principal switcher (Maya L4 / Marcus L3 / Elena L1). Cookie-authenticated state-changing requests must send `X-Requested-With: DecisionContext` (CSRF), which `frontend/src/lib/api.ts` sets.
- **Agent pipeline on stream posts** (`routers/stream.py`): a human message that passes `should_synthesize` runs the Context Synthesizer (spec mutation proposal) and then the Execution Planner (task proposals). Their output is `StateMutationLog` entries with `pending_approval`, which appear in the Focus Feed. Applying an approved mutation goes through `routers/helpers.py:apply_mutation_to_graph` and `sync_parent_proposal_event_status`. Agents never write `living_spec` directly.
- **AI never blocks the human action**: stream, chat `@agent`, live-room `@agent` questions, email synthesis and the end-of-call recap all run as `BackgroundTasks` with their own DB session and announce results over realtime. Live rooms make no per-sentence LLM call; see `agents/meeting_summarizer.py`. Append to `transcript_segments` / `canvas_notes` only through `core/room_state.py` (concurrent speakers). `backend/tests/test_ai_context_flow.py` checks call counts, latency and context reach end to end against a fake LLM server.
- **Other agents**: `bridge_router.py` classifies inbound email/webhooks into nodes (secured by `X-Bridge-Secret`), `live_room_agent.py` handles live rooms, `guardrail.py` answers RBAC-filtered Cmd+K queries, and `worker_agent.py` executes agent-assigned tasks. `agents/tools.py` holds the shared tool-calling schemas.
- **MCP**: `routers/mcp_server.py` serves the HTTP MCP endpoint (`/mcp`, `/api/mcp/rpc`) and reuses the same RBAC helpers as the REST routes. `mcp/decisioncontext_mcp.py` is a stdlib-only stdio proxy to it, so don't add third-party imports there. `routers/mcp_registry.py` handles external MCP server registration, which is a separate concern.
- **Calls (meetings, huddles, live rooms)**: `LiveRoomOverlay.tsx` gets its transport from `lib/useRoomCall.ts`, which asks `POST /api/live-rooms/{id}/media-token`. If `LIVEKIT_URL` is set, the backend (`core/media.py`) mints a LiveKit join token (stdlib HS256, no SDK) and the client uses the SFU (`lib/useLiveKitCall.ts`). Otherwise it uses the peer-to-peer mesh (`lib/useMeshCall.ts`) over `/ws/room/{id}` signaling, which is fine for about 6 people. Both hooks implement the same `CallApi`, so the UI doesn't change with the transport. The mesh uses three fixed transceivers (mic, camera, screen) and `replaceTrack`, never renegotiation. Ending a room calls LiveKit `DeleteRoom`. LiveKit runs with `network_mode: host`, because Docker's UDP port mapping stalls WebRTC negotiation.
- **Realtime**: `core/realtime.py` `realtime_manager` (in-memory, or Redis pub/sub when `REDIS_URL` is set) is started and stopped in the `main.py` lifespan. WebSocket auth uses short-lived tickets (`core/ws_tickets.py`). Broadcasts must respect node access.
- **Frontend**: a single-page app shell (`src/app/page.tsx` → `components/AppShell.tsx`). All backend calls go through the catch-all proxy `src/app/api/[...path]/route.ts` to `BACKEND_INTERNAL_URL` (default `http://127.0.0.1:8001`) under `/api/*`, with a header allowlist. If you add a new request header, also add it to that allowlist and to the CORS `allow_headers` list in `backend/app/main.py`. `src/lib/types.ts` mirrors `backend/app/schemas.py`; keep them in sync.
- `docs/ARCHITECTURE.md` has the full system-flow diagram and data model.
