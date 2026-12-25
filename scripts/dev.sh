#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/backend/.env"
# 127.0.0.1 = this machine only. BIND_HOST=0.0.0.0 lets other devices on your network connect.
BIND_HOST="${BIND_HOST:-127.0.0.1}"

if [ ! -f "$ENV_FILE" ]; then
  echo "Generating local development backend/.env with ephemeral random secrets..."
  GEN_SECRET="$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")"
  GEN_BRIDGE="$(python3 -c "import secrets; print(secrets.token_urlsafe(24))")"
  cat > "$ENV_FILE" <<EOF
APP_ENV=development
DATABASE_URL=sqlite+aiosqlite:///./decisioncontext.db
AUTH_SECRET_KEY=$GEN_SECRET
ENABLE_SAMPLE_WORKSPACE=true
ALLOW_SERVER_CREDENTIAL_FALLBACK=false
AUTO_CREATE_TABLES=true
COOKIE_SECURE=false
COOKIE_SAMESITE=lax
CORS_ORIGINS=http://localhost:3001,http://127.0.0.1:3001
BRIDGE_WEBHOOK_SECRET=$GEN_BRIDGE
LOG_JSON=false
EOF
fi
# Secrets and team data: only for you, not for other accounts on this computer.
chmod 600 "$ENV_FILE"
for db in "$ROOT_DIR"/backend/*.db; do if [ -f "$db" ]; then chmod 600 "$db"; fi; done

if [ "$BIND_HOST" != "127.0.0.1" ] && [ "$BIND_HOST" != "localhost" ] \
  && grep -qiE '^ENABLE_SAMPLE_WORKSPACE=(true|1|yes)' "$ENV_FILE"; then
  echo "Refusing BIND_HOST=$BIND_HOST: ENABLE_SAMPLE_WORKSPACE=true in backend/.env lets" >&2
  echo "unauthenticated requests act as the sample admin, so anyone on your network would" >&2
  echo "have admin access. Set ENABLE_SAMPLE_WORKSPACE=false (real logins) to share on a LAN." >&2
  exit 1
fi

# Auto-bootstrap backend virtualenv & frontend dependencies on first run.
if [ ! -x "$ROOT_DIR/backend/.venv/bin/uvicorn" ]; then
  echo "Creating backend virtualenv and installing Python dependencies..."
  python3 -m venv "$ROOT_DIR/backend/.venv"
  "$ROOT_DIR/backend/.venv/bin/pip" install --upgrade pip -q
  "$ROOT_DIR/backend/.venv/bin/pip" install -r "$ROOT_DIR/backend/requirements.txt"
fi

if [ ! -d "$ROOT_DIR/frontend/node_modules" ]; then
  echo "Installing frontend dependencies..."
  (
    cd "$ROOT_DIR/frontend"
    npm ci || npm install
  )
fi

echo "Running database migrations..."
(
  cd "$ROOT_DIR/backend"
  "$ROOT_DIR/backend/.venv/bin/alembic" upgrade head
)

# Job control gives each background job its own process group (pgid == $!), so
# cleanup can stop the whole tree (npm -> next dev -> next-server, uvicorn reloader
# -> worker) instead of leaving orphans holding ports 8001/3001.
set -m

echo "Starting DecisionContext Backend on http://$BIND_HOST:8001 ..."
(
  cd "$ROOT_DIR/backend"
  exec "$ROOT_DIR/backend/.venv/bin/uvicorn" app.main:app --host "$BIND_HOST" --port 8001 --reload
) &
BACK_PID=$!

echo "Starting DecisionContext Frontend on http://$BIND_HOST:3001 ..."
(
  cd "$ROOT_DIR/frontend"
  exec npm run dev -- --hostname "$BIND_HOST" --port 3001
) &
FRONT_PID=$!

cleanup() {
  trap - EXIT INT TERM
  echo "Shutting down DecisionContext..."
  kill -TERM -- "-$BACK_PID" "-$FRONT_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Exit (and clean up) as soon as either server dies instead of leaving the other running.
wait -n
exit $?
