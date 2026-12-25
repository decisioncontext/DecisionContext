"""End-to-end AI flow: context reaches the AI from every entry point, AI work never
blocks the human action, LLM calls stay within budget, and nothing loops.

Runs the real backend (uvicorn subprocess, sample workspace, temp SQLite) against a
fake OpenRouter server that records every prompt and answers after LLM_DELAY seconds.
A separate process keeps this module's environment away from the other test modules.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.core.diffing import apply_spec_section_patch, merge_spec_change

BACKEND_DIR = Path(__file__).resolve().parents[1]
LLM_DELAY = 0.6
FAST = 0.45  # a human action must return well before one LLM call could finish
NODE = "wn-inference-v2"
H = {"X-Actor-Id": "user-maya", "X-Requested-With": "DecisionContext"}


# --------------------------------------------------------------------------- unit


def test_merge_spec_change_keeps_both_approvals_and_detects_conflicts():
    base = "# T\n\n## Decisions & Updates\n- x\n\n## Rollout\n- r1\n"
    a = apply_spec_section_patch(base, "## Decisions & Updates", ["- A"])
    b = apply_spec_section_patch(base, "## Decisions & Updates", ["- B"])
    c = apply_spec_section_patch(base, "## Rollout", ["- C"])

    ab = merge_spec_change(base, b, a)
    assert ab == "# T\n\n## Decisions & Updates\n- x\n- A\n- B\n\n## Rollout\n- r1\n"
    abc = merge_spec_change(base, c, ab)
    assert abc is not None and "- A\n- B" in abc and "- r1\n- C" in abc
    # Same line edited two different ways -> conflict
    assert merge_spec_change(base, base.replace("- x", "- y"), base.replace("- x", "- z")) is None
    # Unchanged base -> proposal applies as-is
    assert merge_spec_change(base, a, base) == a


# ------------------------------------------------------------------ fake LLM


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.lock = threading.Lock()

    def since(self, i: int) -> list[dict]:
        with self.lock:
            return self.calls[i:]

    def mark(self) -> int:
        with self.lock:
            return len(self.calls)

    def wait_quiet(self, i: int, timeout: float = 20) -> list[dict]:
        """Wait until no new call has started for a while (background agents done)."""
        settle = LLM_DELAY + 0.8
        end = time.monotonic() + timeout
        last_n, last_change = -1, time.monotonic()
        while time.monotonic() < end:
            n = len(self.since(i))
            if n != last_n:
                last_n, last_change = n, time.monotonic()
            elif time.monotonic() - last_change > settle:
                break
            time.sleep(0.1)
        return self.since(i)


def _make_handler(rec: _Recorder):
    class FakeLLM(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            system, user = body["messages"][0]["content"], body["messages"][1]["content"]
            tool = ((body.get("tool_choice") or {}).get("function") or {}).get("name")
            m = re.search(r"DecisionContext's ([A-Za-z &]+?) Agent", system)
            with rec.lock:
                rec.calls.append(
                    {
                        "agent": m.group(1) if m else system[:30],
                        "tool": tool or "text",
                        "tokens": (len(system) + len(user) + len(json.dumps(body.get("tools") or []))) // 4,
                        "user": user,
                    }
                )
            time.sleep(LLM_DELAY)

            args = None
            if tool == "propose_spec_mutation":
                trig = (re.search(r"Trigger Event:\n(.+)", user) or [None, "update"])[1][:200]
                args = {"title": f"Sync: {trig[:60]}", "rationale": "fake", "section_heading": "## Decisions & Updates",
                        "addition_lines": [f"- {trig}"]}
            elif tool == "propose_execution_tasks":
                trig = (re.search(r"Trigger:\n(.+)", user) or [None, ""])[1][:80]
                args = {"tasks": [{"title": f"Follow up: {trig}", "assignee_id": "agent-atlas",
                                   "risk_level": "low", "approval_required": False}]}
            elif tool == "route_external_message":
                args = {"target_node_id": NODE, "classified_intent": "feature_request", "urgency": "normal",
                        "executive_summary": "fake"}
            elif tool == "summarize_meeting":
                lines = user.split("New transcript lines:\n", 1)[-1]
                said = [ln.split(": ", 1)[-1] for ln in lines.splitlines() if ": " in ln][:20]
                decisions = [s for s in said if re.search(r"decision|switch|agreed", s, re.I)]
                args = {"summary": " ".join(said)[:900], "decisions": decisions,
                        "action_items": [{"title": "Update runbook with rollback step"}],
                        "spec_addition_lines": [f"- {d}" for d in decisions]}

            if args is not None:
                msg = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}]}
            else:
                msg = {"role": "assistant", "content": "FAKE-ANSWER"}
            out = json.dumps({"choices": [{"message": msg}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    return FakeLLM


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    rec = _Recorder()
    llm_port, api_port = _free_port(), _free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", llm_port), _make_handler(rec))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    tmp = tmp_path_factory.mktemp("aiflow")
    env = dict(os.environ)
    env.update({
        "DATABASE_URL": f"sqlite+aiosqlite:///{tmp}/t.db", "UPLOAD_DIR": f"{tmp}/up",
        "APP_ENV": "development", "AUTH_SECRET_KEY": "aiflow-strong-secret-key-0123456789abcdefghijklmnop",
        "ENABLE_SAMPLE_WORKSPACE": "true", "AUTO_CREATE_TABLES": "true", "COOKIE_SECURE": "false",
        "ALLOW_SERVER_CREDENTIAL_FALLBACK": "true", "OPENROUTER_API_KEY": "sk-fake-aiflow",
        "OPENROUTER_BASE_URL": f"http://127.0.0.1:{llm_port}", "REDIS_URL": "",
        "BRIDGE_WEBHOOK_SECRET": "aiflow-bridge-secret-123456",
        "LIVEKIT_URL": "", "LIVEKIT_API_KEY": "", "LIVEKIT_API_SECRET": "", "TURN_URLS": "", "TURN_SECRET": "",
    })
    log = open(tmp / "server.log", "w")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port)],
        cwd=BACKEND_DIR, env=env, stdout=log, stderr=log,
    )
    base = f"http://127.0.0.1:{api_port}"
    client = httpx.Client(base_url=base, headers=H, timeout=60)
    try:
        for _ in range(150):
            try:
                if client.get("/api/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        else:
            pytest.fail(f"backend did not start; see {tmp / 'server.log'}")
        yield client, rec, base
    finally:
        client.close()
        proc.terminate()
        proc.wait(10)
        srv.shutdown()
        log.close()


def _timed(fn):
    t = time.monotonic()
    r = fn()
    return r, time.monotonic() - t


# --------------------------------------------------------------------- flow


def test_ai_flow_end_to_end(live):
    c, rec, base = live

    # ---- Node stream ----
    i = rec.mark()
    r, lat = _timed(lambda: c.post(f"/api/nodes/{NODE}/stream", json={
        "content": "Decision: we must cap cold-start at 777ms for codename STREAM-ORCA", "trigger_agents": True}))
    assert r.status_code == 201 and lat < FAST
    calls = rec.wait_quiet(i)
    assert sorted(x["agent"] for x in calls) == ["Context Synthesizer", "Execution Planner"]

    i = rec.mark()
    r, lat = _timed(lambda: c.post(f"/api/nodes/{NODE}/stream", json={
        "content": "I should grab lunch before the standup, anyone want to add coffee?", "trigger_agents": True}))
    assert r.json()["agents_status"] == "none" and rec.wait_quiet(i) == []

    i = rec.mark()
    r, lat = _timed(lambda: c.post(f"/api/nodes/{NODE}/stream", json={
        "content": "@agent what's our current p99 target?", "trigger_agents": True}))
    assert lat < FAST
    calls = rec.wait_quiet(i)
    assert [x["tool"] for x in calls] == ["text"]  # one answer, no spec/task proposals

    # ---- Chat ----
    cid = c.post("/api/chat/channels", json={"kind": "public", "name": "inference-eng",
                                             "linked_work_node_id": NODE}).json()["id"]
    i = rec.mark()
    r, lat = _timed(lambda: c.post(f"/api/chat/channels/{cid}/messages",
                                   json={"body": "FYI the CHAT-HERON migration is blocked until Friday"}))
    assert r.status_code == 201 and lat < FAST and rec.wait_quiet(i) == []

    i = rec.mark()
    r, lat = _timed(lambda: c.post(f"/api/chat/channels/{cid}/messages",
                                   json={"body": "@agent what is the rollout status? vendor codename is CHAT-LYNX"}))
    assert r.status_code == 201 and lat < FAST
    assert len(rec.wait_quiet(i)) == 1
    msgs = c.get(f"/api/chat/channels/{cid}/messages").json()
    assert any(m["body"].startswith("FAKE-ANSWER") for m in msgs)

    # ---- Meeting ----
    rid = c.post(f"/api/nodes/{NODE}/live-room", json={"title": "Probe sync"}).json()["id"]
    meeting = [
        "Morning everyone, can you hear me?",
        "Let's start with the rollout status.",
        "Decision: switch the latency probe to MEET-FALCON.",
        "The budget owner for this quarter is MEET-OTTER.",
        "Can someone update the dashboard after the call?",
        "Why is the canary still at five percent?",
        "Action item: add a rollback step to the runbook.",
        "No, that's it. Thanks all.",
    ]
    i = rec.mark()
    for line in meeting:
        r, lat = _timed(lambda: c.post(f"/api/live-rooms/{rid}/transcript", json={"text": line}))
        assert r.status_code == 200 and lat < FAST, (line, lat)
    assert rec.wait_quiet(i) == []  # no AI per spoken sentence

    i = rec.mark()
    r, lat = _timed(lambda: c.post(f"/api/live-rooms/{rid}/transcript",
                                   json={"text": "@agent what's the current p99 target?"}))
    assert r.json()["agent_reply_status"] == "queued" and lat < FAST
    assert len(rec.wait_quiet(i)) == 1

    # Overlapping speakers: every line is kept
    with cf.ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda k: httpx.post(f"{base}/api/live-rooms/{rid}/transcript", headers=H,
                                         json={"text": f"overlap line {k}"}, timeout=60), range(6)))
    segs = c.get(f"/api/live-rooms/{rid}").json()["transcript_segments"]
    assert sorted(s["text"] for s in segs if s["text"].startswith("overlap line")) == [f"overlap line {k}" for k in range(6)]

    # Summary on demand: one call, then free when nothing new was said
    i = rec.mark()
    s1 = c.post(f"/api/live-rooms/{rid}/summary").json()
    assert s1["reused"] is False and "MEET-FALCON" in s1["summary_segment"]["text"]
    assert len(rec.wait_quiet(i)) == 1
    i = rec.mark()
    assert c.post(f"/api/live-rooms/{rid}/summary").json()["reused"] is True
    assert rec.wait_quiet(i) == []

    c.post(f"/api/live-rooms/{rid}/transcript", json={"text": "One more thing: we agreed to keep MEET-OTTER as owner."})
    i = rec.mark()
    r, lat = _timed(lambda: c.post(f"/api/live-rooms/{rid}/end"))
    assert r.status_code == 200 and lat < FAST
    end_calls = rec.wait_quiet(i)
    assert [x["tool"] for x in end_calls] == ["summarize_meeting"]
    # Incremental: the end call only sends lines after the on-demand summary
    end_prompt = end_calls[0]["user"]
    assert "Summary of earlier discussion" in end_prompt
    new_part = end_prompt.split("New transcript lines:", 1)[1]
    assert "Morning everyone" not in new_part and "we agreed to keep MEET-OTTER" in new_part
    detail = c.get(f"/api/nodes/{NODE}").json()
    room_muts = [m for m in detail["mutations"] if m["source_live_room_id"] == rid]
    assert len([m for m in room_muts if m["target_type"] == "living_spec"]) == 1
    assert len([m for m in room_muts if m["target_type"] == "execution_task"]) == 1

    # ---- Email ----
    i = rec.mark()
    r, lat = _timed(lambda: c.post("/api/bridge/inbound", json={
        "channel": "email", "external_from": "cto@client.example", "external_to": "ops@vektorlabs.ai",
        "subject": "Feature request: streaming inference uptime",
        "raw_body": "Our contract CONTRACT-IBIS requires 99.99% uptime on realtime inference. Please add it."}))
    assert r.status_code == 201
    assert lat < LLM_DELAY * 1.8  # routing (1 call) only; synthesis no longer inline
    assert sorted(x["tool"] for x in rec.wait_quiet(i)) == ["propose_spec_mutation", "route_external_message"]

    # ---- MCP device agent ----
    key = c.post("/api/device-agents", json={"name": "aiflow-cli", "clearance_level": 3}).json()["api_key"]
    i = rec.mark()
    r = httpx.post(f"{base}/mcp", headers={"Authorization": f"Bearer {key}"}, json={
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "post_node_stream_event",
                   "arguments": {"node_id": NODE, "content": "Build MCP-WOMBAT is green; ready to deploy."}}})
    assert r.status_code == 200 and "error" not in r.json()
    assert rec.wait_quiet(i) == []  # agent posts never trigger agents: no loops

    # ---- Context reaches the AI before anything is approved ----
    markers = ["STREAM-ORCA", "CHAT-HERON", "CHAT-LYNX", "MEET-FALCON", "MEET-OTTER", "CONTRACT-IBIS", "MCP-WOMBAT"]
    for marker in markers:
        i = rec.mark()
        r = c.post("/api/query", json={"query": f"What do we know about {marker}?", "work_node_id": NODE})
        assert r.status_code == 200
        prompt = "\n".join(x["user"] for x in rec.wait_quiet(i))
        assert marker in prompt, f"{marker} did not reach the query context"

    i = rec.mark()
    c.post("/api/query", json={"query": "What changed recently on realtime inference?", "work_node_id": NODE})
    q_calls = rec.wait_quiet(i)
    assert len(q_calls) == 1 and q_calls[0]["tokens"] < 2500

    # ---- Approving every pending proposal keeps every one of them ----
    pending = [m for m in c.get(f"/api/nodes/{NODE}").json()["mutations"]
               if m["approval_status"] == "pending_approval" and m["target_type"] == "living_spec"]
    assert len(pending) >= 3
    for m in pending:
        res = c.post(f"/api/focus-feed/mutations/{m['id']}/approve")
        assert res.status_code == 200, res.text
    spec = c.get(f"/api/nodes/{NODE}").json()["node"]["living_spec"]
    for marker in ["STREAM-ORCA", "MEET-FALCON", "CONTRACT-IBIS"]:
        assert marker in spec, f"{marker} lost from spec after approvals"

    # ---- Overlapping edits are refused, not silently overwritten ----
    def propose(new_spec: str) -> str:
        res = httpx.post(f"{base}/mcp", headers={"Authorization": f"Bearer {key}"}, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "propose_spec_update",
                       "arguments": {"node_id": NODE, "proposed_spec": new_spec, "title": "edit"}}})
        text = json.dumps(res.json())
        return re.search(r"mut-[0-9a-f]+", text).group(0)

    first_line = spec.splitlines()[0]
    m1 = propose(spec.replace(first_line, first_line + " (v1)", 1))
    m2 = propose(spec.replace(first_line, first_line + " (v2)", 1))
    assert c.post(f"/api/focus-feed/mutations/{m1}/approve").status_code == 200
    conflict = c.post(f"/api/focus-feed/mutations/{m2}/approve")
    assert conflict.status_code == 409
    assert "(v1)" in c.get(f"/api/nodes/{NODE}").json()["node"]["living_spec"]

    # ---- Budget: the whole scenario stays small ----
    total = rec.since(0)
    assert len(total) <= 30, [x["agent"] for x in total]
