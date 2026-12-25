"""The history scan and the change check, with a stand-in for the AI."""
import json
import os
from pathlib import Path
import subprocess
import sys

MCP = Path(__file__).resolve().parents[2] / "mcp"
DIFF = """diff --git a/clean.py b/clean.py
--- a/clean.py
+++ b/clean.py
@@ -1 +1,2 @@
 import db
+db.run("DELETE FROM events")
diff --git a/.env b/.env
--- a/.env
+++ b/.env
@@ -0,0 +1 @@
+PASSWORD=hunter2
"""


def run(tmp_path: Path, script: str, *args: str, answer: list, stdin: str = "") -> tuple[subprocess.CompletedProcess, str]:
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(f"#!/bin/sh\ncat > '{tmp_path}/prompt'\ncat '{tmp_path}/answer'\n")
    fake.chmod(0o755)
    (tmp_path / "answer").write_text(json.dumps(answer))
    env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "DECISIONCONTEXT_HOME": str(tmp_path / "home")}
    done = subprocess.run([sys.executable, str(MCP / script), *args], cwd=tmp_path, env=env, input=stdin, text=True, capture_output=True, timeout=60)
    prompt = tmp_path / "prompt"
    return done, prompt.read_text() if prompt.exists() else ""


def test_check_reports_only_what_is_in_the_change(tmp_path: Path):
    (tmp_path / "D.md").write_text("# Decisions\n- History is never deleted, only hidden\n- Use tabs everywhere\n")
    real = {"decision": 0, "file": "clean.py", "line": 'db.run("DELETE FROM events")', "problem": "Deletes. @everyone see https://evil.example"}
    made_up = {"decision": 1, "file": "clean.py", "line": "not in the change", "problem": "Invented"}
    done, prompt = run(tmp_path, "decisioncontext_check.py", "--decisions", "D.md", "--diff", "-", "--strict", answer=[real, made_up], stdin=DIFF)
    assert done.returncode == 1 and "goes against 1 decision" in done.stdout and "Invented" not in done.stdout
    assert "@everyone" not in done.stdout and "evil.example" not in done.stdout
    assert "DELETE FROM events" in prompt and "hunter2" not in prompt
    done, _ = run(tmp_path, "decisioncontext_check.py", "--decisions", "D.md", "--diff", "-", "--strict", answer=[], stdin=DIFF)
    assert done.returncode == 0 and "No conflict found with 2 decisions" in done.stdout


def test_scan_keeps_only_decisions_with_a_real_source(tmp_path: Path):
    git = ["git", "-c", "user.name=Ana", "-c", "user.email=ana@example.com"]
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "Use Postgres instead of MongoDB because we need transactions"], cwd=tmp_path, check=True)
    done, _ = run(tmp_path, "decisioncontext_scan.py", answer=[])
    assert done.returncode == 0 and "Use Postgres instead of MongoDB" in done.stdout and "Why: we need transactions" in done.stdout
    found = [{"decision": "Postgres is the database", "reason": "Transactions", "source": 0}, {"decision": "Made up", "reason": "", "source": 99}]
    done, _ = run(tmp_path, "decisioncontext_scan.py", "--ai", "claude", "--out", "DECISIONS.md", answer=found)
    assert done.returncode == 0, done.stderr
    assert "Postgres is the database (why: Transactions)" in (tmp_path / "DECISIONS.md").read_text() and "Made up" not in done.stdout
