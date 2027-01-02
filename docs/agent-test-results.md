# Which coding agents are tested, and how

Tested on 31 December 2026 on Linux (WSL2), each agent in a new home folder, against a real DecisionContext server.

**What "end to end" means here.** The real program was started. `decisioncontext_connect.py` connected it, and it listed our tools, read the project, recorded a decision and proposed a change to the document. Both suggestions waited for a person, and the document stayed as it was until then. Then `--remove` disconnected it. The AI model was a script that always makes the same calls, so these tests show that the connection works, not how well a model uses it. For that, see the [benchmark](../benchmark/README.md), which uses Claude Code with a real model.

| Agent | Version | Status | MCP tools | Project at the start of a session | Decisions saved from replies |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Claude Code | 2.1.346 | **Ran end to end** | Yes | Yes | Yes |
| Codex CLI | 0.180.0 | **Ran end to end** | Yes | Yes | Yes, after you allow the hooks with `/hooks` |
| Gemini CLI | 0.74.1 | **Ran end to end** | Yes | Yes | Yes |
| Antigravity CLI | 1.5.30 | **Ran end to end** | Yes | Yes | Yes |
| GitHub Copilot CLI | 1.0.129 | **Ran end to end** | Yes | No hooks from us | No hooks from us |
| OpenCode | 1.19.6 | **Ran end to end** | Yes | No hooks from us | No hooks from us |
| Cline CLI | 3.0.77 | **Ran end to end** | Yes | No hooks from us | No hooks from us |
| Cursor CLI | 2026.12.29 | **Connected, not run**: it started our server and listed the tools. A session needs a Cursor account | Listed | Not run | Not run |

**Cursor hooks** were checked against [its documentation](https://cursor.com/docs/agent/hooks) and tested with events in that format, but Cursor itself has not started them yet. Its documentation does not say that text can be added to each message, so in the editor, decisions approved during a session may only arrive with the next one.

**Not tested:** the desktop and editor versions of these agents (Cursor, Antigravity, Cline and Copilot in VS Code), macOS, agents installed on Windows, and OpenCode 2, which is in beta.

## Settings checked against the documentation only

The app also shows settings that connect over HTTP, without our bridge. These were compared with each agent's documentation, not run:

| Agent | Settings | Documentation |
| :--- | :--- | :--- |
| Codex | `url`, `bearer_token_env_var` | [MCP](https://developers.openai.com/codex/mcp) |
| Gemini CLI | `httpUrl`, `headers` | [MCP servers](https://geminicli.com/docs/tools/mcp-server/) |
| Antigravity | `serverUrl`, `headers` | [MCP](https://antigravity.google/docs/mcp) |
| Cursor | `url`, `headers` | [MCP](https://cursor.com/docs/context/mcp) |
| GitHub Copilot CLI | `type: http`, `url`, `headers`, `tools` | [Adding MCP servers](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers) |
| OpenCode | `mcp.servers`, `type: remote`, `oauth: false` | [MCP servers](https://opencode.ai/docs/mcp-servers/) (1.19.6 also reads it) |
| Cline | `type: streamableHttp`, `url`, `headers` | [MCP servers](https://docs.cline.bot/mcp/configuring-mcp-servers) |

## What we found

- **Cursor** also runs the hooks of Claude Code. In a repository connected for both, those stay silent in Cursor, so nothing is said twice.
- **Cursor** drops the whole text of a hook when it is over 10,000 characters. Ours stays below that.
- **OpenCode 1** could not be connected: it refuses `--global`, which OpenCode 2 needs. Fixed.
- **Gemini CLI 0.21.3**, a year old, has the hook that saves decisions but does not call it with its default settings. Update Gemini CLI if decisions from your replies don't arrive.
- **Cline** runs without a person only in a folder you trust: start `cline` there once, or set `CLINE_TRUST_WORKSPACE=1`.

## Run it yourself

```bash
cd backend && .venv/bin/pytest -v tests/test_real_agents.py
```

It tests the agents it finds, skips the others, and needs no account or key.
