# Contributing to DecisionContext

Thanks for helping. This guide covers setup, the checks your change must pass, and the rules the codebase relies on.

## Prerequisites

- Python 3.12
- Node.js 22 or newer
- macOS, Linux or Windows with WSL
- Docker (optional: Postgres, Redis and LiveKit through `docker compose`)

## Setup

```bash
# Backend
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt

# Frontend
cd ../frontend
npm ci

# Run both (creates backend/.env with random dev secrets the first time)
cd ..
./scripts/dev.sh
```

The dev setup uses SQLite and the sample workspace, so you can sign in with the principal switcher and no other setup. Without `OPENROUTER_API_KEY` the agents use deterministic offline logic.

## Checks to run before opening a pull request

CI runs the same checks (`.github/workflows/ci.yml`), and [security scanners](SECURITY.md#automatic-checks) on every push:

```bash
cd backend && .venv/bin/pytest -q tests/
cd frontend && npx tsc --noEmit
cd frontend && NEXT_DIST_DIR=.next-verify npm run build
cd desktop && npm ci && npm run typecheck && npm test   # only if you touched desktop/
```

## Rules the codebase relies on

Read [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md) first. In short:

- **Everything hangs off a `WorkNode`.** Don't add a separate surface when the context can live on the node.
- **Record provenance.** Every change to `living_spec` or an `ExecutionTask` writes a `StateMutationLog` entry. Agents propose changes; they never write `living_spec` directly.
- **Check access everywhere.** Every read, write, query, realtime broadcast and MCP tool call goes through the node access checks (`can_access_node`, `require_node_access`).
- **Keep the human-only gates.** Device agent keys (`ctx_agt_...`) must stay blocked from approvals, workspace admin, invites, `access_policy` edits and node deletion.
- **Never block the human on AI.** LLM work runs in `BackgroundTasks` and reports over realtime.
- **Keep an offline path.** Agent code must still work without an LLM key; the tests depend on it.
- **Keep layers in sync.** `models.py`, the Alembic migrations (hand-numbered `0001_`, `0002_`, ...) and `db/schema.postgres.sql` must agree, and `frontend/src/lib/types.ts` must mirror `backend/app/schemas.py`.
- **New request headers** go in both the frontend proxy allowlist (`frontend/src/app/api/[...path]/route.ts`) and the CORS `allow_headers` in `backend/app/main.py`.
- **New test modules** set `os.environ` before importing `app.main` and call `get_settings.cache_clear()`.

## Pull requests

- Changes reach `main` through a pull request with every check passing. The rules are in `.github/rulesets/main.json`; if you rename a CI job, update its name there and in **Settings → Rulesets**.
- Keep each PR focused on one change, and include tests for behavior changes.
- Describe what changed, why, and how you verified it.
- Never commit secrets, `.env` files or local databases.
- Report security problems privately as described in [SECURITY.md](SECURITY.md), not in an issue or PR.

## Releasing

1. Rename "Unreleased" in `CHANGELOG.md` to the new version and set the same version in `backend/app/main.py`, `frontend/package.json`, `desktop/package.json` and `server.json` (a test compares them).
2. Once that is on `main` with every check passing, push the tag: `git tag v0.4.0 && git push origin v0.4.0`.
3. `.github/workflows/release.yml` builds the desktop apps and prepares a **draft** release with the changelog and checksums. Read it, then publish it on GitHub.

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
