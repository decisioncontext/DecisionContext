from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Protocol
import boto3
from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.config import get_settings

CHUNK_SIZE = 64 * 1024
TEXT_PREVIEW_BYTES = 16 * 1024


class StorageBackend(Protocol):
    async def save_upload(
        self,
        workspace_id: str,
        attachment_id: str,
        filename: str,
        upload_file: UploadFile,
        max_bytes: int,
    ) -> tuple[str, int, bytes]:
        ...

    async def open_download(
        self, storage_path: str, content_type: str, filename: str
    ) -> FileResponse | StreamingResponse:
        ...

    async def delete(self, storage_path: str) -> None:
        ...


class LocalDiskStorage:
    """Streaming local-disk attachment store that bounds memory usage."""

    def __init__(self, root_dir: str) -> None:
        self.root = Path(root_dir)

    async def save_upload(
        self,
        workspace_id: str,
        attachment_id: str,
        filename: str,
        upload_file: UploadFile,
        max_bytes: int,
    ) -> tuple[str, int, bytes]:
        ws_dir = self.root / workspace_id
        ws_dir.mkdir(parents=True, exist_ok=True)
        dest = ws_dir / f"{attachment_id}_{filename}"
        tmp_dest = ws_dir / f".tmp_{attachment_id}_{filename}"

        total_bytes = 0
        preview = bytearray()
        try:
            with tmp_dest.open("wb") as fh:
                while True:
                    chunk = await upload_file.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=f"File exceeds {max_bytes // (1024 * 1024)} MB limit",
                        )
                    if len(preview) < TEXT_PREVIEW_BYTES:
                        take = TEXT_PREVIEW_BYTES - len(preview)
                        preview.extend(chunk[:take])
                    await asyncio.to_thread(fh.write, chunk)
            tmp_dest.replace(dest)
            return str(dest), total_bytes, bytes(preview)
        except Exception:
            tmp_dest.unlink(missing_ok=True)
            raise

    async def open_download(
        self, storage_path: str, content_type: str, filename: str
    ) -> FileResponse:
        path = Path(storage_path)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Stored file missing on disk")
        return FileResponse(path, media_type=content_type, filename=filename)

    async def delete(self, storage_path: str) -> None:
        if storage_path.startswith("s3://"):
            return
        Path(storage_path).unlink(missing_ok=True)


class S3Storage:
    """S3-compatible object storage adapter for multi-replica attachments."""

    def __init__(self) -> None:
        settings = get_settings()
        self.bucket = settings.s3_bucket.strip()
        self.prefix = settings.s3_prefix.strip().lstrip("/")
        if self.prefix and not self.prefix.endswith("/"):
            self.prefix += "/"

        kwargs: dict[str, str] = {"region_name": settings.s3_region}
        if settings.s3_endpoint_url.strip():
            kwargs["endpoint_url"] = settings.s3_endpoint_url.strip()
        if settings.s3_access_key_id.strip():
            kwargs["aws_access_key_id"] = settings.s3_access_key_id.strip()
        if settings.s3_secret_access_key.strip():
            kwargs["aws_secret_access_key"] = settings.s3_secret_access_key.strip()
        self.client = boto3.client("s3", **kwargs)

    async def save_upload(
        self,
        workspace_id: str,
        attachment_id: str,
        filename: str,
        upload_file: UploadFile,
        max_bytes: int,
    ) -> tuple[str, int, bytes]:
        buf = bytearray()
        preview = bytearray()
        total_bytes = 0
        while True:
            chunk = await upload_file.read(CHUNK_SIZE)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"File exceeds {max_bytes // (1024 * 1024)} MB limit",
                )
            if len(preview) < TEXT_PREVIEW_BYTES:
                take = TEXT_PREVIEW_BYTES - len(preview)
                preview.extend(chunk[:take])
            buf.extend(chunk)

        key = f"{self.prefix}{workspace_id}/{attachment_id}_{filename}"
        await asyncio.to_thread(
            self.client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=bytes(buf),
            ContentType=upload_file.content_type or "application/octet-stream",
        )
        return f"s3://{key}", total_bytes, bytes(preview)

    async def open_download(
        self, storage_path: str, content_type: str, filename: str
    ) -> StreamingResponse:
        key = storage_path.removeprefix("s3://")
        try:
            obj = await asyncio.to_thread(self.client.get_object, Bucket=self.bucket, Key=key)
        except Exception as exc:
            raise HTTPException(status_code=404, detail="Stored object missing in S3") from exc
        body = obj["Body"]

        def _iter_chunks():
            try:
                while True:
                    chunk = body.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk
            finally:
                body.close()

        return StreamingResponse(
            _iter_chunks(),
            media_type=content_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    async def delete(self, storage_path: str) -> None:
        key = storage_path.removeprefix("s3://")
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)


def get_storage_backend() -> StorageBackend:
    settings = get_settings()
    if settings.storage_backend.strip().lower() == "s3":
        return S3Storage()
    return LocalDiskStorage(settings.upload_dir)
