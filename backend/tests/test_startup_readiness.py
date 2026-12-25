from __future__ import annotations

import asyncio
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.llm_provider import openrouter_client
from app.config import Settings, get_settings, validate_startup_config
from app.core.auth import decode_access_token
from app.core.crypto import ENCRYPTED_PREFIX
from app.core.rate_limit import reset_in_memory_state
import app.database as app_database
import app.main as app_main

STRONG_TEST_SECRET = "prod-grade-random-secret-key-for-decisioncontext-testing-9876543210"
STRONG_PW = "SecurePass123!"
BRIDGE_SECRET = "bridge-secret-value-xyz987"


@pytest.fixture()
def prod_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "prod_readiness.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    reset_in_memory_state()

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("AUTH_SECRET_KEY", STRONG_TEST_SECRET)
    monkeypatch.setenv("SETTINGS_ENCRYPTION_KEY", "enc-master-key-for-readiness-test-0123456789")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("ENABLE_SAMPLE_WORKSPACE", "false")
    monkeypatch.setenv("ALLOW_SERVER_CREDENTIAL_FALLBACK", "false")
    monkeypatch.setenv("AUTO_CREATE_TABLES", "true")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3001,http://127.0.0.1:3001")
    monkeypatch.setenv("BRIDGE_WEBHOOK_SECRET", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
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
        yield client, db_file, upload_dir

    asyncio.run(temp_engine.dispose())
    reset_in_memory_state()
    get_settings.cache_clear()


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_startup_validation_and_alembic_migrations(tmp_path: Path):
    # 1. Missing or weak AUTH_SECRET_KEY must refuse startup
    with pytest.raises(RuntimeError):
        validate_startup_config(Settings(auth_secret_key=""))
    with pytest.raises(RuntimeError):
        validate_startup_config(Settings(auth_secret_key="decisioncontext-dev-secret-change-in-prod"))
    with pytest.raises(RuntimeError):
        validate_startup_config(Settings(auth_secret_key="short-secret"))
    # The key in docker-compose.dev.yml is public: fine for the local demo, never in production.
    compose = (Path(__file__).parents[2] / "docker-compose.dev.yml").read_text()
    published = re.search(r"AUTH_SECRET_KEY:-([^}]+)}", compose).group(1)
    with pytest.raises(RuntimeError, match="published"):
        validate_startup_config(Settings(auth_secret_key=published, app_env="production"))
    validate_startup_config(Settings(auth_secret_key=published, app_env="development", enable_sample_workspace=True))

    # 2. Wildcard CORS must refuse startup
    with pytest.raises(RuntimeError):
        validate_startup_config(
            Settings(auth_secret_key=STRONG_TEST_SECRET, cors_origins="http://localhost:3001,*")
        )

    # 2b. The unauthenticated sample workspace must refuse startup in production
    with pytest.raises(RuntimeError):
        validate_startup_config(
            Settings(auth_secret_key=STRONG_TEST_SECRET, app_env="production", enable_sample_workspace=True)
        )
    validate_startup_config(
        Settings(auth_secret_key=STRONG_TEST_SECRET, app_env="development", enable_sample_workspace=True)
    )

    # 3. S3 backend without bucket must refuse startup
    with pytest.raises(RuntimeError):
        validate_startup_config(
            Settings(auth_secret_key=STRONG_TEST_SECRET, storage_backend="s3", s3_bucket="")
        )

    # 4. Lifespan fails startup cleanly with empty AUTH_SECRET_KEY
    bad_settings_app = app_main.create_app()
    orig_env = dict(__import__("os").environ)
    try:
        __import__("os").environ["AUTH_SECRET_KEY"] = ""
        get_settings.cache_clear()
        with pytest.raises(RuntimeError):
            with TestClient(bad_settings_app):
                pass
    finally:
        __import__("os").environ.clear()
        __import__("os").environ.update(orig_env)
        get_settings.cache_clear()

    # 5. Alembic upgrade head creates full schema on clean DB
    mig_db = tmp_path / "alembic_test.db"
    backend_root = Path(__file__).resolve().parent.parent
    env = dict(__import__("os").environ)
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{mig_db}"
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    con = sqlite3.connect(mig_db)
    tables = {
        row[0]
        for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    con.close()
    assert {
        "workspaces",
        "participants",
        "workspace_invites",
        "refresh_sessions",
        "work_nodes",
        "node_edges",
        "stream_events",
        "execution_tasks",
        "attachments",
        "live_room_sessions",
        "state_mutation_logs",
        "external_bridge_messages",
        "alembic_version",
    }.issubset(tables)


def test_production_defaults_security_cookies_encryption_and_rate_limits(
    prod_client, monkeypatch: pytest.MonkeyPatch
):
    client, db_file, upload_dir = prod_client

    # 1. Sample workspace disabled by default + no unauthenticated access + CORS enforcement
    cfg = client.get("/api/auth/config").json()
    assert cfg["sample_workspace_enabled"] is False
    assert cfg["min_password_length"] == 12

    assert client.post("/api/auth/sample-session").status_code == 403
    assert client.get("/api/workspace").status_code == 401
    assert client.get("/api/workspace", headers={"X-Actor-Id": "user-maya"}).status_code == 401
    assert client.get("/api/mcp/tools").status_code == 401

    cors_denied = client.get(
        "/api/auth/config",
        headers={"Origin": "https://evil.example.com"},
    )
    assert "access-control-allow-origin" not in {k.lower() for k in cors_denied.headers.keys()}
    cors_allowed = client.get(
        "/api/auth/config",
        headers={"Origin": "http://localhost:3001"},
    )
    assert cors_allowed.headers.get("access-control-allow-origin") == "http://localhost:3001"

    # Security & Observability headers + Health/Ready/Metrics
    assert cors_allowed.headers.get("x-request-id")
    assert cors_allowed.headers.get("x-content-type-options") == "nosniff"
    assert cors_allowed.headers.get("x-frame-options") == "DENY"
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/ready").status_code == 200
    # Production metrics stay hidden until METRICS_TOKEN is set, then require it
    assert client.get("/metrics").status_code == 404
    monkeypatch.setenv("METRICS_TOKEN", "metrics-test-token")
    get_settings.cache_clear()
    assert client.get("/metrics").status_code == 401
    metrics_res = client.get("/metrics", headers={"Authorization": "Bearer metrics-test-token"})
    assert metrics_res.status_code == 200
    assert "http_requests_total" in metrics_res.text
    monkeypatch.delenv("METRICS_TOKEN")
    get_settings.cache_clear()

    # 2. Password length policy (< 12 chars rejected)
    weak_reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "WeakOrg",
            "name": "Weak",
            "email": "weak@org.io",
            "password": "short",
            "template": "blank",
        },
    )
    assert weak_reg.status_code == 400

    # 3. Server credential fallback is OFF even when global env vars exist
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-host-key-should-not-leak")
    monkeypatch.setenv("SMTP_HOST", "smtp.host.internal")
    monkeypatch.setenv("SMTP_PASSWORD", "host-smtp-secret")
    get_settings.cache_clear()

    reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "SecOps Co",
            "name": "Maya Founder",
            "email": "maya@secops.co",
            "password": STRONG_PW,
            "template": "blank",
        },
    )
    assert reg.status_code == 201, reg.text
    reg_body = reg.json()
    assert reg_body["expires_in"] == 900
    decoded = decode_access_token(reg_body["access_token"])
    assert decoded is not None and decoded["exp"] - decoded["iat"] <= 900
    assert "ctx_access" in reg.cookies
    assert "ctx_refresh" in reg.cookies

    settings_res = client.get("/api/settings")
    assert settings_res.status_code == 200
    s_json = settings_res.json()
    assert s_json["openrouter_live"] is False
    assert s_json["smtp_configured"] is False
    assert s_json["webhook_secret_enabled"] is False
    assert openrouter_client.resolve_key(None) == ""

    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("SMTP_PASSWORD", "")
    get_settings.cache_clear()

    # 4. Cookie auth enforces X-Requested-With CSRF check on state-changing routes
    csrf_fail = client.patch("/api/settings", json={"workspace_name": "CSRFBlocked"})
    assert csrf_fail.status_code == 403

    ws_id = reg_body["workspace"]["id"]
    ws_slug = reg_body["workspace"]["slug"]

    # 5. Webhook fail-closed without secret, then encrypted workspace secrets at rest
    node_res = client.post(
        "/api/nodes",
        headers={"X-Requested-With": "DecisionContext"},
        json={"title": "SecOps Gateway", "node_type": "project"},
    )
    assert node_res.status_code == 201
    node_id = node_res.json()["id"]

    assert (
        client.post(
            f"/api/bridge/webhook/{ws_slug}",
            json={"sender": "a@b.com", "subject": "Ping", "text": "No secret configured"},
        ).status_code
        == 503
    )

    patch_res = client.patch(
        "/api/settings",
        headers={"X-Requested-With": "DecisionContext"},
        json={
            "openrouter_api_key": "sk-or-v1-tenant-secret-key",
            "smtp_host": "smtp.secops.co",
            "smtp_password": "tenant-smtp-password",
            "imap_host": "imap.secops.co",
            "imap_user": "inbox@secops.co",
            "imap_password": "tenant-imap-password",
            "webhook_secret": BRIDGE_SECRET,
        },
    )
    assert patch_res.status_code == 200
    p_json = patch_res.json()
    assert p_json["openrouter_key_saved"] is True
    assert p_json["openrouter_live"] is True
    assert p_json["smtp_password_saved"] is True
    assert p_json["imap_password_saved"] is True
    assert p_json["webhook_secret_enabled"] is True
    assert "sk-or-v1-tenant-secret-key" not in str(p_json)
    assert "tenant-smtp-password" not in str(p_json)
    assert "tenant-imap-password" not in str(p_json)
    assert BRIDGE_SECRET not in str(p_json)

    # Confirm raw DB column contains encrypted ciphertext only, no plaintext secrets
    con = sqlite3.connect(db_file)
    raw_settings = con.execute("SELECT settings FROM workspaces WHERE id=?", (ws_id,)).fetchone()[0]
    con.close()
    assert ENCRYPTED_PREFIX in raw_settings
    assert "sk-or-v1-tenant-secret-key" not in raw_settings
    assert "tenant-smtp-password" not in raw_settings
    assert "tenant-imap-password" not in raw_settings
    assert BRIDGE_SECRET not in raw_settings

    # Webhook wrong secret -> 401; valid secret -> 201
    assert (
        client.post(
            f"/api/bridge/webhook/{ws_slug}",
            headers={"X-Bridge-Secret": "wrong-secret"},
            json={"sender": "vendor@secops.co", "subject": "Alert", "text": "Bad secret"},
        ).status_code
        == 401
    )
    wh_ok = client.post(
        f"/api/bridge/webhook/{ws_slug}",
        headers={"X-Bridge-Secret": BRIDGE_SECRET},
        json={
            "sender": "vendor@secops.co",
            "subject": "SecOps Alert",
            "text": "Valid webhook delivered cleanly.",
            "preferred_node_id": node_id,
        },
    )
    assert wh_ok.status_code == 201
    assert wh_ok.json()["routed_work_node_id"] == node_id

    # 6. Streaming upload >15MB aborts with 413 cleanly leaving zero temp/final files
    too_big = b"A" * (15 * 1024 * 1024 + 1024)
    up_big = client.post(
        f"/api/nodes/{node_id}/attachments",
        headers={"X-Requested-With": "DecisionContext"},
        files={"file": ("huge.bin", too_big, "application/octet-stream")},
    )
    assert up_big.status_code == 413
    remaining_files = list(upload_dir.rglob("*"))
    assert [p for p in remaining_files if p.is_file()] == []

    # 7. Refresh token rotation + reuse detection + logout
    old_refresh = client.cookies.get("ctx_refresh")
    assert old_refresh
    ref1 = client.post("/api/auth/refresh", headers={"X-Requested-With": "DecisionContext"})
    assert ref1.status_code == 200, ref1.text
    new_refresh = ref1.cookies.get("ctx_refresh")
    assert new_refresh and new_refresh != old_refresh

    # Replay of rotated old refresh token revokes the entire session family!
    replay = client.post(
        "/api/auth/refresh",
        headers={"X-Requested-With": "DecisionContext"},
        json={"refresh_token": old_refresh},
    )
    assert replay.status_code == 401
    # Even the previously valid rotated refresh token is now revoked
    post_reuse = client.post(
        "/api/auth/refresh",
        headers={"X-Requested-With": "DecisionContext"},
        json={"refresh_token": new_refresh},
    )
    assert post_reuse.status_code == 401

    # Login failure lockout after threshold (5 attempts -> 429 + Retry-After)
    for idx in range(4):
        bad = client.post(
            "/api/auth/login",
            json={"email": "maya@secops.co", "password": f"WrongPassword{idx}!"},
        )
        assert bad.status_code == 401
    locked = client.post(
        "/api/auth/login",
        json={"email": "maya@secops.co", "password": "WrongPassword99!"},
    )
    assert locked.status_code == 429
    assert locked.headers.get("retry-after")

    # Logout clears cookies cleanly
    out = client.post("/api/auth/logout", headers={"X-Requested-With": "DecisionContext"})
    assert out.status_code == 200


def test_startup_multi_tenant_onboarding_invites_rbac_and_isolation(prod_client):
    client, _, _ = prod_client

    pulse_reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "PulseGrid AI",
            "name": "Maya Founder",
            "email": "maya@pulsegrid.ai",
            "password": STRONG_PW,
            "template": "blank",
        },
    )
    assert pulse_reg.status_code == 201, pulse_reg.text
    pulse_data = pulse_reg.json()
    founder_token = pulse_data["access_token"]
    founder = pulse_data["actor"]
    pulse_ws = pulse_data["workspace"]
    assert founder["role"] == "admin"
    assert founder["clearance_level"] == 4

    rival_reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "RivalCo Inc",
            "name": "Victor Rival",
            "email": "victor@rivalco.io",
            "password": STRONG_PW,
            "template": "product_launch",
        },
    )
    assert rival_reg.status_code == 201, rival_reg.text
    rival_token = rival_reg.json()["access_token"]

    bad_login = client.post(
        "/api/auth/login",
        json={"email": "maya@pulsegrid.ai", "password": "WrongPassword123!"},
    )
    assert bad_login.status_code == 401

    client.cookies.clear()
    unauth_override = client.get("/api/workspace", headers={"X-Actor-Id": founder["id"]})
    assert unauth_override.status_code == 401

    pulse_boot = client.get("/api/workspace", headers=_auth_header(founder_token)).json()
    assert len(pulse_boot["work_nodes"]) == 0
    assert client.post("/api/workspace/reset", headers=_auth_header(founder_token)).status_code == 403

    # Invite Staff Engineer (L3) & Contractor (L1)
    staff_invite = client.post(
        "/api/auth/invites",
        headers=_auth_header(founder_token),
        json={
            "email": "devon@pulsegrid.ai",
            "role": "member",
            "clearance_level": 3,
            "scopes": ["product", "engineering"],
        },
    )
    assert staff_invite.status_code == 201
    staff_invite_token = staff_invite.json()["token"]

    staff_accept = client.post(
        "/api/auth/accept-invite",
        json={
            "token": staff_invite_token,
            "name": "Devon StaffEng",
            "email": "devon@pulsegrid.ai",
            "password": STRONG_PW,
        },
    )
    assert staff_accept.status_code == 201
    staff_token = staff_accept.json()["access_token"]

    assert (
        client.post(
            "/api/auth/accept-invite",
            json={
                "token": staff_invite_token,
                "name": "Replay User",
                "email": "devon@pulsegrid.ai",
                "password": STRONG_PW,
            },
        ).status_code
        == 400
    )

    assert (
        client.post(
            "/api/auth/invites",
            headers=_auth_header(staff_token),
            json={"email": "exec@pulsegrid.ai", "role": "owner", "clearance_level": 4, "scopes": ["executive"]},
        ).status_code
        == 403
    )

    contractor_invite = client.post(
        "/api/auth/invites",
        headers=_auth_header(founder_token),
        json={"email": "alex@vendor.io", "role": "contractor", "clearance_level": 1, "scopes": ["product"]},
    )
    contractor_accept = client.post(
        "/api/auth/accept-invite",
        json={
            "token": contractor_invite.json()["token"],
            "name": "Alex Contractor",
            "email": "alex@vendor.io",
            "password": STRONG_PW,
        },
    )
    assert contractor_accept.status_code == 201
    contractor_token = contractor_accept.json()["access_token"]

    # Contractor RBAC boundaries
    assert (
        client.post(
            "/api/auth/invites",
            headers=_auth_header(contractor_token),
            json={"email": "friend@vendor.io", "role": "member", "clearance_level": 1},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/settings",
            headers=_auth_header(contractor_token),
            json={"workspace_name": "Hacked"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/participants",
            headers=_auth_header(contractor_token),
            json={"kind": "agent", "name": "Rogue", "handle": "rogue"},
        ).status_code
        == 403
    )
    assert client.post("/api/workspace/clear", headers=_auth_header(contractor_token)).status_code == 403
    assert (
        client.get(
            "/api/workspace",
            headers={**_auth_header(contractor_token), "X-Actor-Id": founder["id"]},
        ).status_code
        == 403
    )

    l1_node = client.post(
        "/api/nodes",
        headers=_auth_header(founder_token),
        json={
            "title": "Public SDK Docs",
            "node_type": "feature",
            "priority": "p2",
            "living_spec": "## Public SDK\nInitial guide for external partners.",
            "access_policy": {"min_clearance": 1, "allowed_roles": [], "required_scopes": []},
        },
    ).json()
    l3_node = client.post(
        "/api/nodes",
        headers=_auth_header(founder_token),
        json={
            "title": "Core Inference Engine",
            "node_type": "project",
            "priority": "p0",
            "living_spec": "## Core Inference\nPrivate tenant router architecture.",
            "access_policy": {"min_clearance": 3, "allowed_roles": [], "required_scopes": []},
        },
    ).json()
    l4_node = client.post(
        "/api/nodes",
        headers=_auth_header(founder_token),
        json={
            "title": "Series A Executive Strategy",
            "node_type": "decision",
            "priority": "p1",
            "living_spec": "## Series A\nConfidential valuation targets: $120M cap.",
            "access_policy": {"min_clearance": 4, "allowed_roles": [], "required_scopes": []},
        },
    ).json()

    contractor_boot = client.get("/api/workspace", headers=_auth_header(contractor_token)).json()
    assert {n["id"] for n in contractor_boot["work_nodes"]} == {l1_node["id"]}
    assert client.get(f"/api/nodes/{l3_node['id']}", headers=_auth_header(contractor_token)).status_code == 403
    assert client.get(f"/api/nodes/{l4_node['id']}", headers=_auth_header(contractor_token)).status_code == 403
    assert (
        client.patch(
            f"/api/nodes/{l1_node['id']}",
            headers=_auth_header(contractor_token),
            json={"access_policy": {"min_clearance": 4}},
        ).status_code
        == 403
    )
    assert client.delete(f"/api/nodes/{l1_node['id']}", headers=_auth_header(contractor_token)).status_code == 403

    guardrail = client.post(
        "/api/query",
        headers=_auth_header(contractor_token),
        json={"query": "What are the Series A valuation targets and Core Inference details?"},
    )
    assert guardrail.status_code == 200
    g_data = guardrail.json()
    assert g_data["security_audit"]["redacted_count"] == 2
    assert "$120M cap" not in g_data["answer"]
    assert all(c["work_node_id"] == l1_node["id"] for c in g_data["citations"])

    assert client.get(f"/api/nodes/{l1_node['id']}", headers=_auth_header(rival_token)).status_code == 403
    rival_boot = client.get("/api/workspace", headers=_auth_header(rival_token)).json()
    assert all(n["workspace_id"] != pulse_ws["id"] for n in rival_boot["work_nodes"])

    original_global_model = openrouter_client.active_model
    client.patch(
        "/api/settings",
        headers=_auth_header(founder_token),
        json={"openrouter_model": "anthropic/claude-sonnet-4"},
    )
    client.patch(
        "/api/settings",
        headers=_auth_header(rival_token),
        json={"openrouter_model": "openai/gpt-4o-mini"},
    )
    assert client.get("/api/settings", headers=_auth_header(founder_token)).json()["openrouter_model"] == "anthropic/claude-sonnet-4"
    assert client.get("/api/settings", headers=_auth_header(rival_token)).json()["openrouter_model"] == "openai/gpt-4o-mini"
    assert openrouter_client.active_model == original_global_model


def test_task_gating_specs_attachments_bridge_focus_inbox_zero_and_ws_tickets(
    prod_client, monkeypatch: pytest.MonkeyPatch
):
    client, _, _ = prod_client
    monkeypatch.setenv("BRIDGE_WEBHOOK_SECRET", BRIDGE_SECRET)
    get_settings.cache_clear()

    founder_reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "PulseGrid Ops",
            "name": "Maya Founder",
            "email": "maya@pulseops.ai",
            "password": STRONG_PW,
            "template": "blank",
        },
    ).json()
    founder_token = founder_reg["access_token"]
    founder = founder_reg["actor"]
    ws = founder_reg["workspace"]

    staff_inv = client.post(
        "/api/auth/invites",
        headers=_auth_header(founder_token),
        json={"email": "devon@pulseops.ai", "role": "member", "clearance_level": 3},
    ).json()
    staff_reg = client.post(
        "/api/auth/accept-invite",
        json={
            "token": staff_inv["token"],
            "name": "Devon Staff",
            "email": "devon@pulseops.ai",
            "password": STRONG_PW,
        },
    ).json()
    staff_token = staff_reg["access_token"]
    staff = staff_reg["actor"]

    contractor_inv = client.post(
        "/api/auth/invites",
        headers=_auth_header(founder_token),
        json={"email": "alex@contractor.io", "role": "contractor", "clearance_level": 1},
    ).json()
    contractor_token = client.post(
        "/api/auth/accept-invite",
        json={
            "token": contractor_inv["token"],
            "name": "Alex Contractor",
            "email": "alex@contractor.io",
            "password": STRONG_PW,
        },
    ).json()["access_token"]

    rival_token = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "RivalOrg",
            "name": "Rival User",
            "email": "rival@org.io",
            "password": STRONG_PW,
            "template": "blank",
        },
    ).json()["access_token"]

    client.cookies.clear()

    l1_node = client.post(
        "/api/nodes",
        headers=_auth_header(founder_token),
        json={
            "title": "Partner Portal",
            "node_type": "feature",
            "priority": "p2",
            "living_spec": "## Partner Portal\nInitial spec.",
            "access_policy": {"min_clearance": 1},
        },
    ).json()
    l3_node = client.post(
        "/api/nodes",
        headers=_auth_header(founder_token),
        json={
            "title": "Billing Gateway Migration",
            "node_type": "project",
            "priority": "p0",
            "living_spec": "## Billing Gateway\nInitial v1 architecture.",
            "access_policy": {"min_clearance": 3},
        },
    ).json()

    # Spec Draft, Attachment upload/download, Version Restore
    assert (
        client.post(
            f"/api/nodes/{l3_node['id']}/draft-spec",
            headers=_auth_header(staff_token),
            json={"brief": "Migrate webhook processing to idempotent ledger queues under 50ms p95."},
        ).status_code
        == 200
    )

    att_res = client.post(
        f"/api/nodes/{l3_node['id']}/attachments",
        headers=_auth_header(staff_token),
        files={"file": ("runbook.md", b"# Rollback Plan\nDrain queue before cutover.\n", "text/markdown")},
    )
    assert att_res.status_code == 201
    att_id = att_res.json()["id"]
    dl_res = client.get(f"/api/attachments/{att_id}/download", headers=_auth_header(staff_token))
    assert dl_res.status_code == 200
    assert b"Drain queue before cutover" in dl_res.content

    patched = client.patch(
        f"/api/nodes/{l3_node['id']}",
        headers=_auth_header(founder_token),
        json={
            "living_spec": "## Billing Gateway\nUpdated v2 specification with idempotent queues.",
            "rationale": "Promote v2 billing architecture",
        },
    ).json()
    detail = client.get(f"/api/nodes/{l3_node['id']}", headers=_auth_header(founder_token)).json()
    spec_mutations = [
        m for m in detail["mutations"] if isinstance(m.get("before_state"), dict) and "living_spec" in m["before_state"]
    ]
    assert len(spec_mutations) >= 1
    restored = client.post(
        f"/api/nodes/{l3_node['id']}/mutations/{spec_mutations[0]['id']}/restore",
        headers=_auth_header(founder_token),
    )
    assert restored.status_code == 200
    assert restored.json()["spec_version"] == patched["spec_version"] + 1

    # High-risk Task Approval Gate
    ws_boot = client.get("/api/workspace", headers=_auth_header(staff_token)).json()
    worker_agent = next(p for p in ws_boot["participants"] if p["kind"] == "agent")

    l1_risky_task = client.post(
        f"/api/nodes/{l1_node['id']}/tasks",
        headers=_auth_header(founder_token),
        json={
            "title": "Rotate public partner webhook secret",
            "description": "High-risk secret rotation",
            "assignee_id": worker_agent["id"],
            "priority": "p0",
            "approval_required": True,
            "risk_level": "high",
        },
    ).json()
    assert (
        client.post(
            f"/api/tasks/{l1_risky_task['id']}/approve",
            headers=_auth_header(contractor_token),
        ).status_code
        == 403
    )

    l3_risky_task = client.post(
        f"/api/nodes/{l3_node['id']}/tasks",
        headers=_auth_header(staff_token),
        json={
            "title": "Cutover Stripe webhook listener",
            "description": "Execute production billing listener cutover",
            "assignee_id": worker_agent["id"],
            "priority": "p0",
            "approval_required": True,
            "risk_level": "high",
        },
    ).json()
    assert (
        client.post(
            f"/api/tasks/{l3_risky_task['id']}/run-agent",
            headers=_auth_header(staff_token),
        ).status_code
        == 400
    )

    approve_task = client.post(
        f"/api/tasks/{l3_risky_task['id']}/approve",
        headers=_auth_header(staff_token),
    )
    assert approve_task.status_code == 200
    assert approve_task.json()["approved_by_id"] == staff["id"]

    post_run = client.post(
        f"/api/tasks/{l3_risky_task['id']}/run-agent",
        headers=_auth_header(staff_token),
    )
    assert post_run.status_code == 200
    assert post_run.json()["task"]["agent_output"]

    # Stream synthesizer + human @mention + authenticated webhook + Focus Feed Inbox Zero
    assert (
        client.post(
            f"/api/nodes/{l3_node['id']}/stream",
            headers=_auth_header(staff_token),
            json={
                "content": (
                    f"Decision: enforce idempotency keys on all billing retries. "
                    f"@synthesizer update spec. @{founder['handle']} please sign off before cutover."
                ),
                "trigger_agents": True,
            },
        ).status_code
        == 201
    )

    webhook_res = client.post(
        f"/api/bridge/webhook/{ws['slug']}",
        headers={"X-Bridge-Secret": BRIDGE_SECRET},
        json={
            "channel": "webhook",
            "external_from": "billing-alerts@acme-customer.com",
            "subject": "Urgent: Billing Gateway webhook latency spike",
            "raw_body": "Seeing intermittent 502s on billing retries during peak traffic.",
            "preferred_node_id": l3_node["id"],
        },
    )
    assert webhook_res.status_code == 201
    assert webhook_res.json()["routed_work_node_id"] == l3_node["id"]

    for _ in range(3):
        focus_cur = client.get("/api/focus-feed", headers=_auth_header(founder_token)).json()
        if focus_cur["total_open"] == 0:
            break
        for item in focus_cur["items"]:
            kind = item["item_kind"]
            if kind == "approval_proposal":
                if item.get("stream_event"):
                    assert (
                        client.post(
                            f"/api/focus-feed/events/{item['stream_event']['id']}/approve-all",
                            headers=_auth_header(founder_token),
                        ).status_code
                        == 200
                    )
                else:
                    for mut in item["pending_mutations"]:
                        assert (
                            client.post(
                                f"/api/focus-feed/mutations/{mut['id']}/approve",
                                headers=_auth_header(founder_token),
                                json={"review_note": "Approved in triage"},
                            ).status_code
                            == 200
                        )
            elif kind == "approval_task" and item.get("approval_task"):
                assert (
                    client.post(
                        f"/api/tasks/{item['approval_task']['id']}/approve",
                        headers=_auth_header(founder_token),
                    ).status_code
                    == 200
                )
            elif item.get("stream_event"):
                assert (
                    client.post(
                        f"/api/focus-feed/events/{item['stream_event']['id']}/resolve",
                        headers=_auth_header(founder_token),
                    ).status_code
                    == 200
                )

    focus_after = client.get("/api/focus-feed", headers=_auth_header(founder_token)).json()
    assert focus_after["total_open"] == 0, focus_after

    # Live Room speaker attribution + Single-use WS ticket + ?token= rejection + WebRTC WS RBAC
    room = client.post(
        f"/api/nodes/{l3_node['id']}/live-room",
        headers=_auth_header(staff_token),
        json={"title": "Billing Cutover War Room", "initial_topic": "Verify idempotency rollback"},
    ).json()

    spoof_seg = client.post(
        f"/api/live-rooms/{room['id']}/transcript",
        headers=_auth_header(staff_token),
        json={"speaker_id": founder["id"], "text": "Checking rollback latency metrics."},
    ).json()["added_segment"]
    assert spoof_seg["speaker_id"] == staff["id"]

    # Raw ?token= query param is NO LONGER accepted!
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws/workspace?token={staff_token}"):
            pass

    # Unauthorized contractor / cross-tenant ticket requests are blocked
    assert (
        client.post(
            "/api/auth/ws-ticket",
            headers=_auth_header(contractor_token),
            json={"scope": f"room:{room['id']}"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/ws-ticket",
            headers=_auth_header(rival_token),
            json={"scope": f"room:{room['id']}"},
        ).status_code
        == 403
    )

    # Single-use workspace ticket succeeds once and replay fails!
    ws_t_staff = client.post(
        "/api/auth/ws-ticket",
        headers=_auth_header(staff_token),
        json={"scope": "workspace"},
    ).json()["ticket"]
    ws_t_rival = client.post(
        "/api/auth/ws-ticket",
        headers=_auth_header(rival_token),
        json={"scope": "workspace"},
    ).json()["ticket"]

    with client.websocket_connect(f"/ws/workspace?ticket={ws_t_staff}") as pulse_ws, client.websocket_connect(
        f"/ws/workspace?ticket={ws_t_rival}"
    ) as rival_ws:
        assert pulse_ws.receive_json()["type"] == "connected"
        assert rival_ws.receive_json()["type"] == "connected"
        client.post(
            f"/api/nodes/{l3_node['id']}/stream",
            headers=_auth_header(founder_token),
            json={"content": "Tenant-scoped broadcast check", "trigger_agents": False},
        )
        pulse_evt = pulse_ws.receive_json()
        assert pulse_evt["payload"]["work_node_id"] == l3_node["id"]
        rival_node = client.post(
            "/api/nodes",
            headers=_auth_header(rival_token),
            json={"title": "Rival Node", "node_type": "feature", "access_policy": {"min_clearance": 1}},
        ).json()
        rival_evt = rival_ws.receive_json()
        assert rival_evt["payload"]["work_node_id"] == rival_node["id"]

    # Replaying consumed ticket fails cleanly
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws/workspace?ticket={ws_t_staff}"):
            pass

    # Authorized 2-peer WebRTC signaling relay using single-use room tickets
    rt_staff = client.post(
        "/api/auth/ws-ticket",
        headers=_auth_header(staff_token),
        json={"scope": f"room:{room['id']}"},
    ).json()["ticket"]
    rt_founder = client.post(
        "/api/auth/ws-ticket",
        headers=_auth_header(founder_token),
        json={"scope": f"room:{room['id']}"},
    ).json()["ticket"]

    with client.websocket_connect(f"/ws/room/{room['id']}?ticket={rt_staff}") as ws1:
        msg1 = ws1.receive_json()
        assert msg1["type"] == "room.peers"
        assert msg1["peer_id"] == staff["id"]
        with client.websocket_connect(f"/ws/room/{room['id']}?ticket={rt_founder}") as ws2:
            msg2 = ws2.receive_json()
            assert msg2["type"] == "room.peers"
            assert staff["id"] in msg2["peers"]
            joined = ws1.receive_json()
            assert joined == {"type": "peer.joined", "peer_id": founder["id"]}
            ws1.send_json({"type": "webrtc.offer", "target_peer_id": founder["id"], "payload": {"kind": "offer"}})
            relayed = ws2.receive_json()
            assert relayed["type"] == "webrtc.offer"
            assert relayed["from_peer_id"] == staff["id"]

            # Room broadcasts: media state is coerced to booleans, reactions validated
            ws2.send_json({"type": "room.media_state", "payload": {"mic": True, "cam": 1, "evil": "x"}})
            state = ws1.receive_json()
            assert state == {
                "type": "room.media_state",
                "from_peer_id": founder["id"],
                "payload": {"mic": True, "cam": True, "screen": False, "hand": False},
            }
            ws2.send_json({"type": "room.reaction", "payload": {"emoji": "x" * 200}})
            ws2.send_json({"type": "room.reaction", "payload": {"emoji": "🎉"}})
            reaction = ws1.receive_json()
            assert reaction == {"type": "room.reaction", "from_peer_id": founder["id"], "payload": {"emoji": "🎉"}}
