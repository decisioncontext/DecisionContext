# Connecting AI agents (MCP)

Your local coding agent (Claude Code, Codex, Antigravity, Cursor, Gemini CLI, GitHub Copilot, OpenCode, Cline or any MCP client) can read the work graph and propose changes through the [Model Context Protocol](https://modelcontextprotocol.io). It sees only what its key allows, and anything that changes a spec goes to a person for approval.

Which agents and versions are tested: [agent test results](agent-test-results.md).

## 1. Create an agent key

In the web app, click **Connect AI agent** in the top bar (or open **Settings → Device Agents**), choose the client and scopes, and copy the `ctx_agt_...` token together with the ready-made config for your client. The token is shown **only once**.

Or with the API, using your session token:

```bash
curl -X POST http://localhost:8001/api/device-agents \
  -H "Authorization: Bearer $SESSION_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "my-laptop-claude", "client_type": "claude_code", "clearance_level": 2,
       "scopes": ["read", "write", "propose"], "expires_in_days": 90}'
```

| Field | Meaning |
| --- | --- |
| `clearance_level` | 1–4. Capped at your own clearance. |
| `scopes` | `read`, `write`, `propose`, `mcp`, plus any domain scopes you hold (such as `finance`). Default: `read`, `write`, `propose`. |
| `expires_in_days` | 1–365, default 90. |

You can rotate (`POST /api/device-agents/{id}/rotate`) or revoke (`DELETE /api/device-agents/{id}`) a key at any time.

## 2. Connect your agents

### All at once (recommended)

In your copy of the DecisionContext folder, run:

```bash
python3 mcp/decisioncontext_connect.py
```

If DecisionContext runs on another computer, clone the code on yours too and add that address, such as `--url https://decisions.example.com`. With the sample workspace on this computer it needs no key and creates a project named after your repository. Otherwise it asks for the key and the project. It:

1. finds Claude Code, Codex, Antigravity, Gemini CLI, Cursor, GitHub Copilot, OpenCode and Cline on your computer,
2. adds DecisionContext to each one's own settings and leaves everything else in them as it is,
3. tests the connection,
4. connects the repository you work in to its project, and sets up [automatic decisions](#5-keep-decisions-from-coding-sessions) for Claude Code, Codex, Gemini CLI, Cursor and Antigravity.

Restart open sessions afterwards. To connect another repository, run it again, from there or with `--folder ~/code/shop`. It remembers the address and the key.

- **Your own workspace** while the sample workspace is on: add `--key` and paste a key from there.
- **Only some agents:** `--tools antigravity,cursor`. **No project:** `--no-project`.
- **Check it:** `--status`. **Undo it:** `--remove`.
- **Where the key is:** in `~/.config/decisioncontext/`, readable only by you, not in the agents' settings. They all use the same key, so they appear in DecisionContext under one name. For separate names, create a key for each and connect them by hand.
- **Keep the DecisionContext folder where it is.** The agents start `mcp/decisioncontext_mcp.py` from it. If you move it, run the command again.
- **Windows and WSL:** an agent installed on Windows has its settings there. Run the command in Windows for those.

### By hand

The app shows these with your key filled in. Each one stores the key in that agent's settings, so keep project files with a key in them out of Git.

| Agent | File | Entry under `mcpServers` |
| --- | --- | --- |
| Claude Code | `.mcp.json` or `~/.claude.json` | `"type": "http"`, `"url"`, `"headers"` |
| Antigravity | `~/.gemini/config/mcp_config.json` | `"serverUrl"`, `"headers"` |
| Gemini CLI | `~/.gemini/settings.json` | `"httpUrl"`, `"headers"` |
| Cursor | `~/.cursor/mcp.json` | `"url"`, `"headers"` |
| GitHub Copilot | `~/.copilot/mcp-config.json` | `"type": "http"`, `"url"`, `"headers"`, `"tools": ["*"]` |
| Cline | `~/.cline/data/settings/cline_mcp_settings.json` | `"type": "streamableHttp"`, `"url"`, `"headers"` |

For example, Claude Code:

```json
{
  "mcpServers": {
    "decisioncontext": {
      "type": "http",
      "url": "http://localhost:8001/mcp",
      "headers": { "Authorization": "Bearer ctx_agt_YOUR_TOKEN" }
    }
  }
}
```

Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.decisioncontext]
url = "http://localhost:8001/mcp"
bearer_token_env_var = "DECISIONCONTEXT_AGENT_TOKEN"
```

OpenCode, in `opencode.jsonc`:

```json
{
  "mcp": {
    "servers": {
      "decisioncontext": {
        "type": "remote",
        "url": "http://localhost:8001/mcp",
        "oauth": false,
        "headers": { "Authorization": "Bearer ctx_agt_YOUR_TOKEN" }
      }
    }
  }
}
```

### Any other client

Frameworks such as LangChain and CrewAI, and any other MCP client, need two things:

- **Address:** `http://localhost:8001/mcp`, transport *Streamable HTTP*
- **Header:** `Authorization: Bearer ctx_agt_YOUR_TOKEN`

For a client that can only start a local program, use the bundled bridge. It has no dependencies beyond Python 3:

```bash
DECISIONCONTEXT_URL=http://localhost:8001 \
DECISIONCONTEXT_AGENT_TOKEN=ctx_agt_YOUR_TOKEN \
python3 mcp/decisioncontext_mcp.py
```

Add `--check` to test the connection and key first. Without the variables, it uses what `decisioncontext_connect.py` saved.

## 3. Tools

| Tool | What it does | Writes? |
| --- | --- | --- |
| `get_workspace_overview` | Workspace, your identity, clearance and scopes, accessible node count, open Focus Feed items | no |
| `list_accessible_nodes` | Nodes you can access, optional `status` filter | no |
| `get_node_context` | Spec, summary, open tasks and recent stream for a node | no |
| `get_decision_history` | Approved, rejected and pending changes on a node, with diffs | no |
| `get_node_catch_up` | What changed on a node since a time (`since`, ISO-8601) | no |
| `search_work_graph` | Question answering across accessible nodes, with citations | no |
| `post_node_stream_event` | Post a message or status update to a node's stream | yes |
| `create_execution_task` | Create a task on a node | yes |
| `update_execution_task` | Update a task; cannot clear human approval gates | yes |
| `propose_spec_update` | Propose a new spec; goes to the Focus Feed for approval | proposal |
| `record_decisions` | Queue up to 5 decisions with their reasons, each approved on its own; repeats are ignored | proposal |

Resources: `decisioncontext://nodes/{node_id}` returns a node's spec, summary and open tasks.

## 4. A good first prompt

Once connected, try asking your agent:

> Use decisioncontext to catch me up on the node I'm working on, then read its spec and open tasks. After you finish the change, post a short status update to the node's stream and propose a spec update if the design changed.

This is the loop DecisionContext is built for: the agent reads live context before coding and writes its decisions back, so teammates see them without asking.

## 5. Keep decisions from coding sessions

With Claude Code, Codex, Gemini CLI, Cursor and Antigravity, decisions can reach the project without anyone writing them up. The command in [section 2](#2-connect-your-agents) sets this up. To set up only this, without the MCP tools, run this in your repository:

```bash
python3 /path/to/decisioncontext/mcp/decisioncontext_capture.py setup --url http://localhost:8001
```

Add `--client codex`, `gemini`, `cursor` or `antigravity` for those. In Codex, type `/hooks` once and allow the new hooks. If you set this up before, run it again to get the latest hooks.

It asks for an agent key with the `read` and `propose` scopes, then for the project. From the next session on:

1. The agent starts with the project's summary, document and open tasks. A long document (over about 6,000 characters) is shortened, rules that hold everywhere first. With each message, it also gets the points it is about and anything approved since the session began. That matching happens on your computer, with a copy of the document that only you can read and that is removed after 3 days.
2. When you settle something the team should know, the agent ends its reply with `Decision: ... Reason: ...`. You see exactly what will be sent.
3. Decisions from one session wait together in **Needs you** until a person approves or declines them, one by one or with **Review all at once**. There, a suggestion that changes an earlier decision, a high-risk task and anything that just arrived start unticked. What the person adds goes into the document under that decision; the reason for declining is shown to the next session. One the project already has, or that someone declined, is not asked again when it is worded the same.

When a suggestion needs changing first, write what is wrong and choose **Send back as a task**. The person who made it gets the task with your words, and their next session starts with it. If a decision turns out wrong after it was approved, use **Needs a correction** in the project's change history: the document keeps it until the correction is approved.

When a request goes against a decision, the agent is asked to build it in a way that keeps the decision, and to say so. If that can't be done, it leaves that part out, names the decision and its reason, and asks you.

When a decision changes, say so in your own words. The agent writes it as "8 times instead of 5", and once someone approves it, it takes the place of the old line in the document.

- **What is sent:** only those lines. The conversation, your code and your files stay on your computer. Text that looks like a password or key is replaced with `[removed]`; this is a safety net, not a guarantee.
- **Where the key is:** `~/.config/decisioncontext/capture.json`, readable only by you. The hooks don't contain it. For Claude Code they go into the repository's `.claude/settings.local.json`, which is personal, so keep it out of Git. For the others they go into your own settings (`~/.codex/hooks.json`, `~/.gemini/settings.json`, `~/.cursor/hooks.json` or `~/.gemini/config/hooks.json` for Antigravity) and do nothing in folders you haven't connected.
- **Antigravity** does not hand its reply to hooks, only the name of the file with the conversation. The hook reads the latest reply from that file, on your computer.
- **Offline:** decisions wait on your computer for up to 14 days and are sent after a later reply. `status` shows what is waiting, and `remove` stops the capture.
- **Limits:** the agent decides what counts as a decision, so it can miss one.
- **Other clients:** over MCP, DecisionContext asks every agent to read the project first and to call `record_decisions`. Agents that start the bridge inside a connected repository are told which project it is. For the others, name it in the file your agent reads (`AGENTS.md`, `GEMINI.md`): "This repository belongs to the DecisionContext project `<project ID>`."

## 6. Check changes against decisions

```bash
python3 /path/to/decisioncontext/mcp/decisioncontext_check.py
```

This compares your branch with `main` and names each decision it goes against, with the line that shows it. It reads the connected project, or a file with `--decisions DECISIONS.md`. The change goes to the AI you choose with `--ai`; files that usually hold secrets are left out. It can be wrong, so it only advises.

To get the same as a comment on GitHub pull requests, copy [`pull-request-check.yml`](pull-request-check.yml) and follow the steps at its top.

To start with the decisions already in your git history, run `mcp/decisioncontext_scan.py --ai claude --send` in a connected repository. They wait in **Needs you** like any other suggestion.

## 7. Calling MCP by hand

The endpoint speaks JSON-RPC 2.0, which helps when debugging:

```bash
curl -s http://localhost:8001/mcp \
  -H "Authorization: Bearer ctx_agt_YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call",
       "params":{"name":"list_accessible_nodes","arguments":{}}}'
```

## Limits and safety

- **Access:** each call is checked against the node's access policy, at the lower of the key's and its owner's clearance.
- **Human-only actions** return `403` for agent keys: approving gated tasks, workspace admin, invites, changing `access_policy`, deleting nodes.
- **Rate limit:** `RATE_LIMIT_MCP_PER_MINUTE` for each agent key (default 120), and ten times that for each network address. Returns `429`.
- **Request size:** `MCP_MAX_BODY_BYTES` (default 1 MiB), returns `413`.
- **Browser calls:** requests from a browser `Origin` that is not in `CORS_ORIGINS` are rejected with `403` (protection against DNS rebinding).
- **Audit:** everything an agent does is recorded with the agent's identity in the node's audit trail.
