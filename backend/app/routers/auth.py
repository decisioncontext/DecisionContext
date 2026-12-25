from __future__ import annotations

import asyncio
import logging

from datetime import datetime, timedelta, timezone
import re
import secrets
from fastapi import APIRouter, BackgroundTasks, Body, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.auth import (
    ACCESS_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    clear_auth_cookies,
    create_access_token,
    create_password_reset_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    needs_rehash,
    hash_token,
    password_reset_subject,
    set_auth_cookies,
    verify_password,
    verify_password_reset_token,
)
from app.core.embeddings import compute_embedding
from app.core.rate_limit import (
    check_login_lockout,
    check_rate_limit,
    clear_login_failures,
    record_login_failure,
)
from app.core.rbac import (
    can_access_live_room,
    can_access_node,
    require_human_actor,
    require_workspace_admin,
    resolve_actor,
)
from app.core.realtime import realtime_manager
from app.core.requests import client_ip
from app.core.ws_tickets import issue_ws_ticket
from app.database import get_db
from app.models import (
    ExecutionTask,
    LiveRoomSession,
    Participant,
    RefreshSession,
    StateMutationLog,
    WorkNode,
    Workspace,
    WorkspaceInvite,
    new_id,
)
from app.routers.helpers import get_current_actor
from app.schemas import (
    AuthLoginIn,
    AuthRegisterIn,
    AuthTokenOut,
    InviteAcceptIn,
    InviteCreateIn,
    PasswordChangeIn,
    PasswordForgotIn,
    PasswordResetIn,
    ParticipantOut,
    RefreshIn,
    WorkspaceOut,
    WsTicketIn,
)
from app.seed import seed_database

UNKNOWN_USER_HASH = hash_password(secrets.token_urlsafe(16))
router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger("decisioncontext.auth")


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:64] or "workspace") + "-" + secrets.token_hex(2)


def _require_csrf_if_cookie(request: Request) -> None:
    has_cookie = bool(
        request.cookies.get(REFRESH_COOKIE_NAME) or request.cookies.get(ACCESS_COOKIE_NAME)
    )
    if (
        has_cookie
        and not request.headers.get("authorization")
        and (request.headers.get("x-requested-with") or "") != "DecisionContext"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF protection: missing X-Requested-With header",
        )


def _enforce_password_policy(password: str) -> None:
    min_len = max(8, int(get_settings().min_password_length))
    if len(password or "") < min_len:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Password must be at least {min_len} characters",
        )


async def _enforce_auth_rate_limit(request: Request, bucket: str, subject: str = "") -> None:
    """Limit attempts per address, and per account or token when `subject` names one.

    A whole office usually shares one address (and without TRUST_PROXY_HEADERS everyone does),
    so with a subject the per-address limit only stops floods.
    """
    limit = get_settings().rate_limit_auth_per_minute
    checks = [(f"auth:{bucket}:{client_ip(request)}", limit * 10 if subject else limit)]
    if subject:
        checks.append((f"auth:{bucket}:subject:{hash_token(subject.strip().lower())}", limit))
    for key, key_limit in checks:
        allowed, retry_after = await check_rate_limit(key, limit=key_limit, window_seconds=60)
        if not allowed:
            break
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication requests. Please slow down.",
            headers={"Retry-After": str(retry_after)},
        )


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def _issue_session(
    db: AsyncSession,
    response: Response,
    request: Request,
    user: Participant,
    ws: Workspace,
) -> AuthTokenOut:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    raw_refresh = generate_refresh_token()
    sess = RefreshSession(
        id=new_id("sess"),
        workspace_id=ws.id,
        participant_id=user.id,
        token_hash=hash_token(raw_refresh),
        expires_at=now + timedelta(seconds=settings.refresh_token_ttl_seconds),
        ip_address=client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:256],
    )
    db.add(sess)
    await db.commit()

    access_token = create_access_token(
        user.id,
        ws.id,
        session_id=sess.id,
        ttl_seconds=settings.access_token_ttl_seconds,
    )
    set_auth_cookies(response, access_token, raw_refresh)
    return AuthTokenOut(
        access_token=access_token,
        expires_in=settings.access_token_ttl_seconds,
        actor=ParticipantOut.model_validate(user),
        workspace=WorkspaceOut.model_validate(ws),
    )


def _provision_default_agents(db: AsyncSession, workspace_id: str) -> dict[str, str]:
    agents = [
        ("synthesizer", "Context Synthesizer", "system_agent", "Living Spec & State Maintainer", "#8b5cf6", 4, ["propose_spec_mutation", "refresh_state_summary"]),
        ("planner", "Execution Planner", "system_agent", "Task Decomposition & Risk Gate Agent", "#10b981", 4, ["propose_execution_tasks", "flag_high_risk"]),
        ("guardrail", "Guardrail & Query", "system_agent", "Zero-Trust Graph Query & Room Copilot", "#f59e0b", 4, ["answer_with_provenance", "live_room_copilot"]),
        ("atlas", "Atlas Execution Agent", "worker_agent", "Autonomous Engineering & Ops Worker", "#06b6d4", 3, ["execute_tasks", "write_code"]),
    ]
    ids: dict[str, str] = {}
    for handle, name, role, title, color, clearance, caps in agents:
        aid = new_id(f"agent-{handle[:4]}")
        ids[handle] = aid
        db.add(
            Participant(
                id=aid,
                workspace_id=workspace_id,
                kind="agent",
                name=name,
                handle=handle,
                email=f"{handle}@agents.decisioncontext.local",
                role=role,
                title=title,
                avatar_color=color,
                clearance_level=clearance,
                scopes=["product", "engineering", "executive", "security", "design"],
                capabilities=caps,
                agent_config={},
            )
        )
    return ids


def _starter_node_for_template(
    template: str, workspace_id: str, owner_id: str, atlas_id: str
) -> tuple[WorkNode, ExecutionTask] | None:
    if template == "blank":
        return None

    templates = {
        "product_launch": (
            "project",
            "Q4 Product Launch Readiness",
            "p1",
            "# Q4 Product Launch Readiness\n\n## Overview\nUnified specification and launch execution tracker.\n\n## Milestones & Goals\n- Finalize release criteria and customer onboarding docs\n- Verify production telemetry and rollback readiness\n\n## Open Decisions\n- Confirm GA launch date and customer rollout cohort\n",
            "Run pre-launch readiness checklist and draft release notes",
        ),
        "engineering_rfc": (
            "feature",
            "Architecture RFC: Core Service Design",
            "p1",
            "# Architecture RFC: Core Service Design\n\n## Context & Problem\nDefine architecture invariants, latency SLOs, and failure boundaries.\n\n## Proposed Design\n- Service interfaces and data ownership\n- Observability and rollout stages\n\n## Risks & Tradeoffs\n- Document migration strategy and backward compatibility\n",
            "Draft interface contracts and benchmark plan",
        ),
        "incident_response": (
            "incident",
            "Incident Runbook & Root Cause Tracker",
            "p0",
            "# Incident Runbook & Root Cause Tracker\n\n## Impact Summary\nDocument customer-facing impact, affected regions, and severity.\n\n## Root Cause Analysis\n- Timeline of triggering events\n\n## Mitigation & Safeguards\n- Immediate containment steps and permanent fix\n",
            "Assemble incident mitigation checklist and postmortem template",
        ),
    }
    node_type, title, prio, spec, task_title = templates.get(
        template, templates["product_launch"]
    )
    nid = new_id("wn")
    node = WorkNode(
        id=nid,
        workspace_id=workspace_id,
        parent_id=None,
        node_type=node_type,
        title=title,
        slug=re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-"),
        status="active",
        priority=prio,
        owner_id=owner_id,
        access_policy={
            "min_clearance": 1,
            "allowed_roles": [],
            "required_scopes": [],
            "explicit_allow_ids": [],
            "explicit_deny_ids": [],
        },
        living_spec=spec,
        spec_version=1,
        state_summary="A starter project to try things out. Rename it, or write your own plan in the document.",
        key_decisions=[],
        embedding=compute_embedding(f"{title}\n{spec}"),
    )
    task = ExecutionTask(
        id=new_id("task"),
        workspace_id=workspace_id,
        work_node_id=nid,
        title=task_title,
        description="Starter task ready for human or Atlas AI execution.",
        assignee_id=atlas_id,
        status="todo",
        priority=prio,
        dependencies=[],
        approval_required=False,
        risk_level="low",
        created_by_id=owner_id,
    )
    return node, task


@router.get("/config")
async def get_auth_config():
    settings = get_settings()
    return {
        "sample_workspace_enabled": settings.enable_sample_workspace,
        "min_password_length": max(8, int(settings.min_password_length)),
        "registration_enabled": settings.allow_registration,
    }


@router.post("/register", response_model=AuthTokenOut, status_code=status.HTTP_201_CREATED)
async def register_workspace(
    body: AuthRegisterIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    if not get_settings().allow_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="New workspaces are turned off on this server. Ask an admin for an invite.",
        )
    await _enforce_auth_rate_limit(request, "register")
    _enforce_password_policy(body.password)

    email_clean = body.email.strip().lower()
    existing = await db.execute(
        select(Participant).where(Participant.email == email_clean)
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    ws_id = new_id("ws")
    ws = Workspace(
        id=ws_id,
        name=body.workspace_name.strip() or "My Workspace",
        slug=_slugify(body.workspace_name or "workspace"),
        settings={"zero_trust_default": True, "auto_synthesize": True},
    )
    db.add(ws)

    handle_base = re.sub(r"[^a-z0-9]+", "", email_clean.split("@")[0])[:24] or "admin"
    user_id = new_id("user")
    user = Participant(
        id=user_id,
        workspace_id=ws_id,
        kind="human",
        name=body.name.strip(),
        handle=handle_base,
        email=email_clean,
        password_hash=hash_password(body.password),
        role="admin",
        title="Workspace Admin",
        avatar_color="#5E6AD2",
        clearance_level=4,
        scopes=["product", "engineering", "executive", "security", "design", "external_comms"],
        capabilities=["approve_high_risk", "manage_policies", "external_reply"],
        agent_config={},
    )
    db.add(user)

    agent_ids = _provision_default_agents(db, ws_id)
    starter = _starter_node_for_template(body.template, ws_id, user_id, agent_ids["atlas"])
    if starter is not None:
        node, task = starter
        db.add(node)
        db.add(task)
        db.add(
            StateMutationLog(
                id=new_id("mut"),
                workspace_id=ws_id,
                work_node_id=node.id,
                target_type="work_node_meta",
                target_id=node.id,
                mutation_type="node_create",
                actor_id=user_id,
                title=f"Initialized '{node.title}'",
                rationale="Workspace onboarding template",
                before_state={},
                after_state={"title": node.title, "spec_version": 1},
                diff_unified=f"+ Created {node.title}",
                approval_status="auto_applied",
                reviewed_by_id=user_id,
            )
        )

    await db.commit()
    await db.refresh(user)
    await db.refresh(ws)
    return await _issue_session(db, response, request, user, ws)


@router.post("/login", response_model=AuthTokenOut)
async def login(
    body: AuthLoginIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    await _enforce_auth_rate_limit(request, "login", body.email)
    email_clean = body.email.strip().lower()

    lockout = await check_login_lockout(email_clean)
    if lockout > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Account temporarily locked.",
            headers={"Retry-After": str(lockout)},
        )

    res = await db.execute(
        select(Participant).where(
            Participant.email == email_clean,
            Participant.kind == "human",
        )
    )
    user = res.scalar_one_or_none()
    # Checked even for an unknown address, so the time it takes doesn't tell who has an account.
    # In a thread, because it is slow on purpose and must not hold up everyone else.
    stored = user.password_hash if user is not None else None
    matches = await asyncio.to_thread(verify_password, body.password, stored or UNKNOWN_USER_HASH)
    if user is None or not user.is_active or not matches:
        lock_sec = await record_login_failure(email_clean)
        if lock_sec > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Account temporarily locked.",
                headers={"Retry-After": str(lock_sec)},
            )
        raise HTTPException(status_code=401, detail="Invalid email or password")

    await clear_login_failures(email_clean)
    if needs_rehash(user.password_hash or ""):
        user.password_hash = await asyncio.to_thread(hash_password, body.password)
    ws_res = await db.execute(select(Workspace).where(Workspace.id == user.workspace_id))
    ws = ws_res.scalar_one()
    return await _issue_session(db, response, request, user, ws)


@router.post("/refresh", response_model=AuthTokenOut)
async def refresh_session(
    request: Request,
    response: Response,
    body: RefreshIn | None = Body(default=None),
    db: AsyncSession = Depends(get_db),
):
    _require_csrf_if_cookie(request)

    raw_refresh = (
        (body.refresh_token if body and body.refresh_token else None)
        or request.cookies.get(REFRESH_COOKIE_NAME)
    )
    if not raw_refresh:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Missing refresh token")
    await _enforce_auth_rate_limit(request, "refresh", raw_refresh)

    token_digest = hash_token(raw_refresh)
    s_res = await db.execute(
        select(RefreshSession).where(RefreshSession.token_hash == token_digest)
    )
    sess = s_res.scalar_one_or_none()
    now = datetime.now(timezone.utc)

    if sess is None:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    # Detect refresh token reuse -> revoke entire token family for that user
    if sess.revoked_at is not None:
        await db.execute(
            update(RefreshSession)
            .where(
                RefreshSession.participant_id == sess.participant_id,
                RefreshSession.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await db.commit()
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token reuse detected; sessions revoked")

    if _ensure_utc(sess.expires_at) <= now:
        sess.revoked_at = now
        await db.commit()
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh session expired")

    p_res = await db.execute(select(Participant).where(Participant.id == sess.participant_id))
    user = p_res.scalar_one_or_none()
    if user is None or not user.is_active:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Session principal inactive")

    ws_res = await db.execute(select(Workspace).where(Workspace.id == user.workspace_id))
    ws = ws_res.scalar_one()

    settings = get_settings()
    next_raw = generate_refresh_token()
    next_sess = RefreshSession(
        id=new_id("sess"),
        workspace_id=ws.id,
        participant_id=user.id,
        token_hash=hash_token(next_raw),
        expires_at=now + timedelta(seconds=settings.refresh_token_ttl_seconds),
        ip_address=client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:256],
    )
    sess.revoked_at = now
    sess.replaced_by_id = next_sess.id
    db.add(next_sess)
    await db.commit()

    access_token = create_access_token(
        user.id,
        ws.id,
        session_id=next_sess.id,
        ttl_seconds=settings.access_token_ttl_seconds,
    )
    set_auth_cookies(response, access_token, next_raw)
    return AuthTokenOut(
        access_token=access_token,
        expires_in=settings.access_token_ttl_seconds,
        actor=ParticipantOut.model_validate(user),
        workspace=WorkspaceOut.model_validate(ws),
    )


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    authorization: str | None = Header(default=None),
):
    _require_csrf_if_cookie(request)
    now = datetime.now(timezone.utc)
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_refresh:
        await db.execute(
            update(RefreshSession)
            .where(
                RefreshSession.token_hash == hash_token(raw_refresh),
                RefreshSession.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
    else:
        raw_access = None
        if authorization and authorization.strip().lower().startswith("bearer "):
            raw_access = authorization.strip()[7:].strip()
        elif request.cookies.get(ACCESS_COOKIE_NAME):
            raw_access = request.cookies.get(ACCESS_COOKIE_NAME)
        payload = decode_access_token(raw_access) if raw_access else None
        if payload and payload.get("sid"):
            await db.execute(
                update(RefreshSession)
                .where(
                    RefreshSession.id == payload["sid"],
                    RefreshSession.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
    await db.commit()
    clear_auth_cookies(response)
    return {"status": "logged_out"}


@router.post("/logout-all")
async def logout_all(
    response: Response,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    now = datetime.now(timezone.utc)
    await db.execute(
        update(RefreshSession)
        .where(
            RefreshSession.participant_id == actor.id,
            RefreshSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    await db.commit()
    clear_auth_cookies(response)
    return {"status": "logged_out_all"}


async def revoke_sessions(db: AsyncSession, participant_id: str) -> None:
    await db.execute(
        update(RefreshSession)
        .where(RefreshSession.participant_id == participant_id, RefreshSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc))
    )


@router.post("/change-password", response_model=AuthTokenOut)
async def change_password(
    body: PasswordChangeIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """Set a new password. Signs the person out everywhere else."""
    require_human_actor(actor, "change a password")
    await _enforce_auth_rate_limit(request, "change_password", actor.id)
    if not verify_password(body.current_password, actor.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Your current password is not right")
    _enforce_password_policy(body.new_password)
    actor.password_hash = hash_password(body.new_password)
    await revoke_sessions(db, actor.id)
    ws = await db.get(Workspace, actor.workspace_id)
    return await _issue_session(db, response, request, actor, ws)


async def _email_reset_link(user_id: str) -> None:
    from app.database import AsyncSessionLocal
    from app.routers.bridge import _resolve_smtp_cfg, _send_smtp_sync, _validate_outbound_mail_host
    from app.routers.helpers import get_workspace_integrations

    try:
        async with AsyncSessionLocal() as db:
            user = await db.get(Participant, user_id)
            integ = await get_workspace_integrations(db, user.workspace_id)
        host, port, smtp_user, password, mail_from = _resolve_smtp_cfg(integ)
        # Only ever link to the configured address: the request's Host header can be forged.
        base = get_settings().public_base_url.strip().rstrip("/")
        if not host or not base:
            logger.warning("Password reset requested, but no email was sent: set up SMTP and PUBLIC_BASE_URL")
            return
        _validate_outbound_mail_host(host, port)
        link = f"{base}/?reset={create_password_reset_token(user.id, user.password_hash, 3600)}"
        text = (
            f"Hi {user.name},\n\nUse this link within an hour to choose a new DecisionContext password:\n{link}\n\n"
            "If you did not ask for this, ignore this email. Your password has not changed.\n"
        )
        await asyncio.to_thread(
            _send_smtp_sync, host, port, smtp_user, password, mail_from, user.email, "Reset your DecisionContext password", text
        )
    except Exception:
        logger.exception("Could not send a password reset email")


@router.post("/forgot-password")
async def forgot_password(
    body: PasswordForgotIn,
    request: Request,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Email a reset link. Answers the same whether or not the account exists."""
    await _enforce_auth_rate_limit(request, "forgot_password", body.email)
    # Nobody should be able to fill someone else's inbox.
    may_send, _ = await check_rate_limit(
        f"auth:reset_mail:{hash_token(body.email.strip().lower())}", limit=3, window_seconds=900
    )
    res = await db.execute(
        select(Participant).where(
            Participant.email == body.email.strip().lower(),
            Participant.kind == "human",
            Participant.is_active.is_(True),
        )
    )
    user = res.scalars().first()
    if user is not None and may_send:
        background.add_task(_email_reset_link, user.id)
    return {"status": "ok"}


@router.post("/reset-password", response_model=AuthTokenOut)
async def reset_password(
    body: PasswordResetIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    await _enforce_auth_rate_limit(request, "reset_password", body.token)
    user = await db.get(Participant, password_reset_subject(body.token))
    if (
        user is None
        or user.kind != "human"
        or not user.is_active
        or not verify_password_reset_token(body.token, user.id, user.password_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This reset link has expired or was already used. Ask for a new one.",
        )
    _enforce_password_policy(body.new_password)
    user.password_hash = hash_password(body.new_password)
    await revoke_sessions(db, user.id)
    if user.email:
        await clear_login_failures(user.email)
    ws = await db.get(Workspace, user.workspace_id)
    return await _issue_session(db, response, request, user, ws)


@router.post("/sample-session", response_model=AuthTokenOut)
async def start_sample_session(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    if not get_settings().enable_sample_workspace:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sample workspace is disabled on this server",
        )
    await seed_database(db)
    res = await db.execute(select(Participant).where(Participant.id == "user-maya"))
    user = res.scalar_one()
    ws_res = await db.execute(select(Workspace).where(Workspace.id == user.workspace_id))
    ws = ws_res.scalar_one()
    return await _issue_session(db, response, request, user, ws)


@router.post("/ws-ticket")
async def create_ws_ticket(
    body: WsTicketIn = Body(default_factory=WsTicketIn),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    scope = (body.scope or "workspace").strip()
    if scope != "workspace":
        if not scope.startswith("room:") or len(scope) <= 5:
            raise HTTPException(status_code=400, detail="Invalid ticket scope")
        room_id = scope[5:]
        r_res = await db.execute(select(LiveRoomSession).where(LiveRoomSession.id == room_id))
        room = r_res.scalar_one_or_none()
        if room is None:
            raise HTTPException(status_code=404, detail="LiveRoom not found")
        # Same rule as the room WebSocket itself: node rooms, channel huddles,
        # meeting rooms and invited participants (huddles have no work node).
        if not await can_access_live_room(db, actor, room):
            raise HTTPException(status_code=403, detail="Zero-Trust Policy Blocked Room Access")

    ticket = await issue_ws_ticket(actor.id, actor.workspace_id, scope)
    return {
        "ticket": ticket,
        "scope": scope,
        "expires_in": get_settings().ws_ticket_ttl_seconds,
    }


@router.get("/me")
async def get_me(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_actor_id: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
):
    access_cookie = request.cookies.get(ACCESS_COOKIE_NAME)
    if not (authorization and authorization.strip()) and not access_cookie:
        raise HTTPException(status_code=401, detail="Not authenticated")
    actor = await resolve_actor(
        db,
        x_actor_id,
        authorization=authorization,
        access_cookie=access_cookie,
    )
    ws_res = await db.execute(select(Workspace).where(Workspace.id == actor.workspace_id))
    ws = ws_res.scalar_one()
    return {
        "actor": ParticipantOut.model_validate(actor),
        "workspace": WorkspaceOut.model_validate(ws),
    }


@router.post("/invites", status_code=status.HTTP_201_CREATED)
async def create_invite(
    body: InviteCreateIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "create workspace invites")
    if actor.role not in {"admin", "owner"} and actor.clearance_level < 3:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient privileges to invite workspace members",
        )
    if body.role not in {"member", "contractor", "admin", "owner"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown role")
    if body.role in {"admin", "owner"}:
        require_workspace_admin(actor)  # otherwise a member could hand out more rights than they have
    requested_clearance = max(1, min(4, body.clearance_level))
    if requested_clearance > actor.clearance_level:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot invite a member with higher clearance than your own",
        )
    scopes = body.scopes
    if actor.role not in {"admin", "owner"} and actor.clearance_level < 4:
        scopes = [s for s in scopes if s in (actor.scopes or [])]  # nobody can pass on access they lack
    token = secrets.token_urlsafe(18)
    invite = WorkspaceInvite(
        id=new_id("inv"),
        workspace_id=actor.workspace_id,
        token=hash_token(token),
        email=body.email.strip().lower(),
        role=body.role,
        clearance_level=requested_clearance,
        scopes=scopes,
        created_by_id=actor.id,
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db.add(invite)
    await db.commit()
    await db.refresh(invite)
    return {
        "invite_id": invite.id,
        "token": token,
        "email": invite.email,
        "invite_url_path": f"/?invite={token}",
        "expires_at": invite.expires_at,
    }


@router.get("/invites/{token}")
async def lookup_invite(token: str, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(WorkspaceInvite).where(WorkspaceInvite.token == hash_token(token)))
    inv = res.scalar_one_or_none()
    if inv is None:
        raise HTTPException(status_code=404, detail="Invite link not found")
    ws_res = await db.execute(select(Workspace).where(Workspace.id == inv.workspace_id))
    ws = ws_res.scalar_one()
    exp = _ensure_utc(inv.expires_at)
    valid = inv.accepted_by_id is None and exp > datetime.now(timezone.utc)
    return {
        "workspace_name": ws.name,
        "email": inv.email,
        "role": inv.role,
        "clearance_level": inv.clearance_level,
        "valid": valid,
    }


@router.post("/accept-invite", response_model=AuthTokenOut, status_code=status.HTTP_201_CREATED)
async def accept_invite(
    body: InviteAcceptIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    await _enforce_auth_rate_limit(request, "accept_invite", body.token)
    _enforce_password_policy(body.password)

    res = await db.execute(select(WorkspaceInvite).where(WorkspaceInvite.token == hash_token(body.token)))
    inv = res.scalar_one_or_none()
    if inv is None or inv.accepted_by_id is not None:
        raise HTTPException(status_code=400, detail="Invite is invalid or already used")
    if _ensure_utc(inv.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Invite link has expired")

    email_clean = body.email.strip().lower()
    existing = await db.execute(
        select(Participant).where(Participant.email == email_clean)
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Email is already registered")

    handle_base = re.sub(r"[^a-z0-9]+", "", email_clean.split("@")[0])[:20] or "member"
    h_exists = await db.execute(
        select(Participant).where(
            Participant.workspace_id == inv.workspace_id,
            Participant.handle == handle_base,
        )
    )
    handle = handle_base if h_exists.scalar_one_or_none() is None else f"{handle_base}{secrets.token_hex(2)}"

    user = Participant(
        id=new_id("user"),
        workspace_id=inv.workspace_id,
        kind="human",
        name=body.name.strip(),
        handle=handle,
        email=email_clean,
        password_hash=hash_password(body.password),
        role=inv.role,
        title="Team Member",
        avatar_color="#0ea5e9",
        clearance_level=inv.clearance_level,
        scopes=inv.scopes,
        capabilities=["collaborate"],
        agent_config={},
    )
    db.add(user)
    inv.accepted_by_id = user.id
    await db.commit()
    await db.refresh(user)
    await realtime_manager.announce_joined(user)

    ws_res = await db.execute(select(Workspace).where(Workspace.id == inv.workspace_id))
    ws = ws_res.scalar_one()
    return await _issue_session(db, response, request, user, ws)
