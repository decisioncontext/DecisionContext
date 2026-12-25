from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
import uvicorn

from app.config import get_settings
from app.core.rate_limit import reset_in_memory_state
import app.database as app_database
import app.main as app_main

STRONG_TEST_SECRET = "prod-grade-random-secret-key-for-device-agent-tests-0123456789"
STRONG_PW = "SecurePass123!"
REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_BRIDGE_SCRIPT = REPO_ROOT / "mcp" / "decisioncontext_mcp.py"


@pytest.fixture()
def device_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "device_agents.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    reset_in_memory_state()

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("AUTH_SECRET_KEY", STRONG_TEST_SECRET)
    monkeypatch.setenv("SETTINGS_ENCRYPTION_KEY", "enc-key-device-agent-tests-0123456789abcdef")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("ENABLE_SAMPLE_WORKSPACE", "false")
    monkeypatch.setenv("ALLOW_SERVER_CREDENTIAL_FALLBACK", "false")
    monkeypatch.setenv("AUTO_CREATE_TABLES", "true")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3001,http://127.0.0.1:3001")
    get_settings.cache_clear()

    temp_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    temp_session_local = async_sessionmaker(
        bind=temp_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    monkeypatch.setattr(app_database, "engine", temp_engine)
    monkeypatch.setattr(app_database, "AsyncSessionLocal", temp_session_local)

    app = app_main.create_app()
    with TestClient(app) as client:
        yield client, db_file

    asyncio.run(temp_engine.dispose())
    reset_in_memory_state()
    get_settings.cache_clear()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_alembic_0002_agent_api_keys_upgrade_and_downgrade(tmp_path: Path):
    mig_db = tmp_path / "alembic_0002.db"
    backend_root = Path(__file__).resolve().parent.parent
    env = dict(__import__("os").environ)
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{mig_db}"

    up1 = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert up1.returncode == 0, up1.stderr + up1.stdout

    con = sqlite3.connect(mig_db)
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    con.close()
    assert "agent_api_keys" in tables

    down = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "0001_initial_schema"],
        cwd=str(backend_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert down.returncode == 0, down.stderr + down.stdout

    con2 = sqlite3.connect(mig_db)
    tables_after_down = {
        row[0] for row in con2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    con2.close()
    assert "agent_api_keys" not in tables_after_down
    assert "work_nodes" in tables_after_down

    up2 = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert up2.returncode == 0, up2.stderr + up2.stdout


def test_device_agent_keys_rbac_safety_gates_and_mcp_http(
    device_client, monkeypatch: pytest.MonkeyPatch
):
    client, db_file = device_client

    # 1. Register Founder (L4 admin)
    reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "AgentLab",
            "name": "Maya Admin",
            "email": "maya@agentlab.dev",
            "password": STRONG_PW,
            "template": "blank",
        },
    )
    assert reg.status_code == 201, reg.text
    admin_token = reg.json()["access_token"]

    # 2. Invite L2 Engineer with engineering scope
    inv = client.post(
        "/api/auth/invites",
        headers=_bearer(admin_token),
        json={
            "email": "devon@agentlab.dev",
            "role": "member",
            "clearance_level": 2,
            "scopes": ["engineering"],
        },
    )
    assert inv.status_code == 201, inv.text
    inv_token = inv.json()["token"]

    acc = client.post(
        "/api/auth/accept-invite",
        json={
            "token": inv_token,
            "name": "Devon Engineer",
            "email": "devon@agentlab.dev",
            "password": STRONG_PW,
        },
    )
    assert acc.status_code == 201, acc.text
    eng_token = acc.json()["access_token"]

    # 3. Admin creates an open engineering node + an L3 restricted security node
    open_node = client.post(
        "/api/nodes",
        headers=_bearer(admin_token),
        json={
            "title": "Public API Gateway",
            "node_type": "feature",
            "living_spec": "# Public API Gateway\n\nTarget throughput: 5k RPS.",
            "access_policy": {"min_clearance": 1, "required_scopes": ["engineering"]},
        },
    ).json()
    secret_node = client.post(
        "/api/nodes",
        headers=_bearer(admin_token),
        json={
            "title": "Executive HSM Master Keys",
            "node_type": "decision",
            "living_spec": "# Executive HSM\n\nSecret Vault Key: VAULT-991-SECRET.",
            "access_policy": {"min_clearance": 3, "required_scopes": ["security"]},
        },
    ).json()

    # 4. Privilege escalation checks when provisioning device agents
    esc_clearance = client.post(
        "/api/device-agents",
        headers=_bearer(eng_token),
        json={
            "name": "Escalated Claude",
            "client_type": "claude_code",
            "clearance_level": 3,
            "scopes": ["read", "write", "propose", "engineering"],
        },
    )
    assert esc_clearance.status_code == 403

    esc_scope = client.post(
        "/api/device-agents",
        headers=_bearer(eng_token),
        json={
            "name": "Scoped Escalation",
            "client_type": "codex",
            "clearance_level": 2,
            "scopes": ["read", "security"],
        },
    )
    assert esc_scope.status_code == 403

    # 5. Valid provision by L2 Engineer
    prov_res = client.post(
        "/api/device-agents",
        headers=_bearer(eng_token),
        json={
            "name": "Devon Claude Code",
            "client_type": "claude_code",
            "device_label": "ThinkPad X1",
            "clearance_level": 2,
            "scopes": ["read", "write", "propose", "engineering"],
        },
    )
    assert prov_res.status_code == 201, prov_res.text
    prov = prov_res.json()
    raw_key = prov["api_key"]
    key_id = prov["agent"]["id"]
    agent_participant_id = prov["agent"]["participant_id"]
    assert raw_key.startswith("ctx_agt_")
    assert "codex_toml" in prov["configs"]
    assert "claude_code_cli" in prov["configs"]

    # Key hash is SHA-256 in DB and plaintext never returned by GET
    con = sqlite3.connect(db_file)
    db_hash = con.execute("SELECT key_hash FROM agent_api_keys WHERE id = ?", (key_id,)).fetchone()[0]
    con.close()
    assert db_hash == hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    assert db_hash != raw_key

    list_res = client.get("/api/device-agents", headers=_bearer(eng_token))
    assert list_res.status_code == 200
    assert raw_key not in list_res.text
    assert list_res.json()[0]["key_prefix"] == raw_key[:16]

    # Cookie-only ctx_agt_ rejected
    assert (
        client.get("/api/workspace", cookies={"ctx_access": raw_key}).status_code
        == 401
    )

    # 6. Human-only safety gates strictly enforced for agent keys
    assert (
        client.patch(
            "/api/settings",
            headers=_bearer(raw_key),
            json={"workspace_name": "Hijacked"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/invites",
            headers=_bearer(raw_key),
            json={"email": "rogue@evil.io", "role": "member", "clearance_level": 1},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/device-agents",
            headers=_bearer(raw_key),
            json={"name": "Self Replicate", "client_type": "custom", "clearance_level": 1},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/nodes/{open_node['id']}",
            headers=_bearer(raw_key),
            json={"access_policy": {"min_clearance": 1, "required_scopes": []}},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/nodes/{open_node['id']}",
            headers=_bearer(raw_key),
        ).status_code
        == 403
    )

    # 7. MCP JSON-RPC 2.0 protocol + Zero-Trust RBAC + Approval Gate enforcement
    init_res = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
    )
    assert init_res.status_code == 200
    assert init_res.json()["result"]["serverInfo"]["name"] == "decisioncontext-mcp"

    notif_res = client.post(
        "/api/mcp/rpc",
        headers=_bearer(raw_key),
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif_res.status_code == 202

    tools_res = client.post(
        "/api/mcp/rpc",
        headers=_bearer(raw_key),
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    tools_payload = tools_res.json()["result"]["tools"]
    tool_names = [t["name"] for t in tools_payload]
    assert len(tool_names) == 11
    assert "propose_spec_update" in tool_names
    assert "get_decision_history" in tool_names
    assert "get_node_catch_up" in tool_names
    ann_by_name = {t["name"]: t["annotations"] for t in tools_payload}
    assert ann_by_name["get_decision_history"]["readOnlyHint"] is True
    assert ann_by_name["get_node_catch_up"]["readOnlyHint"] is True
    assert ann_by_name["propose_spec_update"]["readOnlyHint"] is False

    # MCP protocol 2025-11-25, Origin DNS-rebinding guard, SSE 405, DELETE 204, body size cap, /docs disabled in prod
    init_latest = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={"jsonrpc": "2.0", "id": 99, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
    )
    assert init_latest.status_code == 200
    assert init_latest.json()["result"]["protocolVersion"] == "2025-11-25"
    assert init_latest.headers.get("permissions-policy") is not None
    assert init_latest.headers.get("cross-origin-opener-policy") == "same-origin"
    assert init_latest.headers.get("cache-control") == "no-store"
    assert client.get("/docs").status_code == 404

    evil_origin = client.post(
        "/mcp",
        headers={**_bearer(raw_key), "Origin": "https://evil-attacker.example"},
        json={"jsonrpc": "2.0", "id": 98, "method": "ping"},
    )
    assert evil_origin.status_code == 403

    sse_probe = client.get("/mcp", headers={"Accept": "text/event-stream"})
    assert sse_probe.status_code == 405
    assert "POST" in (sse_probe.headers.get("allow") or "")
    assert client.delete("/mcp").status_code == 204

    # Spoofed X-Forwarded-Host must NOT poison generated MCP configs; allowed origin IS honored
    spoof_prov = client.post(
        "/api/device-agents",
        headers={**_bearer(eng_token), "X-Forwarded-Host": "evil.attacker.tld", "X-Forwarded-Proto": "https"},
        json={"name": "Gemini Agent", "client_type": "gemini_cli", "clearance_level": 2, "scopes": ["read"]},
    )
    assert spoof_prov.status_code == 201
    spoof_data = spoof_prov.json()
    assert "evil.attacker.tld" not in spoof_data["mcp_http_url"]
    gemini_cfg = json.loads(spoof_data["configs"]["gemini_json"])
    assert "httpUrl" in gemini_cfg["mcpServers"]["decisioncontext"]
    # Antigravity took over from Gemini CLI, but refuses its "httpUrl".
    antigravity = json.loads(spoof_data["configs"]["antigravity_json"])["mcpServers"]["decisioncontext"]
    assert set(antigravity) == {"serverUrl", "headers"} and antigravity["serverUrl"] == spoof_data["mcp_http_url"]
    assert json.loads(spoof_data["configs"]["opencode_json"])["mcp"]["servers"]["decisioncontext"]["type"] == "remote"
    assert spoof_data["api_key"] not in spoof_data["configs"]["connect_cmd"]
    client.delete(f"/api/device-agents/{spoof_data['agent']['id']}", headers=_bearer(eng_token))

    allowed_fwd = client.post(
        "/api/device-agents",
        headers={**_bearer(eng_token), "X-Forwarded-Host": "localhost:3001", "X-Forwarded-Proto": "http"},
        json={"name": "Cursor Host Agent", "client_type": "cursor", "clearance_level": 2, "scopes": ["read"]},
    )
    assert allowed_fwd.status_code == 201
    assert allowed_fwd.json()["mcp_http_url"] == "http://localhost:3001/mcp"
    client.delete(f"/api/device-agents/{allowed_fwd.json()['agent']['id']}", headers=_bearer(eng_token))

    # list_accessible_nodes & search_work_graph never leak L3 security node
    list_nodes_rpc = client.post(
        "/api/mcp/rpc",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_accessible_nodes", "arguments": {}},
        },
    ).json()
    accessible_ids = [n["id"] for n in list_nodes_rpc["result"]["structuredContent"]["nodes"]]
    assert open_node["id"] in accessible_ids
    assert secret_node["id"] not in accessible_ids

    denied_ctx = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "get_node_context", "arguments": {"node_id": secret_node["id"]}},
        },
    ).json()
    assert denied_ctx["result"]["isError"] is True

    search_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "search_work_graph", "arguments": {"query": "Executive HSM Master Keys"}},
        },
    ).json()
    assert "VAULT-991-SECRET" not in json.dumps(search_rpc)
    assert search_rpc["result"]["structuredContent"]["citations"] == []
    assert search_rpc["result"]["structuredContent"]["security_audit"]["redacted_count"] == 1

    # resources/list & resources/read obey same Zero-Trust boundary
    res_list = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={"jsonrpc": "2.0", "id": 6, "method": "resources/list", "params": {}},
    ).json()
    uris = [r["uri"] for r in res_list["result"]["resources"]]
    assert f"decisioncontext://nodes/{open_node['id']}" in uris
    assert f"decisioncontext://nodes/{secret_node['id']}" not in uris

    secret_read = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 7,
            "method": "resources/read",
            "params": {"uri": f"decisioncontext://nodes/{secret_node['id']}"},
        },
    ).json()
    assert secret_read["error"]["code"] == -32003

    # High-risk task creation & human-only approval gate
    hi_task_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {
                "name": "create_execution_task",
                "arguments": {
                    "node_id": open_node["id"],
                    "title": "Rotate Production Edge Certs",
                    "risk_level": "high",
                    "assignee_id": agent_participant_id,
                },
            },
        },
    ).json()
    hi_task = hi_task_rpc["result"]["structuredContent"]
    assert hi_task["status"] == "proposed"
    assert hi_task["approval_required"] is True

    # Poll endpoint surfaces assigned tasks when moved or mentions
    post_ev_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "post_node_stream_event",
                "arguments": {"node_id": open_node["id"], "content": "Benchmarks verified on staging."},
            },
        },
    ).json()
    assert post_ev_rpc["result"]["isError"] is False

    # Agent CANNOT approve high-risk task via REST or advance it via MCP
    assert client.post(f"/api/tasks/{hi_task['task_id']}/approve", headers=_bearer(raw_key)).status_code == 403
    adv_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "update_execution_task", "arguments": {"task_id": hi_task["task_id"], "status": "done"}},
        },
    ).json()
    assert adv_rpc["result"]["isError"] is True

    # Human Admin approves high-risk task -> succeeds
    assert client.post(f"/api/tasks/{hi_task['task_id']}/approve", headers=_bearer(admin_token)).status_code == 200

    # Create a low-risk task assigned to the device agent and verify /api/device-agents/poll returns it
    low_task_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 101,
            "method": "tools/call",
            "params": {
                "name": "create_execution_task",
                "arguments": {
                    "node_id": open_node["id"],
                    "title": "Benchmark Gateway p99 Latency",
                    "risk_level": "low",
                    "assignee_id": agent_participant_id,
                },
            },
        },
    ).json()
    low_task_id = low_task_rpc["result"]["structuredContent"]["task_id"]
    poll_res = client.get("/api/device-agents/poll", headers=_bearer(raw_key))
    assert poll_res.status_code == 200, poll_res.text
    assert low_task_id in [t["id"] for t in poll_res.json()["assigned_tasks"]]

    # propose_spec_update creates pending_approval mutation without mutating spec directly
    prop_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "propose_spec_update",
                "arguments": {
                    "node_id": open_node["id"],
                    "proposed_spec": "# Public API Gateway\n\nTarget throughput: 10k RPS.",
                    "title": "Raise API Gateway throughput target",
                    "rationale": "Load test passed 10k RPS",
                },
            },
        },
    ).json()
    mut_id = prop_rpc["result"]["structuredContent"]["mutation_id"]
    assert prop_rpc["result"]["structuredContent"]["approval_status"] == "pending_approval"

    # Admin's Focus Feed links proposal StreamEvent + pending mutation cleanly
    ff_before = client.get("/api/focus-feed", headers=_bearer(admin_token))
    assert ff_before.status_code == 200
    pending_mut_ids_before = [
        m["id"]
        for item in ff_before.json()["items"]
        for m in (item.get("pending_mutations") or [])
    ]
    assert mut_id in pending_mut_ids_before

    node_before = client.get(f"/api/nodes/{open_node['id']}", headers=_bearer(admin_token)).json()
    assert "5k RPS" in node_before["node"]["living_spec"]

    # Agent CANNOT approve its own spec proposal
    assert client.post(f"/api/focus-feed/mutations/{mut_id}/approve", headers=_bearer(raw_key)).status_code == 403

    # Human approves mutation -> spec updates and Focus Feed resolves proposal card
    assert client.post(f"/api/focus-feed/mutations/{mut_id}/approve", headers=_bearer(admin_token)).status_code == 200
    node_after = client.get(f"/api/nodes/{open_node['id']}", headers=_bearer(admin_token)).json()
    assert "10k RPS" in node_after["node"]["living_spec"]

    ff_after = client.get("/api/focus-feed", headers=_bearer(admin_token)).json()
    pending_mut_ids_after = [
        m["id"]
        for item in ff_after["items"]
        for m in (item.get("pending_mutations") or [])
    ]
    assert mut_id not in pending_mut_ids_after

    # 7b. Decision provenance (rationale + diff) exposed over get_node_context, get_decision_history, search_work_graph & get_node_catch_up
    prop_rationale = "Chosen to guarantee zero duplicate webhooks under at-least-once delivery"
    prop2_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 110,
            "method": "tools/call",
            "params": {
                "name": "propose_spec_update",
                "arguments": {
                    "node_id": open_node["id"],
                    "title": "Mandate idempotency keys on edge webhook",
                    "rationale": prop_rationale,
                    "proposed_spec": "# Latency Spec\n- Target p99 < 40ms\n- Idempotency keys mandatory on webhooks",
                },
            },
        },
    ).json()
    mut2_id = prop2_rpc["result"]["structuredContent"]["mutation_id"]
    assert client.post(f"/api/focus-feed/mutations/{mut2_id}/approve", headers=_bearer(eng_token)).status_code == 200

    ctx_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 111,
            "method": "tools/call",
            "params": {"name": "get_node_context", "arguments": {"node_id": open_node["id"]}},
        },
    ).json()
    ctx_muts = ctx_rpc["result"]["structuredContent"]["mutations"]
    assert any(m.get("rationale") == prop_rationale and m.get("diff_unified") for m in ctx_muts)

    hist_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 112,
            "method": "tools/call",
            "params": {
                "name": "get_decision_history",
                "arguments": {"node_id": open_node["id"], "approval_status": "approved"},
            },
        },
    ).json()
    hist_decisions = hist_rpc["result"]["structuredContent"]["decisions"]
    assert any(d["id"] == mut2_id and d["rationale"] == prop_rationale for d in hist_decisions)

    catchup_rpc = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 113,
            "method": "tools/call",
            "params": {"name": "get_node_catch_up", "arguments": {"node_id": open_node["id"]}},
        },
    ).json()
    assert catchup_rpc["result"]["isError"] is False
    assert catchup_rpc["result"]["structuredContent"]["work_node_id"] == open_node["id"]

    prov_search = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={
            "jsonrpc": "2.0",
            "id": 114,
            "method": "tools/call",
            "params": {"name": "search_work_graph", "arguments": {"query": "duplicate webhooks at-least-once"}},
        },
    ).json()
    assert prop_rationale in prov_search["result"]["structuredContent"]["answer"]

    # 7c. Oversized MCP payload -> 413, SSRF guard blocks metadata/loopback mail hosts in production
    monkeypatch.setenv("MCP_MAX_BODY_BYTES", "128")
    get_settings.cache_clear()
    too_big = client.post(
        "/mcp",
        headers=_bearer(raw_key),
        json={"jsonrpc": "2.0", "id": 115, "method": "ping", "params": {"pad": "x" * 300}},
    )
    assert too_big.status_code == 413
    monkeypatch.delenv("MCP_MAX_BODY_BYTES")
    get_settings.cache_clear()

    from app.routers.bridge import _validate_outbound_mail_host

    for bad_host in ("169.254.169.254", "127.0.0.1", "localhost"):
        with pytest.raises(Exception):
            _validate_outbound_mail_host(bad_host, 587)

    # 8. Read-only agent scope blocks MCP writes
    ro_res = client.post(
        "/api/device-agents",
        headers=_bearer(eng_token),
        json={"name": "ReadOnly Auditor", "client_type": "custom", "clearance_level": 1, "scopes": ["read"]},
    )
    assert ro_res.status_code == 201
    ro_key = ro_res.json()["api_key"]
    ro_write = client.post(
        "/mcp",
        headers=_bearer(ro_key),
        json={
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "post_node_stream_event",
                "arguments": {"node_id": open_node["id"], "content": "Should be denied"},
            },
        },
    ).json()
    assert ro_write["result"]["isError"] is True
    assert "write" in ro_write["result"]["structuredContent"]["error"]

    # 9. Key rotation & revocation immediately invalidate old tokens
    rot_res = client.post(f"/api/device-agents/{key_id}/rotate", headers=_bearer(eng_token))
    assert rot_res.status_code == 200
    rotated_key = rot_res.json()["api_key"]
    assert rotated_key != raw_key

    assert client.get("/api/workspace", headers=_bearer(raw_key)).status_code == 401
    assert client.get("/api/workspace", headers=_bearer(rotated_key)).status_code == 200

    rev_res = client.delete(f"/api/device-agents/{key_id}", headers=_bearer(eng_token))
    assert rev_res.status_code == 200
    assert rev_res.json()["revoked_at"] is not None
    assert client.get("/api/workspace", headers=_bearer(rotated_key)).status_code == 401


def test_stdio_mcp_bridge_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "stdio_bridge.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    reset_in_memory_state()

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("AUTH_SECRET_KEY", STRONG_TEST_SECRET)
    monkeypatch.setenv("SETTINGS_ENCRYPTION_KEY", "enc-key-stdio-bridge-tests-0123456789abcdef")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("ENABLE_SAMPLE_WORKSPACE", "false")
    monkeypatch.setenv("AUTO_CREATE_TABLES", "true")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3001,http://127.0.0.1:3001")
    get_settings.cache_clear()

    temp_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    temp_session_local = async_sessionmaker(
        bind=temp_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    monkeypatch.setattr(app_database, "engine", temp_engine)
    monkeypatch.setattr(app_database, "AsyncSessionLocal", temp_session_local)

    app = app_main.create_app()
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=1) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.1)
    else:
        server.should_exit = True
        raise AssertionError("Timed out starting uvicorn for stdio MCP bridge test")

    try:
        # Provision user + Codex agent over HTTP
        reg_req = urllib.request.Request(
            f"{base_url}/api/auth/register",
            data=json.dumps(
                {
                    "workspace_name": "BridgeCo",
                    "name": "Alice Bridge",
                    "email": "alice@bridge.co",
                    "password": STRONG_PW,
                    "template": "blank",
                }
            ).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(reg_req, timeout=5) as r:
            user_token = json.loads(r.read().decode("utf-8"))["access_token"]

        prov_req = urllib.request.Request(
            f"{base_url}/api/device-agents",
            data=json.dumps(
                {
                    "name": "Local Codex CLI",
                    "client_type": "codex",
                    "device_label": "CI Runner",
                    "clearance_level": 2,
                    "scopes": ["read", "write", "propose"],
                }
            ).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {user_token}",
            },
        )
        with urllib.request.urlopen(prov_req, timeout=5) as r:
            agent_key = json.loads(r.read().decode("utf-8"))["api_key"]

        # 1. --check flag verifies connection cleanly
        chk = subprocess.run(
            [sys.executable, str(MCP_BRIDGE_SCRIPT), "--check", "--url", base_url, "--token", agent_key],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert chk.returncode == 0, chk.stderr + chk.stdout
        chk_data = json.loads(chk.stdout)
        assert chk_data["ok"] is True
        assert chk_data["tools_count"] == 11
        assert chk_data["workspace"] == "BridgeCo"

        # 2. Full JSON-RPC stdio conversation (including notification with no response)
        stdin_msgs = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "get_workspace_overview", "arguments": {}},
                    }
                ),
            ]
        ) + "\n"
        stdio_res = subprocess.run(
            [sys.executable, str(MCP_BRIDGE_SCRIPT), "--url", f"{base_url}/api/mcp/rpc", "--token", agent_key],
            input=stdin_msgs,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert stdio_res.returncode == 0, stdio_res.stderr
        lines = [json.loads(line) for line in stdio_res.stdout.strip().splitlines() if line.strip()]
        assert len(lines) == 3  # notification produces no line
        assert lines[0]["id"] == 1 and lines[0]["result"]["serverInfo"]["name"] == "decisioncontext-mcp"
        assert lines[1]["id"] == 2 and len(lines[1]["result"]["tools"]) == 11
        assert lines[2]["id"] == 3 and lines[2]["result"]["structuredContent"]["workspace_name"] == "BridgeCo"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        asyncio.run(temp_engine.dispose())
        reset_in_memory_state()
        get_settings.cache_clear()


def test_agent_keys_cannot_bypass_human_approval_over_rest(device_client: tuple[TestClient, Path]):
    """Agents propose, people approve: the REST API must not be a way around the MCP rules."""
    client, _ = device_client
    reg = client.post(
        "/api/auth/register",
        json={"workspace_name": "Gate Co", "name": "Admin", "email": "gate@example.com",
              "password": STRONG_PW, "template": "blank"},
    )
    assert reg.status_code == 201, reg.text
    admin = _bearer(reg.json()["access_token"])
    client.cookies.clear()

    def make_key(name: str, scopes: list[str]) -> dict[str, str]:
        res = client.post("/api/device-agents", headers=admin,
                          json={"name": name, "clearance_level": 2, "scopes": scopes})
        assert res.status_code == 201, res.text
        return _bearer(res.json()["api_key"])

    def tool(headers: dict[str, str], name: str, args: dict) -> dict:
        res = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        result = res.json()["result"]
        assert result["isError"] is False, result
        return result["structuredContent"]

    agent = make_key("writer", ["read", "write", "propose"])
    reader = make_key("reader", ["read"])
    node = client.post("/api/nodes", headers=admin, json={"title": "Cache", "living_spec": "# Cache\n\nRedis.\n"}).json()
    node_url = f"/api/nodes/{node['id']}"

    # Living Spec: no direct edit; status updates still work.
    assert client.patch(node_url, headers=agent, json={"living_spec": "# Overwritten"}).status_code == 403
    assert client.get(node_url, headers=admin).json()["node"]["living_spec"].strip() == "# Cache\n\nRedis."
    assert client.patch(node_url, headers=agent, json={"status": "blocked"}).status_code == 200

    # Proposals: only people reject, steer or resolve them, and agents can read the reviewer's reason.
    prop = tool(agent, "propose_spec_update", {"node_id": node["id"], "proposed_spec": "# Cache\n\nMemcached.\n"})
    reject_url = f"/api/focus-feed/mutations/{prop['mutation_id']}/reject"
    event_url = f"/api/focus-feed/events/{prop['stream_event_id']}"
    assert client.post(reject_url, headers=agent, json={}).status_code == 403
    assert client.post(f"{event_url}/resolve", headers=agent).status_code == 403
    assert client.post(f"{event_url}/steer", headers=agent, json={"instruction": "x"}).status_code == 403
    assert client.post(reject_url, headers=admin, json={"review_note": "Need persistence"}).status_code == 200
    history = tool(agent, "get_decision_history", {"node_id": node["id"], "approval_status": "rejected"})
    assert history["decisions"][0]["review_note"] == "Need persistence"
    assert client.post(f"{node_url}/mutations/{prop['mutation_id']}/restore", headers=agent).status_code == 403

    # Task gates: agents cannot remove, avoid or delete them.
    gated = tool(agent, "create_execution_task", {"node_id": node["id"], "title": "Drop cache", "risk_level": "high"})
    task_url = f"/api/tasks/{gated['task_id']}"
    assert client.patch(task_url, headers=agent, json={"approval_required": False}).status_code == 403
    assert client.patch(task_url, headers=agent, json={"status": "done"}).status_code == 403
    assert client.delete(task_url, headers=agent).status_code == 403
    rest_high = client.post(f"{node_url}/tasks", headers=agent, json={"title": "Risky", "risk_level": "high"})
    assert rest_high.status_code == 201 and rest_high.json()["approval_required"] is True
    low = client.post(f"{node_url}/tasks", headers=agent, json={"title": "Safe"}).json()
    assert client.patch(f"/api/tasks/{low['id']}", headers=agent, json={"status": "done"}).status_code == 200

    # A read-only key can read and query, but not write.
    assert client.get(node_url, headers=reader).status_code == 200
    assert client.post("/api/query", headers=reader, json={"query": "cache"}).status_code == 200
    assert client.post(f"{node_url}/tasks", headers=reader, json={"title": "nope"}).status_code == 403
    assert client.patch(node_url, headers=reader, json={"status": "done"}).status_code == 403
