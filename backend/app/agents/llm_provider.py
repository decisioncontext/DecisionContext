from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import re
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.agents.tools import ToolDefinition
from app.config import get_settings
from app.core.auth import hash_token
from app.core.net_safety import is_internal_host

logger = logging.getLogger("decisioncontext.llm")
REQUEST_TIMEOUT_SECONDS = 25.0
CUSTOM_TIMEOUT_SECONDS = 90.0  # models on a company's own hardware can be slow
REASONING_TOKEN_ALLOWANCE = 2000

PROVIDERS = ("openrouter", "bedrock", "custom")
AWS_REGION_RE = re.compile(r"[a-z]{2}(-[a-z]+)+-\d")

FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _strip_code_fence(text: str) -> str:
    return FENCE_RE.sub("", text.strip()).strip()


@dataclass(frozen=True)
class AIConnection:
    """Where a request goes: one provider with its address, key and model."""

    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""
    region: str = ""
    aws_credentials: bool = False  # sign with the server's own AWS identity instead of a key
    trusted_url: bool = True  # False: typed in by a workspace admin, so it must not be internal

    @property
    def usable(self) -> bool:
        if not self.model:
            return False
        if self.provider == "custom":
            return bool(self.base_url)  # a key is optional: Ollama and vLLM often have none
        return bool(self.api_key or self.aws_credentials)

    @property
    def url(self) -> str:
        if self.provider == "bedrock":
            return f"{self.base_url}/model/{quote(self.model, safe='')}/converse"
        return f"{self.base_url}/chat/completions"

    @property
    def fingerprint(self) -> tuple[str, str]:
        return hash_token(f"{self.provider}|{self.base_url}|{self.api_key}"), self.model


def clean_base_url(url: str) -> str:
    """Accept what people paste, including the full chat address. Raises ValueError if unusable."""
    cleaned = url.strip().rstrip("/").removesuffix("/chat/completions").rstrip("/")
    parts = urlsplit(cleaned)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("The server address must start with http:// or https://")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The server address must not contain a password, ? or #")
    return cleaned


async def check_base_url(url: str) -> None:
    """Raises ValueError if a workspace may not use this address. Looks the host up again each time."""
    settings = get_settings()
    if not settings.is_production or settings.allow_private_ai_hosts:
        return
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if await asyncio.to_thread(is_internal_host, parts.hostname or "", port):
        raise ValueError(
            "This address is inside the server's private network. "
            "To allow that, set ALLOW_PRIVATE_AI_HOSTS=true on the server"
        )


def _error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        error = data.get("error") or data.get("message") or data.get("Message")
        return str(error["message"] if isinstance(error, dict) else error or "The AI provider returned an error")
    except Exception:
        return "The AI provider returned an error"


def _with_reasoning(payload: dict[str, Any]) -> dict[str, Any]:
    """For models that refuse to run without reasoning: as little as possible, with room for it."""
    out = {**payload, "reasoning": {"effort": "low"}}
    if "max_tokens" in out:
        out["max_tokens"] += REASONING_TOKEN_ALLOWANCE
    return out


def _with_free_tool_choice(payload: dict[str, Any]) -> dict[str, Any]:
    """For models that cannot be forced to call a tool: ask for it in words."""
    if "tools" not in payload:
        return payload
    system, *rest = payload["messages"]
    name = payload["tools"][0]["function"]["name"]
    asked = {**system, "content": f"{system['content']}\n\nAnswer only by calling the {name} tool."}
    return {**payload, "tool_choice": "auto", "messages": [asked, *rest]}


def _with_completion_tokens(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    if "max_tokens" in out:
        out["max_completion_tokens"] = out.pop("max_tokens")
    return out


def _without_temperature(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k != "temperature"}


# How to change a request so that a model accepts it, and what its refusal says.
ADAPTATIONS = {
    "reasoning": (_with_reasoning, re.compile("reasoning is mandatory")),
    "tool_choice": (_with_free_tool_choice, re.compile("forced tool use|tool_?choice")),
    "max_tokens": (_with_completion_tokens, re.compile("max_completion_tokens")),
    "temperature": (_without_temperature, re.compile("temperature")),
}


def _to_converse(payload: dict[str, Any]) -> dict[str, Any]:
    """The same request in the format of Bedrock's Converse API."""
    system, *rest = payload["messages"]
    limits = {"maxTokens": payload.get("max_tokens"), "temperature": payload.get("temperature")}
    out: dict[str, Any] = {
        "system": [{"text": system["content"]}],
        "messages": [{"role": m["role"], "content": [{"text": m["content"]}]} for m in rest],
        "inferenceConfig": {k: v for k, v in limits.items() if v is not None},
    }
    if "tools" in payload:
        functions = [t["function"] for t in payload["tools"]]
        choice = payload["tool_choice"]
        out["toolConfig"] = {
            "tools": [
                {
                    "toolSpec": {
                        "name": f["name"],
                        "description": f["description"],
                        "inputSchema": {"json": f["parameters"]},
                    }
                }
                for f in functions
            ],
            "toolChoice": {"auto": {}} if choice == "auto" else {"tool": {"name": functions[0]["name"]}},
        }
    return out


def _from_converse(data: dict[str, Any]) -> dict[str, Any]:
    blocks = ((data.get("output") or {}).get("message") or {}).get("content") or []
    message = {
        "content": "".join(b["text"] for b in blocks if "text" in b),
        "tool_calls": [
            {"function": {"name": b["toolUse"]["name"], "arguments": b["toolUse"]["input"]}}
            for b in blocks
            if "toolUse" in b
        ],
    }
    return {"choices": [{"message": message}]}


def _sign_for_aws(url: str, body: bytes, region: str) -> dict[str, str]:
    """Headers signed with the server's own AWS identity. Blocks: a role's credentials are fetched."""
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.session import get_session

    credentials = get_session().get_credentials()
    if credentials is None:
        raise RuntimeError("The server has no AWS credentials")
    request = AWSRequest("POST", url, data=body, headers={"Content-Type": "application/json"})
    SigV4Auth(credentials.get_frozen_credentials(), "bedrock", region).add_auth(request)
    return dict(request.headers.items())


class OpenRouterClient:
    """The only way agents reach an AI model: OpenRouter, Amazon Bedrock or an OpenAI-compatible server.

    Requests are written once in the chat-completions format and translated for Bedrock.
    """

    def __init__(self) -> None:
        self._model_override: str | None = None
        self.last_error: str | None = None
        self.last_model_used: str | None = None
        self._errors: dict[tuple[str, str], str] = {}
        self._adaptations: dict[tuple[str, str], set[str]] = {}

    @property
    def active_model(self) -> str:
        if self._model_override and self._model_override.strip():
            return self._model_override.strip()
        return get_settings().openrouter_model

    def set_model(self, model: str | None) -> str:
        cleaned = (model or "").strip()
        self._model_override = cleaned or None
        return self.active_model

    def resolve_key(
        self,
        override_key: str | None = None,
        *,
        allow_server_fallback: bool | None = None,
    ) -> str:
        settings = get_settings()
        allow_fb = (
            settings.allow_server_credential_fallback
            if allow_server_fallback is None
            else allow_server_fallback
        )
        candidate = (override_key or "").strip()
        if not candidate and allow_fb:
            candidate = (settings.openrouter_api_key or "").strip()
        if not candidate or candidate.startswith("your_"):
            return ""
        return candidate

    def connection(self, integrations: dict[str, Any] | None = None) -> AIConnection:
        """The workspace's own provider, or the server's where that is allowed.

        Expects decrypted integrations. A server key is never sent to an address or region that a
        workspace chose.
        """
        settings = get_settings()
        integ = {k: str(v or "").strip() for k, v in (integrations or {}).items()}
        allow_fb = settings.allow_server_credential_fallback
        provider = integ.get("ai_provider") or (
            settings.ai_provider if allow_fb and not integ.get("openrouter_api_key") else "openrouter"
        )
        key = integ.get(f"{provider}_api_key", "")
        model = integ.get(f"{provider}_model", "")

        if provider == "bedrock":
            region = integ.get("bedrock_region") or settings.bedrock_region
            server = allow_fb and not key and region == settings.bedrock_region
            return AIConnection(
                provider,
                model or settings.bedrock_model,
                api_key=key or (settings.bedrock_api_key.strip() if server else ""),
                base_url=f"https://bedrock-runtime.{region}.amazonaws.com",
                region=region,
                aws_credentials=server
                and settings.bedrock_use_aws_credentials
                and not settings.bedrock_api_key.strip(),
            )
        if provider == "custom":
            own_url = integ.get("custom_base_url", "")
            if own_url or not allow_fb:
                return AIConnection(provider, model, api_key=key, base_url=own_url, trusted_url=False)
            return AIConnection(
                provider,
                model or settings.custom_ai_model.strip(),
                api_key=key or settings.custom_ai_api_key.strip(),
                base_url=settings.custom_ai_base_url.strip().rstrip("/"),
            )
        return AIConnection(
            "openrouter",
            model or self.active_model,
            api_key=self.resolve_key(key),
            base_url=settings.openrouter_base_url.rstrip("/"),
        )

    @property
    def is_configured(self) -> bool:
        return self.connection().usable

    def _headers(self, conn: AIConnection) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if conn.api_key:
            headers["Authorization"] = f"Bearer {conn.api_key}"
        if conn.provider == "openrouter":
            settings = get_settings()
            headers["HTTP-Referer"] = settings.openrouter_http_referer
            headers["X-Title"] = settings.openrouter_app_name
        return headers

    def error_for(self, conn: AIConnection) -> str | None:
        """Why the latest request over this connection failed; None if it worked or none was made.

        Kept per process: with several server processes, each knows only its own requests.
        """
        return self._errors.get(conn.fingerprint)

    def _record_failure(self, exc: Exception, conn: AIConnection) -> None:
        # Callers fall back to offline logic, so without this nobody would learn that AI is broken.
        if isinstance(exc, httpx.TimeoutException):
            message = "The AI provider took too long to answer"
        elif isinstance(exc, httpx.ConnectError):
            message = f"Could not reach {urlsplit(conn.base_url).netloc}"
        else:
            message = str(exc)[:240] or type(exc).__name__
        self.last_error = message
        self._errors[conn.fingerprint] = message
        logger.warning("AI request to %s failed; using offline logic instead: %s", conn.model, message)

    async def _send(
        self, client: httpx.AsyncClient, conn: AIConnection, body: dict[str, Any]
    ) -> httpx.Response:
        if conn.provider == "bedrock":
            body = _to_converse(body)
        if conn.aws_credentials:
            raw = json.dumps(body).encode()
            headers = await asyncio.to_thread(_sign_for_aws, conn.url, raw, conn.region)
            return await client.post(conn.url, headers=headers, content=raw)
        return await client.post(conn.url, headers=self._headers(conn), json=body)

    async def _complete(self, payload: dict[str, Any], conn: AIConnection) -> dict[str, Any]:
        """Send a request, adapting it if the model refuses an option we use by default."""
        payload = {"model": conn.model, **payload}
        if conn.provider == "openrouter":
            payload["reasoning"] = {"enabled": False}
        elif "max_tokens" in payload:
            # There is no common way to turn reasoning off elsewhere, and it counts towards the limit.
            payload["max_tokens"] += REASONING_TOKEN_ALLOWANCE
        if not conn.trusted_url:
            await check_base_url(conn.base_url)

        adapted = self._adaptations.setdefault((conn.base_url, conn.model), set())
        timeout = CUSTOM_TIMEOUT_SECONDS if conn.provider == "custom" else REQUEST_TIMEOUT_SECONDS
        async with httpx.AsyncClient(timeout=timeout) as client:
            while True:
                body = payload
                for name in adapted:
                    body = ADAPTATIONS[name][0](body)
                resp = await self._send(client, conn, body)
                if resp.status_code != 400:
                    break
                refusal = _error_message(resp).lower()
                needed = next(
                    (n for n, (_, says) in ADAPTATIONS.items() if n not in adapted and says.search(refusal)),
                    None,
                )
                if needed is None:
                    break
                adapted.add(needed)  # remembered, so only the first request pays for the retry
        if resp.status_code >= 400:
            raise RuntimeError(f"{_error_message(resp)} (HTTP {resp.status_code})")
        data = resp.json()
        self.last_error = None
        self._errors.pop(conn.fingerprint, None)
        self.last_model_used = conn.model
        return _from_converse(data) if conn.provider == "bedrock" else data

    async def invoke_tool(
        self,
        system_prompt: str,
        user_prompt: str,
        tool: ToolDefinition,
        connection: AIConnection | None = None,
    ) -> dict[str, Any] | None:
        conn = connection or self.connection()
        if not conn.usable:
            return None

        payload = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": tool.name}},
            "temperature": 0.2,
        }

        try:
            data = await self._complete(payload, conn)
            choices = data.get("choices") or []
            if not choices:
                return None

            message = choices[0].get("message") or {}
            tool_calls = message.get("tool_calls") or []
            if tool_calls:
                matched = next(
                    (
                        tc
                        for tc in tool_calls
                        if (tc.get("function") or {}).get("name") == tool.name
                    ),
                    tool_calls[0],
                )
                raw_args = (matched.get("function") or {}).get("arguments")
                if isinstance(raw_args, dict):
                    return raw_args
                if isinstance(raw_args, str) and raw_args.strip():
                    parsed = json.loads(raw_args)
                    if isinstance(parsed, dict):
                        return parsed

            content = message.get("content")
            if isinstance(content, str) and content.strip():
                parsed = json.loads(_strip_code_fence(content))
                if isinstance(parsed, dict):
                    return parsed
        except Exception as exc:
            self._record_failure(exc, conn)
            return None
        return None

    async def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.25,
        max_tokens: int = 900,
        connection: AIConnection | None = None,
    ) -> str | None:
        conn = connection or self.connection()
        if not conn.usable:
            return None

        payload = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        try:
            data = await self._complete(payload, conn)
            choices = data.get("choices") or []
            if not choices:
                return None
            content = (choices[0].get("message") or {}).get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
        except Exception as exc:
            self._record_failure(exc, conn)
            return None
        return None


openrouter_client = OpenRouterClient()
