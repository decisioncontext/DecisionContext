# REST & realtime API

All endpoints live under `/api` on the backend (port 8001). The web app reaches them through its own `/api/*` proxy on port 3001.

When `APP_ENV` is not `production`, interactive OpenAPI docs are served at `http://localhost:8001/docs`. They're the complete, always-current reference; this page covers the essentials.

## Authentication

There are three ways to authenticate:

| Method | Use it for | How |
| --- | --- | --- |
| Session token | Scripts acting as you | `POST /api/auth/login`, then `Authorization: Bearer <access_token>` |
| Session cookie | The web app | Set by login. State-changing requests must also send `X-Requested-With: DecisionContext` (CSRF protection). |
| Agent key | Agents and automation | `Authorization: Bearer ctx_agt_...` (see [Connecting AI agents](agents-mcp.md)) |

```bash
# Create an account and workspace (when the sample workspace is off)
curl -s -X POST http://localhost:8001/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"workspace_name": "Acme", "name": "Ada", "email": "ada@example.com",
       "password": "a-long-password", "template": "blank"}'

# Log in
TOKEN=$(curl -s -X POST http://localhost:8001/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "ada@example.com", "password": "a-long-password"}' | jq -r .access_token)
```

Access tokens last 15 minutes (`ACCESS_TOKEN_TTL_SECONDS`); renew with `POST /api/auth/refresh`. Passwords need at least 12 characters (`MIN_PASSWORD_LENGTH`). Sign-in requests are limited per account (`RATE_LIMIT_AUTH_PER_MINUTE`, default 20) and per address (ten times that), with lockout after repeated failures. Registration is limited per address only.

## Common calls

```bash
H="Authorization: Bearer $TOKEN"

# Nodes you can access
curl -s http://localhost:8001/api/nodes -H "$H"

# Create a node
curl -s -X POST http://localhost:8001/api/nodes -H "$H" -H "Content-Type: application/json" \
  -d '{"title": "Checkout v2", "node_type": "feature", "priority": "p1",
       "living_spec": "# Checkout v2\n\nGoal: one-page checkout."}'

# Full node: spec, summary, tasks, proposals, audit trail
curl -s http://localhost:8001/api/nodes/$NODE_ID -H "$H"

# Post to the stream (runs the synthesizer and planner in the background)
curl -s -X POST http://localhost:8001/api/nodes/$NODE_ID/stream -H "$H" -H "Content-Type: application/json" \
  -d '{"content": "Decision: we drop guest checkout for v2."}'

# Decisions waiting on you
curl -s http://localhost:8001/api/focus-feed -H "$H"

# Approve a proposal
curl -s -X POST http://localhost:8001/api/focus-feed/mutations/$MUTATION_ID/approve -H "$H"

# Ask a question across what you can see
curl -s -X POST http://localhost:8001/api/query -H "$H" -H "Content-Type: application/json" \
  -d '{"query": "What did we decide about guest checkout?"}'

# What changed on a node since you last looked
curl -s http://localhost:8001/api/nodes/$NODE_ID/catch-up -H "$H"
```

## Endpoint map

| Area | Prefix | Main endpoints |
| --- | --- | --- |
| Auth | `/api/auth` | `register`, `login`, `refresh`, `logout`, `me`, `invites`, `accept-invite`, `ws-ticket` |
| Workspace | `/api` | `workspace`, `participants`, `settings` |
| Work Nodes | `/api/nodes` | list, create, get, patch, delete, `edges`, `draft-spec`, `mutations/{id}/restore` |
| Stream | `/api/nodes/{id}/stream` | GET history, POST message |
| Catch-up | `/api/nodes/{id}` | `catch-up`, `seen`, `catch-up/summary` |
| Live refresh | `/api/nodes/{id}/live` | GET one node's summary, tasks and Focus Feed items. Call this after a realtime event instead of reloading `/api/workspace` |
| Focus Feed | `/api/focus-feed` | GET feed (each item's `origin` is the message, email, meeting or coding session it came from); approve/reject mutations; `mutations/{id}/send-back` turns a suggestion into a task for the person who made it; approve-all (send `mutation_ids` to approve only what was reviewed, `review_notes` to add to them); `review_note` on approve goes into the document or task with the reviewer's name, on reject it is kept as the reason, resolve, steer, escalate events |
| Tasks | `/api` | `tasks`, `nodes/{id}/tasks`, `tasks/{id}`, `tasks/{id}/approve`, `tasks/{id}/run-agent` |
| People | `/api/participants/{id}`, `/api/participants/{id}/reset-link` | PATCH role, access level or `is_active`; POST a single-use password reset link (admin) |
| Passwords | `/api/auth/change-password`, `/api/auth/forgot-password`, `/api/auth/reset-password` | POST |
| AI check | `/api/settings/test-ai` | POST (admin); sends one tiny request with the workspace's AI provider, key and model and says whether it worked |
| Query | `/api/query` | POST question |
| Decision search | `/api/search/decisions?q=` | GET approved or rejected proposals matching every word, limited to nodes the caller can open |
| Live rooms | `/api` | `nodes/{id}/live-room`, `live-rooms/{id}` + `transcript`, `canvas`, `summary`, `end`, `media-token` |
| Meetings | `/api/meetings` | schedule, `availability`, `rsvp`, `join`, `ics`. For a series, `starts_at` is its first date, `next_starts_at` the current or next one, and `occurrences` lists dates from four weeks ago to nine weeks ahead |
| Chat | `/api/chat` | `channels`, `messages`, reactions, `huddle`, `promote` (turn a message into node context), `presence` |
| Attachments | `/api` | `nodes/{id}/attachments`, `attachments/{id}/download` |
| Email bridge | `/api/bridge` | `inbound`, `webhook/{workspace_slug}`, `outbound`, `messages` (`?unmatched=true`), `messages/{id}/route` (admins), `sync-imap` |
| Device agents | `/api/device-agents` | create, list, `rotate`, revoke |
| MCP | `/mcp`, `/api/mcp/rpc` | JSON-RPC 2.0 MCP endpoint |
| Ops | `/api/health`, `/api/ready`, `/metrics` | liveness, readiness (DB + Redis), Prometheus metrics |

## Inbound webhooks

External systems can post into a workspace, and the Bridge Router files each message under the right node:

```bash
curl -X POST http://localhost:8001/api/bridge/webhook/acme \
  -H "X-Bridge-Secret: $BRIDGE_WEBHOOK_SECRET" -H "Content-Type: application/json" \
  -d '{"from_email": "legal@customer.com", "subject": "Redline v2", "body": "We need a 99.99% SLA."}'
```

The secret is set per workspace in **Settings → Email** (or server-wide with `BRIDGE_WEBHOOK_SECRET`). Without one, the endpoint returns `503`.

## Realtime

1. Get a short-lived ticket: `POST /api/auth/ws-ticket` (valid 60 seconds; body `{"scope": "workspace"}`, or `{"scope": "room:<room_id>"}` for a live room).
2. Connect: `ws://localhost:8001/ws/workspace?ticket=<ticket>`.
3. Receive JSON events such as `stream.agents_completed`, node updates and Focus Feed changes. You only receive events for nodes you can access.

Live room signaling uses `/ws/room/{room_id}`. A server-sent events fallback is available at `/api/events/stream`.

## Errors

| Status | Meaning |
| --- | --- |
| `401` | Missing or expired credentials |
| `403` | No access to that node, a human-only action attempted with an agent key, or a missing CSRF header |
| `404` | Not found, or hidden from you |
| `413` / `429` | Request too large / rate limited |
