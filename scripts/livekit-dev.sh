#!/usr/bin/env bash
# Start a local LiveKit media server for calls and wire it into backend/.env.
# Re-running is safe: existing keys are reused. Restart the backend afterwards.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/backend/.env"
touch "$ENV_FILE"

get_var() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- || true; }

if [ -z "$(get_var LIVEKIT_API_SECRET)" ]; then
  echo "Generating LiveKit API key/secret in backend/.env ..."
  KEY="lk_$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  sed -i -E '/^LIVEKIT_(URL|API_URL|API_KEY|API_SECRET)=/d' "$ENV_FILE"
  {
    echo "LIVEKIT_URL=ws://localhost:7880"
    echo "LIVEKIT_API_URL=http://127.0.0.1:7880"
    echo "LIVEKIT_API_KEY=$KEY"
    echo "LIVEKIT_API_SECRET=$SECRET"
  } >> "$ENV_FILE"
fi

export LIVEKIT_API_KEY="$(get_var LIVEKIT_API_KEY)"
export LIVEKIT_API_SECRET="$(get_var LIVEKIT_API_SECRET)"
export LIVEKIT_NODE_IP="${LIVEKIT_NODE_IP:-127.0.0.1}"

# Only the livekit service; compose still parses the file, so satisfy the other required vars.
POSTGRES_PASSWORD=unused AUTH_SECRET_KEY=unused OPENROUTER_HTTP_REFERER=unused CORS_ORIGINS=unused \
  docker compose -f "$ROOT_DIR/docker-compose.yml" up -d livekit

echo "Waiting for LiveKit on :7880 ..."
for _ in $(seq 1 30); do
  if curl -fs http://127.0.0.1:7880 >/dev/null 2>&1; then
    echo "LiveKit is up. Restart the backend so it picks up LIVEKIT_* from backend/.env."
    exit 0
  fi
  sleep 1
done
echo "LiveKit did not respond; check: docker logs decisioncontext-livekit" >&2
exit 1
