#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/backend/.env"
# 127.0.0.1 = this machine only. BIND_HOST=0.0.0.0 lets other devices on your network connect.
BIND_HOST="${BIND_HOST:-127.0.0.1}"

# Say everything that is missing at once, before changing anything.
PYTHON=""
for candidate in python3.12 python3.13 python3; do
  if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
    PYTHON="$candidate"
    break
  fi
done
MISSING=0
if [ ! -x "$ROOT_DIR/backend/.venv/bin/uvicorn" ] && ! command -v uv >/dev/null 2>&1; then
  if [ -z "$PYTHON" ]; then
    echo "Missing: Python 3.12 or newer. Get it from https://www.python.org/downloads/" >&2
    echo "  macOS: brew install python@3.12    Ubuntu 24.04+: sudo apt install python3 python3-venv" >&2
    MISSING=1
  elif ! "$PYTHON" -c 'import ensurepip, venv' 2>/dev/null; then
    echo "Missing: Python's venv module. Ubuntu or Debian: sudo apt install python3-venv" >&2
    MISSING=1
  fi
fi
if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 22 ? 0 : 1)' 2>/dev/null \
  || ! command -v npm >/dev/null 2>&1; then
  echo "Missing: Node.js 22 or newer, with npm. Get it from https://nodejs.org/" >&2
  MISSING=1
fi
if [ "$MISSING" = 1 ]; then
  echo "Install that and run this again. With Docker you need neither: docker compose -f docker-compose.dev.yml up --build" >&2
  exit 1
fi
for port in 8001 3001; do
  if node -e 'require("net").connect(+process.argv[1], "127.0.0.1").on("connect", () => process.exit(0)).on("error", () => process.exit(1))' "$port"; then
    echo "Port $port is already in use. If that is DecisionContext, open http://localhost:3001; otherwise stop the other program first." >&2
    exit 1
  fi
done

if [ ! -f "$ENV_FILE" ]; then
  echo "Generating local development backend/.env with ephemeral random secrets..."
  GEN_SECRET="$(node -p "require('crypto').randomBytes(48).toString('base64url')")"
  GEN_BRIDGE="$(node -p "require('crypto').randomBytes(24).toString('base64url')")"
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

# Install the dependencies on the first run, and again when an update changed them.
PY_LIST="$ROOT_DIR/backend/requirements.txt"
PY_DONE="$ROOT_DIR/backend/.venv/.installed-requirements.txt"
JS_LIST="$ROOT_DIR/frontend/package-lock.json"
JS_DONE="$ROOT_DIR/frontend/node_modules/.installed-package-lock.json"
if [ ! -x "$ROOT_DIR/backend/.venv/bin/uvicorn" ]; then
  echo "Creating backend virtualenv and installing Python dependencies..."
  if command -v uv >/dev/null 2>&1; then
    # uv also downloads Python when this computer has none that is new enough.
    uv venv --quiet --allow-existing --seed --python ">=3.12,<3.14" "$ROOT_DIR/backend/.venv"
    uv pip install --quiet --python "$ROOT_DIR/backend/.venv/bin/python" -r "$ROOT_DIR/backend/requirements.txt"
  else
    "$PYTHON" -m venv "$ROOT_DIR/backend/.venv"
    "$ROOT_DIR/backend/.venv/bin/pip" install --upgrade pip -q
    "$ROOT_DIR/backend/.venv/bin/pip" install -q -r "$ROOT_DIR/backend/requirements.txt"
  fi
  cp "$PY_LIST" "$PY_DONE"
elif ! cmp -s "$PY_LIST" "$PY_DONE"; then
  echo "Updating Python dependencies..."
  if [ -x "$ROOT_DIR/backend/.venv/bin/pip" ]; then
    "$ROOT_DIR/backend/.venv/bin/pip" install -q -r "$PY_LIST"
  else
    uv pip install --quiet --python "$ROOT_DIR/backend/.venv/bin/python" -r "$PY_LIST"
  fi
  cp "$PY_LIST" "$PY_DONE"
fi

if [ ! -x "$ROOT_DIR/frontend/node_modules/.bin/next" ] || ! cmp -s "$JS_LIST" "$JS_DONE"; then
  echo "Installing frontend dependencies..."
  (
    cd "$ROOT_DIR/frontend"
    npm ci || npm install
  )
  cp "$JS_LIST" "$JS_DONE"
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
# (A loop, because the bash that comes with macOS has no `wait -n`.)
READY=0
while kill -0 "$BACK_PID" 2>/dev/null && kill -0 "$FRONT_PID" 2>/dev/null; do
  if [ "$READY" = 0 ] && node -e '
    Promise.all(["http://127.0.0.1:8001/api/ready", "http://127.0.0.1:3001/"].map((url) => fetch(url)))
      .then((all) => process.exit(all.every((r) => r.ok) ? 0 : 1), () => process.exit(1))' 2>/dev/null; then
    READY=1
    echo ""
    echo "DecisionContext is ready: http://localhost:3001"
    echo "Connect your coding agent: in your own repository, run"
    echo "  python3 $(printf '%q' "$ROOT_DIR/mcp/decisioncontext_connect.py")"
    echo ""
  fi
  sleep 1
done
echo "One of the servers stopped; see the messages above." >&2
exit 1
