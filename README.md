# DecisionContext: your team and your AI agents never lose a decision again

Your team decides something in a chat, on a call or while coding with AI. A week later nobody remembers why, and the next AI session suggests the idea you already turned down.

**DecisionContext keeps each decision with its reason, who approved it and the work it led to.** Your team sees it live, and your AI agents can read it before they write code.

![A decision made while coding with Claude Code reaches the project, a person approves it, and the next AI session starts with it](docs/media/decisioncontext-demo.gif)

**How it works**

1. **You decide as usual.** Write "We decided to use Stripe because it handles tax" in a project, or settle it in a Claude Code session.
2. **DecisionContext suggests the update.** The change waits in **Needs you** with the reason and exactly what would change. AI never edits the project document by itself.
3. **Someone approves it.** The document and tasks update for everyone at once.
4. **The next session knows.** Claude Code, Codex and Gemini CLI start with the project's current decisions. Antigravity, Cursor and other MCP clients can look them up.

**Why teams can trust it**

- **Self-hosted and MIT licensed.** Your data stays on your server. If you connect an AI provider, the text it works on goes to that provider.
- **Works without an AI key**, using built-in rules. Add OpenRouter, AWS Bedrock or your own model for better suggestions.
- **People stay in charge.** Agents get their own limited keys, see only the projects they are allowed to, and cannot approve high-risk work ([`SECURITY.md`](SECURITY.md)).

You can start with one developer and one repository. Chat, tasks, meetings, calls and email are built in for when the team wants everything in one place.

> **Early release.** Automatic capture works with Claude Code and Codex, and with Gemini CLI, which is less tested. An agent can miss a decision. Antigravity, Cursor and other MCP clients can record decisions through the connection.

---

## Try it

You need Docker, but no AI key and no database setup. Get the code and start it. The first start builds everything and can take several minutes; later ones take seconds:

```bash
git clone https://github.com/decisioncontext/DecisionContext.git && cd DecisionContext
docker compose -f docker-compose.dev.yml up --build
```

Open **`http://localhost:3001`** and create a workspace, or open the sample one to look around. Create a project for the repository you work in.

**Connect your coding agents.** Click **Connect AI agent** in the top bar and generate a key. Then run this in the DecisionContext folder:

```bash
python3 mcp/decisioncontext_connect.py
```

It finds the agents on your computer, asks for the key and your repository, connects them and tests the connection. Start a new session in your repository, and decide something: "We'll use Stripe, because it handles tax." The suggestion appears in **Needs you**.

| Agent | Reads your decisions | Hands over new ones | Tested with the real program |
| :--- | :--- | :--- | :--- |
| Claude Code | At the start of every session | Automatically | Yes |
| Codex | At the start of every session | Automatically | Yes, except this command |
| Gemini CLI | At the start of every session | Automatically | Setup and connection |
| Antigravity | When it looks them up | When it records them | Setup only |
| Cursor, GitHub Copilot, OpenCode, Cline | When it looks them up | When it records them | Not yet |

A person approves every decision, whichever way it arrives. Something else, or a LangChain or CrewAI agent? [Connect any MCP client](docs/agents-mcp.md#any-other-client). Only decisions and their reasons are sent automatically, never your code or conversation. [How it works](docs/agents-mcp.md#5-keep-decisions-from-coding-sessions).

**See what your own repository already knows.** This finds decisions in its git history and needs no server or account. Your commit messages go to the AI you name; without `--ai` nothing leaves your computer, but the results are much rougher.

```bash
python3 /path/to/decisioncontext/mcp/decisioncontext_scan.py --ai claude
```

**Catch pull requests that go against a decision.** [Check a change before it is merged](docs/agents-mcp.md#6-check-changes-against-decisions), on your computer or as a GitHub comment.

**Does it help?** In [our benchmark](benchmark/README.md), Claude Code broke 9 of 18 decisions it wasn't told about, and none with DecisionContext. A `CLAUDE.md` that someone keeps up to date did as well.

<details>
<summary>Without Docker</summary>

```bash
chmod +x scripts/dev.sh
./scripts/dev.sh
```

This installs what it needs the first time. To use AI, choose OpenRouter, AWS Bedrock or any OpenAI-compatible server (OpenAI, Azure, Ollama, vLLM) in **Workspace Settings → AI**.

</details>

---

## Example: two agents, one decision

1. **Agent A** reaches a design choice in Claude Code and suggests it with `propose_spec_update` or `record_decisions`, including the reason.
2. **A person** approves or declines it in **Needs you**. They can add a point, which goes into the document with their name, say why they declined, or send it back as a task.
3. **Agent B**, in Cursor or another session, calls `get_decision_history` or `search_work_graph` and sees what was approved, what was turned down and why, before it writes code.

---

The tables below use the API names: a *WorkNode* is a project, the *Living Spec* is its document and the *Focus Feed* is **Needs you**. [Core concepts](docs/concepts.md) lists them all.

## MCP Tools Exposed (11 Tools + `decisioncontext://nodes/{id}` Resources)

| Tool | Access | Purpose |
| :--- | :--- | :--- |
| `get_workspace_overview` | `readOnlyHint` | Inspect workspace, caller clearance, scopes, and Focus queue count |
| `list_accessible_nodes` | `readOnlyHint` | List `WorkNodes` allowed under caller RBAC policy |
| `get_node_context` | `readOnlyHint` | Fetch Living Spec, tasks, stream, and decision rationales/diffs (`include_mutations=true`) |
| `get_decision_history` | `readOnlyHint` | Filter approved/rejected `StateMutationLog` entries with rationales & unified diffs |
| `get_node_catch_up` | `readOnlyHint` | Deterministic, zero-LLM "since you were here" brief across spec diffs, tasks & calls |
| `search_work_graph` | `readOnlyHint` | Zero-Trust search across specs, rationales, diffs, tasks & discussions |
| `post_node_stream_event` | `write` | Post anchored stream messages or `@agent` requests |
| `create_execution_task` | `write` | Create tasks (`risk_level: "high"` automatically gates on human approval) |
| `update_execution_task` | `write` | Update un-gated tasks (agents cannot advance human approval gates) |
| `propose_spec_update` | `propose` | Queue a unified Living Spec diff + rationale into Focus Feed for human approval |
| `record_decisions` | `propose` | Queue up to 5 decisions with their reasons, each approved or declined on its own; repeats are ignored |

---

## Production Deployment (PostgreSQL 16 + pgvector + RLS)

`docker-compose.yml` is **fail-closed by default** (`ENABLE_SAMPLE_WORKSPACE=false`, `AUTO_CREATE_TABLES=false`, `COOKIE_SECURE=true`, PostgreSQL RLS enforced):

```bash
cp .env.example .env
# Populate POSTGRES_PASSWORD, AUTH_SECRET_KEY (32+ chars), PUBLIC_BASE_URL, CORS_ORIGINS
docker compose up --build -d
```

[Deploying to production](docs/deployment.md) has every step, including HTTPS and backups. See [`SECURITY.md`](SECURITY.md) for deployment hardening, Origin/CSRF/SSRF protections, and metrics configuration.

---

## Also Included

- **Spec Huddles & Live Rooms:** WebRTC mesh calls out of the box (optional LiveKit SFU via `docker compose --profile livekit up --build` or `./scripts/livekit-dev.sh`) that convert `Decision:` / `Action item:` notes into spec proposals when ended.
- **Anchored Team Chat, Tasks, Meetings & Email Bridge:** Full Next.js UI + Electron desktop client (`desktop/`) + Python/Postgres backend (`backend/db/schema.postgres.sql`).
- **Architecture Reference:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Documentation & Walkthrough

- **Developer docs:** [`docs/`](docs/README.md): [getting started](docs/getting-started.md), [core concepts](docs/concepts.md), [connecting agents over MCP](docs/agents-mcp.md), [REST & realtime API](docs/api.md), [deployment](docs/deployment.md), [extending DecisionContext](docs/extending.md).
- **Video walkthrough (about 95 seconds, narrated, with captions):** [`docs/media/decisioncontext-walkthrough.mp4`](docs/media/decisioncontext-walkthrough.mp4).
- **Contributing:** [`CONTRIBUTING.md`](CONTRIBUTING.md) · [Code of Conduct](CODE_OF_CONDUCT.md)

---

## Running Tests

```bash
backend/.venv/bin/pytest -v
cd frontend && npm run build
```

Licensed under the [MIT License](LICENSE).
