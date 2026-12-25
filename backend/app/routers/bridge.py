from __future__ import annotations

import asyncio
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
import hmac
from typing import Any
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.bridge_router import attach_to_node, process_inbound_bridge_message, run_bridge_synthesis
from app.config import get_settings
from app.core.crypto import decrypt_integrations
from app.core.mail import imap_connection, smtp_connection
from app.core.net_safety import is_internal_host
from app.core.rbac import can_access_node, require_human_actor, require_workspace_admin
from app.core.realtime import realtime_manager
from app.core.wording import shorten
from app.database import get_db
from app.models import ExternalBridgeMessage, Participant, StreamEvent, WorkNode, Workspace, new_id
from app.routers.helpers import (
    build_node_summary,
    get_authorized_node,
    get_current_actor,
    get_workspace_integrations,
    lock_node,
)
from app.schemas import (
    BridgeInboundIn,
    BridgeInboundOut,
    BridgeOutboundIn,
    BridgeRouteIn,
    BridgeWebhookIn,
    ExternalBridgeMessageOut,
    StateMutationLogOut,
    StreamEventOut,
)

router = APIRouter(prefix="/api/bridge", tags=["external_bridge"])


def _resolve_smtp_cfg(integ: dict[str, Any]) -> tuple[str, int, str, str, str]:
    s = get_settings()
    fb = s.allow_server_credential_fallback
    host = (integ.get("smtp_host") or (s.smtp_host if fb else "") or "").strip()
    port = int(integ.get("smtp_port") or s.smtp_port or 587)
    user = (integ.get("smtp_user") or (s.smtp_user if fb else "") or "").strip()
    password = (integ.get("smtp_password") or (s.smtp_password if fb else "") or "").strip()
    mail_from = (integ.get("smtp_from") or (s.smtp_from if fb else "") or user or "").strip()
    return host, port, user, password, mail_from


def _resolve_imap_cfg(integ: dict[str, Any]) -> tuple[str, int, str, str]:
    s = get_settings()
    fb = s.allow_server_credential_fallback
    host = (integ.get("imap_host") or (s.imap_host if fb else "") or "").strip()
    port = int(integ.get("imap_port") or s.imap_port or 993)
    user = (integ.get("imap_user") or (s.imap_user if fb else "") or "").strip()
    password = (integ.get("imap_password") or (s.imap_password if fb else "") or "").strip()
    return host, port, user, password


def _validate_outbound_mail_host(host: str, port: int) -> None:
    cleaned = (host or "").strip().rstrip(".")
    if not cleaned:
        raise HTTPException(status_code=400, detail="Mail host cannot be blank")

    settings = get_settings()
    if not settings.is_production or settings.allow_private_mail_hosts:
        return

    if is_internal_host(cleaned, port):
        raise HTTPException(
            status_code=400,
            detail="Outbound mail host cannot be a private, loopback or internal address",
        )


def _send_smtp_sync(
    host: str,
    port: int,
    user: str,
    password: str,
    mail_from: str,
    mail_to: str,
    subject: str,
    body: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = mail_from
    msg["To"] = mail_to
    msg.set_content(body)
    with smtp_connection(host, port, user, password) as server:
        server.send_message(msg)


def _test_smtp_sync(host: str, port: int, user: str, password: str) -> None:
    with smtp_connection(host, port, user, password, timeout=10):
        pass


def _decode_mime_header(val: str | None) -> str:
    if not val:
        return ""
    parts = decode_header(val)
    out = []
    for raw, enc in parts:
        if isinstance(raw, bytes):
            out.append(raw.decode(enc or "utf-8", errors="ignore"))
        else:
            out.append(str(raw))
    return "".join(out).strip()


def _fetch_imap_unseen_sync(
    host: str, port: int, user: str, password: str, limit: int = 10
) -> list[dict[str, str]]:
    fetched: list[dict[str, str]] = []
    with imap_connection(host, port) as mail:
        mail.login(user, password)
        mail.select("INBOX")
        typ, data = mail.search(None, "UNSEEN")
        if typ != "OK" or not data or not data[0]:
            return fetched
        ids = data[0].split()[:limit]
        for msg_num in ids:
            t, msg_data = mail.fetch(msg_num, "(RFC822)")
            if t != "OK" or not msg_data:
                continue
            raw_bytes = None
            for part in msg_data:
                if isinstance(part, tuple) and len(part) >= 2:
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue
            em = message_from_bytes(raw_bytes)
            sender = _decode_mime_header(em.get("From")) or "unknown@sender"
            recipient = _decode_mime_header(em.get("To")) or user
            subj = _decode_mime_header(em.get("Subject")) or "(No Subject)"
            body_text = ""
            if em.is_multipart():
                for part in em.walk():
                    if part.get_content_type() == "text/plain" and not part.get("Content-Disposition"):
                        payload = part.get_payload(decode=True) or b""
                        body_text = payload.decode(part.get_content_charset() or "utf-8", errors="ignore")
                        break
            else:
                payload = em.get_payload(decode=True) or b""
                body_text = payload.decode(em.get_content_charset() or "utf-8", errors="ignore")
            fetched.append(
                {
                    "external_from": sender,
                    "external_to": recipient,
                    "subject": subj,
                    "raw_body": (body_text or subj).strip()[:4000],
                }
            )
    return fetched


@router.get("/messages", response_model=list[ExternalBridgeMessageOut])
async def list_bridge_messages(
    unmatched: bool = False,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    nodes_res = await db.execute(
        select(WorkNode).where(WorkNode.workspace_id == actor.workspace_id)
    )
    auth_ids = {n.id for n in nodes_res.scalars().all() if can_access_node(actor, n)[0]}

    stmt = select(ExternalBridgeMessage).where(ExternalBridgeMessage.workspace_id == actor.workspace_id)
    if unmatched:
        stmt = stmt.where(
            ExternalBridgeMessage.routed_work_node_id.is_(None), ExternalBridgeMessage.direction == "inbound"
        )
    msg_res = await db.execute(stmt.order_by(ExternalBridgeMessage.created_at.desc()))
    return [
        ExternalBridgeMessageOut.model_validate(m)
        for m in msg_res.scalars().all()
        # Nobody knows yet who may read a message without a project, so only admins see it.
        if (m.routed_work_node_id in auth_ids if m.routed_work_node_id else _sorts_mail(actor))
    ]


def _sorts_mail(actor: Participant) -> bool:
    return actor.kind == "human" and (actor.role in {"admin", "owner"} or actor.clearance_level >= 4)


async def _announce_unmatched(db: AsyncSession, workspace_id: str) -> None:
    res = await db.execute(
        select(Participant).where(Participant.workspace_id == workspace_id, Participant.is_active.is_(True))
    )
    await realtime_manager.broadcast_event(
        "bridge.inbound_unmatched",
        {},
        workspace_id=workspace_id,
        target_participant_ids=[p.id for p in res.scalars().all() if _sorts_mail(p)],
    )


@router.post("/messages/{message_id}/route", response_model=ExternalBridgeMessageOut)
async def route_bridge_message(
    message_id: str,
    body: BridgeRouteIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    """A person chooses the project for a message that matched none."""
    require_workspace_admin(actor)
    msg = await db.get(ExternalBridgeMessage, message_id)
    if msg is None or msg.workspace_id != actor.workspace_id:
        raise HTTPException(status_code=404, detail="Message not found")
    if msg.routed_work_node_id is not None:
        raise HTTPException(status_code=409, detail="This message already belongs to a project")
    node = await get_authorized_node(db, actor, body.work_node_id)
    await lock_node(db, node)
    await db.refresh(msg)
    if msg.routed_work_node_id is not None:
        raise HTTPException(status_code=409, detail="This message already belongs to a project")
    msg.routing_rationale = f"Chosen by {actor.name}."
    event = await attach_to_node(db, msg, node, f"{msg.subject}: {shorten(msg.raw_body, 160)}")
    await db.commit()
    await db.refresh(msg)
    background_tasks.add_task(run_bridge_synthesis, stream_event_id=event.id)
    await realtime_manager.broadcast_event(
        "bridge.inbound_routed", {"work_node_id": node.id, "bridge_message_id": msg.id}, work_node=node
    )
    return ExternalBridgeMessageOut.model_validate(msg)


@router.post("/inbound", response_model=BridgeInboundOut, status_code=status.HTTP_201_CREATED)
async def receive_inbound_bridge(
    body: BridgeInboundIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    integ = await get_workspace_integrations(db, actor.workspace_id)
    bridge_msg, target_node, stream_event, proposed_mutations = await process_inbound_bridge_message(
        db,
        workspace_id=actor.workspace_id,
        channel=body.channel,
        external_from=body.external_from,
        external_to=body.external_to,
        subject=body.subject,
        raw_body=body.raw_body,
        preferred_node_id=body.preferred_node_id,
        integrations=integ,
    )

    if bridge_msg.stream_event_id:
        background_tasks.add_task(run_bridge_synthesis, stream_event_id=bridge_msg.stream_event_id)

    routed_summary = None
    if target_node is not None:
        await realtime_manager.broadcast_event(
            "bridge.inbound_routed",
            {"work_node_id": target_node.id, "bridge_message_id": bridge_msg.id},
            work_node=target_node,
        )
        if can_access_node(actor, target_node)[0]:
            routed_summary = await build_node_summary(db, target_node)
        else:
            stream_event = None
            proposed_mutations = []
    else:
        await _announce_unmatched(db, actor.workspace_id)

    return BridgeInboundOut(
        bridge_message=ExternalBridgeMessageOut.model_validate(bridge_msg),
        routed_node=routed_summary,
        stream_event=StreamEventOut.model_validate(stream_event) if stream_event else None,
        proposed_mutations=[StateMutationLogOut.model_validate(m) for m in proposed_mutations],
    )


@router.post("/webhook/{workspace_slug}", status_code=status.HTTP_201_CREATED)
async def receive_webhook_bridge(
    workspace_slug: str,
    body: BridgeWebhookIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    x_bridge_secret: str | None = Header(default=None),
):
    settings = get_settings()
    ws_res = await db.execute(select(Workspace).where(Workspace.slug == workspace_slug))
    ws = ws_res.scalar_one_or_none()
    if ws is None:
        raise HTTPException(status_code=404, detail=f"Workspace '{workspace_slug}' not found")

    integ = decrypt_integrations(dict((ws.settings or {}).get("integrations") or {}))
    expected_secret = (integ.get("webhook_secret") or "").strip() or settings.bridge_webhook_secret.strip()
    if not expected_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Inbound webhook secret is not configured for this workspace",
        )
    if not hmac.compare_digest(
        (x_bridge_secret or "").strip().encode("utf-8"),
        expected_secret.encode("utf-8"),
    ):
        raise HTTPException(status_code=401, detail="Invalid X-Bridge-Secret header")
    sender = (body.external_from or body.from_email or body.sender or "webhook@external").strip()
    recipient = (body.external_to or body.to or "ops@decisioncontext.local").strip()
    content = (body.raw_body or body.body or body.text or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="Webhook body/text cannot be empty")

    bridge_msg, target_node, _stream_event, proposed_mutations = await process_inbound_bridge_message(
        db,
        workspace_id=ws.id,
        channel=body.channel,
        external_from=sender,
        external_to=recipient,
        subject=body.subject.strip(),
        raw_body=content,
        preferred_node_id=body.preferred_node_id,
        integrations=integ,
    )

    if bridge_msg.stream_event_id:
        background_tasks.add_task(run_bridge_synthesis, stream_event_id=bridge_msg.stream_event_id)
    if target_node is not None:
        await realtime_manager.broadcast_event(
            "bridge.inbound_routed",
            {"work_node_id": target_node.id, "bridge_message_id": bridge_msg.id},
            work_node=target_node,
        )
    else:
        await _announce_unmatched(db, ws.id)

    return {
        "status": bridge_msg.status,
        "bridge_message_id": bridge_msg.id,
        "routed_work_node_id": target_node.id if target_node else None,
        "classified_intent": bridge_msg.classified_intent,
        "routing_confidence": bridge_msg.routing_confidence,
        "proposed_mutations_count": len(proposed_mutations),
        # Spec synthesis runs after this response; results arrive via stream.agents_completed.
        "agents_status": "queued" if bridge_msg.stream_event_id else "none",
    }


@router.post("/test-smtp")
async def test_smtp_connection(
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_workspace_admin(actor)
    integ = await get_workspace_integrations(db, actor.workspace_id)
    host, port, user, password, _mail_from = _resolve_smtp_cfg(integ)
    if not host:
        return {"ok": False, "message": "SMTP host is not configured."}
    _validate_outbound_mail_host(host, port)
    try:
        await asyncio.to_thread(_test_smtp_sync, host, port, user, password)
        return {"ok": True, "message": f"Connected and authenticated to SMTP {host}:{port}."}
    except Exception as exc:
        return {"ok": False, "message": f"SMTP connection failed: {str(exc)[:200]}"}


@router.post("/sync-imap")
async def sync_imap_inbox(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_workspace_admin(actor)
    integ = await get_workspace_integrations(db, actor.workspace_id)
    host, port, user, password = _resolve_imap_cfg(integ)
    if not host or not user or not password:
        raise HTTPException(
            status_code=400,
            detail="IMAP host, username, and password must be configured in Workspace Settings.",
        )
    _validate_outbound_mail_host(host, port)
    try:
        items = await asyncio.to_thread(_fetch_imap_unseen_sync, host, port, user, password, 10)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"IMAP sync failed: {str(exc)[:200]}") from exc

    routed_ids: list[str] = []
    for item in items:
        bmsg, tnode, _se, _muts = await process_inbound_bridge_message(
            db,
            workspace_id=actor.workspace_id,
            channel="email",
            external_from=item["external_from"],
            external_to=item["external_to"],
            subject=item["subject"],
            raw_body=item["raw_body"],
            integrations=integ,
        )
        routed_ids.append(bmsg.id)
        if bmsg.stream_event_id:
            background_tasks.add_task(run_bridge_synthesis, stream_event_id=bmsg.stream_event_id)
        if tnode is not None:
            await realtime_manager.broadcast_event(
                "bridge.inbound_routed",
                {"work_node_id": tnode.id, "bridge_message_id": bmsg.id},
                work_node=tnode,
            )
        else:
            await _announce_unmatched(db, actor.workspace_id)

    return {"synced_count": len(routed_ids), "bridge_message_ids": routed_ids}


@router.post("/outbound", status_code=status.HTTP_201_CREATED)
async def send_outbound_bridge(
    body: BridgeOutboundIn,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    require_human_actor(actor, "send email to people outside the workspace")
    node = await get_authorized_node(db, actor, body.work_node_id)
    integ = await get_workspace_integrations(db, node.workspace_id)
    host, port, user, password, cfg_from = _resolve_smtp_cfg(integ)

    sender_addr = cfg_from or actor.email or f"{actor.handle}@decisioncontext.local"
    delivery_status = "logged_local"
    smtp_error: str | None = None

    if host:
        _validate_outbound_mail_host(host, port)
        try:
            await asyncio.to_thread(
                _send_smtp_sync,
                host,
                port,
                user,
                password,
                sender_addr,
                body.external_to.strip(),
                body.subject.strip(),
                body.body.strip(),
            )
            delivery_status = "sent_smtp"
        except Exception as exc:
            delivery_status = "smtp_error"
            smtp_error = str(exc)[:240]

    se_id = new_id("se")
    msg_id = new_id("ebm")
    ev = StreamEvent(
        id=se_id,
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        author_id=actor.id,
        event_type="external_email_out",
        content=(
            f"**Outbound Reply to `{body.external_to}`** — *Subject: {body.subject}*\n\n"
            f"{body.body.strip()}"
        ),
        summary=f"Outbound email ({delivery_status}) to {body.external_to}: {body.subject}",
        metadata_json={
            "external_to": body.external_to,
            "subject": body.subject,
            "bridge_message_id": msg_id,
            "delivery_status": delivery_status,
            **({"smtp_error": smtp_error} if smtp_error else {}),
        },
        requires_human_attention=False,
        attention_status="none",
        parent_event_id=body.in_reply_to_event_id,
    )
    db.add(ev)

    if body.in_reply_to_event_id:
        in_res = await db.execute(
            select(StreamEvent).where(StreamEvent.id == body.in_reply_to_event_id)
        )
        in_ev = in_res.scalar_one_or_none()
        if in_ev and in_ev.work_node_id == node.id:
            in_ev.attention_status = "resolved"

    bridge_msg = ExternalBridgeMessage(
        id=msg_id,
        workspace_id=node.workspace_id,
        direction="outbound",
        channel="email",
        external_from=sender_addr,
        external_to=body.external_to,
        subject=body.subject,
        raw_body=body.body,
        classified_intent="outbound_response",
        urgency="normal",
        routed_work_node_id=node.id,
        stream_event_id=se_id,
        routing_confidence=1.0,
        routing_rationale=f"Dispatched ({delivery_status}) from WorkNode '{node.title}' by {actor.name}",
        status=delivery_status,
    )
    db.add(bridge_msg)
    await db.commit()
    await db.refresh(ev)
    await db.refresh(bridge_msg)

    await realtime_manager.broadcast_event(
        "bridge.outbound_sent",
        {"work_node_id": node.id, "stream_event_id": ev.id},
        work_node=node,
    )
    return {
        "bridge_message": ExternalBridgeMessageOut.model_validate(bridge_msg),
        "stream_event": StreamEventOut.model_validate(ev),
    }
