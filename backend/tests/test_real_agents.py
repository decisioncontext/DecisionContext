"""The real coding agents, a real server, our real bridge and hooks. Only the AI model is scripted.

Each test is skipped where that agent is not installed. They use a home folder of their own and need no account.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from scripted_model import ScriptedModel
from test_decision_capture import api, found, key_for, server, waiting  # noqa: F401 - server is a fixture

CONNECT = Path(__file__).resolve().parents[2] / "mcp" / "decisioncontext_connect.py"
SPEC = "# Shop\n- Ship in the EU only (why: customs)\n"


def real(name: str, *places: Path) -> str:
    path = shutil.which(name) or next((str(p) for p in places if p.is_file()), None)
    if not path or path.startswith("/mnt/"):  # under WSL, a program of Windows
        pytest.skip(f"{name} is not installed")
    return path


class Shop:
    """A project with one decision, a repository connected to it, and a home folder with nothing else in it."""

    def __init__(self, server: str, tmp_path: Path, tool: str, exe: str):  # noqa: F811
        self.server, self.tool, self.home, self.repo = server, tool, tmp_path / "home", tmp_path / "shop"
        self.home.mkdir()
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.ana = found(server, "Paper Boats", "Ana Silva")
        self.id = api(server, "POST", "/api/nodes", self.ana, {"title": "Shop", "living_spec": SPEC})["id"]
        self.key = key_for(server, self.ana, 3)["api_key"]
        node = shutil.which("node")
        folders = [str(Path(exe).parent), *([str(Path(node).parent)] if node else []), "/usr/bin", "/bin"]
        self.env = {"HOME": str(self.home), "PATH": ":".join(folders), "TERM": "dumb", "PYTHONDONTWRITEBYTECODE": "1"}
        done = self.run(sys.executable, str(CONNECT), "--url", server, "--tools", tool, "--project", self.id,
                        DECISIONCONTEXT_AGENT_TOKEN=self.key)
        assert done.returncode == 0, done.stdout + done.stderr

    def run(self, *command: str, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(command, cwd=self.repo, env={**self.env, **env}, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60)

    def model(self) -> ScriptedModel:
        return ScriptedModel([
            ("list_accessible_nodes", {}),
            ("get_node_context", {"node_id": self.id}),
            ("record_decisions", {"node_id": self.id, "decisions": [
                {"decision": "Payments go through Stripe", "reason": "It handles tax"}]}),
            ("propose_spec_update", {"node_id": self.id, "proposed_spec": SPEC + "- Prices include tax\n",
                                     "title": "Prices include tax", "rationale": "Buyers asked"}),
        ], "Noted.\n\nDecision: Invoices are kept for ten years. Reason: The law asks for it")

    def check(self, model: ScriptedModel, done: subprocess.CompletedProcess, hooks: bool = True) -> None:
        """What reached the model, and what came back to the project. Agents without our hooks have only the tools."""
        said = done.stdout + done.stderr
        assert done.returncode == 0, said
        ours = [r for r in model.requests if any("record_decisions" in o or o == "call_mcp_tool" for o in r["offered"])]
        assert ours, f"the agent did not offer our tools: {[r['offered'] for r in model.requests]}\n{said}"
        assert "Ship in the EU only" in ours[0 if hooks else -1]["text"], "the project did not reach the model"
        assert len(ours) == len(model.calls) + 1, said
        waits = json.dumps(waiting(self.server, self.ana))
        by_hook = ("Invoices are kept for ten years",) if hooks else ()
        for text in ("Payments go through Stripe", "Prices include tax", *by_hook):
            assert text in waits, f"{text} is not waiting for approval\n{said}"
        # Nothing an agent sends changes the document before a person approves it.
        assert api(self.server, "GET", f"/api/nodes/{self.id}", self.ana)["node"]["living_spec"].strip() == SPEC.strip()
        assert self.key not in ours[-1]["text"] + said
        gone = self.run(sys.executable, str(CONNECT), "--remove", "--tools", self.tool)
        assert gone.returncode == 0 and "was not set up" not in gone.stdout, gone.stdout + gone.stderr


def test_claude_code(server: str, tmp_path: Path):  # noqa: F811
    claude = real("claude")
    shop = Shop(server, tmp_path, "claude", claude)
    with shop.model() as model:
        done = shop.run(claude, "-p", "We use Stripe for payments. Note that.", "--allowedTools", "mcp__decisioncontext",
                        ANTHROPIC_BASE_URL=model.url, ANTHROPIC_API_KEY="none", DISABLE_AUTOUPDATER="1",
                        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    shop.check(model, done)


def test_gemini_cli(server: str, tmp_path: Path):  # noqa: F811
    gemini = real("gemini")
    shop = Shop(server, tmp_path, "gemini", gemini)
    settings = shop.home / ".gemini" / "settings.json"
    settings.write_text(json.dumps({**json.loads(settings.read_text()), "security": {"auth": {"selectedType": "gemini-api-key"}}}))
    with shop.model() as model:
        done = shop.run(gemini, "-m", "gemini-2.5-flash", "--approval-mode", "yolo", "-p", "We use Stripe for payments. Note that.",
                        GOOGLE_GEMINI_BASE_URL=model.url, GEMINI_API_KEY="none", GEMINI_TELEMETRY_ENABLED="false",
                        GEMINI_CLI_TRUST_WORKSPACE="true")
    shop.check(model, done)


def test_codex(server: str, tmp_path: Path):  # noqa: F811
    codex = real("codex")
    shop = Shop(server, tmp_path, "codex", codex)
    with shop.model() as model:
        provider = f'model_providers.scripted={{name="scripted",base_url="{model.url}/v1",wire_api="responses"}}'
        # People allow the hooks once with /hooks; here a flag does that.
        done = shop.run(codex, "exec", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox",
                        "--dangerously-bypass-hook-trust", "-c", 'model_provider="scripted"', "-c", provider, "-m", "gpt-5",
                        "We use Stripe for payments. Note that.")
    shop.check(model, done)


def test_opencode(server: str, tmp_path: Path):  # noqa: F811
    opencode = real("opencode")
    shop = Shop(server, tmp_path, "opencode", opencode)
    with shop.model() as model:
        provider = {"npm": "@ai-sdk/openai-compatible", "options": {"baseURL": f"{model.url}/v1", "apiKey": "none"},
                    "models": {"scripted": {"name": "Scripted", "limit": {"context": 200000, "output": 8000}}}}
        (shop.repo / "opencode.json").write_text(json.dumps({
            "model": "scripted/scripted", "small_model": "scripted/scripted", "provider": {"scripted": provider},
            "autoupdate": False}))
        done = shop.run(opencode, "run", "--print-logs", "--log-level", "WARN", "We use Stripe for payments. Note that.")
    shop.check(model, done, hooks=False)


def test_copilot(server: str, tmp_path: Path):  # noqa: F811
    copilot = real("copilot")
    shop = Shop(server, tmp_path, "copilot", copilot)
    with shop.model() as model:
        done = shop.run(copilot, "-p", "We use Stripe for payments. Note that.", "--allow-all-tools",
                        COPILOT_PROVIDER_BASE_URL=model.url, COPILOT_PROVIDER_TYPE="anthropic", COPILOT_PROVIDER_API_KEY="none",
                        COPILOT_MODEL="claude-sonnet-4", COPILOT_OFFLINE="true", COPILOT_AUTO_UPDATE="false")
    shop.check(model, done, hooks=False)


def test_cline(server: str, tmp_path: Path):  # noqa: F811
    cline = real("cline")
    shop = Shop(server, tmp_path, "cline", cline)
    with shop.model() as model:
        login = shop.run(cline, "auth", "-p", "openai-compatible", "-k", "none", "-m", "scripted", "-b", f"{model.url}/v1")
        assert login.returncode == 0, login.stdout + login.stderr
        done = shop.run(cline, "We use Stripe for payments. Note that.", CLINE_TRUST_WORKSPACE="1")
    shop.check(model, done, hooks=False)


def test_cursor_reaches_our_tools(server: str, tmp_path: Path):  # noqa: F811
    """Its command line needs an account to answer, so this stops at the connection and the tools."""
    cursor = real("cursor-agent")
    shop = Shop(server, tmp_path, "cursor", cursor)
    shop.run(cursor, "mcp", "enable", "decisioncontext")
    tools = shop.run(cursor, "mcp", "list-tools", "decisioncontext")
    assert "record_decisions" in tools.stdout, tools.stdout + tools.stderr


def test_antigravity(server: str, tmp_path: Path):  # noqa: F811
    agy = real("agy", Path(os.path.expanduser("~/.gemini/bin/agy")))
    shop = Shop(server, tmp_path, "antigravity", agy)
    with shop.model() as model:
        done = shop.run(agy, "--settings", json.dumps({"modelProvider": "gemini"}), "--dangerously-skip-permissions",
                        "-p", "We use Stripe for payments. Note that.",
                        GOOGLE_GEMINI_BASE_URL=model.url, GEMINI_API_KEY="none", BROWSER="/bin/false")
    shop.check(model, done)
