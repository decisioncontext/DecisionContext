"""AI providers other than OpenRouter: Amazon Bedrock and OpenAI-compatible servers."""
from __future__ import annotations

import os
import tempfile

os.environ.update(
    DATABASE_URL=f"sqlite+aiosqlite:///{tempfile.mkdtemp()}/providers.db",
    AUTH_SECRET_KEY="test-secret-key-for-ai-providers-0123456789",
    APP_ENV="test",
    ENABLE_SAMPLE_WORKSPACE="true",
    AUTO_CREATE_TABLES="true",
    OPENROUTER_API_KEY="",
)

from botocore.session import get_session
from botocore.validate import ParamValidator
from fastapi.testclient import TestClient
import httpx
import pytest

from app.agents.llm_provider import OpenRouterClient, check_base_url
from app.agents.tools import CORE_AGENT_TOOLS
from app.config import get_settings
from app.main import app

get_settings.cache_clear()
H = {"X-Actor-Id": "user-maya", "X-Requested-With": "DecisionContext"}
TOOL = CORE_AGENT_TOOLS[0]


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def env(monkeypatch):
    def set_env(**values):
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        get_settings.cache_clear()

    yield set_env
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def sent(monkeypatch):
    """Requests to the AI provider, answered by `sent.reply(body)`."""

    class Sent(list):
        reply = staticmethod(lambda body: (200, {}))

    calls = Sent()

    async def fake_post(self, url, headers=None, json=None, content=None, **kwargs):
        import json as jsonlib

        body = json if json is not None else jsonlib.loads(content)
        calls.append({"url": url, "headers": headers, "body": body})
        status, data = calls.reply(body)
        return httpx.Response(status, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return calls


def _bedrock(body):
    if "temperature" in body["inferenceConfig"]:
        return 400, {"message": "The model returned: `temperature` is deprecated for this model."}
    if "tool" in body.get("toolConfig", {}).get("toolChoice", {}):
        return 400, {"message": 'tool_choice: type "tool" and "any" are not supported for this model.'}
    thinking = {"reasoningContent": {"reasoningText": {"text": "hmm"}}}
    answer = (
        {"toolUse": {"toolUseId": "1", "name": TOOL.name, "input": {"title": "T"}}}
        if "toolConfig" in body
        else {"text": "hello"}
    )
    return 200, {"output": {"message": {"role": "assistant", "content": [thinking, answer]}}}


@pytest.mark.asyncio
async def test_bedrock_requests_match_aws_and_adapt_to_new_models(sent):
    sent.reply = _bedrock
    ai = OpenRouterClient()
    conn = ai.connection({"ai_provider": "bedrock", "bedrock_api_key": "k", "bedrock_region": "eu-west-1"})

    assert await ai.invoke_tool("sys", "user", TOOL, connection=conn) == {"title": "T"}
    assert await ai.generate_text("sys", "user", max_tokens=100, connection=conn) == "hello"
    assert len(sent) == 4  # two refusals, then both kinds of request work at once
    assert sent[0]["url"] == (
        "https://bedrock-runtime.eu-west-1.amazonaws.com/model/global.anthropic.claude-haiku-5-5/converse"
    )
    assert sent[0]["headers"]["Authorization"] == "Bearer k"
    assert "HTTP-Referer" not in sent[0]["headers"]
    assert sent[-1]["body"]["inferenceConfig"]["maxTokens"] > 100  # room for reasoning

    # AWS's own description of the API accepts every request we made
    shape = get_session().get_service_model("bedrock-runtime").operation_model("Converse").input_shape
    for call in sent:
        report = ParamValidator().validate({"modelId": "m", **call["body"]}, shape)
        assert not report.has_errors(), report.generate_report()


@pytest.mark.asyncio
async def test_bedrock_can_use_the_servers_own_aws_identity(sent, env):
    sent.reply = _bedrock
    env(
        ALLOW_SERVER_CREDENTIAL_FALLBACK="true",
        AI_PROVIDER="bedrock",
        BEDROCK_USE_AWS_CREDENTIALS="true",
        AWS_ACCESS_KEY_ID="AKIDEXAMPLE",
        AWS_SECRET_ACCESS_KEY="example",
    )
    ai = OpenRouterClient()
    assert await ai.generate_text("sys", "user") == "hello"
    signature = sent[0]["headers"]["Authorization"]
    assert signature.startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/") and "/us-east-1/bedrock/" in signature

    # A workspace that has not been allowed to use it gets nothing
    env(ALLOW_SERVER_CREDENTIAL_FALLBACK="false")
    assert not ai.connection({"ai_provider": "bedrock"}).usable


@pytest.mark.asyncio
async def test_openai_compatible_servers(sent):
    def openai(body):
        if "reasoning" in body:
            return 400, {"error": {"message": "Unrecognized request argument supplied: reasoning"}}
        if "max_tokens" in body:
            return 400, {
                "error": {"message": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."}
            }
        return 200, {"choices": [{"message": {"content": "hello"}}]}

    sent.reply = openai
    ai = OpenRouterClient()
    conn = ai.connection({"ai_provider": "custom", "custom_base_url": "http://gpu:8000/v1", "custom_model": "m"})
    assert await ai.generate_text("sys", "user", connection=conn) == "hello"
    assert sent[-1]["url"] == "http://gpu:8000/v1/chat/completions"
    assert "Authorization" not in sent[-1]["headers"]  # no key needed

    sent.reply = lambda body: (500, {"error": "out of memory"})
    assert await ai.generate_text("sys", "user", connection=conn) is None
    assert ai.error_for(conn) == "out of memory (HTTP 500)"


def test_a_server_key_never_goes_to_an_address_a_workspace_chose(env):
    env(
        ALLOW_SERVER_CREDENTIAL_FALLBACK="true",
        CUSTOM_AI_BASE_URL="https://ai.company.test/v1",
        CUSTOM_AI_API_KEY="server-key",
        CUSTOM_AI_MODEL="m",
        BEDROCK_API_KEY="server-aws",
    )
    ai = OpenRouterClient()
    assert ai.connection({"ai_provider": "custom"}).api_key == "server-key"
    own = ai.connection({"ai_provider": "custom", "custom_base_url": "https://elsewhere.test/v1"})
    assert own.api_key == "" and own.trusted_url is False
    assert ai.connection({"ai_provider": "bedrock"}).api_key == "server-aws"
    assert not ai.connection({"ai_provider": "bedrock", "bedrock_region": "eu-west-1"}).usable


@pytest.mark.asyncio
async def test_internal_addresses_are_refused_in_production(env, monkeypatch):
    monkeypatch.setattr(type(get_settings()), "is_production", property(lambda self: True))
    for url in ("http://localhost:11434/v1", "http://169.254.169.254/v1", "http://10.0.0.5/v1", "http://[::1]/v1"):
        with pytest.raises(ValueError):
            await check_base_url(url)
    await check_base_url("https://8.8.8.8/v1")
    env(ALLOW_PRIVATE_AI_HOSTS="true")
    await check_base_url("http://localhost:11434/v1")


def test_settings_keep_each_providers_key_apart_and_search_uses_it(client, sent):
    def patch(**body):
        return client.patch("/api/settings", headers=H, json=body)

    assert patch(openrouter_api_key="or-key").json()["ai"]["provider"] == "openrouter"

    # Search must send the real key, not the encrypted one from the database
    sent.reply = lambda body: (200, {"choices": [{"message": {"content": "An answer."}}]})
    answer = client.post("/api/query", headers=H, json={"query": "What is the latency target?"})
    assert answer.status_code == 200 and "An answer." in answer.json()["answer"]
    assert sent[-1]["headers"]["Authorization"] == "Bearer or-key"

    ai = patch(ai_provider="bedrock", ai_region="eu-west-1").json()["ai"]
    assert ai["live"] is False and ai["providers"]["openrouter"]["key_saved"] is True
    assert patch(ai_region="evil.test/#").status_code == 422
    ai = patch(ai_api_key="aws-key", ai_model="amazon.nova-pro-v1:0").json()["ai"]
    assert ai["live"] is True and "aws-key" not in str(ai)
    sent.reply = _bedrock
    assert client.post("/api/settings/test-ai", headers=H).json() == {
        "ok": True,
        "message": "amazon.nova-pro-v1:0 is working.",
    }
    assert "/model/amazon.nova-pro-v1%3A0/converse" in sent[-1]["url"]

    ai = patch(
        ai_provider="custom", ai_base_url="https://a.test/v1/chat/completions/", ai_model="m", ai_api_key="a-key"
    ).json()["ai"]
    assert ai["custom_base_url"] == "https://a.test/v1" and ai["providers"]["custom"]["key_saved"] is True
    # Another address must not receive the first one's key
    assert patch(ai_base_url="https://b.test/v1").json()["ai"]["providers"]["custom"]["key_saved"] is False
    assert patch(ai_base_url="file:///etc/passwd").status_code == 422

    ai = patch(ai_provider="openrouter").json()["ai"]
    assert ai["live"] is True and ai["model"] == "anthropic/claude-haiku-5.5"
    member = {**H, "X-Actor-Id": "user-marcus"}
    assert client.patch("/api/settings", headers=member, json={"ai_provider": "custom"}).status_code == 403
