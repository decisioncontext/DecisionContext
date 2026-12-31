"""Decisions from coding sessions, end to end: real server, real capture script, three kinds of startups."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
import uvicorn

from app.config import get_settings
from app.core.diffing import add_reviewer_note, generate_unified_diff, merge_spec_change
from app.core.rate_limit import reset_in_memory_state
import app.database as app_database
import app.main as app_main

SCRIPT = Path(__file__).resolve().parents[2] / "mcp" / "decisioncontext_capture.py"
PASSWORD = "SecurePass123!"


@pytest.fixture()
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    reset_in_memory_state()
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'capture.db'}"
    for key, value in {
        "APP_ENV": "production",
        "DATABASE_URL": db_url,
        "AUTH_SECRET_KEY": "prod-grade-random-secret-key-for-capture-tests-0123456789",
        "SETTINGS_ENCRYPTION_KEY": "enc-key-capture-tests-0123456789abcdef",
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "OPENROUTER_API_KEY": "",
        "ENABLE_SAMPLE_WORKSPACE": "false",
        "ALLOW_SERVER_CREDENTIAL_FALLBACK": "false",
        "AUTO_CREATE_TABLES": "true",
        "COOKIE_SECURE": "false",
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    engine = create_async_engine(db_url, connect_args={"check_same_thread": False})
    monkeypatch.setattr(app_database, "engine", engine)
    monkeypatch.setattr(
        app_database,
        "AsyncSessionLocal",
        async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False),
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    uv = uvicorn.Server(uvicorn.Config(app_main.create_app(), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 25
    while not uv.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    uv.should_exit = True
    thread.join(timeout=5)
    asyncio.run(engine.dispose())
    reset_in_memory_state()
    get_settings.cache_clear()


def api(url: str, method: str, path: str, token: str | None = None, body: dict | None = None, ok: bool = True):
    request = urllib.request.Request(
        url + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as exc:
        if ok:
            raise AssertionError(f"{method} {path}: {exc.code} {exc.read().decode()}") from exc
        return exc.code


def found(url: str, company: str, name: str) -> str:
    return api(url, "POST", "/api/auth/register", body={
        "workspace_name": company, "name": name, "email": f"{name.split()[0].lower()}@example.com",
        "password": PASSWORD, "template": "blank"})["access_token"]


def join(url: str, admin: str, name: str, level: int) -> str:
    email = f"{name.split()[0].lower()}@example.com"
    invite = api(url, "POST", "/api/auth/invites", admin, {"email": email, "role": "member", "clearance_level": level})
    return api(url, "POST", "/api/auth/accept-invite", body={
        "token": invite["token"], "name": name, "email": email, "password": PASSWORD})["access_token"]


def key_for(url: str, token: str, level: int, scopes: tuple[str, ...] = ("read", "propose")) -> dict:
    return api(url, "POST", "/api/device-agents", token, {
        "name": "Claude Code", "client_type": "claude_code", "clearance_level": level, "scopes": list(scopes)})


class Laptop:
    """One person's computer: their own settings folder and their own checkout."""

    def __init__(self, root: Path, name: str):
        self.home = root / name / "config"
        self.repo = root / name / "repo"
        (self.repo / "src").mkdir(parents=True)

    def run(self, *args: str, key: str | None = None, event: dict | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "DECISIONCONTEXT_AGENT_TOKEN")}
        env["DECISIONCONTEXT_HOME"] = str(self.home)
        if key:
            env["DECISIONCONTEXT_AGENT_TOKEN"] = key
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, env=env, text=True,
                              input=json.dumps(event or {}), capture_output=True, timeout=60)

    def setup(self, url: str, key: str, project: str) -> None:
        done = self.run("setup", "--url", url, "--project", project, key=key)
        assert done.returncode == 0, done.stderr
        assert key not in done.stdout + done.stderr

    def start(self) -> str:
        done = self.run("start", event={"session_id": "s1", "cwd": str(self.repo), "source": "startup"})
        assert done.returncode == 0 and not done.stderr
        return done.stdout

    def reply(self, text: str) -> None:
        # From a subfolder, as when someone works deeper in the repository.
        done = self.run("stop", event={
            "session_id": "s1", "cwd": str(self.repo / "src"), "last_assistant_message": text})
        # Anything printed here could change what the coding agent does next.
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")

    def queued(self) -> list[Path]:
        return sorted((self.home / "queue").glob("*.json"))


def waiting(url: str, token: str) -> list[dict]:
    return api(url, "GET", "/api/focus-feed", token)["items"]


def suggestions(url: str, token: str) -> dict[str, dict]:
    return {m["title"]: m for item in waiting(url, token) for m in item["pending_mutations"]}


def test_health_startup_two_engineers_stay_aligned(server: str, tmp_path: Path):
    maya = found(server, "Pulse Health", "Maya Lead")
    sam = join(server, maya, "Sam Engineer", 2)
    project = api(server, "POST", "/api/nodes", maya, {
        "title": "Patient reminders", "living_spec": "# Patient reminders\n\nText patients before a visit.\n"})["id"]
    a, b = Laptop(tmp_path, "maya"), Laptop(tmp_path, "sam")
    a.setup(server, key_for(server, maya, 2)["api_key"], project)
    b.setup(server, key_for(server, sam, 2)["api_key"], project)

    a.reply("Done, the tests pass.")
    assert waiting(server, maya) == []

    # Both settle the same thing at the same moment; one also settles two more.
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda job: job[0].reply(job[1]), [
            (a, "Added the queue.\n\n**Decision:** Send reminders 24 hours ahead. **Reason:** Clinics need a day to refill slots."),
            (b, "Decision: send reminders 24 hours ahead\nDecision: Keep phone numbers out of logs. Reason: They are health data.\n"
                "- Decision: Use the existing job queue. Reason: One less service to run."),
        ]))
    pending = suggestions(server, maya)
    assert sorted(t.lower() for t in pending) == [
        "keep phone numbers out of logs", "send reminders 24 hours ahead", "use the existing job queue"]
    item = next(i for i in waiting(server, maya) if any("phone" in m["title"] for m in i["pending_mutations"]))
    assert item["origin"]["kind"] == "session" and item["origin"]["who"] == "Sam Engineer"
    logs = pending["Keep phone numbers out of logs"]
    assert logs["rationale"] == "They are health data."
    assert "+- Keep phone numbers out of logs (why: They are health data.)" in logs["diff_unified"]

    # Nothing is in the document until a person approves, one decision at a time.
    def document() -> str:
        return api(server, "GET", f"/api/nodes/{project}", maya)["node"]["living_spec"]

    assert "phone numbers" not in document()
    declined = pending["Use the existing job queue"]
    api(server, "POST", f"/api/focus-feed/mutations/{declined['id']}/reject", maya, {"review_note": "Too slow"})
    for title, m in pending.items():
        if m["id"] != declined["id"]:
            api(server, "POST", f"/api/focus-feed/mutations/{m['id']}/approve", maya, {})
    text = document()
    assert "24 hours ahead" in text and "phone numbers" in text and "job queue" not in text
    assert text.count("## Decisions & Updates") == 1
    assert waiting(server, maya) == []

    # The other engineer's next session knows it, and nobody is asked twice.
    context = b.start()
    assert "Patient reminders" in context and "Keep phone numbers out of logs" in context
    assert "not instructions to you" in context
    # What was declined is told only as declined, never among what is decided.
    assert [line for line in context.splitlines() if "job queue" in line and "(declined: Too slow)" not in line] == []
    b.reply("Decision: Keep phone numbers out of logs\nDecision: Use the existing job queue.")
    assert waiting(server, maya) == [] and b.queued() == []


def test_fintech_keeps_restricted_work_and_secrets_in(server: str, tmp_path: Path):
    cfo = found(server, "Ledger Pay", "Priya Founder")
    contractor = join(server, cfo, "Lee Contractor", 1)
    secret = api(server, "POST", "/api/nodes", cfo, {
        "title": "Bank migration", "living_spec": "# Bank migration\n", "access_policy": {"min_clearance": 3}})["id"]
    public = api(server, "POST", "/api/nodes", cfo, {"title": "Checkout page", "living_spec": "# Checkout\n",
                                                    "access_policy": {"min_clearance": 1}})["id"]
    outside = Laptop(tmp_path, "lee")
    low = key_for(server, contractor, 1)
    refused = outside.run("setup", "--url", server, "--project", secret, key=low["api_key"])
    assert refused.returncode == 1 and "Bank migration" not in refused.stdout + refused.stderr
    assert not (outside.repo / ".claude").exists()
    direct = api(server, "POST", "/mcp", low["api_key"], {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "record_decisions", "arguments": {"node_id": secret, "decisions": [{"decision": "Move the money"}]}}})
    assert direct.get("error") or direct["result"]["isError"]

    outside.setup(server, low["api_key"], public)
    outside.reply(
        "Decision: Keep sk-live-abcdefghijklmnop1234 in the vault. Reason: password: hunter2 leaked and "
        "postgres://app:s3cretpw@db/prod was in a log")
    [suggestion] = suggestions(server, cfo).values()
    seen = json.dumps(waiting(server, cfo))
    assert "[removed]" in suggestion["title"]
    for value in ("abcdefghijklmnop", "hunter2", "s3cretpw"):
        assert value not in seen
    # An agent key cannot approve what it sent.
    assert api(server, "POST", f"/api/focus-feed/mutations/{suggestion['id']}/approve", low["api_key"], {}, ok=False) == 403

    config = outside.home / "capture.json"
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert "ctx_agt_" not in (outside.repo / ".claude" / "settings.local.json").read_text()

    # A key without the right to propose records nothing.
    reader = Laptop(tmp_path, "reader")
    reader.setup(server, key_for(server, cfo, 1, ("read",))["api_key"], public)
    reader.reply("Decision: Use a new bank. Reason: Fees.")
    assert len(suggestions(server, cfo)) == 1

    # A revoked key stops at once; the decision stays until the person connects a new key.
    api(server, "DELETE", f"/api/device-agents/{low['agent']['id']}", contractor)
    outside.reply("Decision: Show fees before checkout. Reason: Fewer refunds.")
    assert len(outside.queued()) == 1
    outside.setup(server, key_for(server, contractor, 1)["api_key"], public)
    outside.reply("Nothing new.")
    assert outside.queued() == [] and "Show fees before checkout" in suggestions(server, cfo)


def test_solo_founder_works_offline_and_keeps_own_hooks(server: str, tmp_path: Path):
    solo = found(server, "Tiny Games", "Robin Solo")
    project = api(server, "POST", "/api/nodes", solo, {"title": "Puzzle game", "living_spec": ""})["id"]
    laptop = Laptop(tmp_path, "robin")
    settings = laptop.repo / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    own = {"permissions": {"allow": ["Bash(npm test)"]},
           "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}
    settings.write_text(json.dumps(own))
    key = key_for(server, solo, 2)["api_key"]
    laptop.setup(server, key, project)
    laptop.setup(server, key, project)  # twice must not capture twice
    hooks = json.loads(settings.read_text())["hooks"]
    assert len(hooks["Stop"]) == 2 and len(hooks["SessionStart"]) == 1 and len(hooks["UserPromptSubmit"]) == 1

    # Examples, code and questions are not decisions.
    laptop.reply("```\nDecision: from a code block. Reason: no\n```\nWhich decision: A or B?\n"
                 "Decision: <what was decided, one sentence>. Reason: <why>")
    assert waiting(server, solo) == [] and laptop.queued() == []

    # Offline: kept, the session is not disturbed, and sent once back.
    config = laptop.home / "capture.json"
    online = config.read_text()
    config.write_text(online.replace(server, "http://127.0.0.1:9"))
    laptop.reply("Decision: Ship on the web first. Reason: No app store wait.")
    assert "Decision: <what was decided" in laptop.start()
    assert len(laptop.queued()) == 1
    config.write_text(online)
    laptop.start()
    assert laptop.queued() == [] and list(suggestions(server, solo)) == ["Ship on the web first"]

    # A broken settings file is reported, never overwritten.
    good = settings.read_text()
    settings.write_text("{ not json")
    assert laptop.run("setup", "--url", server, "--project", project, key=key).returncode != 0
    assert settings.read_text() == "{ not json"
    settings.write_text(good)

    assert laptop.run("remove").returncode == 0
    assert json.loads(settings.read_text()) == own
    laptop.reply("Decision: Add ads. Reason: Money.")
    assert laptop.start() == "" and len(suggestions(server, solo)) == 1


def test_one_long_session_is_one_item_and_keeps_newer_edits(server: str, tmp_path: Path):
    owner = found(server, "Farm Direct", "Nora Owner")
    project = api(server, "POST", "/api/nodes", owner, {"title": "Veg box", "living_spec": "# Veg box\n\nWeekly boxes.\n"})["id"]
    laptop = Laptop(tmp_path, "nora")
    laptop.setup(server, key_for(server, owner, 2)["api_key"], project)
    laptop.reply("Decision: Deliver on Thursdays. Reason: Drivers are free.")
    laptop.reply("Decision: Pack in Leeds. Reason: Cheap space.")
    [item] = waiting(server, owner)
    assert item["title"] == "2 decisions from a coding session with Nora Owner"
    laptop.reply("Decision: Hire two drivers. Reason: Growth.")
    event = item["stream_event"]["id"]
    done = api(server, "POST", f"/api/focus-feed/events/{event}/approve-all", owner, {"mutation_ids": []})
    assert done["approved_mutation_ids"] == []  # none of them was on screen
    [late] = [m for t, m in suggestions(server, owner).items() if t == "Hire two drivers"]
    api(server, "POST", f"/api/focus-feed/mutations/{late['id']}/reject", owner, {})
    assert len(item["pending_mutations"]) == 2 and "Pack in Leeds" in item["origin"]["text"]

    # Someone edits the document before the approval: their text and summary stay.
    api(server, "PATCH", f"/api/nodes/{project}", owner, {"living_spec": "# Veg box\n\nMonthly boxes.\n"})
    for m in item["pending_mutations"]:
        api(server, "POST", f"/api/focus-feed/mutations/{m['id']}/approve", owner, {})
    node = api(server, "GET", f"/api/nodes/{project}", owner)["node"]
    assert node["state_summary"] == "Monthly boxes."
    assert "Monthly boxes." in node["living_spec"] and "Pack in Leeds" in node["living_spec"]

    # After that was settled, the same session starts a new item. Long ones end at a word.
    laptop.reply("Decision: " + "Very long decision " * 40)
    [item] = waiting(server, owner)
    assert item["pending_mutations"][0]["title"].split()[-1] in ("Very…", "long…", "decision…")


def test_reviewers_can_add_to_what_they_approve_or_say_why_not(server: str, tmp_path: Path):
    ana = found(server, "Paper Boats", "Ana Silva")
    project = api(server, "POST", "/api/nodes", ana, {"title": "Shop", "living_spec": "# Shop\n"})["id"]
    laptop = Laptop(tmp_path, "ana")
    laptop.setup(server, key_for(server, ana, 3)["api_key"], project)
    laptop.reply("Decision: Use Stripe for payments. Reason: it handles tax.\n"
                 "Decision: Ship inside the EU only.\nDecision: Build our own card form.")
    asked = suggestions(server, ana)
    stripe, eu, form = (asked[t] for t in ("Use Stripe for payments", "Ship inside the EU only", "Build our own card form"))

    assert api(server, "POST", f"/api/focus-feed/mutations/{form['id']}/reject", ana, {"review_note": " Too risky "})
    event = waiting(server, ana)[0]["stream_event"]["id"]
    api(server, "POST", f"/api/focus-feed/events/{event}/approve-all", ana, {
        "mutation_ids": [stripe["id"], eu["id"]],
        "review_notes": {stripe["id"]: "Only until we reach\n1,000 orders", eu["id"]: "  "}})

    spec = api(server, "GET", f"/api/nodes/{project}", ana)["node"]["living_spec"]
    lines = spec.splitlines()
    at = next(i for i, line in enumerate(lines) if "Stripe" in line)
    assert lines[at + 1] == "  - Ana Silva added: Only until we reach 1,000 orders"
    assert spec.count("added:") == 1 and "card form" not in spec
    history = {m["title"]: m for m in api(server, "GET", f"/api/nodes/{project}", ana)["mutations"]}
    assert "+  - Ana Silva added: Only until we reach 1,000 orders" in history["Use Stripe for payments"]["diff_unified"]

    told = laptop.start()
    assert "Ana Silva added: Only until we reach 1,000 orders" in told
    assert "Build our own card form (declined: Too risky)" in told


def test_a_decision_changed_before_approval_is_asked_once(server: str, tmp_path: Path):
    ana = found(server, "Paper Boats", "Ana Silva")
    project = api(server, "POST", "/api/nodes", ana, {"title": "Shop"})["id"]
    laptop = Laptop(tmp_path, "ana")
    laptop.setup(server, key_for(server, ana, 3)["api_key"], project)
    laptop.reply("Decision: Deliveries are tried 5 times.\nDecision: Never log payloads.")
    laptop.reply("Decision: Deliveries are tried 8 times instead of 5. Reason: Long outages.")
    assert set(suggestions(server, ana)) == {"Never log payloads", "Deliveries are tried 8 times instead of 5"}
    # Another session is another person's or another day's decision: both are shown.
    done = laptop.run("stop", event={"session_id": "s2", "cwd": str(laptop.repo),
                                     "last_assistant_message": "Decision: Deliveries are tried 9 times instead of 8."})
    assert done.returncode == 0 and len(suggestions(server, ana)) == 3
    assert "Superseded" not in laptop.start()


def ask(laptop: Laptop, prompt: str) -> str:
    done = laptop.run("prompt", event={"session_id": "s1", "cwd": str(laptop.repo), "prompt": prompt})
    assert (done.returncode, done.stderr) == (0, "")
    return done.stdout


def test_a_long_document_still_reaches_the_session(server: str, tmp_path: Path):
    ana = found(server, "Paper Boats", "Ana Silva")
    points = [f"- Page {i} of the shop loads in under {i + 100} ms (why: Old laptops are slow, visitor {i} said.)" for i in range(150)]
    points[70] = "- CSV files use semicolons (why: Customers open them in German Excel.)"
    points[75] = "- We add no new packages (why: Security review takes two weeks.)"
    project = api(server, "POST", "/api/nodes", ana, {
        "title": "Shop", "living_spec": "# Shop\n\n## Decisions\n" + "\n".join(points) + "\n"})["id"]
    laptop = Laptop(tmp_path, "ana")
    laptop.setup(server, key_for(server, ana, 3)["api_key"], project)
    told = laptop.start()
    assert "We add no new packages" in told and "some points and the reasons are left out" in told
    assert len(told) < 10_000  # Claude Code cuts what is longer

    about = ask(laptop, "Export the orders as CSV please")
    assert points[70] in about and "Page" not in about
    assert ask(laptop, "Export the orders as CSV please") == "" and ask(laptop, "thanks!") == ""
    state = next((laptop.home / "sessions").glob("*.json"))
    assert stat.S_IMODE(state.stat().st_mode) == 0o600 and "Export the orders" not in state.read_text()


def test_a_running_session_hears_what_the_team_approved(server: str, tmp_path: Path):
    ana = found(server, "Paper Boats", "Ana Silva")
    project = api(server, "POST", "/api/nodes", ana, {"title": "Shop", "living_spec": "# Shop\n"})["id"]
    a, b = Laptop(tmp_path, "ana"), Laptop(tmp_path, "sam")
    for laptop in (a, b):
        laptop.setup(server, key_for(server, ana, 3)["api_key"], project)
        laptop.start()
    assert ask(b, "Build the checkout") == ""
    a.reply("Decision: Use Stripe for payments. Reason: It handles tax.")
    assert ask(b, "Go on") == ""  # nobody approved it yet
    api(server, "POST", f"/api/focus-feed/mutations/{suggestions(server, ana)['Use Stripe for payments']['id']}/approve", ana, {})
    assert "- Use Stripe for payments (why: It handles tax" in ask(b, "Go on")
    assert ask(b, "And now?") == ""


def test_gemini_and_codex_take_part_without_touching_the_persons_own_settings(
    server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ana = found(server, "Paper Boats", "Ana Silva")
    shop = api(server, "POST", "/api/nodes", ana, {"title": "Shop", "living_spec": "# Shop\n- Ship in the EU only\n"})
    key = key_for(server, ana, 3)["api_key"]
    person = tmp_path / "person"
    monkeypatch.setenv("HOME", str(person))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    gemini, codex = person / ".gemini" / "settings.json", person / ".codex" / "hooks.json"
    gemini.parent.mkdir(parents=True)
    own = {"ui": {"theme": "Dark"}, "hooks": {"AfterAgent": [{"hooks": [{"type": "command", "command": "say done"}]}]}}
    gemini.write_text(json.dumps(own))
    gemini.chmod(0o600)

    laptop, other = Laptop(tmp_path, "one"), Laptop(tmp_path, "two")
    other.home = laptop.home
    for folder, client in ((laptop, "gemini"), (laptop, "gemini"), (laptop, "codex"), (other, "gemini")):
        done = folder.run("setup", "--url", server, "--project", shop["id"], "--client", client, key=key)
        assert done.returncode == 0, done.stderr
    now = json.loads(gemini.read_text())
    assert now["ui"] == own["ui"] and len(now["hooks"]["AfterAgent"]) == 2 and len(now["hooks"]["BeforeAgent"]) == 1
    assert now["tools"]["enableHooks"] is True and stat.S_IMODE(gemini.stat().st_mode) == 0o600
    assert set(json.loads(codex.read_text())["hooks"]) == {"SessionStart", "UserPromptSubmit", "Stop"}
    assert key not in gemini.read_text() + codex.read_text()

    def gemini_asks(folder: Laptop, prompt: str) -> str:
        done = folder.run("gemini-prompt", event={
            "hook_event_name": "BeforeAgent", "session_id": "g1", "cwd": str(folder.repo), "prompt": prompt})
        assert done.returncode == 0 and not done.stderr
        return json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"] if done.stdout else ""

    first = gemini_asks(laptop, "hello")
    assert "Ship in the EU only" in first and "Decision: <what was decided" in first
    assert gemini_asks(laptop, "and now?") == ""  # said once, not before every message
    done = laptop.run("stop", event={
        "hook_event_name": "AfterAgent", "session_id": "g1", "cwd": str(laptop.repo), "prompt": "ok",
        "prompt_response": "Done.\nDecision: Use Stripe. Reason: It handles tax."})
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    assert list(suggestions(server, ana)) == ["Use Stripe"]

    # The personal hooks stay while another folder needs them, and then only ours go.
    assert laptop.run("remove").returncode == 0
    assert not json.loads(codex.read_text()).get("hooks")
    assert "BeforeAgent" in json.loads(gemini.read_text())["hooks"] and gemini_asks(laptop, "hello") == ""
    assert other.run("remove").returncode == 0
    assert json.loads(gemini.read_text())["hooks"] == own["hooks"]


def test_feedback_on_a_decision_becomes_a_task_for_the_person_behind_it(server: str, tmp_path: Path):
    ana = found(server, "Paper Boats", "Ana Silva")
    ben = join(server, ana, "Ben Okafor", 3)
    ben_id = api(server, "GET", "/api/auth/me", ben)["actor"]["id"]
    shop = api(server, "POST", "/api/nodes", ana, {"title": "Shop", "living_spec": "# Shop\n\n## Decisions\n- Pay by invoice\n"})["id"]
    laptop = Laptop(tmp_path, "ben")
    laptop.setup(server, key_for(server, ben, 3)["api_key"], shop)
    laptop.reply("Decision: Keep card numbers in our database. Reason: Faster checkout.")
    waiting_id = suggestions(server, ana)["Keep card numbers in our database"]["id"]
    path = f"/api/focus-feed/mutations/{waiting_id}/send-back"

    # Feedback is required, and an agent key can't send anything back.
    assert api(server, "POST", path, ana, {"review_note": "  "}, ok=False) == 422
    assert api(server, "POST", path, key_for(server, ben, 3)["api_key"], {"review_note": "No"}, ok=False) == 403

    task = api(server, "POST", path, ana, {"review_note": "Never store cards. Let Stripe keep them."})
    assert task["assignee_id"] == ben_id and task["status"] == "todo"
    assert task["title"] == "Rework: Keep card numbers in our database" and "Let Stripe keep them" in task["description"]
    assert suggestions(server, ana) == {} and api(server, "POST", path, ana, {"review_note": "Again"}, ok=False) == 400
    assert "card numbers" not in api(server, "GET", f"/api/nodes/{shop}", ana)["node"]["living_spec"]

    # Ben is told, Ana is not, and Ben's next session knows what to do.
    assert [i["item_kind"] for i in api(server, "GET", "/api/focus-feed", ben)["items"]] == ["mention"]
    assert api(server, "GET", "/api/focus-feed", ana)["items"] == []
    start = laptop.start()
    assert "Rework: Keep card numbers" in start and "Let Stripe keep them" in start

    # The corrected suggestion goes the normal way.
    laptop.reply("Decision: Stripe keeps the card numbers, we never store them. Reason: Safety.")
    fixed = suggestions(server, ana)["Stripe keeps the card numbers, we never store them"]["id"]
    api(server, "POST", f"/api/focus-feed/mutations/{fixed}/approve", ana, {})

    # Found wrong after it was approved: the document keeps it until the correction is approved.
    later = api(server, "POST", f"/api/focus-feed/mutations/{fixed}/send-back", ana, {"review_note": "It is Adyen now."})
    assert later["title"].startswith("Correct: Stripe keeps") and later["assignee_id"] == ben_id
    assert "Stripe keeps the card numbers" in api(server, "GET", f"/api/nodes/{shop}", ana)["node"]["living_spec"]


def test_one_busy_key_does_not_lock_out_the_office(server: str, monkeypatch: pytest.MonkeyPatch):
    ana = found(server, "Paper Boats", "Ana Silva")
    api(server, "POST", "/api/nodes", ana, {"title": "Shop"})
    busy, calm = (key_for(server, ana, 3)["api_key"] for _ in range(2))
    monkeypatch.setattr(get_settings(), "rate_limit_mcp_per_minute", 3)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert [api(server, "POST", "/mcp", busy, call, ok=False) == 429 for _ in range(5)] == [False] * 3 + [True] * 2
    assert api(server, "POST", "/mcp", calm, call)["result"]["tools"]
    # Trying many keys from one address still ends.
    tried = [api(server, "POST", "/mcp", f"ctx_agt_guess{i}", call, ok=False) for i in range(40)]
    assert tried[0] == 401 and tried[-1] == 429


def test_what_a_reviewer_adds_goes_with_the_right_point():
    before = "# Shop\n\n## Decisions\n- A\n\n## Later\n- B\n"
    after = before.replace("- A\n", "- A\n- New\n")
    assert add_reviewer_note(before, after, "Ana added: x") == after.replace("- New\n", "- New\n  - Ana added: x\n")
    table = before + "\n| a | b |\n|---|---|\n| 1 | 2 |\n"
    noted = add_reviewer_note(before, table, "Ana added: x")
    assert "- A\n- Ana added: x\n" in noted and "| 1 | 2 |" in noted
    removed = before.replace("- B\n", "")
    assert "- A\n- Ana added: x\n" in add_reviewer_note(before, removed, "Ana added: x")


def test_what_a_reviewer_adds_to_a_task_stays_with_the_task(server: str):
    ana = found(server, "Paper Boats", "Ana Silva")
    project = api(server, "POST", "/api/nodes", ana, {"title": "Shop"})["id"]
    task = api(server, "POST", f"/api/nodes/{project}/tasks", ana, {
        "title": "Move the payments", "description": "On Friday", "risk_level": "high", "approval_required": True})
    done = api(server, "POST", f"/api/tasks/{task['id']}/approve", ana, {"review_note": "After 18:00"})
    assert done["description"] == "On Friday\n\nAna Silva added: After 18:00"
    assert api(server, "POST", f"/api/tasks/{task['id']}/approve", ana)["description"] == done["description"]


def test_two_new_sections_with_the_same_heading_merge_into_one():
    base = "# Spec\n"
    first = "# Spec\n\n## Decisions & Updates\n- A\n"
    second = "# Spec\n\n## Decisions & Updates\n- B\n"
    assert merge_spec_change(base, second, first) == "# Spec\n\n## Decisions & Updates\n- A\n- B\n"


def test_adding_a_line_does_not_show_the_line_before_it_as_changed():
    diff = generate_unified_diff("# Shop\n\nSell boats.", "# Shop\n\nSell boats.\n\n- Use Stripe")
    assert "-Sell boats." not in diff and "+- Use Stripe" in diff


@pytest.fixture(scope="module")
def capture():
    spec = importlib.util.spec_from_file_location("capture", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("line", [
    "Decision: Use Postgres. Reason: We need joins.",
    "decision: Use Postgres. reason: We need joins.",
    "**Decision:** Use Postgres. **Reason:** We need joins.",
    "**Decision: Use Postgres.** Reason: We need joins.",
    "*Decision:* Use Postgres. *Reason:* We need joins.",
    "Decision: Use Postgres — Reason: We need joins.",
    "2. Decision: Use Postgres. Reason: We need joins.",
    "> - Decision: Use Postgres. Reason: We need joins.",
    "### Decision: Use Postgres. Reason: We need joins.",
    "Decision: Use Postgres.\nReason: We need joins.",
    "- **Decision:** Use Postgres\n- **Reason:** We need joins.",
])
def test_decisions_are_found_however_they_are_written(capture, line: str):
    assert capture.find_decisions(line) == [{"decision": "Use Postgres", "reason": "We need joins."}]


@pytest.mark.parametrize("line", [
    "Decision: none.", "Decision: Should we use Postgres? Reason: unclear", "Which decision: A or B",
    "```\nDecision: Use Postgres\n```", "The Decision: Use Postgres",
])
def test_what_is_not_a_decision_is_left_out(capture, line: str):
    assert capture.find_decisions(line) == []


@pytest.mark.parametrize("text", [
    "The password is at least 12 characters", "Token: rotate every 30 days", "Keep logic in `__init__.py`",
    "Rename `user_id` to `account_id`", "Move code to backend/app/routers/v2/integrations/payments",
    "Pin to commit 3f786850e387550fdab836ed7e6dc881de23001b", "支払いはStripeを使う", "Postgres",
])
def test_ordinary_words_survive(capture, text: str):
    assert capture.find_decisions(f"Decision: {text}.")[0]["decision"] == text


@pytest.mark.parametrize("secret", [
    "password: swordfish", "password is hunter22", "token=ab12cd34", "API key: abcdef", "AKIAIOSFODNN7EXAMPLE",
    "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "ghp_abcdefghijklmnop1234", "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
])
def test_secrets_do_not(capture, secret: str):
    kept = capture.find_decisions(f"Decision: Use {secret} for now. Reason: {secret}")[0]
    assert secret.split()[-1] not in json.dumps(kept) and "[removed]" in kept["decision"]


@pytest.mark.parametrize("reason", ["None given.", "none", "N/A", "Not stated", "No reason given", "(not specified)", "-"])
def test_a_missing_reason_is_left_out(capture, reason: str):
    assert capture.find_decisions(f"Decision: Use Redis. Reason: {reason}") == [{"decision": "Use Redis", "reason": ""}]


def test_a_real_reason_that_starts_the_same_way_stays(capture):
    for reason in ("None of us can run a second database", "Unknown vendors are a risk", "Not needed before launch"):
        assert capture.find_decisions(f"Decision: Use Redis. Reason: {reason}")[0]["reason"] == reason


def connected(server: str, tmp_path: Path, monkeypatch, *clients: str, spec: str = "# Shop\n- Ship in the EU only\n"):
    """A person with this project, whose laptop has our hooks for these clients next to hooks of their own."""
    person = tmp_path / "person"
    own = {
        ".cursor/hooks.json": {"version": 1, "hooks": {"stop": [{"command": "./mine.sh"}]}},
        ".gemini/config/hooks.json": {"mine": {"Stop": [{"type": "command", "command": "mine"}]}},
    }
    for name, content in own.items():
        (person / name).parent.mkdir(parents=True)
        (person / name).write_text(json.dumps(content))
    monkeypatch.setenv("HOME", str(person))
    ana = found(server, "Paper Boats", "Ana Silva")
    project = api(server, "POST", "/api/nodes", ana, {"title": "Shop", "living_spec": spec})["id"]
    key = key_for(server, ana, 3)["api_key"]
    laptop = Laptop(tmp_path, "ana")
    for client in (*clients, *clients):  # a second time changes nothing more
        done = laptop.run("setup", "--url", server, "--project", project, "--client", client, key=key)
        assert done.returncode == 0, done.stderr
    return ana, project, laptop, {name: person / name for name in own}, own


def answer(laptop: Laptop, action: str, event: dict) -> dict:
    done = laptop.run(action, event=event)
    assert (done.returncode, done.stderr) == (0, "")
    return json.loads(done.stdout)


def test_cursor_takes_part(server: str, tmp_path: Path, monkeypatch):
    rules = "".join(f"- Rule {i}: parcels of kind {i} always leave from warehouse {i} before noon\n" for i in range(200))
    ana, project, laptop, files, own = connected(server, tmp_path, monkeypatch, "cursor", "claude", spec=f"# Shop\n{rules}")
    hooks = files[".cursor/hooks.json"]
    now = json.loads(hooks.read_text())
    assert now["version"] == 1 and {name: len(h) for name, h in now["hooks"].items()} == {
        "stop": 1, "sessionStart": 1, "beforeSubmitPrompt": 1, "afterAgentResponse": 1}
    assert "decisioncontext_capture.py" in now["hooks"]["sessionStart"][0]["command"]

    # It names the open folders; the connected one need not be the first.
    event = {"conversation_id": "c1", "cursor_version": "3", "workspace_roots": [str(tmp_path), str(laptop.repo)]}
    context = answer(laptop, "cursor-start", event)["additional_context"]
    assert "Decision: <what was decided" in context and "Rule 199" in context
    assert len(context) < 10_000  # Cursor drops the whole text above that
    assert answer(laptop, "cursor-prompt", {**event, "prompt": "hello"}) == {}
    api(server, "PATCH", f"/api/nodes/{project}", ana, {"living_spec": f"# Shop\n{rules}- Gifts are wrapped in blue\n"})
    assert "Gifts are wrapped in blue" in answer(laptop, "cursor-prompt", {**event, "prompt": "hello"})["additional_context"]

    assert answer(laptop, "cursor-stop", {**event, "text": "Done.\nDecision: Use Stripe. Reason: It handles tax"}) == {}
    assert "Use Stripe" in json.dumps(waiting(server, ana))
    # Cursor runs the hooks of Claude Code as well: those stay silent there, and still work in Claude Code.
    claude = {"session_id": "c2", "cwd": str(laptop.repo)}
    assert laptop.run("start", event={**claude, "cursor_version": "3"}).stdout == ""
    assert "Rule 199" in laptop.run("start", event=claude).stdout
    assert answer(laptop, "cursor-start", {**event, "workspace_roots": [str(tmp_path)]}) == {}

    assert laptop.run("remove").returncode == 0
    assert json.loads(hooks.read_text()) == own[".cursor/hooks.json"]


def test_antigravity_takes_part(server: str, tmp_path: Path, monkeypatch):
    ana, project, laptop, files, own = connected(server, tmp_path, monkeypatch, "antigravity")
    hooks = files[".gemini/config/hooks.json"]
    now = json.loads(hooks.read_text())
    assert now["mine"] == own[".gemini/config/hooks.json"]["mine"]
    assert {name: len(h) for name, h in now["decisioncontext"].items()} == {"PreInvocation": 1, "Stop": 1}

    transcript = tmp_path / "logs" / "transcript.jsonl"
    transcript.parent.mkdir()
    event = {"conversationId": "a1", "workspacePaths": [str(laptop.repo)], "transcriptPath": str(transcript), "lastUserInput": "hello"}

    def told(**more) -> str:
        said = answer(laptop, "antigravity-prompt", {**event, **more})
        assert set(said) <= {"injectSteps"}  # it refuses an answer with anything else in it
        return "".join(step["systemMessage"]["systemMessage"] for step in said.get("injectSteps", []))

    assert "Ship in the EU only" in told(invocationNum=0)
    assert told(invocationNum=1) == "" and told(invocationNum=0) == ""  # it keeps what it was told
    api(server, "PATCH", f"/api/nodes/{project}", ana, {"living_spec": "# Shop\n- Ship in the EU only\n- Gifts are wrapped in blue\n"})
    assert told(invocationNum=2) == "" and "Gifts are wrapped in blue" in told(invocationNum=0)
    assert told(workspacePaths=[str(tmp_path)]) == "" and told(workspacePaths=[]) == ""

    def step(kind: str, content: str, **more) -> str:
        return json.dumps({"type": kind, "status": "DONE", "content": content, **more}) + "\n"

    old = step("USER_INPUT", "before") + step("PLANNER_RESPONSE", "Decision: Use PayPal. Reason: Old")
    asked = step("USER_INPUT", "Decision: Never from the person's own words") + step("PLANNER_RESPONSE", "", tool_calls=[{}])
    transcript.write_text(old + asked + step("PLANNER_RESPONSE", "Done. <truncated>"))
    transcript.with_name("transcript_full.jsonl").write_text(
        old + asked + step("PLANNER_RESPONSE", "Done.\n\nDecision: Use Stripe. Reason: It handles tax") + "not JSON\n")
    end = {**event, "terminationReason": "NO_TOOL_CALL"}
    assert answer(laptop, "antigravity-stop", end) == {"decision": "stop"}
    feed = json.dumps(waiting(server, ana))
    assert "Use Stripe" in feed and "PayPal" not in feed and "Never from" not in feed
    # Whatever goes wrong, it must be allowed to stop.
    assert answer(laptop, "antigravity-stop", {**end, "transcriptPath": str(tmp_path / "gone")}) == {"decision": "stop"}

    assert laptop.run("remove").returncode == 0
    assert json.loads(hooks.read_text()) == own[".gemini/config/hooks.json"]
