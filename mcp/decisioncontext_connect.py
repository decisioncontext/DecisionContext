#!/usr/bin/env python3
"""Connect the coding agents on this computer to DecisionContext. No dependencies beyond Python 3.

It finds the agents you have, adds DecisionContext to each one's own settings and tests the connection.
They all start the bridge next to this file (decisioncontext_mcp.py), which reads the address and the key from
one file that only you can read, so no agent's settings contain the key.

  python3 mcp/decisioncontext_connect.py --url http://localhost:8001   # run in your repository
  python3 mcp/decisioncontext_connect.py --tools antigravity,cursor    # only these
  python3 mcp/decisioncontext_connect.py --status
  python3 mcp/decisioncontext_connect.py --remove
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - runs only the agents' own "mcp add" and our bridge
import sys

import decisioncontext_capture as capture

NAME = "decisioncontext"
BRIDGE = Path(__file__).resolve().with_name("decisioncontext_mcp.py")
CONNECTION = capture.HOME / "connection.json"
COMMAND = [sys.executable or "python3", str(BRIDGE)]


def home(*parts: str) -> Path:
    return Path.home().joinpath(*parts)


def program(name: str, *places: Path) -> str | None:
    """The program's path. Under WSL, one that belongs to Windows has its settings there, so it doesn't count."""
    path = shutil.which(name) or next((str(p) for p in places if os.access(p, os.X_OK) and p.is_file()), None)
    return None if path and sys.platform == "linux" and path.startswith("/mnt/") else path


# "file" is where the agent keeps its servers and "entry" what it needs there. Those without a file are asked to add it
# themselves. "capture" is the agent's name in decisioncontext_capture.py, if its hooks can hand over decisions.
TOOLS: dict[str, dict] = {
    "claude": {
        "name": "Claude Code",
        "found": lambda: program("claude", home(".local", "bin", "claude")),
        "add": lambda exe: [exe, "mcp", "add", "--scope", "user", NAME, "--", *COMMAND],
        "remove": lambda exe: [exe, "mcp", "remove", "--scope", "user", NAME],
        "capture": "claude",
    },
    "codex": {
        "name": "Codex",
        "found": lambda: program("codex"),
        "add": lambda exe: [exe, "mcp", "add", NAME, "--", *COMMAND],
        "remove": lambda exe: [exe, "mcp", "remove", NAME],
        "capture": "codex",
    },
    "antigravity": {
        "name": "Antigravity",
        "found": lambda: program("agy", home(".gemini", "bin", "agy")) or home(".gemini", "antigravity-cli").is_dir(),
        "file": lambda: home(".gemini", "config", "mcp_config.json"),
    },
    "gemini": {
        "name": "Gemini CLI",
        "found": lambda: program("gemini"),
        "file": lambda: home(".gemini", "settings.json"),
        "capture": "gemini",
    },
    "cursor": {
        "name": "Cursor",
        "found": lambda: home(".cursor").is_dir(),
        "file": lambda: home(".cursor", "mcp.json"),
    },
    "copilot": {
        "name": "GitHub Copilot",
        "found": lambda: program("copilot") or copilot_home().is_dir(),
        "file": lambda: copilot_home() / "mcp-config.json",
        "entry": {"type": "local", "tools": ["*"]},
    },
    "opencode": {
        "name": "OpenCode",
        "found": lambda: program("opencode", home(".opencode", "bin", "opencode")),
        "add": lambda exe: [exe, "mcp", "add", "--global", NAME, "--", *COMMAND],
        "by_hand_to_remove": "delete decisioncontext from ~/.config/opencode/opencode.jsonc",
    },
    "cline": {
        "name": "Cline",
        "found": lambda: program("cline") or home(".cline").is_dir(),
        "file": lambda: Path(os.environ.get("CLINE_MCP_SETTINGS_PATH") or home(".cline", "data", "settings", "cline_mcp_settings.json")),
    },
}


def copilot_home() -> Path:
    return Path(os.environ.get("COPILOT_HOME") or home(".copilot"))


class NotChanged(Exception):
    """This agent's settings were left as they are; the text says why."""


def edit_file(path: Path, entry: dict | None) -> None:
    """Set or remove only our own entry. A file we can't read safely, such as one with comments, is not touched."""
    path = path.resolve()  # a link stays a link
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    try:
        settings = json.loads(text) if text.strip() else {}
    except ValueError as exc:
        raise NotChanged(f"{path} is not plain JSON") from exc
    if not isinstance(settings, dict) or not isinstance(settings.get("mcpServers", {}), dict):
        raise NotChanged(f"{path} is not in the expected format")
    if entry is None and NAME not in settings.get("mcpServers", {}):
        return
    servers = settings.setdefault("mcpServers", {})
    if entry is None:
        del servers[NAME]
    else:
        servers[NAME] = entry
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    capture.write_private(path, json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    path.chmod(mode)


def run(command: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)  # nosec B603
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NotChanged(f"{Path(command[0]).name} could not be run: {exc}") from exc


def connect(tool: dict) -> None:
    if "file" in tool:
        edit_file(tool["file"](), {**tool.get("entry", {}), "command": COMMAND[0], "args": COMMAND[1:]})
        return
    exe = tool["found"]()
    if not exe:
        raise NotChanged("it was not found on this computer")
    if "remove" in tool:
        run(tool["remove"](exe))  # an old entry would make "add" fail; that there is none is fine
    done = run(tool["add"](exe))
    if done.returncode:
        raise NotChanged((done.stderr or done.stdout).strip().splitlines()[-1][:200] if (done.stderr or done.stdout).strip() else "its own command failed")


def disconnect(tool: dict) -> None:
    if "file" in tool:
        edit_file(tool["file"](), None)
    elif "remove" in tool:
        exe = tool["found"]()
        if exe:
            run(tool["remove"](exe))
    else:
        raise NotChanged(tool["by_hand_to_remove"])


def chosen_tools(names: str | None) -> list[str]:
    if not names:
        return [key for key, tool in TOOLS.items() if tool["found"]()]
    wanted = [n.strip().lower() for n in names.split(",") if n.strip()]
    unknown = [n for n in wanted if n not in TOOLS]
    if unknown:
        raise SystemExit(f"Unknown: {', '.join(unknown)}. Choose from {', '.join(TOOLS)}.")
    return wanted


def test_bridge() -> dict | None:
    """Start the bridge the way the agents will: without anything from this shell that would hide a mistake."""
    env = {k: v for k, v in os.environ.items() if k not in ("DECISIONCONTEXT_URL", "DECISIONCONTEXT_AGENT_TOKEN")}
    done = subprocess.run([*COMMAND, "--check"], capture_output=True, text=True, timeout=120, env=env)  # nosec B603
    if done.returncode:
        print(done.stderr.strip(), file=sys.stderr)
        return None
    return json.loads(done.stdout)


def repository(folder: Path) -> Path | None:
    return next((f for f in (folder, *folder.parents) if (f / ".git").exists()), None)


def set_up(args: argparse.Namespace) -> int:
    names = chosen_tools(args.tools)
    if not names:
        print(f"No coding agent was found on this computer. Name yours with --tools: {', '.join(TOOLS)}.", file=sys.stderr)
        return 1
    url = args.url.rstrip("/")
    if not re.match(r"https?://", url):
        print("The address must start with http:// or https://", file=sys.stderr)
        return 2
    print(("Connecting: " if args.tools else "Found: ") + ", ".join(TOOLS[n]["name"] for n in names))
    token = (os.environ.get("DECISIONCONTEXT_AGENT_TOKEN") or getpass.getpass("Agent key (ctx_agt_..., not shown): ")).strip()
    try:
        capture.call_tool(url, token, "list_accessible_nodes", {"limit": 1}, 15)
    except (OSError, ValueError, capture.ToolError) as exc:
        print(f"Could not reach DecisionContext with this address and key: {exc}. Nothing was changed.", file=sys.stderr)
        return 1
    capture.write_private(CONNECTION, json.dumps({"url": url, "token": token}, indent=2))
    connected = []
    for name in names:
        try:
            connect(TOOLS[name])
            connected.append(name)
            print(f"  connected      {TOOLS[name]['name']}")
        except (NotChanged, OSError) as exc:
            print(f"  not connected  {TOOLS[name]['name']}: {exc}")
    if len(connected) < len(names):
        print("To connect one by hand, add an MCP server with this command: " + " ".join(COMMAND))
    if not connected:
        return 1
    result = test_bridge()
    if result is None:
        return 1
    print(f"Tested: reached {result.get('workspace') or 'DecisionContext'} as @{result.get('actor')}, {result['tools_count']} tools.")
    if url.startswith("http://") and not re.match(r"http://(localhost|127\.0\.0\.1|\[::1\])(:|/|$)", url):
        print("Warning: this address is not encrypted, so others on the network could read the key. Use https.")
    folder = Path(args.folder).resolve()
    top = repository(folder) or (folder if args.project else None)
    hooks = [TOOLS[n]["capture"] for n in connected if TOOLS[n].get("capture")]
    if not args.no_project and top:
        status = capture.connect_folder(top, url, token, args.project, hooks)
        if status:
            return status
    elif not args.no_project:
        print("Run this again inside a repository to choose the project it belongs to.")
    print(f"The key is in {capture.HOME}, which only you can read. Restart open sessions to begin.")
    return 0


def show_status() -> int:
    try:
        print(f"Address: {json.loads(CONNECTION.read_text(encoding='utf-8'))['url']}")
    except (OSError, ValueError, KeyError):
        print("Not set up on this computer.")
        return 1
    print("Found: " + (", ".join(TOOLS[n]["name"] for n in chosen_tools(None)) or "no coding agents"))
    result = test_bridge()
    if result:
        print(f"Connection works: {result.get('workspace')} as @{result.get('actor')}.")
    return capture.status() if result else 1


def take_out(args: argparse.Namespace) -> int:
    for name in chosen_tools(args.tools):
        try:
            disconnect(TOOLS[name])
            print(f"  removed      {TOOLS[name]['name']}")
        except (NotChanged, OSError) as exc:
            print(f"  not removed  {TOOLS[name]['name']}: {exc}")
    if not args.tools:
        CONNECTION.unlink(missing_ok=True)
        print("The key still works until you revoke it in Settings. To stop keeping decisions from a repository, run "
              "decisioncontext_capture.py remove there.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Connect the coding agents on this computer to DecisionContext")
    parser.add_argument("--url", default=os.environ.get("DECISIONCONTEXT_URL", "http://localhost:8001"))
    parser.add_argument("--tools", help=f"only these, separated by commas: {', '.join(TOOLS)}")
    parser.add_argument("--folder", default=".", help="the repository to connect to a project")
    parser.add_argument("--project", help="project ID; asked for if left out")
    parser.add_argument("--no-project", action="store_true", help="don't connect this repository to a project")
    parser.add_argument("--status", action="store_true", help="show and test what is set up")
    parser.add_argument("--remove", action="store_true", help="take DecisionContext out of the agents' settings")
    args = parser.parse_args()
    if args.status:
        return show_status()
    return take_out(args) if args.remove else set_up(args)


if __name__ == "__main__":
    raise SystemExit(main())
