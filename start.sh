#!/usr/bin/env bash
# Start DecisionContext on this computer. No Docker, database or AI key needed.
#
#   ./start.sh                run it here; Ctrl+C stops it
#   ./start.sh --background   start it, wait until it is ready and return
#   ./start.sh --status       is it running?
#   ./start.sh --stop         stop the one started with --background
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR="$ROOT_DIR/.decisioncontext"
PID_FILE="$STATE_DIR/server.pid"
LOG_FILE="$STATE_DIR/server.log"
APP_URL="http://localhost:3001"

# The number alone is not enough: after a restart it can belong to another program.
running_pid() {
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null)" || return 1
  [ -n "$pid" ] || return 1
  case "$(ps -p "$pid" -o args= 2>/dev/null)" in
    *"$ROOT_DIR/scripts/dev.sh"*) echo "$pid" ;;
    *) return 1 ;;
  esac
}

case "${1:-}" in
  "")
    exec bash "$ROOT_DIR/scripts/dev.sh"
    ;;
  --background)
    if running_pid >/dev/null; then
      echo "DecisionContext is already running: $APP_URL"
      exit 0
    fi
    mkdir -p "$STATE_DIR"
    chmod 700 "$STATE_DIR"
    echo "Starting DecisionContext. The first time it installs what it needs, which can take a few minutes."
    # Its own process group, so it keeps running when this terminal or agent command ends.
    set -m
    nohup bash "$ROOT_DIR/scripts/dev.sh" >"$LOG_FILE" 2>&1 </dev/null &
    PID=$!
    set +m
    echo "$PID" >"$PID_FILE"
    for _ in $(seq 1 900); do
      if ! kill -0 "$PID" 2>/dev/null; then
        rm -f "$PID_FILE"
        echo "It did not start:" >&2
        tail -n 25 "$LOG_FILE" >&2
        exit 1
      fi
      if grep -q "^DecisionContext is ready" "$LOG_FILE"; then
        echo "DecisionContext is ready: $APP_URL"
        echo "Stop it with: $ROOT_DIR/start.sh --stop"
        exit 0
      fi
      sleep 1
    done
    echo "Still starting after 15 minutes. See $LOG_FILE" >&2
    exit 1
    ;;
  --status)
    if running_pid >/dev/null; then
      echo "Running: $APP_URL (log: $LOG_FILE)"
    else
      echo "Not running in the background."
      exit 1
    fi
    ;;
  --stop)
    if ! PID="$(running_pid)"; then
      echo "Not running in the background."
      exit 0
    fi
    kill -TERM "$PID"
    for _ in $(seq 1 20); do
      if ! kill -0 "$PID" 2>/dev/null; then
        rm -f "$PID_FILE"
        echo "Stopped."
        exit 0
      fi
      sleep 1
    done
    echo "It is still shutting down (process $PID)." >&2
    exit 1
    ;;
  -h | --help)
    sed -n '2,7p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    ;;
  *)
    echo "Unknown option: $1 (try --help)" >&2
    exit 2
    ;;
esac
