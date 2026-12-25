from functools import lru_cache
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

_WEAK_SECRET_SUBSTRINGS = (
    "change-in-prod",
    "change-this",
    "dev-secret",
    "decisioncontext-dev",
    "1context-dev",
    "demo1234",
    "default-secret",
)
# Published in docker-compose.dev.yml and the CI workflow: anyone could sign their own sessions with them.
_PUBLIC_SECRET_SUBSTRINGS = ("local-ephemeral", "ci-only")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "DecisionContext Living State Engine"
    app_env: str = "production"
    database_url: str = "sqlite+aiosqlite:///./decisioncontext.db"
    auth_secret_key: str = ""
    settings_encryption_key: str = ""
    upload_dir: str = "./uploads"

    # Production Safety & Seeding Gates (Fail-closed by default)
    enable_sample_workspace: bool = False
    allow_server_credential_fallback: bool = False
    auto_create_tables: bool = False

    # Cookies, Tokens, Password Policy & Rate Limiting
    cookie_secure: bool | None = None
    cookie_samesite: str = "lax"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 86400 * 7
    ws_ticket_ttl_seconds: int = 60
    min_password_length: int = 12
    rate_limit_auth_per_minute: int = 20
    rate_limit_lockout_threshold: int = 5
    rate_limit_lockout_seconds: int = 300
    trust_proxy_headers: bool = False
    trusted_proxy_count: int = 1
    allow_registration: bool = True  # whether anyone who reaches the server may create a workspace

    # Distributed Realtime & Object Storage
    redis_url: str = ""
    storage_backend: str = "local"  # local | s3
    s3_bucket: str = ""
    s3_region: str = "us-east-1"
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_prefix: str = "attachments/"

    # Observability
    log_level: str = "INFO"
    log_json: bool = True
    metrics_token: str = ""

    # AI provider for workspaces that have not chosen one: openrouter, bedrock or custom
    ai_provider: Literal["openrouter", "bedrock", "custom"] = "openrouter"

    # Amazon Bedrock: an API key, or the server's own AWS credentials (IAM role, profile)
    bedrock_api_key: str = ""
    bedrock_use_aws_credentials: bool = False
    bedrock_region: str = "us-east-1"
    bedrock_model: str = "global.anthropic.claude-haiku-5-5"

    # Any server with an OpenAI-compatible API: OpenAI, Azure, Ollama, vLLM, LiteLLM...
    custom_ai_base_url: str = ""
    custom_ai_api_key: str = ""
    custom_ai_model: str = ""

    # OpenRouter
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "anthropic/claude-haiku-5.5"
    openrouter_app_name: str = "DecisionContext"
    openrouter_http_referer: str = "http://localhost:3001"

    # Optional External Comms Bridge Webhook Secret, SMTP & IMAP
    bridge_webhook_secret: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""

    # Optional LiveKit SFU media server. When unset, calls fall back to peer-to-peer mesh.
    livekit_url: str = ""  # client-facing ws(s):// URL browsers connect to
    livekit_api_url: str = ""  # server-to-server http(s):// URL; derived from livekit_url if empty
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_token_ttl_seconds: int = 3600

    # Optional TURN relay for peer-to-peer calls (coturn with use-auth-secret).
    # Comma-separated URLs, e.g. "turn:192.168.1.10:3478?transport=tcp".
    turn_urls: str = ""
    turn_secret: str = ""
    turn_credential_ttl_seconds: int = 12 * 3600

    cors_origins: str = "http://localhost:3001,http://127.0.0.1:3001"
    public_base_url: str = ""
    rate_limit_mcp_per_minute: int = 120
    mcp_max_body_bytes: int = 1_048_576
    mcp_max_batch: int = 20
    allow_private_mail_hosts: bool = False
    allow_private_ai_hosts: bool = False
    default_workspace_id: str = "ws-vektor"
    default_actor_id: str = "user-maya"

    @property
    def livekit_enabled(self) -> bool:
        return bool(self.livekit_url.strip())

    @property
    def livekit_server_api_url(self) -> str:
        explicit = self.livekit_api_url.strip()
        if explicit:
            return explicit.rstrip("/")
        url = self.livekit_url.strip().rstrip("/")
        if url.startswith("wss://"):
            return "https://" + url[len("wss://"):]
        if url.startswith("ws://"):
            return "http://" + url[len("ws://"):]
        return url

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @property
    def effective_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production


def validate_startup_config(settings: Settings) -> None:
    """Fail fast on insecure secrets, wildcard CORS, or incomplete S3 config."""
    secret = (settings.auth_secret_key or "").strip()
    lower_secret = secret.lower()
    if len(secret) < 32 or any(sub in lower_secret for sub in _WEAK_SECRET_SUBSTRINGS):
        raise RuntimeError(
            "Invalid AUTH_SECRET_KEY: must be at least 32 characters and not a development placeholder."
        )

    if settings.is_production and any(sub in lower_secret for sub in _PUBLIC_SECRET_SUBSTRINGS):
        raise RuntimeError("Invalid AUTH_SECRET_KEY: this key is published with the source code. Generate your own.")

    if settings.is_production and settings.enable_sample_workspace:
        raise RuntimeError(
            "Invalid ENABLE_SAMPLE_WORKSPACE=true with APP_ENV=production: the sample workspace "
            "lets unauthenticated requests act as its admin. Use APP_ENV=development for demos."
        )

    if any(origin == "*" for origin in settings.cors_origin_list):
        raise RuntimeError(
            "Invalid CORS_ORIGINS: wildcard '*' is forbidden when credentialed cookies are enabled."
        )

    if settings.storage_backend.strip().lower() == "s3" and not settings.s3_bucket.strip():
        raise RuntimeError("Invalid STORAGE_BACKEND='s3': S3_BUCKET must be configured.")

    if settings.turn_urls.strip() and len(settings.turn_secret.strip()) < 32:
        raise RuntimeError("Invalid TURN_SECRET: must be at least 32 characters when TURN_URLS is set.")

    if settings.livekit_enabled:
        if not settings.livekit_url.strip().startswith(("ws://", "wss://")):
            raise RuntimeError("Invalid LIVEKIT_URL: must start with ws:// or wss://.")
        if not settings.livekit_api_key.strip():
            raise RuntimeError("Invalid LiveKit config: LIVEKIT_API_KEY must be set when LIVEKIT_URL is.")
        if len(settings.livekit_api_secret.strip()) < 32:
            raise RuntimeError("Invalid LIVEKIT_API_SECRET: must be at least 32 characters.")


@lru_cache
def get_settings() -> Settings:
    return Settings()
