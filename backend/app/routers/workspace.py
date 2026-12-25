from __future__ import annotations

import re
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.llm_provider import (
    AWS_REGION_RE,
    PROVIDERS,
    check_base_url,
    clean_base_url,
    openrouter_client,
)
from app.config import get_settings
from app.core.auth import create_password_reset_token
from app.core.crypto import decrypt_integrations, encrypt_integrations, encrypt_secret
from app.core.realtime import realtime_manager
from app.core.rbac import can_access_node, require_workspace_admin
from app.database import get_db
from app.models import (
    Attachment,
    ExecutionTask,
    ExternalBridgeMessage,
    LiveRoomSession,
    NodeEdge,
    Participant,
    StateMutationLog,
    StreamEvent,
    WorkNode,
    Workspace,
    new_id,
)
from app.core.catch_up import changes_since_view_counts
from app.routers.auth import revoke_sessions
from app.routers.helpers import build_node_summaries, count_focus_items, get_current_actor
from app.schemas import (
    AIProviderOut,
    AISettingsOut,
    LiveRoomSessionOut,
    NodeEdgeOut,
    ParticipantCreateIn,
    ParticipantOut,
    ParticipantPatchIn,
    WorkspaceBootstrapOut,
    WorkspaceOut,
    WorkspaceSettingsOut,
    WorkspaceSettingsPatchIn,
)
from app.seed import seed_database

router = APIRouter(prefix="/api", tags=["workspace"])


def _build_settings_out(ws: Workspace) -> WorkspaceSettingsOut:
    settings = get_settings()
    integ = decrypt_integrations(dict((ws.settings or {}).get("integrations") or {}))
    allow_fb = settings.allow_server_credential_fallback

    ai = openrouter_client.connection(integ)
    choices = {p: openrouter_client.connection({**integ, "ai_provider": p}) for p in PROVIDERS}
    openrouter = choices["openrouter"]
    saved_or_key = (integ.get("openrouter_api_key") or "").strip()

    smtp_host = (integ.get("smtp_host") or (settings.smtp_host if allow_fb else "") or "").strip()
    smtp_port = int(integ.get("smtp_port") or settings.smtp_port or 587)
    smtp_user = (integ.get("smtp_user") or (settings.smtp_user if allow_fb else "") or "").strip()
    smtp_from = (integ.get("smtp_from") or (settings.smtp_from if allow_fb else "") or "").strip()
    smtp_password_saved = bool((integ.get("smtp_password") or "").strip())

    imap_host = (integ.get("imap_host") or (settings.imap_host if allow_fb else "") or "").strip()
    imap_port = int(integ.get("imap_port") or settings.imap_port or 993)
    imap_user = (integ.get("imap_user") or (settings.imap_user if allow_fb else "") or "").strip()
    imap_password_saved = bool((integ.get("imap_password") or "").strip())

    webhook_secret_enabled = bool(
        (integ.get("webhook_secret") or "").strip() or settings.bridge_webhook_secret.strip()
    )

    return WorkspaceSettingsOut(
        workspace_id=ws.id,
        workspace_name=ws.name,
        workspace_slug=ws.slug,
        ai=AISettingsOut(
            provider=ai.provider,
            live=ai.usable,
            model=ai.model,
            error=openrouter_client.error_for(ai),
            address=ai.base_url,
            region=choices["bedrock"].region,
            custom_base_url=integ.get("custom_base_url") or "",
            providers={
                p: AIProviderOut(key_saved=bool(integ.get(f"{p}_api_key")), model=c.model)
                for p, c in choices.items()
            },
        ),
        openrouter_live=openrouter.usable,
        openrouter_key_saved=bool(saved_or_key),
        openrouter_model=openrouter.model,
        openrouter_error=openrouter_client.error_for(openrouter),
        openrouter_base_url=settings.openrouter_base_url,
        smtp_configured=bool(smtp_host),
        smtp_password_saved=smtp_password_saved,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_user=smtp_user,
        smtp_from=smtp_from,
        imap_configured=bool(imap_host and imap_user),
        imap_password_saved=imap_password_saved,
        imap_host=imap_host,
        imap_port=imap_port,
        imap_user=imap_user,
        webhook_url_path=f"/api/bridge/webhook/{ws.slug}",
        webhook_secret_enabled=webhook_secret_enabled,
    )


@router.get("/workspace", response_model=WorkspaceBootstrapOut)
async def get_workspace_bootstrap(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    ws_res = await db.execute(select(Workspace).where(Workspace.id == actor.workspace_id))
    ws = ws_res.scalar_one()

    part_res = await db.execute(
        select(Participant)
        .where(Participant.workspace_id == ws.id)
        .order_by(Participant.kind.asc(), Participant.clearance_level.desc(), Participant.name.asc())
    )
    participants = list(part_res.scalars().all())

    nodes_res = await db.execute(
        select(WorkNode)
        .where(WorkNode.workspace_id == ws.id)
        .order_by(WorkNode.created_at.asc())
    )
    all_nodes = list(nodes_res.scalars().all())
    authorized_nodes = [n for n in all_nodes if can_access_node(actor, n)[0]]
    auth_ids = {n.id for n in authorized_nodes}

    node_summaries = await build_node_summaries(db, authorized_nodes)
    change_counts = await changes_since_view_counts(db, actor, authorized_nodes)
    for summary in node_summaries:
        summary.changes_since_view = change_counts.get(summary.id, 0)

    edges_res = await db.execute(
        select(NodeEdge).where(NodeEdge.workspace_id == ws.id)
    )
    visible_edges = [
        NodeEdgeOut.model_validate(e)
        for e in edges_res.scalars().all()
        if e.source_node_id in auth_ids and e.target_node_id in auth_ids
    ]

    rooms_res = await db.execute(
        select(LiveRoomSession).where(
            LiveRoomSession.workspace_id == ws.id,
            LiveRoomSession.status == "active",
        )
    )
    active_rooms: list[LiveRoomSessionOut] = []
    for r in rooms_res.scalars().all():
        if r.work_node_id:
            if r.work_node_id in auth_ids:
                active_rooms.append(LiveRoomSessionOut.model_validate(r))
        elif actor.id in (r.participant_ids or []):
            active_rooms.append(LiveRoomSessionOut.model_validate(r))

    focus_count = await count_focus_items(db, actor)

    return WorkspaceBootstrapOut(
        workspace=WorkspaceOut.model_validate(ws),
        current_actor=ParticipantOut.model_validate(actor),
        participants=[ParticipantOut.model_validate(p) for p in participants],
        work_nodes=node_summaries,
        edges=visible_edges,
        focus_feed_count=focus_count,
        active_live_rooms=active_rooms,
    )


@router.get("/participants", response_model=list[ParticipantOut])
async def list_participants(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(
        select(Participant).where(Participant.workspace_id == actor.workspace_id)
    )
    return [ParticipantOut.model_validate(p) for p in res.scalars().all()]


@router.post("/participants", response_model=ParticipantOut, status_code=status.HTTP_201_CREATED)
async def create_participant(
    body: ParticipantCreateIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_workspace_admin(actor)
    clean_handle = re.sub(r"[^a-z0-9_-]+", "", body.handle.lower().lstrip("@"))
    if not clean_handle:
        raise HTTPException(status_code=400, detail="Handle must contain alphanumeric characters")

    existing = await db.execute(
        select(Participant).where(
            Participant.workspace_id == actor.workspace_id,
            Participant.handle == clean_handle,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"Handle @{clean_handle} already exists")

    prefix = "agent" if body.kind == "agent" else "user"
    bounded_clearance = min(actor.clearance_level, max(1, min(4, body.clearance_level)))
    participant = Participant(
        id=new_id(prefix),
        workspace_id=actor.workspace_id,
        kind="agent" if body.kind == "agent" else "human",
        name=body.name.strip(),
        handle=clean_handle,
        email=(body.email or f"{clean_handle}@decisioncontext.local").strip(),
        password_hash=None,
        role=body.role,
        title=body.title.strip() or ("Worker Agent" if body.kind == "agent" else "Workspace Member"),
        avatar_color=body.avatar_color or "#5E6AD2",
        clearance_level=bounded_clearance,
        scopes=body.scopes,
        capabilities=["execute_tasks"] if body.kind == "agent" else ["collaborate"],
        agent_config={},
    )
    db.add(participant)
    await db.commit()
    await db.refresh(participant)
    await realtime_manager.announce_joined(participant)
    return ParticipantOut.model_validate(participant)


async def _manageable_person(db: AsyncSession, actor: Participant, participant_id: str) -> Participant:
    require_workspace_admin(actor)
    person = await db.get(Participant, participant_id)
    if person is None or person.workspace_id != actor.workspace_id or person.kind != "human":
        raise HTTPException(status_code=404, detail="Person not found")
    if person.clearance_level > actor.clearance_level or (person.role == "owner" and actor.role != "owner"):
        raise HTTPException(status_code=403, detail="You cannot manage someone with more access than you have")
    return person


@router.patch("/participants/{participant_id}", response_model=ParticipantOut)
async def update_participant(
    participant_id: str,
    body: ParticipantPatchIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Change someone's role or access level, or remove them. What they wrote stays."""
    person = await _manageable_person(db, actor, participant_id)
    if person.id == actor.id:
        # Also guarantees that a workspace never loses its last owner.
        raise HTTPException(status_code=400, detail="Ask another admin to change your own access")
    if body.role == "owner" and actor.role != "owner":
        raise HTTPException(status_code=403, detail="Only an owner can make someone an owner")
    if body.clearance_level is not None:
        if body.clearance_level > actor.clearance_level:
            raise HTTPException(status_code=403, detail="You cannot give more access than you have")
        person.clearance_level = body.clearance_level
    if body.role is not None:
        person.role = body.role
    if body.is_active is not None:
        person.is_active = body.is_active
        if not body.is_active:
            await revoke_sessions(db, person.id)
    await db.commit()
    await db.refresh(person)
    await realtime_manager.broadcast_event(
        "participant.updated", {"participant_id": person.id}, workspace_id=person.workspace_id
    )
    return ParticipantOut.model_validate(person)


@router.post("/participants/{participant_id}/reset-link")
async def create_reset_link(
    participant_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """A single-use link with which someone who forgot their password can choose a new one."""
    person = await _manageable_person(db, actor, participant_id)
    if not person.is_active:
        raise HTTPException(status_code=400, detail="Restore this person first")
    if not person.password_hash:
        raise HTTPException(status_code=400, detail="This person has no account yet. Send them an invite instead.")
    return {"reset_url_path": f"/?reset={create_password_reset_token(person.id, person.password_hash)}"}


@router.get("/settings", response_model=WorkspaceSettingsOut)
async def get_workspace_settings(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    ws_res = await db.execute(select(Workspace).where(Workspace.id == actor.workspace_id))
    ws = ws_res.scalar_one()
    return _build_settings_out(ws)


async def _patch_ai(body: WorkspaceSettingsPatchIn, integ: dict) -> None:
    """Each provider keeps its own key and model, so switching never sends a key to another one."""
    if body.ai_provider is not None:
        integ["ai_provider"] = body.ai_provider
    provider = body.ai_provider or openrouter_client.connection(decrypt_integrations(integ)).provider

    if body.ai_region is not None and provider == "bedrock":
        region = body.ai_region.strip().lower()
        if not AWS_REGION_RE.fullmatch(region):
            raise HTTPException(status_code=422, detail="Enter an AWS region such as us-east-1")
        integ["bedrock_region"] = region

    if body.ai_base_url is not None and provider == "custom":
        url = body.ai_base_url.strip()
        if url:
            try:
                url = clean_base_url(url)
                await check_base_url(url)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        if url != integ.get("custom_base_url", ""):
            integ["custom_base_url"] = url
            integ.pop("custom_api_key", None)  # it belonged to the other address

    if body.ai_model is not None and body.ai_model.strip():
        integ[f"{provider}_model"] = body.ai_model.strip()

    if body.ai_api_key is not None:
        if body.ai_api_key.strip():
            integ[f"{provider}_api_key"] = encrypt_secret(body.ai_api_key.strip())
        else:
            integ.pop(f"{provider}_api_key", None)


@router.patch("/settings", response_model=WorkspaceSettingsOut)
async def patch_workspace_settings(
    body: WorkspaceSettingsPatchIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_workspace_admin(actor)
    ws_res = await db.execute(select(Workspace).where(Workspace.id == actor.workspace_id))
    ws = ws_res.scalar_one()

    ws_settings = dict(ws.settings or {})
    integ = dict(ws_settings.get("integrations") or {})

    if body.workspace_name is not None and body.workspace_name.strip():
        ws.name = body.workspace_name.strip()

    await _patch_ai(body, integ)

    if body.openrouter_model is not None and body.openrouter_model.strip():
        clean_model = body.openrouter_model.strip()
        integ["openrouter_model"] = clean_model

    if body.openrouter_api_key is not None:
        if body.openrouter_api_key.strip():
            integ["openrouter_api_key"] = encrypt_secret(body.openrouter_api_key.strip())
        else:
            integ.pop("openrouter_api_key", None)

    if body.webhook_secret is not None:
        if body.webhook_secret.strip():
            integ["webhook_secret"] = encrypt_secret(body.webhook_secret.strip())
        else:
            integ.pop("webhook_secret", None)

    for key in ("smtp_host", "smtp_user", "smtp_from", "imap_host", "imap_user"):
        val = getattr(body, key)
        if val is not None:
            integ[key] = val.strip()

    for key in ("smtp_port", "imap_port"):
        val = getattr(body, key)
        if val is not None:
            integ[key] = int(val)

    for secret_key in ("smtp_password", "imap_password"):
        val = getattr(body, secret_key)
        if val is not None and val.strip():
            integ[secret_key] = encrypt_secret(val.strip())

    ws_settings["integrations"] = encrypt_integrations(integ)
    ws.settings = ws_settings
    await db.commit()
    await db.refresh(ws)
    return _build_settings_out(ws)


@router.post("/settings/test-ai")
async def test_ai_connection(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Send one tiny request with the workspace's key and model, and report what came back."""
    require_workspace_admin(actor)
    ws = await db.get(Workspace, actor.workspace_id)
    integ = decrypt_integrations(dict((ws.settings or {}).get("integrations") or {}))
    conn = openrouter_client.connection(integ)
    if not conn.usable:
        return {"ok": False, "message": "AI is not set up yet, so agents use offline logic."}
    reply = await openrouter_client.generate_text(
        "You are a connection test.", "Reply with OK.", max_tokens=20, connection=conn
    )
    if reply:
        return {"ok": True, "message": f"{conn.model} is working."}
    reason = openrouter_client.error_for(conn) or "it returned an empty reply"
    return {"ok": False, "message": f"{conn.model} is not working: {reason}"}


@router.post("/workspace/clear")
async def clear_workspace_items(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_workspace_admin(actor)
    wid = actor.workspace_id
    await db.execute(delete(Attachment).where(Attachment.workspace_id == wid))
    await db.execute(delete(ExternalBridgeMessage).where(ExternalBridgeMessage.workspace_id == wid))
    await db.execute(delete(StateMutationLog).where(StateMutationLog.workspace_id == wid))
    await db.execute(delete(ExecutionTask).where(ExecutionTask.workspace_id == wid))
    await db.execute(delete(LiveRoomSession).where(LiveRoomSession.workspace_id == wid))
    await db.execute(delete(StreamEvent).where(StreamEvent.workspace_id == wid))
    await db.execute(delete(NodeEdge).where(NodeEdge.workspace_id == wid))
    await db.execute(delete(WorkNode).where(WorkNode.workspace_id == wid))
    await db.commit()
    return {"status": "cleared"}


@router.post("/workspace/reset")
async def reset_workspace(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_workspace_admin(actor)
    if not get_settings().enable_sample_workspace:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sample workspace is disabled on this server",
        )
    if actor.workspace_id != "ws-vektor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the Vektor Labs sample workspace can be reset to seed state",
        )
    await seed_database(db, force_reset=True)
    return {"status": "reset_complete"}
