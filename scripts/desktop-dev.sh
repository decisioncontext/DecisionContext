#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export DECISIONCONTEXT_SERVER_URL="${DECISIONCONTEXT_SERVER_URL:-http://127.0.0.1:3001}"

cd "$ROOT_DIR/desktop"
exec npm run dev -- "$@"
