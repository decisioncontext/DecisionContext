from __future__ import annotations

import os
import time

os.environ.update(
    APP_ENV="development",
    AUTH_SECRET_KEY="test-accounts-secret-0123456789-abcdefghij",
    ENABLE_SAMPLE_WORKSPACE="true",
    AUTO_CREATE_TABLES="true",
    OPENROUTER_API_KEY="",
    COOKIE_SECURE="false",
)

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.core import auth as auth_core
from app.main import app

get_settings.cache_clear()

PW = "a-long-password-1"
SPEC = "# Plan\n\n- one\n- two\n- three\n- four\n"


@pytest_asyncio.fixture
async def team():
    """A workspace with an owner, an L3 member and an L1 contractor, each with their own client."""
    get_settings.cache_clear()
    async with app.router.lifespan_context(app):
        clients = []

        def client():
            c = AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test", headers={"X-Requested-With": "DecisionContext"}
            )
            clients.append(c)
            return c

        tag = str(time.time_ns())
        owner, member, contractor = client(), client(), client()
        r = await owner.post(
            "/api/auth/register",
            json={"workspace_name": "T", "name": "Olu", "email": f"o{tag}@example.com", "password": PW, "template": "blank"},
        )
        assert r.status_code == 201, r.text
        ids = {"owner": r.json()["actor"]["id"]}
        for name, c, role, level in (("member", member, "member", 3), ("contractor", contractor, "contractor", 1)):
            mail = f"{name}{tag}@example.com"
            inv = await owner.post("/api/auth/invites", json={"email": mail, "role": role, "clearance_level": level})
            r = await c.post(
                "/api/auth/accept-invite",
                json={"token": inv.json()["token"], "name": name, "email": mail, "password": PW},
            )
            assert r.status_code == 201, r.text
            ids[name] = r.json()["actor"]["id"]
        yield {"owner": owner, "member": member, "contractor": contractor, "ids": ids, "tag": tag, "client": client}
        for c in clients:
            await c.aclose()


@pytest.mark.asyncio
async def test_simultaneous_edits_are_merged_or_refused_but_never_lost(team):
    owner, member = team["owner"], team["member"]
    node = (await owner.post("/api/nodes", json={"title": "P", "node_type": "feature", "living_spec": SPEC})).json()
    url, base = f"/api/nodes/{node['id']}", {"base_spec": SPEC, "base_spec_version": 1}

    r = await owner.patch(url, json={"living_spec": SPEC.replace("- one", "- ONE"), **base})
    assert r.status_code == 200
    r = await member.patch(url, json={"living_spec": SPEC.replace("- four", "- FOUR"), **base})
    assert r.status_code == 200
    assert "- ONE" in r.json()["living_spec"] and "- FOUR" in r.json()["living_spec"]

    # Same line: refused, and the saved text stays as it was
    r = await member.patch(url, json={"living_spec": SPEC.replace("- one", "- uno"), **base})
    assert r.status_code == 409
    assert "- ONE" in (await owner.get(url)).json()["node"]["living_spec"]


@pytest.mark.asyncio
async def test_password_change_and_reset(team):
    owner, member, mail = team["owner"], team["member"], f"member{team['tag']}@example.com"
    login = lambda pw: team["client"]().post("/api/auth/login", json={"email": mail, "password": pw})  # noqa: E731

    second = team["client"]()
    assert (await second.post("/api/auth/login", json={"email": mail, "password": PW})).status_code == 200
    change = {"current_password": "wrong", "new_password": "another-password-2"}
    assert (await member.post("/api/auth/change-password", json=change)).status_code == 400
    change["current_password"] = PW
    assert (await member.post("/api/auth/change-password", json=change)).status_code == 200
    assert (await member.get("/api/auth/me")).status_code == 200
    assert (await second.post("/api/auth/refresh")).status_code == 401  # signed out elsewhere
    assert (await login(PW)).status_code == 401

    member_id = team["ids"]["member"]
    assert (await team["contractor"].post(f"/api/participants/{member_id}/reset-link")).status_code == 403
    path = (await owner.post(f"/api/participants/{member_id}/reset-link")).json()["reset_url_path"]
    token = path.split("reset=")[1]
    fresh = team["client"]()
    bad = await fresh.post("/api/auth/reset-password", json={"token": token[:-2] + "xx", "new_password": "third-password-3"})
    assert bad.status_code == 400
    ok = await fresh.post("/api/auth/reset-password", json={"token": token, "new_password": "third-password-3"})
    assert ok.status_code == 200
    again = await fresh.post("/api/auth/reset-password", json={"token": token, "new_password": "fourth-password-4"})
    assert again.status_code == 400  # single use
    assert (await login("third-password-3")).status_code == 200
    expired = auth_core.create_password_reset_token("x", "h", ttl_seconds=-1)
    assert not auth_core.verify_password_reset_token(expired, "x", "h")


@pytest.mark.asyncio
async def test_forgot_password_emails_the_configured_address_only(team, monkeypatch):
    from app.routers import bridge

    monkeypatch.setattr(get_settings(), "public_base_url", "https://ctx.example.com")
    sent = []
    monkeypatch.setattr(bridge, "_send_smtp_sync", lambda *a: sent.append(a))
    await team["owner"].patch("/api/settings", json={"smtp_host": "smtp.example.com", "smtp_from": "hi@example.com"})
    anyone = team["client"]()
    mail = f"member{team['tag']}@example.com"
    known = await anyone.post("/api/auth/forgot-password", json={"email": mail}, headers={"Host": "evil.example"})
    unknown = await anyone.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()
    assert len(sent) == 1 and sent[0][5] == mail
    assert "https://ctx.example.com/?reset=" in sent[0][7] and "evil" not in sent[0][7]


@pytest.mark.asyncio
async def test_managing_people(team):
    owner, member, contractor, ids = team["owner"], team["member"], team["contractor"], team["ids"]
    # A member can neither manage people nor create owners through an invite
    assert (await member.patch(f"/api/participants/{ids['contractor']}", json={"clearance_level": 2})).status_code == 403
    invite = {"email": "x@example.com", "role": "owner", "clearance_level": 3}
    assert (await member.post("/api/auth/invites", json=invite)).status_code == 403
    # Nobody changes their own access, so the last owner cannot disappear
    assert (await owner.patch(f"/api/participants/{ids['owner']}", json={"is_active": False})).status_code == 400

    r = await owner.patch(f"/api/participants/{ids['contractor']}", json={"clearance_level": 2, "role": "member"})
    assert r.status_code == 200 and r.json()["clearance_level"] == 2

    key = (await contractor.post("/api/device-agents", json={"name": "bot", "clearance_level": 1})).json()["api_key"]
    agent = team["client"]()
    agent.headers["Authorization"] = f"Bearer {key}"
    assert (await agent.get("/api/nodes")).status_code == 200
    assert (await owner.patch(f"/api/participants/{ids['contractor']}", json={"is_active": False})).status_code == 200
    # Removed at once: session, refresh, sign-in and their agents
    assert (await contractor.get("/api/nodes")).status_code == 401
    assert (await contractor.post("/api/auth/refresh")).status_code == 401
    assert (await agent.get("/api/nodes")).status_code == 401
    mail = f"contractor{team['tag']}@example.com"
    assert (await team["client"]().post("/api/auth/login", json={"email": mail, "password": PW})).status_code == 401
    assert (await owner.patch(f"/api/participants/{ids['contractor']}", json={"is_active": True})).status_code == 200
    assert (await team["client"]().post("/api/auth/login", json={"email": mail, "password": PW})).status_code == 200


@pytest.mark.asyncio
async def test_free_slots_are_in_the_callers_working_hours(team):
    params = {"date": "2030-01-15", "utc_offset_minutes": -360}
    slots = (await team["owner"].get("/api/meetings/availability", params=params)).json()["free_slots"]
    assert slots[0]["starts_at"].startswith("2030-01-15T15:00")  # 09:00 at UTC-6


@pytest.mark.asyncio
async def test_a_replaced_token_does_not_survive_sign_out(team):
    from app.routers import auth as auth_router

    member = team["member"]
    old = member.cookies.get(auth_router.REFRESH_COOKIE_NAME)
    assert (await member.post("/api/auth/refresh")).status_code == 200
    assert (await member.post("/api/auth/logout")).status_code == 200
    assert (await team["client"]().post("/api/auth/refresh", json={"refresh_token": old})).status_code == 401


@pytest.mark.asyncio
async def test_an_office_behind_one_address_can_sign_in(team):
    from app.core.rate_limit import reset_in_memory_state

    reset_in_memory_state()
    mail = f"member{team['tag']}@example.com"
    limit = get_settings().rate_limit_auth_per_minute
    for i in range(limit + 5):
        r = await team["client"]().post("/api/auth/login", json={"email": f"p{i}{team['tag']}@example.com", "password": "x"})
        assert r.status_code == 401
    assert (await team["client"]().post("/api/auth/login", json={"email": mail, "password": PW})).status_code == 200
    # Visitors without a session are told so, however many there are
    codes = [(await team["client"]().post("/api/auth/refresh")).status_code for _ in range(limit + 5)]
    assert set(codes) == {401}
    # One account is still limited
    codes = [(await team["client"]().post("/api/auth/login", json={"email": mail, "password": PW})).status_code for _ in range(limit)]
    assert codes[-1] == 429
    reset_in_memory_state()


@pytest.mark.asyncio
async def test_bad_input_is_refused_not_a_crash(team):
    owner = team["owner"]
    for bad in ({"title": "  "}, {"title": "x" * 300}, {"title": "a", "node_type": "banana"}, {"title": "a", "priority": "zz"}):
        assert (await owner.post("/api/nodes", json=bad)).status_code == 422, bad
    node = (await owner.post("/api/nodes", json={"title": "\u65e5\u672c\u8a9e"})).json()
    assert node["title"] == "\u65e5\u672c\u8a9e"
    assert (await owner.patch(f"/api/nodes/{node['id']}", json={"status": "banana"})).status_code == 422
    r = await owner.post(f"/api/nodes/{node['id']}/tasks", json={"title": "a", "assignee_id": "nobody"})
    assert r.status_code == 400
    assert (await owner.post(f"/api/nodes/{node['id']}/stream", json={"content": "  "})).status_code == 422
    ch = await owner.post("/api/chat/channels", json={"kind": "public", "name": "\u8a2d\u8a08"})
    assert ch.json()["name"] == "\u8a2d\u8a08"


@pytest.mark.asyncio
async def test_mentions_reach_only_the_person_mentioned(team):
    owner, member, contractor = team["owner"], team["member"], team["contractor"]
    node = (await owner.post("/api/nodes", json={"title": "N"})).json()["id"]

    async def feed(who):
        return [i for i in (await who.get("/api/focus-feed")).json()["items"] if i["item_kind"] == "mention"]

    async def post(text):
        r = await owner.post(f"/api/nodes/{node}/stream", json={"content": text, "trigger_agents": False})
        assert r.status_code == 201

    await post("write to someone@member.example, or @membership")
    assert not await feed(member)
    await post("@Member and @contractor, please check")  # first names, not handles
    assert len(await feed(member)) == len(await feed(contractor)) == 1 and not await feed(owner)
    event = (await feed(member))[0]["stream_event"]["id"]
    assert (await member.post(f"/api/focus-feed/events/{event}/resolve")).status_code == 200
    assert not await feed(member) and len(await feed(contractor)) == 1
