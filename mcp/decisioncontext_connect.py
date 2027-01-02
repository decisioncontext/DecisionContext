#!/usr/bin/env python3
"""Connect the coding agents on this computer to DecisionContext. No dependencies beyond Python 3.

It finds the agents you have, adds DecisionContext to each one's own settings and tests the connection.
They all start the bridge next to this file (decisioncontext_mcp.py), which reads the address and the key from
one file that only you can read, so no agent's settings contain the key.

  python3 mcp/decisioncontext_connect.py                               # asks for what it needs
  python3 mcp/decisioncontext_connect.py --folder ~/code/shop          # another repository, same key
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
import urllib.error
import urllib.parse
import urllib.request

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
        "capture": "antigravity",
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
        "entry": {"type": "stdio"},
        "capture": "cursor",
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
        # Version 2 needs --global to reach every project. Version 1 always does that, and refuses the option.
        "add": lambda exe: [exe, "mcp", "add", "--global", NAME, "--", *COMMAND],
        "or_add": lambda exe: [exe, "mcp", "add", NAME, "--", *COMMAND],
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


def edit_file(path: Path, entry: dict | None) -> bool:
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
        return False
    servers = settings.setdefault("mcpServers", {})
    if entry is None:
        del servers[NAME]
    else:
        servers[NAME] = entry
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    capture.write_private(path, json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    path.chmod(mode)
    return True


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
    if done.returncode and "or_add" in tool:
        done = run(tool["or_add"](exe))
    if done.returncode:
        raise NotChanged((done.stderr or done.stdout).strip().splitlines()[-1][:200] if (done.stderr or done.stdout).strip() else "its own command failed")


def disconnect(tool: dict) -> bool:
    """Whether there was something to remove."""
    if "file" in tool:
        return edit_file(tool["file"](), None)
    if "remove" in tool:
        exe = tool["found"]()
        return bool(exe) and run(tool["remove"](exe)).returncode == 0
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


def work_folder(args: argparse.Namespace) -> Path | None:
    """The repository to connect. Right after cloning DecisionContext people are in its folder, but work in another."""
    folder = Path(args.folder or ".").resolve()
    top = repository(folder)
    if args.folder or (top and top != BRIDGE.parent.parent):
        return top or folder
    if not sys.stdin.isatty():
        return None
    while True:
        try:
            answer = input("Folder of the repository you work in (Enter to skip): ").strip().strip("'\"")
        except EOFError:
            return None
        if not answer:
            return None
        folder = Path(answer).expanduser().resolve()
        if folder.is_dir():
            return repository(folder) or folder
        print(f"There is no folder {folder}.")


def answers(url: str) -> bool:
    """Whether anything is running at this address; asked before the key, so nobody pastes one for nothing."""
    try:
        capture.OPENER.open(urllib.request.Request(url, method="HEAD"), timeout=10).close()
    except urllib.error.HTTPError:
        return True
    except (OSError, ValueError):
        return False
    return True


def saved_connection() -> dict:
    try:
        saved = json.loads(CONNECTION.read_text(encoding="utf-8"))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def refused(url: str, key: str) -> str | None:
    """Why DecisionContext doesn't take this key, or None if it does."""
    try:
        capture.call_tool(url, key, "list_accessible_nodes", {"limit": 1}, 15)
    except (OSError, ValueError, capture.ToolError) as exc:
        if str(exc) in ("HTTP 401", "HTTP 403"):
            return "DecisionContext does not accept this key. Copy the whole key, or create a new one with Connect AI agent"
        return f"{url} did not answer like DecisionContext does ({exc})"
    return None


def app_request(url: str, path: str, body: dict | None = None):
    """Call the app itself, without a key."""
    data = json.dumps(body).encode() if body is not None else None
    base = re.sub(r"(/api)?/mcp(/rpc)?$", "", url)
    request = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    with capture.OPENER.open(request, timeout=15) as response:
        return json.loads(response.read().decode())


def sample_is_open(url: str) -> bool:
    """The sample workspace on this computer lets anyone in as its admin, so there is no key to ask for."""
    if urllib.parse.urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1"):
        return False
    try:
        return app_request(url, "/api/auth/config").get("sample_workspace_enabled") is True
    except (OSError, ValueError, AttributeError):
        return False


def sample_project(url: str, token: str, folder: Path) -> str:
    """The project this repository already has in the sample workspace, or a new one with its name."""
    nodes = capture.call_tool(url, token, "list_accessible_nodes", {"limit": 100}, 15).get("nodes", [])
    known = capture.load_config()["projects"].get(str(folder), {}).get("node_id")
    for node in nodes:
        if node["id"] == known:
            return known
    for node in nodes:
        if node["title"].lower() == folder.name.lower():
            return node["id"]
    return app_request(url, "/api/nodes", {"title": folder.name})["id"]


def get_key(url: str, ask: bool = False) -> tuple[str, bool]:
    """The key, and whether it is one we made for the sample workspace.

    The app shows a key only once, so the saved one is used again for the next repository.
    """
    key = os.environ.get("DECISIONCONTEXT_AGENT_TOKEN", "").strip()
    if key:
        return key, False
    saved = saved_connection()
    if not ask and saved.get("url") == url and saved.get("token") and refused(url, saved["token"]) is None:
        print("Using the key saved on this computer. For another one, add --key.")
        return saved["token"], saved.get("sample") is True and sample_is_open(url)
    if not ask and sample_is_open(url):
        made = app_request(url, "/api/device-agents", {
            "name": "Coding agents", "client_type": "custom", "clearance_level": 2, "scopes": ["read", "write", "propose"],
        })
        print("Using the sample workspace. For your own workspace, add --key.")
        return made["api_key"], True
    print("You need an agent key: in DecisionContext, click Connect AI agent, then Generate Agent Token.")
    try:
        return getpass.getpass("Paste the key (ctx_agt_..., it is not shown): ").strip(), False
    except EOFError:
        return "", False


def set_up(args: argparse.Namespace) -> int:
    names = chosen_tools(args.tools)
    if not names:
        print(f"No coding agent was found on this computer. Name yours with --tools: {', '.join(TOOLS)}.", file=sys.stderr)
        return 1
    url = (args.url or saved_connection().get("url") or "http://localhost:8001").rstrip("/")
    if not re.match(r"https?://", url):
        print("The address must start with http:// or https://", file=sys.stderr)
        return 2
    print(("Connecting: " if args.tools else "Found: ") + ", ".join(TOOLS[n]["name"] for n in names), flush=True)
    if not answers(url):
        print(f"Nothing answers at {url}. Start DecisionContext first, or name its address with --url. "
              "Nothing was changed.", file=sys.stderr)
        return 1
    try:
        token, sample = get_key(url, args.key)
    except (OSError, ValueError, KeyError) as exc:
        print(f"The sample workspace did not give out a key ({exc}). Create one in the app and add --key.", file=sys.stderr)
        return 1
    if not token:
        print("No key was given. Nothing was changed. Without a terminal, set DECISIONCONTEXT_AGENT_TOKEN.", file=sys.stderr)
        return 1
    why = refused(url, token)
    if why:
        print(f"{why}. Nothing was changed.", file=sys.stderr)
        return 1
    capture.write_private(CONNECTION, json.dumps({"url": url, "token": token, "sample": sample}, indent=2))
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
    top = None if args.no_project else work_folder(args)
    hooks = [TOOLS[n]["capture"] for n in connected if TOOLS[n].get("capture")]
    if top:
        project = args.project
        if sample and not project:
            try:
                project = sample_project(url, token, top)
            except (OSError, ValueError, KeyError, capture.ToolError) as exc:
                print(f"No project could be created for {top.name}: {exc}", file=sys.stderr)
                return 1
        status = capture.connect_folder(top, url, token, project, hooks)
        if status:
            return status
    elif not args.no_project:
        print("No repository was connected to a project. To do that, run this again with --folder and its path.")
    if sample:
        print('Decisions wait for your approval at http://localhost:3001: open the sample workspace, then "Needs you".')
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
            done = disconnect(TOOLS[name])
            print(f"  {'removed' if done else 'was not set up':14} {TOOLS[name]['name']}")
        except (NotChanged, OSError) as exc:
            print(f"  {'not removed':14} {TOOLS[name]['name']}: {exc}")
    if not args.tools:
        CONNECTION.unlink(missing_ok=True)
        print("The key still works until you revoke it in Settings. To stop keeping decisions from a repository, run "
              "decisioncontext_capture.py remove there.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Connect the coding agents on this computer to DecisionContext")
    parser.add_argument("--url", default=os.environ.get("DECISIONCONTEXT_URL"),
                        help="address of DecisionContext (default: the last one used, or http://localhost:8001)")
    parser.add_argument("--tools", help=f"only these, separated by commas: {', '.join(TOOLS)}")
    parser.add_argument("--folder", help="the repository to connect to a project (default: the one you are in)")
    parser.add_argument("--project", help="project ID; asked for if left out")
    parser.add_argument("--key", action="store_true", help="ask for a key, also when the sample workspace needs none")
    parser.add_argument("--no-project", action="store_true", help="don't connect this repository to a project")
    parser.add_argument("--status", action="store_true", help="show and test what is set up")
    parser.add_argument("--remove", action="store_true", help="take DecisionContext out of the agents' settings")
    args = parser.parse_args()
    if args.status:
        return show_status()
    return take_out(args) if args.remove else set_up(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        raise SystemExit(130) from None
