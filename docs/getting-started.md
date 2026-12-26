# Getting started

This gets DecisionContext running locally with a sample workspace, so you can click around before connecting anything.

The [README](../README.md#get-started) has a prompt that lets your AI agent do all of this.

## 1. Start it

You need Python 3.12 and Node.js 22, or newer. On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/install).

```bash
git clone https://github.com/decisioncontext/DecisionContext.git ~/DecisionContext
~/DecisionContext/start.sh
```

If something is missing, it says what and how to get it. The first run installs the dependencies inside that folder and writes `backend/.env` with random development secrets, `APP_ENV=development` and the sample workspace turned on. It then runs the database migrations and starts the web app on port 3001 and the API on port 8001. Your data is in `backend/decisioncontext.db`.

| Command | What it does |
| --- | --- |
| `./start.sh` | Runs until you press Ctrl+C |
| `./start.sh --background` | Returns once it is ready |
| `./start.sh --status` | Says whether it runs in the background |
| `./start.sh --stop` | Stops it |

**With Docker instead:** `docker compose -f docker-compose.dev.yml up --build`. It has its own data, separate from `start.sh`.

Either way, this is for your own computer only: the sample workspace has no login, so don't expose it to a network.

Open `http://localhost:3001` and click **Open the sample workspace**.

## 2. Connect your coding agent

In the repository you work on:

```bash
python3 ~/DecisionContext/mcp/decisioncontext_connect.py
```

[Connecting AI agents](agents-mcp.md) says what this changes and how to choose one agent.

## 3. Take the tour

The sample workspace, *Vektor*, has three people with different access, so you can see access control at work:

| Person | Role | Clearance | Sees |
| --- | --- | --- | --- |
| Maya Chen | Admin | L4 | everything |
| Marcus Vance | Systems engineer | L3 | engineering nodes, not the Acme deal |
| Elena Rostova | Contractor | L1 | one project node only |

Try this:

1. **Needs you:** everything waiting for your decision, such as changes AI suggests, high-risk tasks and email to answer. Each one says why it came up, what would change and what happens if you approve.
2. **Open a project:** the overview says where things stand, what needs you, what happens next and, under *How we got here*, which message, email or meeting led to each decision and task. The document and tasks have their own tabs; files, change history and links are under *More*. The conversation is on the right.
3. **Write in the conversation:** for example "We need a circuit breaker on the inference gateway". AI suggests a change to the document and a task. Nothing changes until someone approves.
4. **Press Cmd+K (Ctrl+K)** and ask "What is the Acme ARR?" as Maya, then switch to Elena and ask again. Elena's answer leaves out what she can't see.
5. **Start a call** on a project. Lines starting with `Decision:` or `Action item:` are captured, and ending the call turns them into a suggested change and tasks.

## 4. Turn on real AI (optional)

Without an AI provider, the agents use deterministic offline logic, which is enough to try the workflow. For real model output, choose a provider in **Settings → AI**:

| Provider | What you enter |
| --- | --- |
| **OpenRouter** | An [OpenRouter](https://openrouter.ai) key and a model, such as `anthropic/claude-haiku-5.5`. |
| **AWS Bedrock** | An AWS region, a Bedrock API key and a model or inference profile ID, such as `global.anthropic.claude-haiku-5-5`. Your AWS account needs access to that model. |
| **Your own server** | The address of any OpenAI-compatible API, its model name, and a key if it needs one. |

Addresses for common servers:

- OpenAI: `https://api.openai.com/v1`
- Azure OpenAI: `https://YOUR-RESOURCE.openai.azure.com/openai/v1`, with the deployment name as the model
- Ollama on the same machine: `http://localhost:11434/v1`. If the backend runs in Docker, use `http://host.docker.internal:11434/v1`, and make Ollama listen on more than localhost.

The model must support tool calling. **Save** tests the connection. If a request fails later, for example because a model was retired, agents fall back to offline logic, and the sidebar and AI settings show the reason.

To set one provider for the whole server instead, edit `backend/.env` and restart the backend:

```bash
ALLOW_SERVER_CREDENTIAL_FALLBACK=true
AI_PROVIDER=openrouter            # or bedrock, or custom
OPENROUTER_API_KEY=sk-or-...
```

`backend/.env.example` lists the settings for Bedrock and custom servers. On AWS, `BEDROCK_USE_AWS_CREDENTIALS=true` uses the server's own IAM role, so no key is stored. The role needs `bedrock:InvokeModel`.

## 5. Use real accounts instead of the demo

1. Open `http://localhost:3001` signed out and create an account. It gets its own workspace.
2. Create a project, then click **Connect AI agent** in the top bar and create a key.
3. In your repository, run `python3 ~/DecisionContext/mcp/decisioncontext_connect.py --key` and paste the key.

To switch the sample workspace off, set `ENABLE_SAMPLE_WORKSPACE=false` in `backend/.env` and restart. Do this before anyone else can reach the server, because the sample has no login. New workspaces start from a template (`blank`, `product_launch`, `engineering_rfc` or `incident_response`).

## Next steps

- Learn the model: [Core concepts](concepts.md)
- Change the code and run the tests: [CONTRIBUTING.md](../CONTRIBUTING.md)

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `Missing: ...` on start | Install what it names, then run it again. On Ubuntu or Debian, Python's venv module is separate: `sudo apt install python3-venv`. |
| It did not start in the background | The reason is at the end of `.decisioncontext/server.log`. |
| The agent does not know DecisionContext | Start a new session: agents read their settings only at the start. In Claude Code, `/mcp` shows the connection. |
| `DecisionContext is not running` when connecting | Start it first. For a server elsewhere, add `--url https://your-server`. |
| `Invalid AUTH_SECRET_KEY` on start | Delete `backend/.env` and run `./start.sh` again to regenerate it, or set a random value of 32+ characters. |
| `ENABLE_SAMPLE_WORKSPACE=true with APP_ENV=production` | The demo workspace is unauthenticated, so it is refused in production. Use `APP_ENV=development` locally. |
| Camera or microphone blocked from another device | Browsers only allow media on `https://` or `localhost`. On Windows with WSL2, `./scripts/lan-share.sh` shares the dev app on your Wi-Fi over HTTPS. Elsewhere, put an HTTPS proxy in front, as in [Deploying](deployment.md#3-put-https-in-front). |
| Port 3001 or 8001 already in use | Stop the other process, or run the backend and frontend by hand on other ports (see [CONTRIBUTING.md](../CONTRIBUTING.md)). |
