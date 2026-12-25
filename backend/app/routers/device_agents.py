from __future__ import annotations

from datetime import datetime, timedelta, timezone
import ipaddress
import json
import re
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings

from app.core.auth import generate_agent_api_key, hash_token
from app.core.rbac import can_access_node, require_human_actor
from app.core.realtime import realtime_manager
from app.database import get_db
from app.models import (
    AgentApiKey,
    ExecutionTask,
    Participant,
    StreamEvent,
    WorkNode,
    new_id,
)
from app.routers.helpers import get_current_actor
from app.schemas import (
    DeviceAgentCreateIn,
    DeviceAgentOut,
    DeviceAgentPollOut,
    DeviceAgentProvisionedOut,
    ExecutionTaskOut,
    StreamEventOut,
)

router = APIRouter(prefix="/api/device-agents", tags=["device-agents"])

ACTION_SCOPES = {"read", "write", "propose", "mcp"}

CLIENT_DISPLAY = {
    "claude_code": "Claude Code",
    "codex": "OpenAI Codex",
    "cursor": "Cursor",
    "gemini_cli": "Gemini CLI",
    "antigravity": "Antigravity",
    "copilot": "GitHub Copilot",
    "opencode": "OpenCode",
    "cline": "Cline",
    "custom": "Custom Local Agent",
}

CLIENT_COLOR = {
    "claude_code": "#D97706",
    "codex": "#10B981",
    "cursor": "#6366F1",
    "gemini_cli": "#2563EB",
    "antigravity": "#0EA5E9",
    "copilot": "#7C3AED",
    "opencode": "#475569",
    "cline": "#DB2777",
    "custom": "#64748B",
}


def _slugify_handle(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    return (slug[:48] or "device-agent").strip("-")


def _normalize_scopes(raw_scopes: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_scopes or ["read", "write", "propose"]:
        cleaned = item.strip().lower()
        if not cleaned or cleaned in seen:
            continue
        if not re.fullmatch(r"[a-z0-9:_-]{1,40}", cleaned):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid scope format: {item}",
            )
        seen.add(cleaned)
        out.append(cleaned)
    if "read" not in seen:
        out.insert(0, "read")
    return out


_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]+$")


def _is_trusted_forwarded_origin(proto: str, host: str) -> bool:
    if proto not in {"http", "https"} or not host or not _SAFE_HOST_RE.fullmatch(host):
        return False
    settings = get_settings()
    candidate = f"{proto}://{host}".rstrip("/")
    allowed = {o.rstrip("/") for o in settings.cors_origin_list}
    if candidate in allowed:
        return True
    if not settings.is_production:
        hostname = (urlparse(candidate).hostname or "").lower()
        if hostname in {"localhost", "127.0.0.1"}:
            return True
        try:
            ip = ipaddress.ip_address(hostname)
            if ip.is_private or ip.is_loopback:
                return True
        except ValueError:
            pass
    return False


def _resolve_public_base_url(request: Request) -> str:
    settings = get_settings()
    if settings.public_base_url.strip():
        return settings.public_base_url.strip().rstrip("/")

    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if fwd_host and fwd_proto and _is_trusted_forwarded_origin(fwd_proto, fwd_host):
        return f"{fwd_proto}://{fwd_host}".rstrip("/")

    base = str(request.base_url).rstrip("/")
    parsed = urlparse(base)
    if (parsed.hostname or "").lower() == "backend":
        return "http://localhost:3001"
    return base


def _build_configs(request: Request, raw_key: str) -> tuple[str, dict[str, str]]:
    base_url = _resolve_public_base_url(request)
    mcp_url = f"{base_url}/mcp"
    claude_json = json.dumps(
        {
            "mcpServers": {
                "decisioncontext": {
                    "type": "http",
                    "url": mcp_url,
                    "headers": {"Authorization": f"Bearer {raw_key}"},
                }
            }
        },
        indent=2,
    )
    cursor_json = json.dumps(
        {
            "mcpServers": {
                "decisioncontext": {
                    "url": mcp_url,
                    "headers": {"Authorization": f"Bearer {raw_key}"},
                }
            }
        },
        indent=2,
    )
    gemini_json = json.dumps(
        {
            "mcpServers": {
                "decisioncontext": {
                    "httpUrl": mcp_url,
                    "headers": {"Authorization": f"Bearer {raw_key}"},
                }
            }
        },
        indent=2,
    )
    headers = {"Authorization": f"Bearer {raw_key}"}
    # Each client names these fields differently, and Antigravity refuses Gemini CLI's "httpUrl".
    antigravity_json = json.dumps({"mcpServers": {"decisioncontext": {"serverUrl": mcp_url, "headers": headers}}}, indent=2)
    copilot_json = json.dumps(
        {"mcpServers": {"decisioncontext": {"type": "http", "url": mcp_url, "headers": headers, "tools": ["*"]}}}, indent=2
    )
    opencode_json = json.dumps(
        {"mcp": {"servers": {"decisioncontext": {"type": "remote", "url": mcp_url, "oauth": False, "headers": headers}}}},
        indent=2,
    )
    cline_json = json.dumps(
        {"mcpServers": {"decisioncontext": {"type": "streamableHttp", "url": mcp_url, "headers": headers}}}, indent=2
    )
    connect_cmd = f"python3 /path/to/decisioncontext/mcp/decisioncontext_connect.py --url {base_url}"
    codex_toml = (
        "[mcp_servers.decisioncontext]\n"
        f'url = "{mcp_url}"\n'
        'bearer_token_env_var = "DECISIONCONTEXT_AGENT_TOKEN"\n'
        f'# export DECISIONCONTEXT_AGENT_TOKEN="{raw_key}"'
    )
    claude_cli = (
        f"claude mcp add --transport http decisioncontext {mcp_url} "
        f'--header "Authorization: Bearer {raw_key}"'
    )
    stdio_cmd = (
        f"DECISIONCONTEXT_URL={base_url} "
        f"DECISIONCONTEXT_AGENT_TOKEN={raw_key} "
        "python3 /path/to/decisioncontext/mcp/decisioncontext_mcp.py"
    )
    return mcp_url, {
        "claude_code_cli": claude_cli,
        "claude_code_json": claude_json,
        "codex_toml": codex_toml,
        "cursor_json": cursor_json,
        "gemini_json": gemini_json,
        "antigravity_json": antigravity_json,
        "copilot_json": copilot_json,
        "opencode_json": opencode_json,
        "cline_json": cline_json,
        "connect_cmd": connect_cmd,
        "stdio_cmd": stdio_cmd,
    }


def _to_device_agent_out(row: AgentApiKey, participant: Participant | None) -> DeviceAgentOut:
    return DeviceAgentOut(
        id=row.id,
        workspace_id=row.workspace_id,
        participant_id=row.participant_id,
        owner_participant_id=row.owner_participant_id,
        name=participant.name if participant else (row.device_label or row.key_prefix),
        handle=participant.handle if participant else row.participant_id,
        client_type=row.client_type,
        device_label=row.device_label,
        key_prefix=row.key_prefix,
        scopes=list(row.scopes or []),
        clearance_level=row.clearance_level,
        is_active=bool(participant.is_active) if participant else False,
        last_used_at=row.last_used_at,
        last_client_ip=row.last_client_ip,
        last_user_agent=row.last_user_agent,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        created_at=row.created_at,
    )


def _ensure_manage_access(actor: Participant, key_row: AgentApiKey) -> None:
    is_admin = actor.role in {"admin", "owner"} or actor.clearance_level >= 4
    if not is_admin and key_row.owner_participant_id != actor.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the agent owner or a workspace admin can manage this device agent",
        )


@router.get("", response_model=list[DeviceAgentOut])
async def list_device_agents(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "list device agent keys")
    is_admin = actor.role in {"admin", "owner"} or actor.clearance_level >= 4
    stmt = select(AgentApiKey).where(AgentApiKey.workspace_id == actor.workspace_id)
    if not is_admin:
        stmt = stmt.where(AgentApiKey.owner_participant_id == actor.id)
    stmt = stmt.order_by(AgentApiKey.created_at.desc())

    res = await db.execute(stmt)
    rows = list(res.scalars().all())
    if not rows:
        return []

    p_ids = list({r.participant_id for r in rows})
    p_res = await db.execute(select(Participant).where(Participant.id.in_(p_ids)))
    p_map = {p.id: p for p in p_res.scalars().all()}
    return [_to_device_agent_out(r, p_map.get(r.participant_id)) for r in rows]


@router.post("", response_model=DeviceAgentProvisionedOut, status_code=status.HTTP_201_CREATED)
async def create_device_agent(
    body: DeviceAgentCreateIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "register device agent keys")

    if not body.name.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Agent name cannot be blank",
        )

    if body.clearance_level > actor.clearance_level:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Cannot grant clearance L{body.clearance_level} above your own L{actor.clearance_level}",
        )

    scopes = _normalize_scopes(body.scopes)
    domain_scopes = set(scopes) - ACTION_SCOPES
    is_admin = actor.role in {"admin", "owner"} or actor.clearance_level >= 4
    if domain_scopes and not is_admin:
        actor_scopes = set(actor.scopes or [])
        disallowed = sorted(domain_scopes - actor_scopes)
        if disallowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Cannot grant domain scopes you do not hold: {disallowed}",
            )

    base_handle = _slugify_handle(body.name)
    handle = base_handle
    existing_res = await db.execute(
        select(Participant.handle).where(Participant.workspace_id == actor.workspace_id)
    )
    existing_handles = set(existing_res.scalars().all())
    if handle in existing_handles:
        handle = f"{base_handle[:38]}-{new_id('k').split('-')[-1][:6]}"

    participant = Participant(
        id=new_id("agent-dev"),
        workspace_id=actor.workspace_id,
        kind="agent",
        name=body.name.strip(),
        handle=handle,
        email=f"{handle}@device-agents.decisioncontext.local",
        role="agent",
        title=f"{CLIENT_DISPLAY.get(body.client_type, 'Local')} Agent",
        avatar_color=CLIENT_COLOR.get(body.client_type, "#64748B"),
        clearance_level=body.clearance_level,
        scopes=scopes,
        capabilities=["mcp_client", body.client_type],
        agent_config={
            "mode": "local_device",
            "client_type": body.client_type,
            "device_label": body.device_label.strip(),
            "owner_id": actor.id,
        },
        is_active=True,
    )
    db.add(participant)
    await db.flush()

    raw_key, key_prefix = generate_agent_api_key()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=body.expires_in_days) if body.expires_in_days else None

    key_row = AgentApiKey(
        id=new_id("agtkey"),
        workspace_id=actor.workspace_id,
        participant_id=participant.id,
        owner_participant_id=actor.id,
        client_type=body.client_type,
        device_label=body.device_label.strip(),
        key_prefix=key_prefix,
        key_hash=hash_token(raw_key),
        scopes=scopes,
        clearance_level=body.clearance_level,
        expires_at=expires_at,
    )
    db.add(key_row)
    await db.commit()
    await db.refresh(participant)
    await db.refresh(key_row)
    await realtime_manager.announce_joined(participant)

    mcp_url, configs = _build_configs(request, raw_key)
    return DeviceAgentProvisionedOut(
        agent=_to_device_agent_out(key_row, participant),
        api_key=raw_key,
        mcp_http_url=mcp_url,
        configs=configs,
    )


@router.post("/{key_id}/rotate", response_model=DeviceAgentProvisionedOut)
async def rotate_device_agent_key(
    key_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "rotate device agent keys")
    res = await db.execute(
        select(AgentApiKey).where(
            AgentApiKey.id == key_id,
            AgentApiKey.workspace_id == actor.workspace_id,
        )
    )
    key_row = res.scalar_one_or_none()
    if key_row is None:
        raise HTTPException(status_code=404, detail="Device agent key not found")
    _ensure_manage_access(actor, key_row)

    if key_row.revoked_at is not None:
        raise HTTPException(status_code=400, detail="Cannot rotate a revoked device agent key")
    if key_row.clearance_level > actor.clearance_level:
        raise HTTPException(
            status_code=403,
            detail="Cannot rotate key with clearance above your current clearance level",
        )

    p_res = await db.execute(select(Participant).where(Participant.id == key_row.participant_id))
    participant = p_res.scalar_one_or_none()
    if participant is None or not participant.is_active:
        raise HTTPException(status_code=400, detail="Associated agent participant is inactive")

    raw_key, key_prefix = generate_agent_api_key()
    key_row.key_prefix = key_prefix
    key_row.key_hash = hash_token(raw_key)
    await db.commit()
    await db.refresh(key_row)

    mcp_url, configs = _build_configs(request, raw_key)
    return DeviceAgentProvisionedOut(
        agent=_to_device_agent_out(key_row, participant),
        api_key=raw_key,
        mcp_http_url=mcp_url,
        configs=configs,
    )


@router.delete("/{key_id}", response_model=DeviceAgentOut)
async def revoke_device_agent(
    key_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "revoke device agent keys")
    res = await db.execute(
        select(AgentApiKey).where(
            AgentApiKey.id == key_id,
            AgentApiKey.workspace_id == actor.workspace_id,
        )
    )
    key_row = res.scalar_one_or_none()
    if key_row is None:
        raise HTTPException(status_code=404, detail="Device agent key not found")
    _ensure_manage_access(actor, key_row)

    p_res = await db.execute(select(Participant).where(Participant.id == key_row.participant_id))
    participant = p_res.scalar_one_or_none()

    if key_row.revoked_at is None:
        key_row.revoked_at = datetime.now(timezone.utc)
    if participant is not None:
        participant.is_active = False
    await db.commit()
    await db.refresh(key_row)
    if participant is not None:
        await db.refresh(participant)
    return _to_device_agent_out(key_row, participant)


@router.get("/poll", response_model=DeviceAgentPollOut)
async def poll_device_agent_work(
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Lightweight poll endpoint for headless local daemons to check assigned tasks and @mentions."""
    node_res = await db.execute(select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id))
    accessible_nodes = {n.id: n for n in node_res.scalars().all() if can_access_node(actor, n)[0]}
    if not accessible_nodes:
        return DeviceAgentPollOut(actor_id=actor.id, assigned_tasks=[], mentions=[])

    node_ids = list(accessible_nodes.keys())
    task_res = await db.execute(
        select(ExecutionTask)
        .where(
            ExecutionTask.workspace_id == actor.workspace_id,
            ExecutionTask.work_node_id.in_(node_ids),
            ExecutionTask.assignee_id == actor.id,
            ExecutionTask.status.in_(["todo", "in_progress", "blocked"]),
        )
        .order_by(ExecutionTask.updated_at.desc())
        .limit(limit)
    )
    assigned_tasks = [ExecutionTaskOut.model_validate(t) for t in task_res.scalars().all()]

    mention_handle = f"@{actor.handle}".lower()
    ev_res = await db.execute(
        select(StreamEvent)
        .where(
            StreamEvent.workspace_id == actor.workspace_id,
            StreamEvent.work_node_id.in_(node_ids),
        )
        .order_by(StreamEvent.created_at.desc())
        .limit(limit * 3)
    )
    mentions = [
        StreamEventOut.model_validate(ev)
        for ev in ev_res.scalars().all()
        if ev.author_id != actor.id and mention_handle in (ev.content or "").lower()
    ][:limit]

    return DeviceAgentPollOut(
        actor_id=actor.id,
        assigned_tasks=assigned_tasks,
        mentions=mentions,
    )
