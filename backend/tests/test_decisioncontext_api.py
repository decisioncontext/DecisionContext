from __future__ import annotations

import os
import tempfile

_TMP_DIR = tempfile.mkdtemp(prefix="decisioncontext_test_")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DIR}/test_decisioncontext.db"
os.environ["UPLOAD_DIR"] = f"{_TMP_DIR}/uploads"
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["APP_ENV"] = "development"
os.environ["AUTH_SECRET_KEY"] = "test-strong-secret-key-for-decisioncontext-pytest-suite-9876543210"
os.environ["ENABLE_SAMPLE_WORKSPACE"] = "true"
os.environ["ALLOW_SERVER_CREDENTIAL_FALLBACK"] = "false"
os.environ["AUTO_CREATE_TABLES"] = "true"
os.environ["COOKIE_SECURE"] = "false"
os.environ["BRIDGE_WEBHOOK_SECRET"] = "test-bridge-secret-123456"
# Keep media settings hermetic: env vars override whatever a developer's backend/.env
# has (e.g. TURN_URLS written by scripts/lan-share.sh).
for _var in ("TURN_URLS", "TURN_SECRET", "LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"):
    os.environ[_var] = ""

from fastapi.testclient import TestClient  # noqa: E402
import pytest  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _headers(actor_id: str) -> dict[str, str]:
    return {"X-Actor-Id": actor_id}


def _stream_agent_results(client: TestClient, node_id: str, post_res, actor_id: str = "user-maya") -> dict:
    """Agents run as a background task after POST /stream responds (TestClient waits for it).

    Collect what they produced for this message from the node detail.
    """
    assert post_res.status_code == 201, post_res.text
    body = post_res.json()
    assert body["agents_status"] == "queued"
    human_id = body["human_event"]["id"]
    detail = client.get(f"/api/nodes/{node_id}", headers=_headers(actor_id)).json()
    return {
        "agent_events": [e for e in detail["stream_events"] if e["parent_event_id"] == human_id],
        "proposed_mutations": [m for m in detail["mutations"] if m["source_event_id"] == human_id],
        "proposed_tasks": [t for t in detail["tasks"] if t.get("source_event_id") == human_id],
    }


def test_seed_integrity_and_health(client: TestClient):
    health = client.get("/api/health")
    assert health.status_code == 200
    h_data = health.json()
    assert h_data["status"] == "ok"
    assert h_data["llm_provider"] == "openrouter"

    ready = client.get("/api/ready")
    assert ready.status_code == 200
    assert ready.json()["db"] == "ok"

    ws = client.get("/api/workspace", headers=_headers("user-maya"))
    assert ws.status_code == 200
    data = ws.json()

    humans = [p for p in data["participants"] if p["kind"] == "human"]
    agents = [p for p in data["participants"] if p["kind"] == "agent"]
    assert len(humans) == 3
    assert len(agents) == 4
    assert len(data["work_nodes"]) == 3
    assert len(data["edges"]) == 3
    assert data["focus_feed_count"] >= 4

    mcp = client.get("/api/mcp/tools", headers=_headers("user-maya"))
    assert mcp.status_code == 200
    assert len(mcp.json()["tools"]) >= 3


def test_new_project_summary_is_what_its_author_wrote():
    from app.core.wording import opening_summary

    assert opening_summary("# Shop\n\nSell **paper boats** online.\n- Launch in March", "Maya") == "Sell paper boats online."
    assert opening_summary("", "Maya").startswith("Maya just started this.")


def test_focus_items_say_what_led_to_them(client):
    """A decision comes with the message or email behind it, and only for people who may see that."""
    def feed(actor_id: str) -> dict:
        res = client.get("/api/focus-feed", headers=_headers(actor_id))
        assert res.status_code == 200, res.text
        return {i["id"]: i for i in res.json()["items"]}

    maya = feed("user-maya")
    said = maya["ff-ev-se-inf-prop"]["origin"]
    assert said["kind"] == "message" and said["who"] == "Maya Chen"
    wrote = maya["ff-ev-se-acme-prop"]["origin"]
    assert wrote["kind"] == "email" and wrote["who"] == "legal@acmefintech.io"
    assert "(s)" not in "".join(i["title"] + i["summary"] for i in maya.values())

    elena = feed("user-elena")
    assert "ff-ev-se-acme-prop" not in elena
    assert "acmefintech" not in str(elena)


def test_zero_trust_rbac_and_guardrail_query(client: TestClient):
    # Maya (L4 admin + executive) sees all 3 WorkNodes
    maya_nodes = client.get("/api/nodes", headers=_headers("user-maya")).json()
    assert {n["id"] for n in maya_nodes} == {"wn-inference-v2", "wn-incident-ws", "wn-client-acme"}

    # Marcus (L3 member + engineering) sees 2 WorkNodes (not Acme executive node)
    marcus_nodes = client.get("/api/nodes", headers=_headers("user-marcus")).json()
    assert {n["id"] for n in marcus_nodes} == {"wn-inference-v2", "wn-incident-ws"}

    # Elena (L1 contractor) sees only 1 WorkNode
    elena_nodes = client.get("/api/nodes", headers=_headers("user-elena")).json()
    assert {n["id"] for n in elena_nodes} == {"wn-inference-v2"}

    # Direct access to restricted nodes is blocked with 403
    assert client.get("/api/nodes/wn-client-acme", headers=_headers("user-elena")).status_code == 403
    assert client.get("/api/nodes/wn-incident-ws", headers=_headers("user-elena")).status_code == 403
    assert client.get("/api/nodes/wn-client-acme", headers=_headers("user-marcus")).status_code == 403

    # Guardrail Query for Maya reveals Acme $480k ARR with provenance citations
    q_maya = client.post(
        "/api/query",
        headers=_headers("user-maya"),
        json={"query": "What is the Acme FinTech ARR and SLA requirement?"},
    )
    assert q_maya.status_code == 200
    qm = q_maya.json()
    assert "$480k" in qm["answer"]
    assert qm["security_audit"]["redacted_count"] == 0
    assert any(c["work_node_id"] == "wn-client-acme" for c in qm["citations"])

    # Guardrail Query for Elena NEVER leaks restricted Acme data and reports redactions
    q_elena = client.post(
        "/api/query",
        headers=_headers("user-elena"),
        json={"query": "What is the Acme FinTech ARR and SLA requirement?"},
    )
    assert q_elena.status_code == 200
    qe = q_elena.json()
    assert "$480k" not in qe["answer"]
    assert "Acme FinTech" not in qe["answer"]
    assert qe["security_audit"]["redacted_count"] >= 2
    # Citations may only point at nodes Elena can access (generic words such as "SLA"
    # can match her own node); restricted nodes must never be cited or titled.
    assert {c["work_node_id"] for c in qe["citations"]} <= {"wn-inference-v2"}
    assert all("Acme" not in (c.get("work_node_title") or "") for c in qe["citations"])
    assert "$480k" not in str(qe["citations"])


def test_stream_synthesizer_planner_approve_reject_and_steer(client: TestClient):
    # 1. Post stream message triggering Context Synthesizer + Execution Planner
    res = client.post(
        "/api/nodes/wn-inference-v2/stream",
        headers=_headers("user-marcus"),
        json={
            "content": "@agent tighten streaming TTFT SLO to 80ms P99 and implement WebTransport fallback in production",
            "trigger_agents": True,
        },
    )
    payload = _stream_agent_results(client, "wn-inference-v2", res)
    assert len(payload["agent_events"]) == 1
    assert len(payload["proposed_mutations"]) >= 2
    assert len(payload["proposed_tasks"]) >= 1

    spec_mut = next(m for m in payload["proposed_mutations"] if m["target_type"] == "living_spec")
    assert "80ms P99" in spec_mut["diff_unified"]
    assert spec_mut["approval_status"] == "pending_approval"

    before_detail = client.get("/api/nodes/wn-inference-v2", headers=_headers("user-maya")).json()
    before_ver = before_detail["node"]["spec_version"]

    # 2. Approve spec mutation and verify Living Spec + Audit Trail
    approve_res = client.post(
        f"/api/focus-feed/mutations/{spec_mut['id']}/approve",
        headers=_headers("user-maya"),
        json={"review_note": "Approved 80ms SLO target"},
    )
    assert approve_res.status_code == 200
    approved = approve_res.json()
    assert approved["approval_status"] == "approved"
    assert approved["reviewed_by_id"] == "user-maya"

    after_detail = client.get("/api/nodes/wn-inference-v2", headers=_headers("user-maya")).json()
    assert after_detail["node"]["spec_version"] == before_ver + 1
    assert "80ms P99" in after_detail["node"]["living_spec"]

    # 3. Post another proposal and test Rejection (spec unchanged)
    res2 = client.post(
        "/api/nodes/wn-inference-v2/stream",
        headers=_headers("user-marcus"),
        json={"content": "@agent add experimental QUIC multicast target 55ms P99"},
    )
    payload2 = _stream_agent_results(client, "wn-inference-v2", res2)
    mut2 = next(m for m in payload2["proposed_mutations"] if m["target_type"] == "living_spec")
    prop_event_id = payload2["agent_events"][0]["id"]

    rej_res = client.post(
        f"/api/focus-feed/mutations/{mut2['id']}/reject",
        headers=_headers("user-maya"),
        json={"review_note": "Skip QUIC multicast for now"},
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["approval_status"] == "rejected"

    detail_after_rej = client.get("/api/nodes/wn-inference-v2", headers=_headers("user-maya")).json()
    assert "QUIC multicast" not in detail_after_rej["node"]["living_spec"]

    # 4. Test Focus Feed Steer flow on a fresh proposal
    res3 = client.post(
        "/api/nodes/wn-inference-v2/stream",
        headers=_headers("user-marcus"),
        json={"content": "@agent add regional edge cache layer"},
    )
    ev3_id = _stream_agent_results(client, "wn-inference-v2", res3)["agent_events"][0]["id"]
    steer_res = client.post(
        f"/api/focus-feed/events/{ev3_id}/steer",
        headers=_headers("user-maya"),
        json={"instruction": "Use Redis Cluster with 500ms TTL instead of local in-memory cache"},
    )
    assert steer_res.status_code == 200
    steered_muts = steer_res.json()["proposed_mutations"]
    assert any("Redis Cluster" in m["diff_unified"] or "Redis Cluster" in m["title"] for m in steered_muts)
    assert prop_event_id != ev3_id


def test_focus_feed_escalate_and_live_room_lifecycle(client: TestClient):
    ff = client.get("/api/focus-feed", headers=_headers("user-maya")).json()
    assert ff["total_open"] >= 1
    target_item = next(i for i in ff["items"] if i["stream_event"] is not None)
    event_id = target_item["stream_event"]["id"]

    # Escalate directly to Live Room
    room_res = client.post(
        f"/api/focus-feed/events/{event_id}/escalate",
        headers=_headers("user-maya"),
    )
    assert room_res.status_code == 200
    room = room_res.json()
    room_id = room["id"]
    assert room["status"] == "active"
    assert len(room["canvas_notes"]) >= 1

    # Question in Live Room -> answered in the background, never blocking the speaker
    q_turn = client.post(
        f"/api/live-rooms/{room_id}/transcript",
        headers=_headers("user-maya"),
        json={"speaker_id": "user-maya", "text": "@room What is our current latency target on Realtime Inference?"},
    )
    assert q_turn.status_code == 200
    assert q_turn.json()["agent_reply_status"] == "queued"
    assert q_turn.json()["agent_reply_segment"] is None
    # TestClient runs background tasks before returning, so the reply is stored now.
    segs = client.get(f"/api/live-rooms/{room_id}", headers=_headers("user-maya")).json()["transcript_segments"]
    reply = next(s for s in segs if s.get("kind") == "agent_reply")
    assert "Realtime Inference" in reply["text"]

    # Ordinary talk: no agent work, no canvas note
    chat_turn = client.post(
        f"/api/live-rooms/{room_id}/transcript",
        headers=_headers("user-maya"),
        json={"text": "Okay, can everyone see my screen? Let's update the dashboard later."},
    )
    assert chat_turn.json()["agent_reply_status"] == "none"
    assert chat_turn.json()["added_canvas_notes"] == []

    # Explicit decision -> canvas note only (no per-sentence LLM proposals)
    d_turn = client.post(
        f"/api/live-rooms/{room_id}/transcript",
        headers=_headers("user-maya"),
        json={
            "speaker_id": "user-maya",
            "text": "Decision: add automated canary rollback when P99 exceeds 110ms and deploy telemetry probe.",
        },
    )
    assert d_turn.status_code == 200
    d_data = d_turn.json()
    assert len(d_data["added_canvas_notes"]) == 1
    assert d_data["proposed_mutations"] == []

    # Summary on demand, then again with nothing new -> reused, no new segment
    s1 = client.post(f"/api/live-rooms/{room_id}/summary", headers=_headers("user-maya"))
    assert s1.status_code == 200, s1.text
    assert s1.json()["reused"] is False
    assert "canary rollback" in s1.json()["summary_segment"]["text"]
    s2 = client.post(f"/api/live-rooms/{room_id}/summary", headers=_headers("user-maya"))
    assert s2.json()["reused"] is True
    assert s2.json()["summary_segment"]["id"] == s1.json()["summary_segment"]["id"]

    # End Live Room -> summary event now, one spec proposal from the meeting's decisions
    end_res = client.post(
        f"/api/live-rooms/{room_id}/end",
        headers=_headers("user-maya"),
    )
    assert end_res.status_code == 200
    end_data = end_res.json()
    assert end_data["room"]["status"] == "ended"
    assert end_data["summary_event"]["event_type"] == "live_room_summary"
    detail = client.get(f"/api/nodes/{room['work_node_id']}", headers=_headers("user-maya")).json()
    room_muts = [m for m in detail["mutations"] if m["source_live_room_id"] == room_id]
    spec_muts = [m for m in room_muts if m["target_type"] == "living_spec"]
    assert len(spec_muts) == 1
    assert "canary rollback" in spec_muts[0]["diff_unified"]


def test_external_comms_bridge_inbound_and_outbound(client: TestClient):
    in_res = client.post(
        "/api/bridge/inbound",
        headers=_headers("user-maya"),
        json={
            "channel": "email",
            "external_from": "sre@partnerbank.com",
            "external_to": "ops@vektorlabs.ai",
            "subject": "URGENT P0: WebSocket jitter and 400ms backpressure spike on us-east-1",
            "raw_body": "Our trading stream experienced 450ms jitter and WebSocket backpressure drops. Please mitigate immediately.",
        },
    )
    assert in_res.status_code == 201
    in_data = in_res.json()
    assert in_data["bridge_message"]["routed_work_node_id"] == "wn-incident-ws"
    assert in_data["stream_event"]["event_type"] == "external_email_in"
    assert in_data["stream_event"]["requires_human_attention"] is True

    # Outbound reply directly from WorkNode stream
    out_res = client.post(
        "/api/bridge/outbound",
        headers=_headers("user-marcus"),
        json={
            "work_node_id": "wn-incident-ws",
            "external_to": "sre@partnerbank.com",
            "subject": "Re: URGENT P0: WebSocket jitter",
            "body": "64KB per-socket ring-buffer hotfix is staged for approval and resolves jitter to 31ms.",
            "in_reply_to_event_id": in_data["stream_event"]["id"],
        },
    )
    assert out_res.status_code == 201
    assert out_res.json()["stream_event"]["event_type"] == "external_email_out"


async def test_openrouter_client_tool_calling_and_config(monkeypatch):
    import httpx
    from app.agents.llm_provider import openrouter_client
    from app.agents.tools import CORE_AGENT_TOOLS

    tool = next(t for t in CORE_AGENT_TOOLS if t.name == "propose_spec_mutation")

    try:
        monkeypatch.setenv("ALLOW_SERVER_CREDENTIAL_FALLBACK", "true")
        # Placeholder / empty keys must report unconfigured
        monkeypatch.setenv("OPENROUTER_API_KEY", "")
        get_settings.cache_clear()
        assert openrouter_client.is_configured is False

        monkeypatch.setenv("OPENROUTER_API_KEY", "your_openrouter_key_here")
        get_settings.cache_clear()
        assert openrouter_client.is_configured is False

        # Valid key enables OpenRouter client when fallback explicitly allowed
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test-key")
        monkeypatch.setenv("OPENROUTER_MODEL", "google/gemini-2.5-flash")
        get_settings.cache_clear()
        assert openrouter_client.is_configured is True

        captured: list[dict] = []

        async def fake_post(self, url, headers=None, json=None, **kwargs):
            captured.append({"url": url, "headers": headers, "json": json})
            if len(captured) == 1:
                body = {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "type": "function",
                                        "function": {
                                            "name": "propose_spec_mutation",
                                            "arguments": '{"title":"Test Patch","rationale":"OpenRouter tool call","section_heading":"## Decisions & Updates","addition_lines":["- Added OpenRouter"]}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                }
            else:
                body = {
                    "choices": [
                        {
                            "message": {
                                "content": '```json\n{"title":"Fenced Patch","rationale":"Fallback","section_heading":"## Decisions & Updates","addition_lines":["- Fenced"]}\n```'
                            }
                        }
                    ]
                }
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

        res1 = await openrouter_client.invoke_tool("system", "user", tool)
        assert res1 is not None
        assert res1["title"] == "Test Patch"
        assert captured[0]["url"] == "https://openrouter.ai/api/v1/chat/completions"
        assert captured[0]["headers"]["Authorization"] == "Bearer sk-or-v1-test-key"
        assert captured[0]["headers"]["HTTP-Referer"] == "http://localhost:3001"
        assert captured[0]["headers"]["X-Title"] == "DecisionContext"
        assert captured[0]["json"]["reasoning"] == {"enabled": False}
        assert captured[0]["json"]["tool_choice"] == {
            "type": "function",
            "function": {"name": "propose_spec_mutation"},
        }

        res2 = await openrouter_client.invoke_tool("system", "user", tool)
        assert res2 is not None
        assert res2["title"] == "Fenced Patch"
    finally:
        openrouter_client.set_model(None)
        monkeypatch.setenv("OPENROUTER_API_KEY", "")
        monkeypatch.setenv("ALLOW_SERVER_CREDENTIAL_FALLBACK", "false")
        get_settings.cache_clear()


def test_settings_participants_webhook_and_crud(client: TestClient, monkeypatch):
    from app.agents.llm_provider import openrouter_client

    # 1. Settings GET & PATCH (live OpenRouter model switch)
    s0 = client.get("/api/settings", headers=_headers("user-maya"))
    assert s0.status_code == 200
    assert s0.json()["webhook_url_path"] == "/api/bridge/webhook/vektor-labs"

    try:
        s1 = client.patch(
            "/api/settings",
            headers=_headers("user-maya"),
            json={"workspace_name": "Vektor Labs HQ", "openrouter_model": "openai/gpt-6-luna"},
        )
        assert s1.status_code == 200
        assert s1.json()["workspace_name"] == "Vektor Labs HQ"
        assert s1.json()["openrouter_model"] == "openai/gpt-6-luna"
    finally:
        openrouter_client.set_model(None)
        client.patch(
            "/api/settings",
            headers=_headers("user-maya"),
            json={"workspace_name": "Vektor Labs", "openrouter_model": s0.json()["openrouter_model"]},
        )

    # 2. Create a new human participant
    p_res = client.post(
        "/api/participants",
        headers=_headers("user-maya"),
        json={
            "kind": "human",
            "name": "Devon Brooks",
            "handle": "devon",
            "role": "member",
            "title": "Staff SRE",
            "clearance_level": 3,
            "scopes": ["engineering", "security"],
        },
    )
    assert p_res.status_code == 201
    assert p_res.json()["handle"] == "devon"

    # 3. Webhook intake endpoint
    wh_res = client.post(
        "/api/bridge/webhook/vektor-labs",
        headers={"X-Bridge-Secret": "test-bridge-secret-123456"},
        json={
            "from": "alerts@pagerduty.com",
            "subject": "WebSocket queue depth saturation on us-east-1",
            "text": "Triggered P0 alert for WebSocket backpressure spike.",
        },
    )
    assert wh_res.status_code == 201
    assert wh_res.json()["routed_work_node_id"] == "wn-incident-ws"

    # 4. Node + Edge + Task create & delete lifecycle
    n_res = client.post(
        "/api/nodes",
        headers=_headers("user-maya"),
        json={"title": "Temp Cleanup Node", "node_type": "decision", "priority": "p2"},
    )
    assert n_res.status_code == 201
    temp_node_id = n_res.json()["id"]

    edge_res = client.post(
        f"/api/nodes/{temp_node_id}/edges",
        headers=_headers("user-maya"),
        json={"target_node_id": "wn-inference-v2", "relation_type": "relates_to"},
    )
    assert edge_res.status_code == 201
    edge_id = edge_res.json()["id"]

    t_res = client.post(
        f"/api/nodes/{temp_node_id}/tasks",
        headers=_headers("user-maya"),
        json={"title": "Disposable task", "assignee_id": "user-maya"},
    )
    assert t_res.status_code == 201
    task_id = t_res.json()["id"]

    assert client.delete(f"/api/tasks/{task_id}", headers=_headers("user-maya")).status_code == 200
    assert (
        client.delete(
            f"/api/nodes/{temp_node_id}/edges/{edge_id}",
            headers=_headers("user-maya"),
        ).status_code
        == 200
    )
    assert client.delete(f"/api/nodes/{temp_node_id}", headers=_headers("user-maya")).status_code == 200
    assert client.get(f"/api/nodes/{temp_node_id}", headers=_headers("user-maya")).status_code == 404

    # 5. Guardrail LLM path strictly isolates RBAC context
    seen_prompts: list[str] = []

    async def fake_generate_text(system_prompt: str, user_prompt: str, **kwargs):
        seen_prompts.append(user_prompt)
        return "Synthesized OpenRouter answer citing [wn-client-acme] ($480k ARR)."

    monkeypatch.setattr(openrouter_client, "generate_text", fake_generate_text)
    monkeypatch.setenv("ALLOW_SERVER_CREDENTIAL_FALLBACK", "true")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test")
    get_settings.cache_clear()
    try:
        qm = client.post(
            "/api/query",
            headers=_headers("user-maya"),
            json={"query": "What is the Acme FinTech ARR?"},
        )
        assert qm.status_code == 200
        assert "Synthesized OpenRouter answer" in qm.json()["answer"]
        assert len(seen_prompts) == 1

        # Elena MUST NOT trigger LLM with restricted Acme context and gets zero citations
        qe = client.post(
            "/api/query",
            headers=_headers("user-elena"),
            json={"query": "What is the Acme FinTech ARR?"},
        )
        assert qe.status_code == 200
        assert qe.json()["citations"] == []
        assert qe.json()["security_audit"]["redacted_count"] >= 2
        assert len(seen_prompts) == 1
    finally:
        monkeypatch.setenv("OPENROUTER_API_KEY", "")
        monkeypatch.setenv("ALLOW_SERVER_CREDENTIAL_FALLBACK", "false")
        get_settings.cache_clear()


def test_real_auth_invites_attachments_worker_and_webrtc_signaling(client: TestClient):
    # 1. Register a brand-new customer workspace
    reg = client.post(
        "/api/auth/register",
        json={
            "workspace_name": "Acme Robotics",
            "name": "Alice Founder",
            "email": "alice@acmerobotics.io",
            "password": "securepassword123",
            "template": "product_launch",
        },
    )
    assert reg.status_code == 201
    reg_data = reg.json()
    token = reg_data["access_token"]
    auth_headers = {"Authorization": f"Bearer {token}"}

    # Verify /api/auth/me and strict workspace isolation (no Vektor Labs nodes!)
    me = client.get("/api/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["actor"]["email"] == "alice@acmerobotics.io"

    ws = client.get("/api/workspace", headers=auth_headers).json()
    node_ids = {n["id"] for n in ws["work_nodes"]}
    assert "wn-inference-v2" not in node_ids
    assert len(node_ids) == 1
    cust_node_id = ws["work_nodes"][0]["id"]

    # Login check
    login_res = client.post(
        "/api/auth/login",
        json={"email": "alice@acmerobotics.io", "password": "securepassword123"},
    )
    assert login_res.status_code == 200
    assert login_res.json()["actor"]["id"] == reg_data["actor"]["id"]

    # 2. Invite & accept invite flow
    inv = client.post(
        "/api/auth/invites",
        headers=auth_headers,
        json={"email": "bob@acmerobotics.io", "role": "member", "clearance_level": 3, "scopes": ["engineering"]},
    )
    assert inv.status_code == 201
    inv_token = inv.json()["token"]
    lookup = client.get(f"/api/auth/invites/{inv_token}")
    assert lookup.status_code == 200
    assert lookup.json()["valid"] is True
    assert lookup.json()["workspace_name"] == "Acme Robotics"

    acc = client.post(
        "/api/auth/accept-invite",
        json={
            "token": inv_token,
            "name": "Bob Engineer",
            "email": "bob@acmerobotics.io",
            "password": "bobpassword123",
        },
    )
    assert acc.status_code == 201
    bob_headers = {"Authorization": f"Bearer {acc.json()['access_token']}"}
    assert acc.json()["workspace"]["id"] == reg_data["workspace"]["id"]

    # 3. File Attachment upload, text extraction, download & delete
    up = client.post(
        f"/api/nodes/{cust_node_id}/attachments",
        headers=auth_headers,
        files={"file": ("launch_notes.md", b"# Launch Plan\nTarget 99.99% uptime", "text/markdown")},
    )
    assert up.status_code == 201
    att_id = up.json()["id"]
    assert "99.99% uptime" in up.json()["extracted_text"]

    dl = client.get(f"/api/attachments/{att_id}/download", headers=bob_headers)
    assert dl.status_code == 200
    assert b"Launch Plan" in dl.content

    # 4. Cross-workspace tasks, AI worker task execution, AI spec drafting & version restore
    tasks = client.get("/api/tasks", headers=auth_headers).json()
    assert len(tasks) >= 1
    task_id = tasks[0]["id"]

    run_res = client.post(f"/api/tasks/{task_id}/run-agent", headers=auth_headers)
    assert run_res.status_code == 200
    assert run_res.json()["task"]["agent_output"]

    draft_res = client.post(
        f"/api/nodes/{cust_node_id}/draft-spec",
        headers=auth_headers,
        json={"brief": "Ship automated robotics telemetry dashboard with 50ms edge alerts"},
    )
    assert draft_res.status_code == 200
    assert "telemetry dashboard" in draft_res.json()["node"]["living_spec"].lower()
    v_after_draft = draft_res.json()["node"]["spec_version"]

    detail = client.get(f"/api/nodes/{cust_node_id}", headers=auth_headers).json()
    assert len(detail["attachments"]) == 1
    spec_mut = next(m for m in detail["mutations"] if m["target_type"] == "living_spec")

    restore_res = client.post(
        f"/api/nodes/{cust_node_id}/mutations/{spec_mut['id']}/restore",
        headers=auth_headers,
    )
    assert restore_res.status_code == 200
    assert restore_res.json()["spec_version"] == v_after_draft + 1

    assert client.delete(f"/api/attachments/{att_id}", headers=auth_headers).status_code == 200

    # 5. Settings secret masking (saving API key & SMTP password returns booleans only)
    s_patch = client.patch(
        "/api/settings",
        headers=auth_headers,
        json={
            "openrouter_api_key": "sk-or-v1-secret-customer-key",
            "smtp_host": "smtp.example.com",
            "smtp_password": "super-secret-smtp-password",
        },
    )
    assert s_patch.status_code == 200
    s_body = s_patch.json()
    assert s_body["openrouter_key_saved"] is True
    assert s_body["openrouter_live"] is True
    assert s_body["smtp_configured"] is True
    assert "sk-or-v1-secret-customer-key" not in str(s_body)
    assert "super-secret-smtp-password" not in str(s_body)

    # Clear key cleanly so subsequent tests aren't affected
    client.patch("/api/settings", headers=auth_headers, json={"openrouter_api_key": ""})

    # 6. Multi-peer WebRTC signaling WebSocket relay via single-use WS tickets
    room = client.post(f"/api/nodes/{cust_node_id}/live-room", headers=auth_headers).json()
    room_id = room["id"]
    t_alice = client.post(
        "/api/auth/ws-ticket", headers=auth_headers, json={"scope": f"room:{room_id}"}
    ).json()["ticket"]
    t_bob = client.post(
        "/api/auth/ws-ticket", headers=bob_headers, json={"scope": f"room:{room_id}"}
    ).json()["ticket"]
    with client.websocket_connect(f"/ws/room/{room_id}?ticket={t_alice}") as ws_alice:
        hello_a = ws_alice.receive_json()
        assert hello_a["type"] == "room.peers"
        with client.websocket_connect(f"/ws/room/{room_id}?ticket={t_bob}") as ws_bob:
            hello_b = ws_bob.receive_json()
            assert hello_b["type"] == "room.peers"
            assert reg_data["actor"]["id"] in hello_b["peers"]
            joined_msg = ws_alice.receive_json()
            assert joined_msg["type"] == "peer.joined"

            ws_bob.send_json(
                {
                    "type": "webrtc.offer",
                    "target_peer_id": reg_data["actor"]["id"],
                    "payload": {"sdp": "v=0-mock-sdp"},
                }
            )
            relayed = ws_alice.receive_json()
            assert relayed["type"] == "webrtc.offer"
            assert relayed["payload"]["sdp"] == "v=0-mock-sdp"


def test_stream_post_survives_agent_failure(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    import app.routers.stream as stream_router

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("simulated LLM outage")

    monkeypatch.setattr(stream_router, "run_context_synthesizer", _boom)
    # Fresh client: earlier tests leave a session cookie on the shared one.
    client = TestClient(app)
    res = client.post(
        "/api/nodes/wn-inference-v2/stream",
        headers=_headers("user-maya"),
        json={"content": "@agent tighten cold-start budget to 2s", "trigger_agents": True},
    )
    assert res.status_code == 201, res.text
    assert res.json()["agents_status"] == "queued"
    human_id = res.json()["human_event"]["id"]

    detail = client.get("/api/nodes/wn-inference-v2", headers=_headers("user-maya")).json()
    assert any(e["id"] == human_id for e in detail["stream_events"])
    assert not any(m["source_event_id"] == human_id for m in detail["mutations"])


def test_live_room_media_token_mesh_and_livekit(monkeypatch: pytest.MonkeyPatch):
    import base64
    import hashlib
    import hmac as _hmac
    import json as _json
    import time as _time

    c = TestClient(app)  # fresh client: no session cookie from earlier tests
    room = c.post("/api/nodes/wn-incident-ws/live-room", headers=_headers("user-maya"), json={})
    assert room.status_code == 200, room.text
    room_id = room.json()["id"]

    # No media server configured -> peer-to-peer mesh.
    mesh = c.post(f"/api/live-rooms/{room_id}/media-token", headers=_headers("user-maya"))
    assert mesh.status_code == 200, mesh.text
    m = mesh.json()
    assert (m["provider"], m["room_name"], m["url"], m["token"]) == ("mesh", room_id, None, None)
    assert m["ice_servers"] == [{"urls": ["stun:stun.l.google.com:19302"]}]

    # With a TURN relay configured, the mesh gets short-lived TURN REST credentials.
    settings = get_settings()
    turn_secret = "turn-test-secret-0123456789-abcdefghijkl"
    monkeypatch.setattr(settings, "turn_urls", "turn:192.0.2.1:3478?transport=tcp")
    monkeypatch.setattr(settings, "turn_secret", turn_secret)
    ice = c.post(f"/api/live-rooms/{room_id}/media-token", headers=_headers("user-maya")).json()["ice_servers"][0]
    assert ice["urls"] == ["turn:192.0.2.1:3478?transport=tcp"]
    expiry, ident = ice["username"].split(":")
    assert ident == "user-maya" and int(expiry) > _time.time()
    expected = base64.b64encode(_hmac.new(turn_secret.encode(), ice["username"].encode(), hashlib.sha1).digest()).decode()
    assert ice["credential"] == expected

    secret = "lk-test-secret-0123456789-abcdefghijklmnop"
    monkeypatch.setattr(settings, "livekit_url", "ws://localhost:7880")
    monkeypatch.setattr(settings, "livekit_api_key", "lk_test")
    monkeypatch.setattr(settings, "livekit_api_secret", secret)

    lk = c.post(f"/api/live-rooms/{room_id}/media-token", headers=_headers("user-maya")).json()
    assert lk["provider"] == "livekit" and lk["url"] == "ws://localhost:7880"
    header_b64, claims_b64, sig_b64 = lk["token"].split(".")
    expected_sig = _hmac.new(secret.encode(), f"{header_b64}.{claims_b64}".encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode() == sig_b64
    claims = _json.loads(base64.urlsafe_b64decode(claims_b64 + "=" * (-len(claims_b64) % 4)))
    assert claims["iss"] == "lk_test" and claims["sub"] == "user-maya"
    assert claims["video"]["room"] == room_id and claims["video"]["roomJoin"] is True
    assert "roomAdmin" not in claims["video"]
    assert claims["exp"] > _time.time()

    # Elena (L1 contractor) can't access this node, so gets no media token.
    denied = c.post(f"/api/live-rooms/{room_id}/media-token", headers=_headers("user-elena"))
    assert denied.status_code == 403

    # Ended rooms hand out no tokens (LiveKit DeleteRoom is best-effort and unreachable here).
    assert c.post(f"/api/live-rooms/{room_id}/end", headers=_headers("user-maya")).status_code == 200
    ended = c.post(f"/api/live-rooms/{room_id}/media-token", headers=_headers("user-maya"))
    assert ended.status_code == 409


@pytest.mark.asyncio
async def test_ai_failures_are_reported_and_reasoning_only_models_work(monkeypatch):
    import httpx
    from app.agents.llm_provider import AIConnection, OpenRouterClient
    from app.agents.tools import ToolDefinition

    sent: list[dict] = []

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        sent.append(json)
        req = httpx.Request("POST", url)
        if json["model"] == "old/retired":
            return httpx.Response(404, json={"error": {"message": "no longer available"}}, request=req)
        if json["reasoning"].get("enabled") is False:
            message = "Reasoning is mandatory for this endpoint and cannot be disabled."
            return httpx.Response(400, json={"error": {"message": message}}, request=req)
        if isinstance(json.get("tool_choice"), dict):
            message = "This model does not support forced tool use. Use automatic tool choice."
            return httpx.Response(400, json={"error": {"message": message}}, request=req)
        content = '{"title": "T"}' if json.get("tools") else "hello"
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]}, request=req)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    client = OpenRouterClient()

    def conn(key: str, model: str) -> AIConnection:
        return client.connection({"openrouter_api_key": key, "openrouter_model": model})

    # A retired model still falls back to offline logic, but the reason is kept for the settings page
    assert await client.generate_text("s", "u", connection=conn("k1", "old/retired")) is None
    assert client.error_for(conn("k1", "old/retired")) == "no longer available (HTTP 404)"
    # ... and only for the workspace whose key it was
    assert client.error_for(conn("k2", "old/retired")) is None

    # Refused without reasoning: retried with it at once, and not refused a second time
    sent.clear()
    assert await client.generate_text("s", "u", max_tokens=100, connection=conn("k1", "new/thinker")) == "hello"
    assert await client.generate_text("s", "u", max_tokens=100, connection=conn("k1", "new/thinker")) == "hello"
    assert [m["reasoning"] for m in sent] == [{"enabled": False}, {"effort": "low"}, {"effort": "low"}]
    assert sent[1]["max_tokens"] > 100
    assert client.error_for(conn("k1", "new/thinker")) is None

    # A model can refuse both options, one after the other
    tool = ToolDefinition(name="propose", description="d", parameters={"type": "object"})
    assert await client.invoke_tool("s", "u", tool, connection=conn("k1", "new/both")) == {"title": "T"}
    assert sent[-1]["tool_choice"] == "auto" and "propose tool" in sent[-1]["messages"][0]["content"]
    assert sent[-1]["reasoning"] == {"effort": "low"}
