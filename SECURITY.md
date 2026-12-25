# Security Policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report them privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Include:

- the affected component (backend route, MCP tool, frontend, desktop app, Docker setup)
- steps to reproduce, or a proof of concept
- the impact you expect (data exposure across nodes or workspaces, privilege escalation, and so on)

We aim to acknowledge reports within 3 business days and to agree on a disclosure date with you once a fix is ready.

## Supported versions

Security fixes go to `main` and the latest release.

## Automatic checks

Every push and pull request is scanned, and `main` once a week as well (`.github/workflows/security.yml`):

| What | With |
| --- | --- |
| Leaked keys and passwords, in the whole history | TruffleHog |
| Packages with known vulnerabilities | OSV-Scanner |
| Unsafe code | Semgrep, Bandit |
| Docker images | Trivy |
| The GitHub workflows themselves | zizmor |

The tests also try every API route signed out, from another company, and as a colleague and an agent without access (`backend/tests/test_api_security.py`). New routes are included by themselves.

A finding fails the check. If it is a false alarm, mark that one line and say why, instead of switching the rule off. These tools find known kinds of mistakes; they don't replace a review by a person.

## Scope

Areas we consider most sensitive:

- **Per-node RBAC:** any read, write, search, realtime broadcast or MCP tool call that reaches a `WorkNode` the actor cannot access.
- **Device agent keys (`ctx_agt_...`):** bypassing the human-only gates (task approvals, workspace admin, invites, `access_policy` edits, node deletion, email to outsiders) or exceeding the owner's clearance or domain scopes.
- **MCP Transport (`/mcp`, `/api/mcp/rpc`):** Origin validation against DNS rebinding (`403`), cookie CSRF guard (`X-Requested-With: DecisionContext`), request body caps (`MCP_MAX_BODY_BYTES`, `413`), and rate limiting (`RATE_LIMIT_MCP_PER_MINUTE`, `429`).
- **Outbound Mail SSRF Guard:** in production (`APP_ENV=production`), `SMTP_HOST` / `IMAP_HOST` are blocked from targeting loopback, RFC1918 private IPs, link-local metadata ranges (`169.254.0.0/16`), or `.local`/`.internal` hostnames unless `ALLOW_PRIVATE_MAIL_HOSTS=true`.
- **Authentication:** session tokens, refresh, WebSocket tickets, CSRF (`X-Requested-With`), rate limiting. Known limit: signing out ends the session, but an access token someone already copied works until it expires (`ACCESS_TOKEN_TTL_SECONDS`, 15 minutes). Removing a person works at once.
- **Secrets at rest:** workspace AI/SMTP credentials, which are encrypted with `SETTINGS_ENCRYPTION_KEY`.
- **External Comms Bridge:** inbound webhooks authenticated by `X-Bridge-Secret`.
- **Text from outsiders reaching an agent:** inbound messages, and suggestions AI made from them, must stay out of what an agent can read until a person approves them (`backend/app/core/agent_view.py`).

Out of scope: the sample workspace (`ENABLE_SAMPLE_WORKSPACE=true`), which is an intentionally unauthenticated demo and refuses to start with `APP_ENV=production`.

## Deployment hardening checklist

- `APP_ENV=production`, `ENABLE_SAMPLE_WORKSPACE=false`, `ALLOW_SERVER_CREDENTIAL_FALLBACK=false`.
- Random `AUTH_SECRET_KEY` and `SETTINGS_ENCRYPTION_KEY` (32+ characters each). Keep `SETTINGS_ENCRYPTION_KEY` stable: changing it makes stored workspace secrets unreadable.
- Serve over HTTPS with `COOKIE_SECURE=true`, and set `CORS_ORIGINS` to your exact frontend origin.
- Set `ALLOW_REGISTRATION=false` once your workspace exists, so strangers cannot create their own.
- Set `TRUST_PROXY_HEADERS=true` only behind a reverse proxy you control, and `TRUSTED_PROXY_COUNT` if there is more than one.
- Set `METRICS_TOKEN` if you want `/metrics`; it returns 404 in production without one.
- Don't expose the backend port (8001) or Postgres/Redis directly to the internet; put the frontend or a reverse proxy in front.
