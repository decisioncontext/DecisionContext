"""Every route the app has, tried by people who must not get in. New routes are covered by themselves."""
import asyncio
import json
import re
import ssl
import time

import pytest
from fastapi import Request, WebSocketDisconnect
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.core import mail, rate_limit
from app.core.auth import ACCESS_COOKIE_NAME, hash_token
from app.core.net_safety import is_internal_host
from app.core.rate_limit import reset_in_memory_state
from app.core.requests import MAX_BODY_BYTES, client_ip
import app.database as app_database
import app.main as app_main
from app.models import WorkspaceInvite

SECRET = "ZEBRA"
PASSWORD = "SecurePass123!"
# Routes that work without signing in, each for a reason.
PUBLIC = {
    "/api/auth/config", "/api/auth/register", "/api/auth/login", "/api/auth/refresh", "/api/auth/logout",
    "/api/auth/forgot-password", "/api/auth/reset-password", "/api/auth/accept-invite", "/api/auth/invites/{token}",
    "/api/health", "/api/ready", "/metrics",
    "GET /mcp", "GET /api/mcp/rpc", "DELETE /mcp", "DELETE /api/mcp/rpc",  # name and version only; no sessions kept
}

# These act on the caller's own session or workspace and take no id. The event stream never ends.
OWN_THINGS_ONLY = {"/api/auth/logout-all", "/api/auth/change-password", "/api/workspace/clear", "/api/workspace/reset", "/api/events/stream"}


class World:
    pass


def _routes(app):
    spec = app.openapi()
    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            content = op.get("requestBody", {}).get("content", {})
            schema = next(iter(content.values()), {}).get("schema", {})
            ref = schema.get("$ref") or next((s["$ref"] for s in schema.get("anyOf", []) if "$ref" in s), None)
            model = spec["components"]["schemas"][ref.split("/")[-1]] if ref else None
            yield method.upper(), path, model, "multipart/form-data" in content


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("security")
    patch = pytest.MonkeyPatch()
    for name, value in {
        "APP_ENV": "production",
        "DATABASE_URL": f"sqlite+aiosqlite:///{tmp}/security.db",
        "AUTH_SECRET_KEY": "prod-grade-random-secret-key-for-security-tests-0123456789",
        "SETTINGS_ENCRYPTION_KEY": "enc-key-security-tests-0123456789abcdef",
        "UPLOAD_DIR": f"{tmp}/uploads",
        "OPENROUTER_API_KEY": "",
        "ENABLE_SAMPLE_WORKSPACE": "false",
        "AUTO_CREATE_TABLES": "true",
        "COOKIE_SECURE": "false",
        "RATE_LIMIT_AUTH_PER_MINUTE": "1000",
        "RATE_LIMIT_MCP_PER_MINUTE": "1000",
    }.items():
        patch.setenv(name, value)
    get_settings.cache_clear()
    reset_in_memory_state()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp}/security.db", connect_args={"check_same_thread": False})
    patch.setattr(app_database, "engine", engine)
    patch.setattr(app_database, "AsyncSessionLocal", async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False))
    app = app_main.create_app()
    with TestClient(app, raise_server_exceptions=False) as client:
        w = World()
        w.client, w.routes = client, list(_routes(app))

        def call(method, path, token=None, body=None, **kw):
            client.cookies.clear()
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            return client.request(method, path, headers={**headers, **kw.pop("headers", {})}, json=body, **kw)

        def ok(*args, **kw):
            res = call(*args, **kw)
            assert res.status_code < 300, (args[:2], res.status_code, res.text)
            return res.json()

        w.call, w.ok = call, ok

        def register(name):
            return ok("POST", "/api/auth/register", None, {
                "workspace_name": name, "name": f"{name} Boss", "email": f"{name.lower()}@example.com",
                "password": PASSWORD, "template": "blank",
            })

        boss, other = register("Alpha"), register("Beta")
        w.boss, w.other = boss["access_token"], other["access_token"]
        w.other_id = other["actor"]["id"]

        ok("PATCH", "/api/settings", w.boss, {"webhook_secret": "a-long-webhook-secret"})

        def join(name, clearance, role="member"):
            inv = ok("POST", "/api/auth/invites", w.boss, {
                "email": f"{name}@example.com", "role": role, "clearance_level": clearance, "scopes": ["product"],
            })
            return ok("POST", "/api/auth/accept-invite", None, {
                "token": inv["token"], "name": name, "email": f"{name}@example.com", "password": PASSWORD,
            }), inv

        low, invite = join("low", 1)
        lead, _ = join("lead", 3)
        w.low, w.lead, w.low_id = low["access_token"], lead["access_token"], low["actor"]["id"]

        def project(owner, title, clearance):
            return ok("POST", "/api/nodes", owner, {
                "title": f"{SECRET} {title}", "living_spec": f"# {SECRET}\n\n- {SECRET} costs 5\n",
                "access_policy": {"min_clearance": clearance},
            })["id"]

        def fill(node):
            """One of everything that can hang off a project."""
            ids = {"node_id": node}
            ids["task_id"] = ok("POST", f"/api/nodes/{node}/tasks", w.boss, {
                "title": f"{SECRET} task", "approval_required": True, "risk_level": "high"})["id"]
            ok("POST", f"/api/nodes/{node}/stream", w.boss, {"content": f"We decided to use {SECRET} because it is cheap."})
            detail = ok("GET", f"/api/nodes/{node}", w.boss)
            pending = [m for m in detail["mutations"] if m["approval_status"] == "pending_approval"]
            assert pending, "the message should have led to a suggestion"
            ids["mutation_id"], ids["event_id"] = pending[0]["id"], pending[0]["source_event_id"]
            res = client.post(f"/api/nodes/{node}/attachments", headers={"Authorization": f"Bearer {w.boss}"},
                              files={"file": ("plan.txt", f"{SECRET} file".encode(), "text/plain")})
            assert res.status_code == 201, res.text
            ids["attachment_id"] = res.json()["id"]
            ids["edge_id"] = ok("POST", f"/api/nodes/{node}/edges", w.boss, {"target_node_id": project(w.boss, "linked", 4)})["id"]
            ids["room_id"] = ok("POST", f"/api/nodes/{node}/live-room", w.boss, {"title": f"{SECRET} call"})["id"]
            ids["channel_id"] = ok("POST", "/api/chat/channels", w.boss, {
                "kind": "group", "name": f"{SECRET}-{node[-4:]}", "member_ids": [lead["actor"]["id"]]})["id"]
            ids["message_id"] = ok("POST", f"/api/chat/channels/{ids['channel_id']}/messages", w.boss, {"body": f"{SECRET} chat"})["id"]
            ids["meeting_id"] = ok("POST", "/api/meetings", w.boss, {
                "title": f"{SECRET} meeting", "starts_at": "2030-01-01T10:00:00Z", "ends_at": "2030-01-01T11:00:00Z",
                "work_node_id": node, "send_invites": False})["id"]
            return ids

        w.fill, w.project = fill, project
        key = ok("POST", "/api/device-agents", w.boss, {
            "name": "Laptop", "client_type": "claude_code", "clearance_level": 2, "scopes": ["read", "write", "propose"]})
        w.agent, w.key_id = key["api_key"], key["agent"]["id"]
        w.secret = fill(project(w.boss, "salaries", 4))
        w.shared = fill(project(w.boss, "website", 1))
        for ids in (w.secret, w.shared):
            ids.update(participant_id=boss["actor"]["id"], key_id=w.key_id, token=invite["token"],
                       workspace_slug=boss["workspace"]["slug"])
        yield w
    patch.undo()
    get_settings.cache_clear()
    reset_in_memory_state()


def _body(model, ids):
    """A valid request that points at the target's things wherever it can."""
    if model is None:
        return None
    special = {
        "target_node_id": ids["node_id"], "work_node_id": ids["node_id"], "target_work_node_id": ids["node_id"],
        "parent_event_id": ids["event_id"], "parent_message_id": ids["message_id"], "chat_channel_id": ids["channel_id"],
        "assignee_id": ids["participant_id"], "speaker_id": ids["participant_id"], "linked_work_node_id": ids["node_id"],
        "starts_at": "2030-02-01T10:00:00Z", "ends_at": "2030-02-01T11:00:00Z", "scope": f"room:{ids['room_id']}",
        "status": None, "emoji": "👍", "rsvp": "accepted", "mode": "task", "kind": None, "mutation_ids": [ids["mutation_id"]],
        "external_to": "x@example.com", "handle": "newperson", "clearance_level": 1, "living_spec": None, "title": "x",
    }
    out = {}
    for name in model.get("properties", {}):
        value = special.get(name, "x" if name in model.get("required", []) else None)
        if value is not None:
            out[name] = value
    return out


def _attack(w, method, path, model, upload, ids, token):
    url = re.sub(r"\{(\w+)\}", lambda m: str(ids.get(m[1], "missing")), path)
    if upload:
        w.client.cookies.clear()
        return w.client.request(method, url, headers={"Authorization": f"Bearer {token}"} if token else {},
                                files={"file": ("x.txt", b"x", "text/plain")})
    query = {"q": SECRET, "date": "2030-01-01", "participant_ids": ids["participant_id"], "work_node_id": ids["node_id"]}
    return w.call(method, url, token, _body(model, ids), params=query if method == "GET" else None)


def _snapshot(w, ids):
    node = w.ok("GET", f"/api/nodes/{ids['node_id']}", w.boss)
    chat = w.ok("GET", f"/api/chat/channels/{ids['channel_id']}/messages", w.boss)
    meeting = w.ok("GET", f"/api/meetings/{ids['meeting_id']}", w.boss)
    people = [p for p in w.ok("GET", "/api/participants", w.boss) if p["kind"] == "human"]  # anyone may add an agent of their own
    return json.dumps([node, chat, meeting, people], sort_keys=True)


def test_nobody_gets_in_without_signing_in(world):
    open_routes = []
    for method, path, model, upload in world.routes:
        if path in PUBLIC or f"{method} {path}" in PUBLIC:
            continue
        res = _attack(world, method, path, model, upload, world.shared, None)
        if res.status_code not in (401, 403):
            open_routes.append((method, path, res.status_code, res.text[:120]))
    assert not open_routes


@pytest.mark.parametrize("who, target", [("other", "shared"), ("other", "secret"), ("low", "secret"), ("agent", "secret")])
def test_real_ids_do_not_open_what_someone_may_not_see(world, who, target):
    """Another company, and a colleague or agent without access, holding the right ids."""
    token, ids = getattr(world, who), getattr(world, target)
    before, problems = _snapshot(world, ids), []
    for method, path, model, upload in world.routes:
        if path in PUBLIC or path in OWN_THINGS_ONLY:
            continue
        res = _attack(world, method, path, model, upload, ids, token)
        named = [n for n in re.findall(r"\{(\w+)\}", path) if n not in {"workspace_slug", "participant_id", "key_id"}]
        if res.status_code >= 500 or res.status_code == 422:
            problems.append((method, path, res.status_code, "never reached the access check: " + res.text[:200]))
        elif named and res.status_code < 400:
            problems.append((method, path, res.status_code, res.text[:200]))
        elif res.status_code < 400 and ids["node_id"] in res.text:
            problems.append((method, path, res.status_code, "mentions the project: " + res.text[:300]))
        elif who == "other" and SECRET in res.text:
            problems.append((method, path, res.status_code, "leaks: " + res.text[:300]))
    assert not problems, "\n".join(map(str, problems))
    assert _snapshot(world, ids) == before


def test_live_updates_need_a_sign_in_and_the_right_page(world):
    def connects(**headers):
        world.client.cookies.clear()
        try:
            with world.client.websocket_connect("/ws/workspace", headers=headers) as ws:
                return ws.receive_json()["type"] == "connected"
        except WebSocketDisconnect:
            return False

    assert world.call("GET", "/api/events/stream").status_code == 401
    assert not connects()
    cookie = f"{ACCESS_COOKIE_NAME}={world.boss}"
    assert connects(cookie=cookie, origin="http://localhost:3001")
    assert not connects(cookie=cookie, origin="https://evil.example")


def test_only_someone_who_may_approve_can_switch_the_approval_off(world):
    task = world.fill(world.project(world.boss, "gate", 1))["task_id"]
    for change in ({"approval_required": False}, {"risk_level": "low"}, {"approval_required": False, "status": "in_progress"}):
        assert world.call("PATCH", f"/api/tasks/{task}", world.low, change).status_code == 403, change
        assert world.call("PATCH", f"/api/tasks/{task}", world.agent, change).status_code == 403, change
    assert world.call("PATCH", f"/api/tasks/{task}", world.low, {"title": "Clearer title"}).status_code == 200
    assert world.call("PATCH", f"/api/tasks/{task}", world.lead, {"approval_required": False}).status_code == 200


def test_agents_cannot_write_to_outsiders_or_delete_other_peoples_files(world):
    ids = world.fill(world.project(world.boss, "mail", 1))
    mail = {"work_node_id": ids["node_id"], "external_to": "x@example.com", "subject": "Hi", "body": "Hi"}
    meeting = {"title": "Demo", "starts_at": "2030-01-02T10:00:00Z", "ends_at": "2030-01-02T11:00:00Z"}
    assert world.call("POST", "/api/bridge/outbound", world.agent, mail).status_code == 403
    assert world.call("POST", "/api/bridge/outbound", world.low, mail).status_code == 201
    assert world.call("POST", "/api/meetings", world.agent, {**meeting, "external_emails": ["x@example.com"]}).status_code == 403
    own = world.ok("POST", "/api/meetings", world.agent, meeting)["id"]
    assert world.call("PATCH", f"/api/meetings/{own}", world.agent, {"external_emails": ["x@example.com"]}).status_code == 403
    assert world.call("DELETE", f"/api/attachments/{ids['attachment_id']}", world.agent).status_code == 403


def test_own_things_cannot_point_at_what_someone_may_not_see(world):
    node, secret = world.shared["node_id"], world.secret
    def refused(method, path, body):
        res = world.call(method, path, world.low, body)
        assert res.status_code in (400, 403, 404), (path, body, res.status_code, res.text)

    refused("POST", f"/api/nodes/{node}/tasks", {"title": "x", "dependencies": [secret["task_id"]]})
    refused("POST", f"/api/nodes/{node}/tasks", {"title": "x", "assignee_id": world.other_id})
    refused("POST", "/api/nodes", {"title": "x", "parent_id": secret["node_id"]})
    refused("POST", f"/api/nodes/{node}/edges", {"target_node_id": secret["node_id"]})
    meeting = {"title": "x", "starts_at": "2030-01-02T10:00:00Z", "ends_at": "2030-01-02T11:00:00Z"}
    refused("POST", "/api/meetings", {**meeting, "work_node_id": secret["node_id"]})
    refused("POST", "/api/meetings", {**meeting, "attendee_ids": [world.other_id]})
    refused("POST", "/api/chat/channels", {"kind": "group", "name": "x", "member_ids": [world.other_id]})
    world.client.cookies.clear()
    res = world.client.post(f"/api/nodes/{node}/attachments", headers={"Authorization": f"Bearer {world.low}"},
                            files={"file": ("x.txt", b"x")}, data={"stream_event_id": secret["event_id"]})
    assert res.status_code == 400
    mutation = world.fill(world.project(world.boss, "edited", 1))
    detail = world.ok("GET", f"/api/nodes/{mutation['node_id']}", world.boss)
    for m in detail["mutations"]:
        if m["approval_status"] == "pending_approval" and m["target_type"] == "execution_task":
            refused("POST", f"/api/focus-feed/mutations/{m['id']}/approve", {"edited_after_state": {"assignee_id": world.other_id}})


def test_nobody_passes_on_more_access_than_they_have(world):
    invite = {"email": "new@example.com", "clearance_level": 3, "scopes": ["product", "security"]}
    assert world.call("POST", "/api/auth/invites", world.lead, {**invite, "clearance_level": 4}).status_code == 403
    assert world.call("POST", "/api/auth/invites", world.lead, {**invite, "role": "admin"}).status_code == 403
    token = world.ok("POST", "/api/auth/invites", world.lead, invite)["token"]
    joined = world.ok("POST", "/api/auth/accept-invite", None, {
        "token": token, "name": "New", "email": "new@example.com", "password": PASSWORD})
    assert joined["actor"]["scopes"] == ["product"]
    for change in ({"clearance_level": 4}, {"role": "admin"}):
        assert world.call("PATCH", f"/api/participants/{world.low_id}", world.low, change).status_code == 403


def test_invite_links_are_not_stored(world):
    token = world.ok("POST", "/api/auth/invites", world.boss, {"email": "z@example.com"})["token"]
    stored = world.client.portal.call(_invite_tokens)
    assert token not in stored and hash_token(token) in stored


async def _invite_tokens():
    async with app_database.AsyncSessionLocal() as db:
        return set((await db.execute(select(WorkspaceInvite.token))).scalars())


def test_requests_that_are_too_large_are_refused(world):
    batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(21)]
    assert world.call("POST", "/mcp", world.agent, batch).status_code == 400
    assert len(world.ok("POST", "/mcp", world.agent, batch[:20])) == 20

    def chunks(size):
        for _ in range(size // 65536):
            yield b"a" * 65536

    login, json_type = "/api/auth/login", {"content-type": "application/json"}
    assert world.client.post(login, content=b"a" * (MAX_BODY_BYTES + 1), headers=json_type).status_code == 413
    assert world.client.post(login, content=chunks(MAX_BODY_BYTES + 65536 * 2), headers=json_type).status_code == 413
    assert world.client.post("/mcp", content=chunks(2_000_000), headers=json_type | {"Authorization": f"Bearer {world.agent}"}).status_code == 413


def test_new_workspaces_can_be_turned_off(world, monkeypatch):
    body = {"workspace_name": "Gamma", "name": "G", "email": "gamma@example.com", "password": PASSWORD, "template": "blank"}
    monkeypatch.setattr(get_settings(), "allow_registration", False)
    assert world.call("POST", "/api/auth/register", None, body).status_code == 403
    assert world.ok("GET", "/api/auth/config")["registration_enabled"] is False


def test_a_faked_address_does_not_get_around_the_limits(monkeypatch):
    settings = get_settings()
    def seen(header, proxies=1, trust=True):
        monkeypatch.setattr(settings, "trust_proxy_headers", trust)
        monkeypatch.setattr(settings, "trusted_proxy_count", proxies)
        headers = [(b"x-forwarded-for", header.encode())] if header else []
        return client_ip(Request({"type": "http", "headers": headers, "client": ("10.0.0.1", 1)}))

    assert seen("6.6.6.6, 203.0.113.7") == "203.0.113.7"
    assert seen("6.6.6.6, 203.0.113.7, 10.1.1.1", proxies=2) == "203.0.113.7"
    assert seen("203.0.113.7", proxies=2) == "203.0.113.7"
    assert seen("6.6.6.6", trust=False) == seen("") == "10.0.0.1"


def test_old_rate_limit_entries_are_forgotten(monkeypatch):
    monkeypatch.setattr(rate_limit, "_next_prune", 0.0)
    rate_limit._rate_buckets["old"] = [time.monotonic() - 4000]
    rate_limit._rate_buckets["recent"] = [time.monotonic()]
    asyncio.run(rate_limit.check_rate_limit("now", 5, 60))
    assert "old" not in rate_limit._rate_buckets and "recent" in rate_limit._rate_buckets
    reset_in_memory_state()


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "100.100.100.200", "::1", "::ffff:10.0.0.1", "0.0.0.0", "224.0.0.1"])
def test_internal_addresses_are_recognised(address):
    assert is_internal_host(address, 443)
    assert not is_internal_host("8.8.8.8", 443)


class FakeSmtp:
    offers_encryption = True

    def __init__(self, host, port, timeout, context=None):
        self.log = FakeSmtp.log = ["tls"] if context else []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def ehlo(self):
        pass

    def has_extn(self, _name):
        return self.offers_encryption

    def starttls(self, context):
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        self.log.append("tls")

    def login(self, *_):
        self.log.append("login")


def test_mail_passwords_only_travel_encrypted(monkeypatch):
    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", FakeSmtp)
    for port in (25, 465, 587, 2525):
        with mail.smtp_connection("8.8.8.8", port, "me", "pw"):
            assert FakeSmtp.log == ["tls", "login"], port
    monkeypatch.setattr(FakeSmtp, "offers_encryption", False)
    with pytest.raises(mail.smtplib.SMTPException), mail.smtp_connection("8.8.8.8", 25, "me", "pw"):
        pass
    assert "login" not in FakeSmtp.log
