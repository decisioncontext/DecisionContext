#!/usr/bin/env python3
"""Zero-dependency stdio MCP bridge for DecisionContext.

Forwards line-delimited JSON-RPC 2.0 messages from stdin/stdout to a running
DecisionContext backend's Streamable HTTP MCP endpoint (`/mcp`) using a scoped
`ctx_agt_...` Bearer token.

Usage:
  DECISIONCONTEXT_URL=http://localhost:8001 DECISIONCONTEXT_AGENT_TOKEN=ctx_agt_... \
    python3 mcp/decisioncontext_mcp.py

  python3 mcp/decisioncontext_mcp.py --check

Without those variables it uses the address and key that decisioncontext_connect.py saved.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request


HOME = Path(os.environ.get("DECISIONCONTEXT_HOME") or Path.home() / ".config" / "decisioncontext")


def _read(name: str) -> dict:
    try:
        data = json.loads((HOME / name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _name_project(response: dict) -> None:
    """Tell the agent which project this folder belongs to, if it was connected to one."""
    projects = _read("capture.json").get("projects")
    result = response.get("result")
    if not isinstance(projects, dict) or not isinstance(result, dict):
        return
    here = Path.cwd()
    project = next((projects[str(f)] for f in (here, *here.parents) if str(f) in projects), None)
    if project:
        result["instructions"] = (
            f"{result.get('instructions') or ''}\nThis repository belongs to the DecisionContext project "
            f"\"{project.get('title')}\" ({project.get('node_id')})."
        ).strip()


def _post_jsonrpc(mcp_url: str, token: str, payload: dict) -> tuple[int, dict | None]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        mcp_url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "decisioncontext-stdio-mcp/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - main() allows only http(s)
        raw = resp.read().decode("utf-8").strip()
        if not raw:
            return resp.status, None
        return resp.status, json.loads(raw)


def _run_check(mcp_url: str, token: str) -> int:
    try:
        _, init_res = _post_jsonrpc(
            mcp_url,
            token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "decisioncontext-check"}},
            },
        )
        _, tools_res = _post_jsonrpc(
            mcp_url,
            token,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        _, ov_res = _post_jsonrpc(
            mcp_url,
            token,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_workspace_overview", "arguments": {}},
            },
        )
        tools = ((tools_res or {}).get("result") or {}).get("tools", [])
        server_info = ((init_res or {}).get("result") or {}).get("serverInfo", {})
        ov_struct = ((ov_res or {}).get("result") or {}).get("structuredContent", {})
        print(
            json.dumps(
                {
                    "ok": True,
                    "mcp_url": mcp_url,
                    "server": server_info,
                    "tools_count": len(tools),
                    "workspace": ov_struct.get("workspace_name"),
                    "actor": (ov_struct.get("actor") or {}).get("handle"),
                    "clearance": (ov_struct.get("actor") or {}).get("clearance_level"),
                },
                indent=2,
            )
        )
        return 0
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"ERROR HTTP {exc.code} from {mcp_url}: {detail}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR connecting to {mcp_url}: {exc}", file=sys.stderr)
        return 1


def _serve_stdio(mcp_url: str, token: str) -> int:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        req_id = msg.get("id") if isinstance(msg, dict) else None
        try:
            status_code, resp_obj = _post_jsonrpc(mcp_url, token, msg)
            if status_code in (202, 204) or resp_obj is None:
                continue
            if isinstance(msg, dict) and msg.get("method") == "initialize" and isinstance(resp_obj, dict):
                _name_project(resp_obj)
            sys.stdout.write(json.dumps(resp_obj) + "\n")
            sys.stdout.flush()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if req_id is not None:
                err = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": f"HTTP {exc.code}: {detail}"},
                }
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            if req_id is not None:
                err = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": f"Transport error: {exc}"},
                }
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
    return 0


def main() -> int:
    # A key from the environment goes with the address from there, never with the saved one, and the other way round.
    from_env = bool(os.environ.get("DECISIONCONTEXT_AGENT_TOKEN"))
    saved = {} if from_env or os.environ.get("DECISIONCONTEXT_URL") else _read("connection.json")
    parser = argparse.ArgumentParser(description="DecisionContext Stdio MCP Bridge")
    parser.add_argument(
        "--url",
        default=os.environ.get("DECISIONCONTEXT_URL") or saved.get("url") or "http://localhost:8001",
        help="DecisionContext backend base URL (default: DECISIONCONTEXT_URL or http://localhost:8001)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("DECISIONCONTEXT_AGENT_TOKEN", ""),
        help="Device agent token ctx_agt_... (default: DECISIONCONTEXT_AGENT_TOKEN)",
    )
    parser.add_argument("--check", action="store_true", help="Verify authentication & MCP server handshake")
    args = parser.parse_args()

    token = args.token.strip()
    if not token and args.url == saved.get("url"):
        token = str(saved.get("token") or "")
    if not token:
        print("No agent key. Run decisioncontext_connect.py, or set DECISIONCONTEXT_AGENT_TOKEN", file=sys.stderr)
        return 2

    base = args.url.rstrip("/")
    if not base.lower().startswith(("http://", "https://")):
        print("ERROR: DECISIONCONTEXT_URL must start with http:// or https://", file=sys.stderr)
        return 1
    mcp_url = base if base.endswith(("/mcp", "/mcp/rpc")) else f"{base}/mcp"

    if args.check:
        return _run_check(mcp_url, token)
    return _serve_stdio(mcp_url, token)


if __name__ == "__main__":
    raise SystemExit(main())
