# Changelog

## Unreleased

### Added

- `./start.sh` starts everything with one command, without Docker. It says what is missing and when it is ready, and can run in the background.
- With the sample workspace on your computer, `mcp/decisioncontext_connect.py` needs no key and creates a project named after your repository.
- The README is shorter and has a prompt that lets your AI agent do the whole setup.
- `mcp/decisioncontext_connect.py` connects every coding agent on your computer with one command and tests the connection. The key stays in one private file, not in the agents' settings. See [Connecting AI agents](docs/agents-mcp.md#2-connect-your-agents).
- Settings for Antigravity, which replaced Gemini CLI for individual users, and for GitHub Copilot, OpenCode and Cline.
- The stdio bridge tells an agent which project the repository belongs to.
- Cursor and Antigravity start each session with the project and save decisions by themselves, like Claude Code, Codex and Gemini CLI. Run the connect command again to get this.
- Tests that run the real coding agents with a scripted model, and [their results](docs/agent-test-results.md).
- `server.json` describes DecisionContext for the MCP Registry.

### Fixed

- `mcp/decisioncontext_connect.py` connects OpenCode 1, which refused the command meant for OpenCode 2.
- `scripts/dev.sh` works with the bash that comes with macOS.
- `scripts/dev.sh` installs changed dependencies after an update.

### Changed

- The web app uses Next.js 16, TypeScript 7 and Tailwind CSS 4. It needs Chrome 111, Safari 16.4, Firefox 128 or newer.

## 0.4.0 (2026-12-24)

### Upgrading

Run `alembic upgrade head`; the Docker setup does it at startup. Migration 0007 keeps only a hash of invite links. Links you already sent keep working.

Mail servers now need a valid certificate. For one inside your own network, set `ALLOW_PRIVATE_MAIL_HOSTS=true`.

### Security

- Only someone who may approve a high-risk task can switch its approval off or lower its risk. Before, any member of the project could.
- Agent keys can no longer email people outside the workspace, invite them to meetings, or delete files other people added.
- An invite never carries scopes the person sending it does not have.
- A faked `X-Forwarded-For` header no longer gets around the rate limits. Set `TRUSTED_PROXY_COUNT` if you have more than one proxy.
- Mail passwords are sent only over an encrypted connection to a server with a valid certificate.
- `ALLOW_REGISTRATION=false` stops strangers from creating workspaces on your server.
- Requests over 16 MB, and MCP batches of more than 20 calls, are refused.
- Another website, even on a sibling domain, cannot open the live connection with someone's session.
- AI and mail server addresses in shared provider networks (`100.64.0.0/10`) count as internal.
- Tests try every API route signed out, from another company, and as a colleague and an agent without access.

### Added

- Decisions made while coding with Claude Code reach the project by themselves. `mcp/decisioncontext_capture.py setup` connects a repository: each session starts with the project's current state, and what you decide waits in *Needs you* for approval. Only the decision and its reason are sent. See [Connecting AI agents](docs/agents-mcp.md#5-keep-decisions-from-coding-sessions).
- An email that fits no project waits under *Email* for an admin to choose one (`POST /api/bridge/messages/{id}/route`). Before, it went to the closest guess, whatever its access level.
- `mcp/decisioncontext_scan.py` finds decisions in a repository's git history, `mcp/decisioncontext_check.py` compares a change with your decisions (also as a [GitHub comment](docs/pull-request-check.yml)), and [`benchmark/`](benchmark/README.md) measures whether agents keep to them.
- Reviewers can send a suggestion back as a task, or ask for a correction of a decision that was already approved.
- MCP tool `record_decisions` does the same from any agent.
- Every push is scanned for leaked secrets, vulnerable packages and unsafe code. See [Security](SECURITY.md#automatic-checks).
- Production refuses to start with an `AUTH_SECRET_KEY` that is published in this repository.
- `docker-compose.yml` passes on the documented settings it used to ignore, such as `TRUST_PROXY_HEADERS`, `SMTP_HOST`, `TURN_URLS` and the rate limits.
- Each version tag builds the Linux and Windows desktop apps and prepares a GitHub release with checksums.

### Changed

- The product is now called DecisionContext, before it was 1Context. Scripts, settings (`DECISIONCONTEXT_…`), links (`decisioncontext://`) and the MCP server have the new name. An existing database, saved keys and agent keys keep working.
- A project opens on an overview: where things stand, what needs you, what happens next and how it got here. *How we got here* links each message, email or meeting to the decisions and tasks that came from it. Files, change history and links moved under *More*.
- Every decision shows why it came up, what would change and what happens if you approve. High-risk tasks are approved there, no longer with one click from the task board.
- Suggested changes can be declined from the project overview, and new ones appear there while it is open.
- The app uses everyday words, for example *Needs you*, *Project* and *Conversation*. API and MCP names are unchanged; [Core concepts](docs/concepts.md) lists both.
- Everyday sentences count as decisions ("Let's go with the blue packaging"), in English and simple German, French and Spanish. Small talk that contains a technical word no longer does.
- A changed decision replaces the old one in the document, crossed out for the person who approves it.
- A decision with nothing to do no longer creates a task. Without an AI key, tasks go to the person the message names, or to the project's owner.
- *Approve all* approves only what was on screen; a change that arrives in between keeps waiting.
- A document edit no longer puts a version number in the project summary, and approving an older suggestion no longer brings back an old summary.
- Two suggestions that add the same new section no longer leave its heading there twice.
- People and agents who join show up by name at once on pages that are already open, no longer as "System" or "Someone".
- A suggested task says who it is for in plain words.
- A new decision joins the "Decisions" section a document already has, instead of starting a second one.
- Search lists decisions that are about your words before ones that only sit next to them in the document.
- API: Focus Feed items have `origin`, and catch-up briefs have `changes`. The text of `headline` and of item titles is worded differently.

## 0.3.0 (2026-12-22)

First public release.

### Upgrading

Run `alembic upgrade head`; the Docker setup does it at startup. Migration 0005 makes Postgres check foreign keys at commit. Migration 0006 records which meetings were emailed, and reopens repeating meetings that their first call had closed.

If `OPENROUTER_MODEL` is set to `google/gemini-2.5-flash`, change it: OpenRouter no longer serves that model. The default is now `anthropic/claude-haiku-5.5`.

### Security

- Only admins can create invites for admins and owners.
- Agent keys can no longer get around human approval through the REST API. Direct spec edits, restores, rejecting, resolving and steering are for people only, and agents cannot change a gated task or its risk level.
- Agent keys without the `write` scope are refused on state-changing REST calls.
- The development Docker setup listens on `127.0.0.1` only.

### Added

- AI can run on AWS Bedrock or any OpenAI-compatible server, such as OpenAI, Azure OpenAI, Ollama or vLLM, as well as OpenRouter.
- Meetings can be edited and rescheduled. A new time asks people to reply again, and attendees who were emailed an invitation are emailed changes and cancellations.
- In search, the arrow keys choose a result and Enter opens it. A question still goes to the AI.
- `@firstname` mentions a person when only one has that name.
- People can change their password, and reset a forgotten one: by email if the workspace has SMTP set up, with a link from an admin, or with `python -m app.reset_password` on the server.
- Admins can change someone's role and access level, and remove or restore people. Removing someone signs them out at once and stops their agents.
- A new workspace shows its first steps.
- The catch-up panel shows the exact change, or the task description, before you can approve.
- Search finds past decisions and the reasons for them.
- Every main screen works on a phone.
- Search in work nodes, direct messages, channel members, meeting attendees and the team list, and a filter on the task board.
- **Test connection** in the AI settings, and a visible warning when AI requests fail.

### Fixed

- Search never got an AI answer when the key was saved in the workspace: it sent the key in its encrypted form.
- When two people edited a spec at once, the later save silently erased the other one. Edits to different lines are now merged; edits to the same line ask which to keep.
- Saving a spec in the editor destroyed tables, checklists, strikethrough and images.
- Unsaved spec text was lost when switching tabs, and when the server could not be reached.
- Deleting all work nodes needed one click. It now asks for the workspace name.
- Meeting times are entered and shown in your own timezone instead of UTC.
- A used or expired invite link says so instead of showing the join form.
- Repeating meetings: the whole series ended with its first call, only the first date was shown, later dates were ignored for clashes and free slots, and times moved by an hour when the clocks changed.
- A meeting invitation showed the title of a work node the person could not open. Inviting someone who could not join is now refused with the reason.
- Everyone saw everyone's mentions in the Focus Feed, and one person clearing a mention cleared it for all.
- Past meetings that nobody started stayed in the agenda.
- Small grey text was too faint in both themes, and dialogs did not take or return keyboard focus.
- The example webhook command left out the required secret.
- After a lost connection the screen could stay out of date until a reload. Failed reloads are now retried, dead connections are noticed within about 35 seconds, and an open chat loads the messages it missed.
- With several tabs open, renewing an expired session could sign you out on every device.
- A whole office signing in from one address hit the sign-in limit after 20 people. The limit now counts per account, with a higher one per address.
- When the server was briefly away, signed-in people were sent to the sign-in page.
- Empty or overlong titles, unknown statuses or assignees, and unstorable characters crashed the request or were saved as they were. They are now refused with a clear message.
- Public channel names in non-Latin scripts all became "channel".
- Creating a workspace failed on Postgres.
- The sample workspace stopped the server from starting on Postgres.
- Models that require reasoning or refuse forced tool use silently fell back to offline logic.
- The Leave and End buttons of a call were off the screen on phones.

### Performance

- Browsers fetch only what changed instead of reloading the whole workspace.
- Workspace, node, channel and Focus Feed lists no longer run queries per item.
- One slow connection no longer delays realtime events for everyone else.

### Builds

- Fonts are bundled, so building the frontend no longer needs Google Fonts.
- The frontend image is about half its previous size.
