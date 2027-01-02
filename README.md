# DecisionContext

**Your team and your AI agents never lose a decision again.**

A shared decision log and living spec for teams that build with AI coding agents. Self-hosted, and connected over MCP.

You decide something in a chat, on a call or while coding with AI. A week later nobody remembers why, and the next AI session suggests the idea you already turned down.

DecisionContext keeps every decision with its reason, and gives it to your AI agent before it writes code.

![A decision made while coding with Claude Code reaches the project, a person approves it, and the next AI session starts with it](docs/media/decisioncontext-demo.gif)

1. **You decide** something while you work with your AI agent.
2. **You approve it.** AI never changes the project document by itself.
3. **Every next session knows it**, yours and your teammates'.

Free, open source (MIT) and on your own computer or server. Works with Claude Code, Codex, Gemini CLI, Antigravity, GitHub Copilot, OpenCode and Cline, and connects to Cursor ([what is tested](docs/agent-test-results.md)).

---

## Get started

Open your AI agent in the repository you work on, and paste this:

```text
Set up DecisionContext for this repository:
1. Clone https://github.com/decisioncontext/DecisionContext.git to ~/DecisionContext, unless it is already there.
2. Run ~/DecisionContext/start.sh --background and wait until it says it is ready. The first time takes a few
   minutes. If it says something is missing, tell me and ask before you install it.
3. In this repository, run: python3 ~/DecisionContext/mcp/decisioncontext_connect.py --tools NAME
   NAME is the agent you are: claude, codex, antigravity, gemini, cursor, copilot, opencode or cline.
4. Give me the link it prints and tell me to start a new session.
```

That's all. You need [Python 3.12+](https://www.python.org/downloads/) and [Node.js 22+](https://nodejs.org/) on macOS, Linux or Windows with [WSL](https://learn.microsoft.com/windows/wsl/install). No Docker, account or AI key.

<details>
<summary><b>Rather do it yourself? Two steps</b></summary>

**1. Start DecisionContext.** The first time, this also installs what it needs, inside its own folder:

```bash
git clone https://github.com/decisioncontext/DecisionContext.git ~/DecisionContext
~/DecisionContext/start.sh
```

**2. Connect your agents.** In another terminal, in the repository you work on:

```bash
python3 ~/DecisionContext/mcp/decisioncontext_connect.py
```

It finds the agents on your computer and creates a project named after your repository.

</details>

## Try it

1. Start a **new session** of your agent and tell it: *"We'll use Stripe for payments because it handles tax. Note that decision."*
2. Open **http://localhost:3001** and choose **Open the sample workspace**. Your decision is under **Needs you**, next to some examples. Approve it.
3. Start another session and ask: *"What did we decide about payments?"*

## Works with your coding agent

| Agent | Knows your decisions | Saves new ones | Tested with the real program |
| :--- | :--- | :--- | :--- |
| **Claude Code** | from the start of each session | by itself | Yes |
| **Codex** | from the start of each session | by itself, once you allow it with `/hooks` | Yes |
| **Gemini CLI** | from the start of each session | by itself | Yes |
| **Antigravity** | from the start of each session | by itself | Yes |
| **GitHub Copilot CLI, OpenCode, Cline CLI** | when they look them up | when they record them | Yes |
| **Cursor** | from the start of each session | by itself | Connection and tools, not yet the saving |

These tests check the connection with a scripted model. [Versions and details](docs/agent-test-results.md).

Something else? [Connect any MCP client](docs/agents-mcp.md#any-other-client).

## Questions

**Does the agent load everything we ever decided?**
No. A session gets only the project of the repository you are in. When that project grows long, the session starts with a short version, and each message brings along the points that fit what you ask. The agent can look up the rest.

**What if one repository holds many features?**
They share that repository's project, and the matching above picks what fits.

**What leaves my computer?**
Only each decision and its reason go to DecisionContext, which runs on your computer or server. Your code and conversation don't. If you turn on an AI provider in the settings, the text it works on goes to that provider.

**Can an agent approve its own suggestions?**
No. A person approves them, and each agent sees only the projects you allow. [Security](SECURITY.md)

**How is it different from `CLAUDE.md`, decision records (ADRs) or agent memory?**
A `CLAUDE.md` or an ADR works well as long as someone writes it and keeps it up to date. Agent memory fills itself, often without anyone checking it. Here your agent suggests each decision with its reason, a person approves it, and everyone's agents read the same current list.

**Does it help?**
In [our benchmark](benchmark/README.md), Claude Code broke 9 of 18 decisions it wasn't told about, and none with DecisionContext. A `CLAUDE.md` that someone keeps up to date did as well. With DecisionContext nobody has to write it: you only approve.

**Is it finished?**
It's an early release. An agent can miss a decision, so look at **Needs you** now and then.

## What next?

| I want to | Do this |
| :--- | :--- |
| Stop it, or start it again | `~/DecisionContext/start.sh --stop` or `--background` |
| Use my own workspace, not the sample | [Use your own workspace](docs/getting-started.md#5-use-real-accounts-instead-of-the-demo) |
| Use it with my team | [Put it on a server](docs/deployment.md) |
| Find decisions already in my Git history | [Scan a repository](docs/agents-mcp.md#6-check-changes-against-decisions) |
| Catch pull requests that go against a decision | [Check a change](docs/agents-mcp.md#6-check-changes-against-decisions) |
| Use Docker | [Start with Docker](docs/getting-started.md#1-start-it) |
| Disconnect my agents | the connect command with `--remove` |
| Fix a problem | [Troubleshooting](docs/getting-started.md#troubleshooting) |

Teams can also keep their chat, tasks, meetings, calls and email next to the decisions. [Watch the 95-second video](docs/media/decisioncontext-walkthrough.mp4).

<details>
<summary><b>For developers: tools agents get over MCP</b></summary>

In these names, a *node* is a project, the *Living Spec* is its document and the *Focus Feed* is **Needs you**.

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

Resource: `decisioncontext://nodes/{id}`. More in [Connecting AI agents](docs/agents-mcp.md).

</details>

**All guides:** [getting started](docs/getting-started.md) · [concepts](docs/concepts.md) · [AI agents](docs/agents-mcp.md) · [API](docs/api.md) · [deployment](docs/deployment.md) · [extending](docs/extending.md) · [architecture](docs/ARCHITECTURE.md)

**Help out:** [contributing](CONTRIBUTING.md) · [code of conduct](CODE_OF_CONDUCT.md) · [report a problem](https://github.com/decisioncontext/DecisionContext/issues)

[MIT License](LICENSE)
