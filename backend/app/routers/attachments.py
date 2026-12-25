from __future__ import annotations

import os
from pathlib import Path
import re
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import require_human_actor
from app.core.realtime import realtime_manager
from app.core.requests import MAX_UPLOAD_BYTES
from app.core.storage import get_storage_backend
from app.database import get_db
from app.models import Attachment, Participant, StateMutationLog, StreamEvent, new_id
from app.routers.helpers import get_authorized_node, get_current_actor
from app.schemas import AttachmentOut

router = APIRouter(prefix="/api", tags=["attachments"])

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".json", ".log",
    ".py", ".ts", ".tsx", ".js", ".sql", ".yaml", ".yml", ".toml", ".xml", ".html",
}


def _safe_filename(name: str) -> str:
    base = os.path.basename(name or "attachment.bin")
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned[:160] or "attachment.bin"


def _extract_text(filename: str, content_type: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext in TEXT_EXTENSIONS or content_type.startswith("text/") or content_type in {"application/json", "application/xml"}:
        return data.decode("utf-8", errors="ignore")[:12000]
    return ""


@router.get("/nodes/{node_id}/attachments", response_model=list[AttachmentOut])
async def list_node_attachments(
    node_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)
    res = await db.execute(
        select(Attachment)
        .where(Attachment.work_node_id == node.id)
        .order_by(Attachment.created_at.desc())
    )
    return [AttachmentOut.model_validate(a) for a in res.scalars().all()]


@router.post("/nodes/{node_id}/attachments", response_model=AttachmentOut, status_code=status.HTTP_201_CREATED)
async def upload_node_attachment(
    node_id: str,
    file: UploadFile = File(...),
    stream_event_id: str | None = Form(default=None),
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    node = await get_authorized_node(db, actor, node_id)
    if stream_event_id:
        event = await db.get(StreamEvent, stream_event_id)
        if event is None or event.work_node_id != node.id:
            raise HTTPException(status_code=400, detail="That message is not in this project")
    safe_name = _safe_filename(file.filename or "upload.bin")
    att_id = new_id("att")
    storage = get_storage_backend()
    storage_path, size_bytes, preview_bytes = await storage.save_upload(
        workspace_id=node.workspace_id,
        attachment_id=att_id,
        filename=safe_name,
        upload_file=file,
        max_bytes=MAX_UPLOAD_BYTES,
    )

    ctype = file.content_type or "application/octet-stream"
    extracted = _extract_text(safe_name, ctype, preview_bytes)

    att = Attachment(
        id=att_id,
        workspace_id=node.workspace_id,
        work_node_id=node.id,
        stream_event_id=stream_event_id,
        uploaded_by_id=actor.id,
        filename=safe_name,
        content_type=ctype,
        size_bytes=size_bytes,
        storage_path=storage_path,
        extracted_text=extracted,
    )
    db.add(att)
    db.add(
        StateMutationLog(
            id=new_id("mut"),
            workspace_id=node.workspace_id,
            work_node_id=node.id,
            target_type="work_node_meta",
            target_id=att_id,
            mutation_type="node_create",
            actor_id=actor.id,
            title=f"Attached file '{safe_name}' ({size_bytes} bytes)",
            rationale="File attachment uploaded to WorkNode",
            before_state={},
            after_state={"attachment_id": att_id, "filename": safe_name},
            diff_unified=f"+ [Attachment] {safe_name} ({ctype})",
            approval_status="auto_applied",
            reviewed_by_id=actor.id,
        )
    )
    await db.commit()
    await db.refresh(att)

    await realtime_manager.broadcast_event(
        "attachment.created",
        {"work_node_id": node.id, "attachment_id": att.id},
        work_node=node,
    )
    return AttachmentOut.model_validate(att)


@router.get("/attachments/{attachment_id}/download")
async def download_attachment(
    attachment_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(Attachment).where(Attachment.id == attachment_id))
    att = res.scalar_one_or_none()
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    await get_authorized_node(db, actor, att.work_node_id)

    return await get_storage_backend().open_download(
        att.storage_path, att.content_type, att.filename
    )


@router.delete("/attachments/{attachment_id}")
async def delete_attachment(
    attachment_id: str,
    db: AsyncSession = Depends(get_db),
    actor: Participant = Depends(get_current_actor),
):
    res = await db.execute(select(Attachment).where(Attachment.id == attachment_id))
    att = res.scalar_one_or_none()
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    await get_authorized_node(db, actor, att.work_node_id)

    if att.uploaded_by_id != actor.id:
        require_human_actor(actor, "delete files other people added")

    await get_storage_backend().delete(att.storage_path)
    await db.delete(att)
    await db.commit()
    return {"status": "deleted", "attachment_id": attachment_id}
