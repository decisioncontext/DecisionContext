"""One command connects every coding agent: real server, real scripts, a home folder of its own."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

from test_decision_capture import api, found, key_for, server  # noqa: F401 - server is a fixture

MCP = Path(__file__).resolve().parents[2] / "mcp"
FAKE = """#!/bin/sh
echo "$@" >> "$HOME/{name}.log"
case "$*" in *remove*) exit 1;; esac
"""


class Computer:
    def __init__(self, tmp_path: Path):
        self.home, self.repo, self.bin = tmp_path / "home", tmp_path / "shop", tmp_path / "bin"
        for folder in (self.home, self.repo / ".git", self.repo / "src", self.bin):
            folder.mkdir(parents=True)

    def install(self, *names: str) -> None:
        for name in names:
            (self.bin / name).write_text(FAKE.format(name=name))
            (self.bin / name).chmod(0o755)

    def run(self, script: str, *args: str, key: str = "", stdin: str = "") -> subprocess.CompletedProcess:
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
        if key:
            env["DECISIONCONTEXT_AGENT_TOKEN"] = key
        return subprocess.run([sys.executable, str(MCP / script), *args], cwd=self.repo, env=env, input=stdin,
                              capture_output=True, text=True, timeout=60)

    def connect(self, *args: str, key: str = "") -> subprocess.CompletedProcess:
        return self.run("decisioncontext_connect.py", *args, key=key)

    def json(self, *parts: str) -> dict:
        return json.loads(self.home.joinpath(*parts).read_text())

    def everything(self) -> str:
        return "".join(p.read_text() for p in self.home.rglob("*") if p.is_file() and ".config/decisioncontext" not in str(p))


@pytest.fixture()
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path)


def test_one_command_connects_every_agent_and_keeps_the_key_out_of_their_settings(server: str, computer: Computer):  # noqa: F811
    ana = found(server, "Paper Boats", "Ana Silva")
    shop = api(server, "POST", "/api/nodes", ana, {"title": "Shop", "living_spec": "# Shop\n- Ship in the EU only\n"})
    key = key_for(server, ana, 3)["api_key"]
    computer.install("claude", "codex", "agy", "gemini", "copilot", "opencode", "cline")
    own = {"mcpServers": {"mine": {"command": "mine"}}, "theme": "Größe"}
    for parts in ((".gemini", "config", "mcp_config.json"), (".cursor", "mcp.json")):
        path = computer.home.joinpath(*parts)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(own))
        path.chmod(0o644)
    real = computer.home / "dotfiles.json"
    (computer.home / ".cursor" / "mcp.json").rename(real)
    (computer.home / ".cursor" / "mcp.json").symlink_to(real)

    for _ in range(2):  # a second time changes nothing more
        done = computer.connect("--url", server, "--project", shop["id"], "--folder", "src", key=key)
        assert done.returncode == 0, done.stdout + done.stderr
    assert "not connected" not in done.stdout and "Tested: reached Paper Boats" in done.stdout

    bridge = str(MCP / "decisioncontext_mcp.py")
    files = {
        "antigravity": (".gemini", "config", "mcp_config.json"), "gemini": (".gemini", "settings.json"), "cursor": (".cursor", "mcp.json"),
        "copilot": (".copilot", "mcp-config.json"), "cline": (".cline", "data", "settings", "cline_mcp_settings.json"),
    }
    for name, parts in files.items():
        entry = computer.json(*parts)["mcpServers"]["decisioncontext"]
        assert entry["args"] == [bridge], name
    antigravity = computer.json(*files["antigravity"])
    assert antigravity["mcpServers"]["mine"] == {"command": "mine"} and antigravity["theme"] == "Größe"
    assert stat.S_IMODE(computer.home.joinpath(*files["antigravity"]).stat().st_mode) == 0o644
    assert (computer.home / ".cursor" / "mcp.json").is_symlink()
    assert "mcp add --scope user decisioncontext --" in (computer.home / "claude.log").read_text()
    assert "mcp add decisioncontext --" in (computer.home / "codex.log").read_text()
    assert "mcp add --global decisioncontext --" in (computer.home / "opencode.log").read_text()

    # The key is in our own private files and nowhere else.
    assert key not in computer.everything() + done.stdout + done.stderr
    for name in ("connection.json", "capture.json"):
        assert stat.S_IMODE((computer.home / ".config" / "decisioncontext" / name).stat().st_mode) == 0o600
    assert "Stop" in json.loads((computer.repo / ".claude" / "settings.local.json").read_text())["hooks"]
    assert "Stop" in computer.json(".codex", "hooks.json")["hooks"]

    # What an agent sees when it starts the bridge in this repository, without a key of its own.
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    read = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_node_context", "arguments": {"node_id": shop["id"]}}}
    answers = computer.run("decisioncontext_mcp.py", stdin=json.dumps(hello) + "\n" + json.dumps(read) + "\n").stdout.splitlines()
    assert f'project "Shop" ({shop["id"]})' in json.loads(answers[0])["result"]["instructions"]
    assert "Ship in the EU only" in answers[1]
    assert "Connection works: Paper Boats" in computer.connect("--status").stdout

    gone = computer.connect("--remove")
    assert gone.returncode == 0 and "OpenCode: delete decisioncontext" in gone.stdout
    assert computer.json(*files["antigravity"]) == own
    assert not (computer.home / ".config" / "decisioncontext" / "connection.json").exists()


def test_nothing_is_changed_when_something_is_wrong(server: str, computer: Computer):  # noqa: F811
    ana = found(server, "Paper Boats", "Ana Silva")
    key = key_for(server, ana, 3)["api_key"]
    assert "No coding agent was found" in computer.connect("--url", server, key=key).stderr
    (computer.home / ".cursor").mkdir()
    settings = computer.home / ".cursor" / "mcp.json"
    settings.write_text('{\n  // my servers\n  "mcpServers": {}\n}\n')

    wrong = computer.connect("--url", server, key="ctx_agt_wrong")
    assert wrong.returncode == 1 and "Nothing was changed" in wrong.stderr
    assert not (computer.home / ".config").exists()

    done = computer.connect("--url", server, "--no-project", key=key)
    assert done.returncode == 1 and "not plain JSON" in done.stdout and "decisioncontext_mcp.py" in done.stdout
    assert "// my servers" in settings.read_text()
    assert "Unknown: vim" in computer.connect("--tools", "vim", key=key).stderr


def test_the_saved_key_never_goes_to_another_address(server: str, computer: Computer):  # noqa: F811
    saved = computer.home / ".config" / "decisioncontext"
    saved.mkdir(parents=True)
    (saved / "connection.json").write_text(json.dumps({"url": server, "token": "ctx_agt_saved"}))
    other = computer.run("decisioncontext_mcp.py", "--url", "http://127.0.0.1:9", "--check")
    assert other.returncode == 2 and "No agent key" in other.stderr
