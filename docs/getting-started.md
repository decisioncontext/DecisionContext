# Getting started

This gets DecisionContext running locally with a sample workspace, so you can click around before connecting anything.

## Fastest: Docker (no setup)

```bash
docker compose -f docker-compose.dev.yml up --build
```

The first start builds everything and can take several minutes. Then open `http://localhost:3001`. This runs the sample workspace on SQLite with no API keys. It's for trying DecisionContext on your own machine only; don't expose it to a network. Then skip to [step 3](#3-take-the-tour).

## 1. Install (local development)

You need Python 3.12 and Node.js 22 or newer.

```bash
git clone https://github.com/decisioncontext/DecisionContext.git && cd DecisionContext

python3.12 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements-dev.txt

(cd frontend && npm ci)
```

## 2. Run

```bash
./scripts/dev.sh
```

The first run writes `backend/.env` with random development secrets, `APP_ENV=development` and the sample workspace turned on. It then runs the database migrations and starts:

- the backend API on `http://127.0.0.1:8001`
- the web app on `http://127.0.0.1:3001`

Open `http://127.0.0.1:3001` and click **Open the sample workspace**.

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

Set `ENABLE_SAMPLE_WORKSPACE=false` in `backend/.env` and restart. The app then shows sign-up and login, and each new account gets its own workspace from a template (`blank`, `product_launch`, `engineering_rfc` or `incident_response`).

## Next steps

- Connect your coding agent: click **Connect AI agent** in the top bar, or see [Connecting AI agents (MCP)](agents-mcp.md)
- Learn the model: [Core concepts](concepts.md)
- Run the tests: `cd backend && .venv/bin/pytest -q tests/`

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `Invalid AUTH_SECRET_KEY` on start | Delete `backend/.env` and re-run `./scripts/dev.sh` to regenerate it, or set a random value of 32+ characters. |
| `ENABLE_SAMPLE_WORKSPACE=true with APP_ENV=production` | The demo workspace is unauthenticated, so it is refused in production. Use `APP_ENV=development` locally. |
| Camera or microphone blocked from another device | Browsers only allow media on `https://` or `localhost`. On Windows with WSL2, `./scripts/lan-share.sh` shares the dev app on your Wi-Fi over HTTPS. Elsewhere, put an HTTPS proxy in front, as in [Deploying](deployment.md#3-put-https-in-front). |
| Port 3001 or 8001 already in use | Stop the other process, or run the backend and frontend by hand on other ports (see [CONTRIBUTING.md](../CONTRIBUTING.md)). |
