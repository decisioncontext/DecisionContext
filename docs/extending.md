# Extending DecisionContext

This page shows where to make the most common changes. Read [CONTRIBUTING.md](../CONTRIBUTING.md) for setup and the checks CI runs.

## Code map

```
backend/app/
  main.py            app factory, middleware, health/ready/metrics
  config.py          settings (env vars) and startup validation
  models.py          SQLAlchemy models: WorkNode, StreamEvent, ExecutionTask, StateMutationLog, ...
  schemas.py         Pydantic request/response models (mirrored in frontend/src/lib/types.ts)
  core/              auth, rbac (access checks), realtime, storage, crypto, rate limits, catch-up
  routers/           one module per API area; helpers.py has get_current_actor and apply_mutation_to_graph
  agents/            synthesizer, planner, guardrail, bridge router, live room, worker, meeting summarizer
backend/alembic/     migrations (hand-numbered 0001_, 0002_, ...)
backend/db/schema.postgres.sql   canonical Postgres DDL with row-level security
frontend/src/
  components/        AppShell, WorkNodeWorkspace, LiveRoomOverlay, CatchUpPanel, ...
  lib/api.ts         typed API client (sends the CSRF header)
  app/api/[...path]  proxy from the frontend to the backend
mcp/decisioncontext_mcp.py  stdlib-only stdio MCP bridge
mcp/decisioncontext_capture.py  sends decisions from coding agent sessions for approval (stdlib only)
mcp/decisioncontext_scan.py     finds decisions in git history (stdlib only)
mcp/decisioncontext_check.py    compares a change with the decisions (stdlib only)
benchmark/           measures whether coding agents keep to decisions
desktop/             Electron desktop app
```

## Add an API endpoint

1. Add the route to the module in `backend/app/routers/` for its area, and take the actor from `Depends(get_current_actor)`.
2. If it touches a node, call `require_node_access(...)` before reading or writing, including for list endpoints (filter with `can_access_node`).
3. If an agent key must not perform it, call `require_human_actor(actor, "...")` from `core/rbac.py`.
4. Add request/response models to `schemas.py` and mirror them in `frontend/src/lib/types.ts`.
5. Add the client call to `frontend/src/lib/api.ts`.
6. If the endpoint needs a new request header, add it to the proxy allowlist in `frontend/src/app/api/[...path]/route.ts` and to `allow_headers` in `backend/app/main.py`.
7. Write a test (see "Tests" below).

## Change the data model

1. Edit `backend/app/models.py`.
2. Create a migration: `cd backend && .venv/bin/alembic revision -m "describe_change"`, then rename the file to the next free number (look in `backend/alembic/versions/`) and write `upgrade()` and `downgrade()` by hand.
3. Apply the same change to `backend/db/schema.postgres.sql`, including RLS policies for new tables.
4. Check it: `.venv/bin/alembic upgrade head`. CI also runs upgrade, downgrade and upgrade again against Postgres.

## Add or change an agent

Agents live in `backend/app/agents/`. The rules:

- **Call LLMs only through `llm_provider.OpenRouterClient`.** It talks to OpenRouter, Amazon Bedrock and OpenAI-compatible servers. It uses the workspace's own provider and key first, and the server's only when that is allowed. Pass it decrypted integrations (`get_workspace_integrations`).
- **Always keep an offline path.** When no key is configured, return deterministic output. The tests run without a key.
- **Propose, never write.** Return a `StateMutationLog` with `pending_approval` (with a diff and rationale) instead of editing `living_spec` or tasks directly. Approval goes through `apply_mutation_to_graph`.
- **Never block the request.** Start agent work as a FastAPI `BackgroundTask` with its own DB session, and announce the result through `realtime_manager`.
- **Respect access.** Only give the model context from nodes the actor can access.
- **Use the shared tool schemas** in `agents/tools.py` for tool calling.

A minimal agent follows the synthesizer's pattern:

```python
from app.agents.llm_provider import openrouter_client
from app.agents.tools import ToolDefinition

MY_TOOL = ToolDefinition(name="propose_x", description="...", parameters={...})

async def run_my_agent(db, node, trigger_text, integrations):
    llm_args = await openrouter_client.invoke_tool(
        system_prompt="You are DecisionContext's X agent. ...",
        user_prompt=f"WorkNode: {node.title}\nSpec:\n{node.living_spec}\n\nEvent:\n{trigger_text}",
        tool=MY_TOOL,
        connection=openrouter_client.connection(integrations),  # the workspace's provider, key and model
    )
    # invoke_tool returns None when no key is configured or the call fails:
    data = llm_args if llm_args else deterministic_offline_answer(node, trigger_text)
    return await build_pending_mutation(db, node, data)    # pending_approval, never applied directly
```

Look at `synthesizer.py` (spec proposals) and `planner.py` (task proposals) for complete examples, and at `routers/stream.py` for how they are scheduled.

## Add an MCP tool

1. Add the tool to the tool list in `backend/app/routers/mcp_server.py` (name, description, `inputSchema`, and read/write annotations).
2. Handle it in the `tools/call` dispatcher, reusing the same RBAC helpers as the REST route that does the same thing.
3. Agent keys must never reach human-only actions through MCP either. Add a test in `tests/test_device_agents_mcp.py`.
4. Document it in [agents-mcp.md](agents-mcp.md).

## Tests

```bash
cd backend && .venv/bin/pytest -q tests/                  # everything
cd backend && .venv/bin/pytest -v -k "approve"             # by name
```

New test modules must set `os.environ` (temporary SQLite DB, `OPENROUTER_API_KEY=""`, and so on) **before** importing `app.main`, then call `get_settings.cache_clear()`. Copy the setup at the top of an existing test module. `tests/test_ai_context_flow.py` shows how to test agent behavior end to end against a fake LLM server.

Frontend: `npx tsc --noEmit` and `npm run build`. Desktop: `npm run typecheck && npm test`.
