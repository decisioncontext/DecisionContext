# Deploying to production

`docker-compose.yml` runs a production stack: Postgres 16 with pgvector, Redis, the backend and the frontend, plus an optional LiveKit media server for larger calls. (`docker-compose.dev.yml` is a single-user demo; don't deploy it.)

## 1. Configure

```bash
cp .env.example .env
```

Fill in every empty value. Generate each secret with:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

| Variable | Required | Notes |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | yes | Database password. |
| `AUTH_SECRET_KEY` | yes | Signs sessions. 32+ random characters; weak values, and the example keys published in this repository, are refused at startup. |
| `SETTINGS_ENCRYPTION_KEY` | strongly recommended | Encrypts workspace AI/SMTP secrets at rest. Keep it stable: changing it makes stored secrets unreadable. |
| `CORS_ORIGINS` | yes | Your exact frontend origin, such as `https://app.example.com`. `*` is refused. |
| `OPENROUTER_HTTP_REFERER` | optional | Your app's address, which OpenRouter shows in its statistics. |
| `NEXT_PUBLIC_WS_URL` | optional | Leave empty when the proxy routes `/ws/*` on the app domain (below). Otherwise the backend's public `wss://` URL. Baked in at build time, so rebuild after changing it. |
| `PUBLIC_BASE_URL` | recommended | The public URL of the app, such as `https://app.example.com`. Trusted as an `Origin` by the MCP endpoint. |
| `ALLOW_REGISTRATION` | recommended | Set to `false` once your workspace exists. Until then, anyone who can open the app can create a workspace of their own on your server. Invites keep working. |
| `LIVEKIT_*` | optional | Only with the `livekit` profile or LiveKit Cloud. Without them, calls use peer-to-peer (fine for about 6 people). The secret needs 32+ characters. |
| `BRIDGE_WEBHOOK_SECRET` | optional | Server-wide secret for inbound webhooks (workspaces can set their own). |
| `ALLOW_PRIVATE_AI_HOSTS` | optional | `true` lets workspace admins use an AI server inside your private network, such as Ollama or vLLM. Off by default, because it lets them make the backend call internal addresses. `CUSTOM_AI_BASE_URL`, which only you can set, works without it. |
| `STORAGE_BACKEND` + `S3_*` | optional | `s3` stores attachments in S3 or a compatible store instead of a local volume. |
| `METRICS_TOKEN` | optional | Turns on `/metrics` (Bearer token). Without it, `/metrics` returns 404 in production. |
| `UVICORN_WORKERS` | optional | Backend worker processes (default 2). Realtime stays consistent across workers through Redis. |

Keep these at their safe defaults: `APP_ENV=production`, `ENABLE_SAMPLE_WORKSPACE=false`, `ALLOW_SERVER_CREDENTIAL_FALLBACK=false`, `COOKIE_SECURE=true`. The backend refuses to start with the sample workspace in production.

## 2. Start

```bash
docker compose up -d --build
# or, with the bundled LiveKit media server for larger calls:
docker compose --profile livekit up -d --build
```

The backend runs `alembic upgrade head` on every start, then serves on port 8001. The frontend serves on port 3001. Health checks:

- `GET /api/health`: the process is up.
- `GET /api/ready`: the database (and Redis, if configured) are reachable.

## 3. Put HTTPS in front

Browsers only allow camera and microphone on HTTPS, and session cookies are `Secure`. Terminate TLS in a reverse proxy, for example Caddy:

```caddy
app.example.com {
    # Realtime WebSockets go straight to the backend; everything else,
    # including /api/* and the MCP endpoint /api/mcp/rpc, goes through the frontend.
    reverse_proxy /ws/* 127.0.0.1:8001
    reverse_proxy 127.0.0.1:3001
}
livekit.example.com {
    reverse_proxy 127.0.0.1:7880
}
```

Agents then connect to `https://app.example.com/api/mcp/rpc`.

With the proxy in place:

- set `TRUST_PROXY_HEADERS=true`, so rate limiting sees real client IPs, but only when the proxy is the only way in. With more than one proxy in a row, such as a CDN in front of Caddy, set `TRUSTED_PROXY_COUNT` to how many there are;
- the compose file opens port 8001 only to this machine. Keep 5432 and 6379 closed to the outside too, and firewall 3001 so people can only come in through HTTPS;
- the project text itself is not encrypted in the database, only saved passwords and keys are. Put the database and its backups on an encrypted disk.

## 4. Calls (optional LiveKit)

With the `livekit` profile, LiveKit uses host networking. Open 7881/tcp, 3478/udp, 50000–50100/udp and 30000–40000/udp (TURN relay) in your firewall. To use LiveKit Cloud instead, set only `LIVEKIT_URL`, `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` and leave the profile off.

## 5. Operate

| Task | How |
| --- | --- |
| Upgrade | `git pull && docker compose up -d --build`; migrations run automatically. |
| Back up | `docker compose exec db pg_dump -U postgres decisioncontext > backup.sql`, plus the `uploads_data` volume if you use local storage. |
| Restore | `docker compose exec -T db psql -U postgres decisioncontext < backup.sql` |
| Logs | JSON logs on stdout (`LOG_JSON=true`); each request carries an `X-Request-Id`. |
| Metrics | Prometheus at `/metrics` with `Authorization: Bearer $METRICS_TOKEN`. |
| Rotate `AUTH_SECRET_KEY` | Logs everyone out. If `SETTINGS_ENCRYPTION_KEY` is unset, it also makes stored workspace secrets unreadable. |

## Production checklist

- [ ] All secrets random and stored outside the repository
- [ ] `APP_ENV=production`, sample workspace off
- [ ] HTTPS everywhere; `CORS_ORIGINS` set to the exact frontend origin
- [ ] Backend, Postgres and Redis ports not publicly reachable
- [ ] `SETTINGS_ENCRYPTION_KEY` set and backed up
- [ ] Database backups scheduled and a restore tested
- [ ] If using LiveKit: call ports open, and a call tested between two different networks

See also [SECURITY.md](../SECURITY.md).

## Locked out?

An admin can create a reset link for anyone under **Workspace Settings → Team & Invites → Manage**. If no admin can sign in either, run this on the server:

```bash
docker compose exec backend python -m app.reset_password person@company.com
```

"Forgot password?" on the sign-in page sends email only if the workspace has SMTP set up and `PUBLIC_BASE_URL` is set.
