from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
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

STRONG_TEST_SECRET = "prod-grade-random-secret-key-for-meetings-chat-tests-0123456"
STRONG_PW = "SecurePass123!"


@pytest.fixture()
def mc_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "meetings_chat.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    reset_in_memory_state()

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("AUTH_SECRET_KEY", STRONG_TEST_SECRET)
    monkeypatch.setenv("SETTINGS_ENCRYPTION_KEY", "enc-key-meetings-chat-tests-0123456789abc")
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


def _setup_workspace(client: TestClient):
    reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "SyncCorp",
            "name": "Maya Founder",
            "email": "maya@synccorp.io",
            "password": STRONG_PW,
            "template": "blank",
        },
    )
    assert reg.status_code == 201, reg.text
    admin_token = reg.json()["access_token"]
    admin_id = reg.json()["actor"]["id"]

    inv_eng = client.post(
        "/api/auth/invites",
        headers=_bearer(admin_token),
        json={
            "email": "devon@synccorp.io",
            "role": "member",
            "clearance_level": 2,
            "scopes": ["engineering"],
        },
    ).json()
    acc_eng = client.post(
        "/api/auth/accept-invite",
        json={
            "token": inv_eng["token"],
            "name": "Devon Engineer",
            "email": "devon@synccorp.io",
            "password": STRONG_PW,
        },
    ).json()

    inv_con = client.post(
        "/api/auth/invites",
        headers=_bearer(admin_token),
        json={
            "email": "sam@synccorp.io",
            "role": "contractor",
            "clearance_level": 1,
            "scopes": ["public"],
        },
    ).json()
    acc_con = client.post(
        "/api/auth/accept-invite",
        json={
            "token": inv_con["token"],
            "name": "Sam Contractor",
            "email": "sam@synccorp.io",
            "password": STRONG_PW,
        },
    ).json()

    return (
        admin_token,
        admin_id,
        acc_eng["access_token"],
        acc_eng["actor"]["id"],
        acc_con["access_token"],
        acc_con["actor"]["id"],
    )


def test_alembic_0003_meetings_and_chat_upgrade_and_downgrade(tmp_path: Path):
    mig_db = tmp_path / "alembic_0003.db"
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
    cols = {row[1]: row for row in con.execute("PRAGMA table_info(live_room_sessions)").fetchall()}
    con.close()

    assert {"chat_channels", "chat_channel_members", "chat_messages", "scheduled_meetings"}.issubset(tables)
    assert "chat_channel_id" in cols and "meeting_id" in cols
    assert cols["work_node_id"][3] == 0  # nullable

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
    tables_down = {row[0] for row in con2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    con2.close()
    assert "chat_channels" not in tables_down
    assert "scheduled_meetings" not in tables_down

    up2 = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert up2.returncode == 0, up2.stderr + up2.stdout


def test_chat_dms_channels_threads_reactions_promote_huddle_and_ws(mc_client):
    client, _ = mc_client
    admin_tok, admin_id, eng_tok, eng_id, con_tok, _con_id = _setup_workspace(client)

    # 1. Auto-seeded #general channel
    chans = client.get("/api/chat/channels", headers=_bearer(admin_tok))
    assert chans.status_code == 200
    general_id = chans.json()[0]["id"]
    assert chans.json()[0]["name"] == "general"

    # 2. Idempotent 1:1 DM creation between Maya and Devon
    dm1 = client.post(
        "/api/chat/channels",
        headers=_bearer(admin_tok),
        json={"kind": "dm", "member_ids": [eng_id]},
    )
    assert dm1.status_code == 201, dm1.text
    dm_id = dm1.json()["id"]

    dm2 = client.post(
        "/api/chat/channels",
        headers=_bearer(eng_tok),
        json={"kind": "dm", "member_ids": [admin_id]},
    )
    assert dm2.json()["id"] == dm_id

    # 3. Contractor (3rd party) Zero-Trust DM isolation
    assert client.get(f"/api/chat/channels/{dm_id}/messages", headers=_bearer(con_tok)).status_code == 403
    assert client.post(f"/api/chat/channels/{dm_id}/read", headers=_bearer(con_tok)).status_code == 403
    assert client.post(f"/api/chat/channels/{dm_id}/huddle", headers=_bearer(con_tok)).status_code == 403
    con_channels = client.get("/api/chat/channels", headers=_bearer(con_tok)).json()
    assert dm_id not in [c["id"] for c in con_channels]

    # 4. WebSocket Zero-Trust DM & typing frame isolation + presence
    t_eng = client.post("/api/auth/ws-ticket", headers=_bearer(eng_tok), json={"scope": "workspace"}).json()["ticket"]
    t_con = client.post("/api/auth/ws-ticket", headers=_bearer(con_tok), json={"scope": "workspace"}).json()["ticket"]
    t_adm = client.post("/api/auth/ws-ticket", headers=_bearer(admin_tok), json={"scope": "workspace"}).json()["ticket"]

    with client.websocket_connect(f"/ws/workspace?ticket={t_eng}") as ws_eng:
        hello_eng = ws_eng.receive_json()
        assert hello_eng["type"] == "connected"
        with client.websocket_connect(f"/ws/workspace?ticket={t_con}") as ws_con:
            assert ws_con.receive_json()["type"] == "connected"
            with client.websocket_connect(f"/ws/workspace?ticket={t_adm}") as ws_adm:
                assert ws_adm.receive_json()["type"] == "connected"
                ws_adm.send_json({"type": "chat.typing", "channel_id": dm_id, "is_typing": True})

                # Post a DM message while WS sockets connected
                m1 = client.post(
                    f"/api/chat/channels/{dm_id}/messages",
                    headers=_bearer(admin_tok),
                    json={"body": "Need to audit Redis failover latencies today."},
                )
                assert m1.status_code == 201
                m1_id = m1.json()["id"]

                # Engineer receives DM typing + DM chat.message; Contractor must NOT receive private DM typing/message
                eng_events = []
                for _ in range(8):
                    ev = ws_eng.receive_json()
                    eng_events.append(ev)
                    if ev["type"] == "chat.message" and ev.get("payload", {}).get("message_id") == m1_id:
                        break
                assert any(e["type"] == "chat.typing" and e["payload"]["channel_id"] == dm_id for e in eng_events)
                assert any(e["type"] == "chat.message" and e["payload"]["message_id"] == m1_id for e in eng_events)

                # Drain Contractor queue briefly using ping sentinel to prove DM frames never arrived
                ws_con.send_text("ping")
                con_events = []
                for _ in range(6):
                    frame = ws_con.receive_text()
                    if frame == "pong":
                        break
                    con_events.append(frame)
                assert not any(dm_id in f or m1_id in f for f in con_events)

    # 5. Unread count & mark read
    eng_chans = client.get("/api/chat/channels", headers=_bearer(eng_tok)).json()
    dm_entry = next(c for c in eng_chans if c["id"] == dm_id)
    assert dm_entry["unread_count"] == 1
    assert client.post(f"/api/chat/channels/{dm_id}/read", headers=_bearer(eng_tok)).status_code == 200
    eng_chans2 = client.get("/api/chat/channels", headers=_bearer(eng_tok)).json()
    assert next(c for c in eng_chans2 if c["id"] == dm_id)["unread_count"] == 0

    # 6. Thread reply, emoji reaction toggle, edit, and soft delete
    rep = client.post(
        f"/api/chat/channels/{dm_id}/messages",
        headers=_bearer(eng_tok),
        json={"body": "I reproduced a 140ms spike under load.", "parent_message_id": m1_id},
    )
    assert rep.status_code == 201
    top_msgs = client.get(f"/api/chat/channels/{dm_id}/messages", headers=_bearer(eng_tok)).json()
    assert top_msgs[0]["reply_count"] == 1
    thread = client.get(
        f"/api/chat/channels/{dm_id}/messages?parent_message_id={m1_id}",
        headers=_bearer(eng_tok),
    ).json()
    assert len(thread) == 1

    rx = client.post(
        f"/api/chat/messages/{m1_id}/reactions",
        headers=_bearer(eng_tok),
        json={"emoji": "🔥"},
    )
    assert rx.status_code == 200 and eng_id in rx.json()["reactions"]["🔥"]
    rx2 = client.post(
        f"/api/chat/messages/{m1_id}/reactions",
        headers=_bearer(eng_tok),
        json={"emoji": "🔥"},
    )
    assert "🔥" not in rx2.json()["reactions"]

    # Non-author cannot edit; author can edit & delete
    assert (
        client.patch(
            f"/api/chat/messages/{m1_id}",
            headers=_bearer(eng_tok),
            json={"body": "Tampered"},
        ).status_code
        == 403
    )
    edited = client.patch(
        f"/api/chat/messages/{m1_id}",
        headers=_bearer(admin_tok),
        json={"body": "Audit Redis failover & sentinel quorum latencies today."},
    )
    assert edited.status_code == 200 and edited.json()["edited_at"] is not None

    # 7. Promote DM message + thread to WorkNode (Zero-Trust explicit_allow to DM participants) & promote to Task
    prom_node = client.post(
        f"/api/chat/messages/{m1_id}/promote",
        headers=_bearer(eng_tok),
        json={"mode": "work_node", "title": "Redis Sentinel Failover Audit", "node_type": "incident"},
    )
    assert prom_node.status_code == 200, prom_node.text
    promoted_wn_id = prom_node.json()["work_node"]["id"]
    assert client.get(f"/api/nodes/{promoted_wn_id}", headers=_bearer(eng_tok)).status_code == 200
    assert client.get(f"/api/nodes/{promoted_wn_id}", headers=_bearer(con_tok)).status_code == 403

    # Contractor cannot promote another user's private DM message
    assert (
        client.post(
            f"/api/chat/messages/{m1_id}/promote",
            headers=_bearer(con_tok),
            json={"mode": "work_node"},
        ).status_code
        == 403
    )

    prom_task = client.post(
        f"/api/chat/messages/{rep.json()['id']}/promote",
        headers=_bearer(admin_tok),
        json={"mode": "task", "title": "Capture Sentinel p99 traces", "target_work_node_id": promoted_wn_id},
    )
    assert prom_task.status_code == 200 and prom_task.json()["task"]["work_node_id"] == promoted_wn_id

    # 8. 1-click Huddle on a standalone group channel (work_node_id=None) -> transcript -> end_live_room posts chat recap
    grp = client.post(
        "/api/chat/channels",
        headers=_bearer(admin_tok),
        json={"kind": "group", "name": "Ops Triage", "member_ids": [eng_id]},
    ).json()
    huddle = client.post(f"/api/chat/channels/{grp['id']}/huddle", headers=_bearer(admin_tok))
    assert huddle.status_code == 200, huddle.text
    room = huddle.json()
    assert room["work_node_id"] is None and room["chat_channel_id"] == grp["id"]

    # Call connection for a node-less huddle: members get a room ticket and can join
    # the signaling socket; an outsider is refused (regression: ws-ticket required a node).
    for tok in (admin_tok, eng_tok):
        t = client.post("/api/auth/ws-ticket", headers=_bearer(tok), json={"scope": f"room:{room['id']}"})
        assert t.status_code == 200, t.text
        with client.websocket_connect(f"/ws/room/{room['id']}?ticket={t.json()['ticket']}") as rws:
            assert rws.receive_json()["type"] == "room.peers"
        mt = client.post(f"/api/live-rooms/{room['id']}/media-token", headers=_bearer(tok))
        assert mt.status_code == 200 and mt.json()["provider"] == "mesh"
    outsider = client.post("/api/auth/ws-ticket", headers=_bearer(con_tok), json={"scope": f"room:{room['id']}"})
    assert outsider.status_code == 403

    tr = client.post(
        f"/api/live-rooms/{room['id']}/transcript",
        headers=_bearer(eng_tok),
        json={"text": "Decision: Pin sentinel quorum to 3 nodes across AZs."},
    )
    assert tr.status_code == 200 and len(tr.json()["added_canvas_notes"]) == 1

    end_res = client.post(f"/api/live-rooms/{room['id']}/end", headers=_bearer(admin_tok))
    assert end_res.status_code == 200
    grp_msgs = client.get(f"/api/chat/channels/{grp['id']}/messages", headers=_bearer(eng_tok)).json()
    assert any("Call ended" in m["body"] for m in grp_msgs)

    # 9. @guardrail mention in #general generates grounded reply respecting caller RBAC
    q_msg = client.post(
        f"/api/chat/channels/{general_id}/messages",
        headers=_bearer(admin_tok),
        json={"body": "@guardrail summarize Redis Sentinel Failover Audit"},
    )
    assert q_msg.status_code == 201
    gen_msgs = client.get(f"/api/chat/channels/{general_id}/messages", headers=_bearer(admin_tok)).json()
    assert len(gen_msgs) >= 2

    # Soft delete redacts body cleanly
    del_res = client.delete(f"/api/chat/messages/{m1_id}", headers=_bearer(admin_tok))
    assert del_res.status_code == 200 and del_res.json()["body"] == "" and del_res.json()["deleted_at"] is not None


def test_meetings_scheduling_conflicts_availability_rsvp_ics_and_join(mc_client):
    client, _ = mc_client
    admin_tok, _admin_id, eng_tok, eng_id, con_tok, _con_id = _setup_workspace(client)

    node = client.post(
        "/api/nodes",
        headers=_bearer(admin_tok),
        json={
            "title": "Q4 Launch Coordination",
            "node_type": "project",
            "access_policy": {"min_clearance": 1, "required_scopes": ["engineering"]},
        },
    ).json()

    day = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
        hour=14, minute=0, second=0, microsecond=0
    )
    day_str = day.strftime("%Y-%m-%d")

    # 1. Create private standalone meeting between Maya and Devon
    m1 = client.post(
        "/api/meetings",
        headers=_bearer(admin_tok),
        json={
            "title": "Architecture Sync",
            "agenda": "Finalize storage failover SLA",
            "starts_at": day.isoformat(),
            "ends_at": (day + timedelta(hours=1)).isoformat(),
            "recurrence_rule": "weekly",
            "attendee_ids": [eng_id],
        },
    )
    assert m1.status_code == 201, m1.text
    m1_id = m1.json()["id"]

    # Zero-Trust privacy: Sam (contractor not invited to standalone meeting) cannot view/RSVP/join/ICS
    assert client.get(f"/api/meetings/{m1_id}", headers=_bearer(con_tok)).status_code == 403
    assert client.post(f"/api/meetings/{m1_id}/rsvp", headers=_bearer(con_tok), json={"rsvp": "accepted"}).status_code == 403
    assert client.post(f"/api/meetings/{m1_id}/join", headers=_bearer(con_tok)).status_code == 403
    assert client.get(f"/api/meetings/{m1_id}/ics", headers=_bearer(con_tok)).status_code == 403
    assert client.get("/api/meetings", headers=_bearer(con_tok)).json() == []

    # 2. Availability slot finder reports 14:00-15:00 busy and excludes overlapping 60m slots
    avail = client.get(
        f"/api/meetings/availability?participant_ids={eng_id}&date={day_str}&duration_minutes=60",
        headers=_bearer(admin_tok),
    )
    assert avail.status_code == 200, avail.text
    avail_json = avail.json()
    assert len(avail_json["busy_intervals"]) == 1
    free_starts = [s["starts_at"] for s in avail_json["free_slots"]]
    assert not any("T14:00:00" in s for s in free_starts)
    assert any("T10:00:00" in s for s in free_starts)

    # 3. Scheduling overlapping WorkNode-linked meeting triggers has_conflict
    m2 = client.post(
        "/api/meetings",
        headers=_bearer(eng_tok),
        json={
            "title": "Q4 Launch Triage",
            "starts_at": (day + timedelta(minutes=30)).isoformat(),
            "ends_at": (day + timedelta(minutes=90)).isoformat(),
            "work_node_id": node["id"],
            "attendee_ids": [],
        },
    )
    assert m2.status_code == 201
    m2_id = m2.json()["id"]

    listed = client.get("/api/meetings", headers=_bearer(eng_tok)).json()
    by_id = {m["id"]: m for m in listed}
    assert by_id[m1_id]["has_conflict"] is True and m2_id in by_id[m1_id]["conflicting_meeting_ids"]
    assert by_id[m2_id]["has_conflict"] is True

    # 4. RSVP & RFC 5545 .ics export
    rsvp_res = client.post(
        f"/api/meetings/{m1_id}/rsvp",
        headers=_bearer(eng_tok),
        json={"rsvp": "accepted"},
    )
    assert rsvp_res.status_code == 200
    assert next(a for a in rsvp_res.json()["attendees"] if a["participant_id"] == eng_id)["rsvp"] == "accepted"

    ics_res = client.get(f"/api/meetings/{m1_id}/ics", headers=_bearer(eng_tok))
    assert ics_res.status_code == 200
    assert "text/calendar" in ics_res.headers["content-type"]
    assert "BEGIN:VCALENDAR" in ics_res.text
    assert "RRULE:FREQ=WEEKLY" in ics_res.text
    assert "PARTSTAT=ACCEPTED" in ics_res.text
    assert "SUMMARY:Architecture Sync" in ics_res.text

    # 5. 1-click Join Live Room -> sets meeting status="live" -> end_live_room marks completed
    join_res = client.post(f"/api/meetings/{m1_id}/join", headers=_bearer(eng_tok))
    assert join_res.status_code == 200, join_res.text
    room = join_res.json()
    assert room["meeting_id"] == m1_id and room["status"] == "active"

    mtg_live = client.get(f"/api/meetings/{m1_id}", headers=_bearer(admin_tok)).json()
    assert mtg_live["status"] == "live" and mtg_live["live_room_id"] == room["id"]

    assert client.post(f"/api/live-rooms/{room['id']}/end", headers=_bearer(admin_tok)).status_code == 200
    mtg_done = client.get(f"/api/meetings/{m1_id}", headers=_bearer(admin_tok)).json()
    assert mtg_done["status"] == "scheduled"  # weekly: only this occurrence is over

    # 6. Human-only safety guard blocks ctx_agt_ device agent tokens from deleting scheduled meetings
    dev = client.post(
        "/api/device-agents",
        headers=_bearer(admin_tok),
        json={"name": "Meeting Bot", "client_type": "claude_code", "clearance_level": 2},
    ).json()
    assert client.delete(f"/api/meetings/{m1_id}", headers=_bearer(dev["api_key"])).status_code == 403
    assert client.delete(f"/api/meetings/{m1_id}", headers=_bearer(admin_tok)).status_code == 200


def test_someone_who_joins_is_announced_to_open_pages(mc_client):
    """Otherwise their messages show as "System" until everyone reloads."""
    client, _ = mc_client

    def account(name: str) -> dict:
        r = client.post("/api/auth/register", json={
            "workspace_name": f"{name} Co", "name": name, "email": f"{name.lower()}@join.example.com",
            "password": "a-long-password-123"})
        assert r.status_code == 201, r.text
        client.cookies.clear()
        return r.json()

    def ticket(token: str) -> str:
        return client.post("/api/auth/ws-ticket", headers=_bearer(token), json={"scope": "workspace"}).json()["ticket"]

    owner, outsider = account("Joanna")["access_token"], account("Outsider")["access_token"]
    invite = client.post("/api/auth/invites", headers=_bearer(owner),
                         json={"email": "kim@join.example.com", "role": "member", "clearance_level": 2}).json()
    def new_agent(token: str) -> None:
        r = client.post("/api/device-agents", headers=_bearer(token),
                        json={"name": "Laptop", "client_type": "claude_code", "clearance_level": 1, "scopes": ["read"]})
        assert r.status_code == 201, r.text

    def next_joined(ws) -> str:
        while (event := ws.receive_json())["type"] != "participant.joined":
            pass
        return event["payload"]["participant_id"]

    def names(token: str) -> dict[str, str]:
        return {p["id"]: p["name"] for p in client.get("/api/participants", headers=_bearer(token)).json()}

    # One connection at a time: closing one while another is open can hang the test client on SQLite.
    with client.websocket_connect(f"/ws/workspace?ticket={ticket(owner)}") as page:
        joined = client.post("/api/auth/accept-invite", json={
            "token": invite["token"], "name": "Kim", "email": "kim@join.example.com", "password": "a-long-password-123"})
        assert joined.status_code == 201, joined.text
        client.cookies.clear()
        new_agent(owner)
        assert [names(owner)[next_joined(page)] for _ in range(2)] == ["Kim", "Laptop"]

    with client.websocket_connect(f"/ws/workspace?ticket={ticket(outsider)}") as other:
        new_agent(owner)
        new_agent(outsider)
        assert next_joined(other) in names(outsider)  # the other company's agent, added first, is not announced
