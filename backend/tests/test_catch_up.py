"""Catch-up brief: what changed on a WorkNode since a participant last looked."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.core.rate_limit import reset_in_memory_state
import app.database as app_database
import app.main as app_main

STRONG_TEST_SECRET = "prod-grade-random-secret-key-for-catch-up-tests-0123456789"
STRONG_PW = "SecurePass123!"


@pytest.fixture()
def cu_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "catch_up.db"
    reset_in_memory_state()
    for key, val in {
        "APP_ENV": "production",
        "DATABASE_URL": f"sqlite+aiosqlite:///{db_file}",
        "AUTH_SECRET_KEY": STRONG_TEST_SECRET,
        "SETTINGS_ENCRYPTION_KEY": "enc-key-catch-up-tests-0123456789abcdef",
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "ENABLE_SAMPLE_WORKSPACE": "false",
        "ALLOW_SERVER_CREDENTIAL_FALLBACK": "false",
        "AUTO_CREATE_TABLES": "true",
        "COOKIE_SECURE": "false",
        "CORS_ORIGINS": "http://localhost:3001",
        "OPENROUTER_API_KEY": "",
    }.items():
        monkeypatch.setenv(key, val)
    get_settings.cache_clear()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(app_database, "engine", engine)
    monkeypatch.setattr(
        app_database,
        "AsyncSessionLocal",
        async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False),
    )
    with TestClient(app_main.create_app()) as client:
        yield client
    asyncio.run(engine.dispose())
    reset_in_memory_state()
    get_settings.cache_clear()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _setup(client: TestClient):
    reg = client.post(
        "/api/auth/register",
        json={"workspace_name": "CatchCorp", "name": "Paula Product", "email": "paula@catch.io",
              "password": STRONG_PW, "template": "blank"},
    )
    assert reg.status_code == 201, reg.text
    po_tok = reg.json()["access_token"]

    def invite(email: str, name: str, role: str, clearance: int):
        inv = client.post("/api/auth/invites", headers=_bearer(po_tok),
                          json={"email": email, "role": role, "clearance_level": clearance, "scopes": ["engineering"]}).json()
        acc = client.post("/api/auth/accept-invite",
                          json={"token": inv["token"], "name": name, "email": email, "password": STRONG_PW}).json()
        return acc["access_token"], acc["actor"]

    eng_tok, eng = invite("erin@catch.io", "Erin Engineer", "member", 3)
    con_tok, _con = invite("cory@catch.io", "Cory Contractor", "contractor", 1)

    node = client.post(
        "/api/nodes",
        headers=_bearer(eng_tok),
        json={"title": "Checkout Revamp", "living_spec": "# Checkout Revamp\n\n## Decisions & Updates\n- Keep guest checkout\n",
              "access_policy": {"min_clearance": 2}},
    )
    assert node.status_code == 201, node.text
    return po_tok, eng_tok, eng, con_tok, node.json()["id"]


def _badge(client: TestClient, tok: str, node_id: str) -> int:
    nodes = client.get("/api/workspace", headers=_bearer(tok)).json()["work_nodes"]
    return next(n for n in nodes if n["id"] == node_id)["changes_since_view"]


def test_catch_up_brief_lifecycle(cu_client: TestClient):
    client = cu_client
    po_tok, eng_tok, eng, con_tok, node_id = _setup(client)

    # First open: the PO starts fresh and is marked as caught up
    first = client.get(f"/api/nodes/{node_id}/catch-up", headers=_bearer(po_tok))
    assert first.status_code == 200, first.text
    assert first.json()["first_visit"] is True
    assert _badge(client, po_tok, node_id) == 0

    # While the PO is away, the engineer works on the node
    msg = client.post(
        f"/api/nodes/{node_id}/stream",
        headers=_bearer(eng_tok),
        json={"content": "Decision: we must require 3DS for every card payment over $500", "trigger_agents": True},
    )
    assert msg.status_code == 201, msg.text
    client.post(f"/api/nodes/{node_id}/stream", headers=_bearer(eng_tok),
                json={"content": "@paula can you confirm the $500 threshold with finance?", "trigger_agents": False})
    gate = client.post(
        f"/api/nodes/{node_id}/tasks",
        headers=_bearer(eng_tok),
        json={"title": "Enable 3DS in production", "approval_required": True, "risk_level": "high"},
    )
    assert gate.status_code == 201, gate.text

    # Badge counts others' activity only
    assert _badge(client, po_tok, node_id) >= 2
    assert client.get(f"/api/nodes/{node_id}/catch-up", headers=_bearer(eng_tok)).json()["discussion_count"] == 0

    # PO's brief: what changed and what needs them, without opening the stream
    brief = client.get(f"/api/nodes/{node_id}/catch-up", headers=_bearer(po_tok)).json()
    assert brief["first_visit"] is False
    kinds = {i["kind"] for i in brief["needs_you"]}
    assert {"approval", "task_gate", "mention"}.issubset(kinds), brief["needs_you"]
    assert brief["discussion_count"] == 2
    assert brief["discussion_people"] == ["Erin Engineer"]
    assert "need you" in brief["headline"] or "needs you" in brief["headline"]
    assert "(s)" not in brief["headline"]

    # What is being approved comes with the item, so nobody has to approve blind
    approval = next(i for i in brief["needs_you"] if i["kind"] == "approval")
    assert approval["diff_unified"].strip()

    # PO approves the spec proposal, then the engineer catches up on it
    spec_mut = next(i for i in brief["needs_you"]
                    if i["kind"] == "approval" and not i["title"].startswith("Add task"))
    assert client.post(f"/api/focus-feed/mutations/{spec_mut['ref_id']}/approve", headers=_bearer(po_tok)).status_code == 200
    eng_brief = client.get(f"/api/nodes/{node_id}/catch-up", headers=_bearer(eng_tok)).json()
    assert eng_brief["spec_change"]["to_version"] > eng_brief["spec_change"]["from_version"]
    assert "3DS" in eng_brief["spec_change"]["diff_unified"]
    assert len(eng_brief["decisions"]) == 1

    # Opening again: nothing new, badge cleared
    again = client.get(f"/api/nodes/{node_id}/catch-up", headers=_bearer(po_tok)).json()
    assert again["total_changes"] == 0 and again["discussion_count"] == 0
    assert _badge(client, po_tok, node_id) == 0
    # Things that still need the PO stay listed until they act
    assert any(i["kind"] == "task_gate" for i in again["needs_you"])

    # Explicit "since" lets a brief cover a longer window without moving the marker
    window = client.get(f"/api/nodes/{node_id}/catch-up", headers=_bearer(po_tok),
                        params={"since": first.json()["generated_at"], "mark_seen": "false"}).json()
    assert window["discussion_count"] == 2

    # AI summary is optional; with no LLM key it falls back to the headline (no call)
    summ = client.post(f"/api/nodes/{node_id}/catch-up/summary", headers=_bearer(po_tok),
                       json={"since": first.json()["generated_at"]})
    assert summ.status_code == 200 and summ.json()["used_llm"] is False
    assert summ.json()["summary"] == window["headline"]

    # The decision is findable by what was decided, only by people who can open the node
    def find(tok: str, q: str) -> list[dict]:
        res = client.get("/api/search/decisions", headers=_bearer(tok), params={"q": q})
        assert res.status_code == 200, res.text
        return res.json()

    hits = find(eng_tok, "3ds card")
    assert [h["work_node_id"] for h in hits] == [node_id]
    assert hits[0]["approval_status"] == "approved" and hits[0]["reviewed_by_name"] == "Paula Product"
    assert find(eng_tok, "3ds zebra") == [] and find(eng_tok, "%%") == []
    assert find(con_tok, "3ds card") == []

    # Mark-seen endpoint and access control
    assert client.post(f"/api/nodes/{node_id}/seen", headers=_bearer(eng_tok)).status_code == 204
    assert client.get(f"/api/nodes/{node_id}/catch-up", headers=_bearer(con_tok)).status_code == 403


def test_alembic_0004_node_views_upgrade_and_downgrade(tmp_path: Path):
    mig_db = tmp_path / "alembic_0004.db"
    backend_root = Path(__file__).resolve().parent.parent
    env = dict(__import__("os").environ)
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{mig_db}"

    def alembic(*args: str) -> None:
        res = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=str(backend_root), env=env,
                             capture_output=True, text=True, timeout=30)
        assert res.returncode == 0, res.stderr + res.stdout

    def tables() -> set[str]:
        con = sqlite3.connect(mig_db)
        try:
            return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            con.close()

    alembic("upgrade", "head")
    assert "node_views" in tables()
    alembic("downgrade", "0003_meetings_and_chat")
    assert "node_views" not in tables() and "chat_channels" in tables()
    alembic("upgrade", "head")
    assert "node_views" in tables()


def test_workspace_load_query_count_does_not_grow_with_size(cu_client: TestClient):
    """The workspace, node list and channel list must not run queries per node or per channel."""
    from sqlalchemy import event

    reg = cu_client.post("/api/auth/register", json={
        "workspace_name": "Big Co", "name": "Admin", "email": "big@example.com",
        "password": STRONG_PW, "template": "blank"})
    assert reg.status_code == 201, reg.text
    admin = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    cu_client.cookies.clear()

    def add(count: int) -> str:
        node_id = ""
        for i in range(count):
            node_id = cu_client.post("/api/nodes", headers=admin, json={"title": f"N{i}"}).json()["id"]
            res = cu_client.post("/api/chat/channels", headers=admin, json={
                "kind": "public", "name": f"c{i}", "member_ids": [], "linked_work_node_id": node_id})
            assert res.status_code in (200, 201), res.text
        return node_id

    def queries(path: str) -> int:
        seen: list[str] = []
        hook = lambda conn, cur, stmt, *rest: seen.append(stmt)  # noqa: E731
        engine = app_database.engine.sync_engine
        event.listen(engine, "before_cursor_execute", hook)
        try:
            assert cu_client.get(path, headers=admin).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", hook)
        return len(seen)

    paths = ["/api/workspace", "/api/nodes", "/api/chat/channels", "/api/focus-feed"]
    add(2)
    small = {p: queries(p) for p in paths}
    node_id = add(10)
    assert {p: queries(p) for p in paths} == small

    # Counts stay right, and the single-node endpoint agrees with the full list.
    for body in ({"title": "open"}, {"title": "gate", "approval_required": True}):
        assert cu_client.post(f"/api/nodes/{node_id}/tasks", headers=admin, json=body).status_code == 201
    live = cu_client.get(f"/api/nodes/{node_id}/live", headers=admin).json()
    assert live["node"]["open_tasks_count"] == 2
    assert live["node"]["awaiting_approval_tasks_count"] == 1
    assert {t["title"] for t in live["tasks"]} == {"open", "gate"}
    feed = cu_client.get("/api/focus-feed", headers=admin).json()["items"]
    assert live["focus_items"] == [i for i in feed if i["work_node_id"] == node_id]
    assert len(live["focus_items"]) == 1
    listed = {n["id"]: n for n in cu_client.get("/api/workspace", headers=admin).json()["work_nodes"]}
    assert listed[node_id] == live["node"]
