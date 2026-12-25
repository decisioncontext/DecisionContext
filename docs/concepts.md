# Core concepts

The app uses everyday words for these ideas; the API, MCP tools and code use the names on the left.

| In the API and code | In the app |
| --- | --- |
| Work Node | Project |
| Focus Feed | Needs you |
| `living_spec` | Document |
| Stream | Conversation |
| Proposal (`pending_approval`) | Suggested change |
| Approval gate (`awaiting_approval`) | Needs approval |
| Live room, huddle | Call |
| State graph | Map |
| Email bridge | Email |
| Clearance L1 / L2 / L3 / L4 | Limited access / Team / Core team / Full access |

## Work Node

A **Work Node** is the unit everything hangs off: a project, feature, incident, deal or decision. Instead of a Slack channel plus a Confluence page plus a Jira epic, there is one node that holds:

| Field / relation | What it is |
| --- | --- |
| `living_spec` | The current spec, in Markdown. Changes only through approved proposals or direct human edits, all logged. |
| `state_summary` | A short, current summary of where things stand. |
| Stream (`StreamEvent`) | The conversation: human messages, agent replies, inbound email, system events. |
| Tasks (`ExecutionTask`) | Work items, assigned to people or to worker agents such as `@atlas`. |
| Live rooms (`LiveRoomSession`) | Calls with transcript and shared canvas, anchored to the node. |
| Bridge messages | External email and webhooks routed into the node. |
| Edges | Links to related nodes. |
| `access_policy` | Who may see the node (see below). |

Chat channels can also be linked to a node, so channel discussion counts as node context.

## Proposals and provenance

Agents **never** edit a spec or task list directly. They write a `StateMutationLog` entry with `approval_status = pending_approval`, which contains:

- who proposed it (person or agent),
- the source event that triggered it,
- a unified diff of the change,
- a rationale.

Pending proposals appear in the **Focus Feed**. A person approves them, rejects them, steers them or sends them back as a task. Approving applies the diff to the graph. Every change, human or agent, keeps its log entry, so each node has a full audit trail and you can restore an earlier spec.

## The agents

| Agent | Triggered by | Produces |
| --- | --- | --- |
| Context Synthesizer | A human stream message that looks like a decision or change | A spec change proposal |
| Execution Planner | The synthesizer's proposal | Task proposals; risky tasks are marked `approval_required` |
| Bridge Router | Inbound email or webhook | Routes it to the right node, can propose updates |
| Guardrail Query | Cmd+K question | An answer built only from nodes you can access, with citations |
| Live Room Agent | `@agent` in a call, end of call | Answers, captured decisions, a recap proposal |
| Worker Agent | Task assigned to an agent | Executes the task and reports back |

All agent work runs in the background, so posting a message is instant and results arrive over realtime. Without an LLM key each agent falls back to deterministic offline logic.

## Access control

Every read, write, search, realtime broadcast and MCP call checks access per node. A participant can access a node when:

1. their **clearance level** (L1–L4) meets the node's minimum, and
2. they are not on the node's **block list**, and
3. if the node restricts **roles**, has an **allow list**, or requires **scopes** (such as `finance` or `legal`), they match it.

Search and agent answers only ever use nodes the asker can access. Restricted nodes are counted as "redacted" but never named.

## Device agents and human-only gates

Local agents (Claude Code, Codex, Antigravity, Cursor and others) act through revocable `ctx_agt_...` keys. A key's clearance is capped at its owner's clearance. Some actions are reserved for people, and agent keys get `403 Forbidden` for them:

- approving high-risk or `approval_required` tasks,
- workspace admin and settings,
- creating invitations,
- changing a node's `access_policy` or deleting a node.

## Catch-up

Each person has a "last seen" mark per node. The catch-up brief shows what changed since then (decisions, spec changes, tasks, messages), so anyone can get back up to speed on a node quickly.

## Realtime

Changes are broadcast over WebSockets to every viewer who can access the node. With `REDIS_URL` set, broadcasts go through Redis pub/sub so several backend workers stay in sync.
