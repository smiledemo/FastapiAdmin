from collections.abc import AsyncIterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.config.setting import settings

from ..access import utcnow
from ..model import Resource
from ..service import public
from .model import ArchiveObject, ArchiveRendition, ArchiveUpload, ArchiveVersion
from .schema import ConfirmedOriginal, UploadInput
from .service import ArchiveService
from .storage import ArchiveStorageError, StorageAdapter, StoredBytes

UPLOAD_TTL = timedelta(minutes=30)
MAX_RENDITION_BYTES = 32 * 1024 * 1024
PREVIEW = "archive:preview"
DOWNLOAD = "archive:download"
DELIVERY_ACTIONS = {PREVIEW, DOWNLOAD}
MEDIA_SIGNATURES = {"application/pdf": b"%PDF-", "image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
MEDIA_EXTENSIONS = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


def upload_key(upload: ArchiveUpload) -> str:
    return f"originals/{upload.tenant_id}/{upload.resource_id}/{upload.token}"


def verify(content: bytes, metadata, *, status: int) -> None:
    if len(content) != metadata.byte_size or sha256(content).hexdigest() != metadata.sha256:
        raise HTTPException(status, "档案文件大小或 SHA-256 校验不一致")


async def read_upload(chunks: AsyncIterable[bytes], metadata) -> bytes:
    content = bytearray()
    async for chunk in chunks:
        if len(content) + len(chunk) > metadata.byte_size:
            raise HTTPException(413, "上传数据超过预期大小")
        content.extend(chunk)
    verify(content, metadata, status=422)
    return bytes(content)


@dataclass(frozen=True)
class ArchiveFileService(ArchiveService):
    storage: StorageAdapter

    async def resource_version(self, resource_id: int, action: str, *, locked: bool = False):
        query = (
            select(ArchiveVersion, Resource.state)
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .where(
                ArchiveVersion.resource_id == resource_id,
                ArchiveVersion.tenant_id == self.tenant_id,
                await self.scope_query(action),
            )
        )
        if locked:
            query = query.with_for_update(of=(ArchiveVersion, Resource))
        result = (await self.db.execute(query)).one_or_none()
        if result is None or (locked and not await self.authorize(action, resource_id)):
            raise HTTPException(404, "未找到可操作的档案资源版本")
        return result

    async def original(self, version_id: int) -> ArchiveObject | None:
        return await self.db.scalar(select(ArchiveObject).where(ArchiveObject.tenant_id == self.tenant_id, ArchiveObject.version_id == version_id))

    async def begin_upload(self, resource_id: int, data: UploadInput, request_key: str):
        return await self.begin_intake(resource_id, data, request_key)

    async def begin_intake(self, resource_id: int, data: UploadInput, request_key: str, *, scan_manifest: list | None = None):
        version, state = await self.resource_version(resource_id, "archive:edit", locked=True)
        query = select(ArchiveUpload).where(
            ArchiveUpload.tenant_id == self.tenant_id,
            ArchiveUpload.resource_id == resource_id,
            ArchiveUpload.user_id == self.user_id,
            ArchiveUpload.request_key == request_key,
        )
        existing = await self.db.scalar(query)
        if existing is not None:
            if existing.scan_manifest != scan_manifest or any(getattr(existing, field) != value for field, value in data.model_dump().items()):
                raise HTTPException(409, "幂等键已用于其他上传请求")
            self.check_upload_expiry(existing)
            return existing
        if await self.draft_state(version.id, state) != "draft" or await self.original(version.id) is not None:
            raise HTTPException(409, "只有未登记原件的草稿可上传")
        if scan_manifest is None and data.byte_size > settings.MAX_FILE_SIZE:
            raise HTTPException(413, "档案原件超过允许大小")
        upload = ArchiveUpload(
            tenant_id=self.tenant_id,
            resource_id=resource_id,
            user_id=self.user_id,
            request_key=request_key,
            token=uuid4().hex,
            bucket=self.storage.bucket,
            expires_at=utcnow() + UPLOAD_TTL,
            scan_manifest=scan_manifest,
            **data.model_dump(),
        )
        self.db.add(upload)
        await self.flush()
        self.audit("archive.upload.start", resource_id, version_id=version.id)
        return upload

    async def get_upload(self, resource_id: int, token: str, *, locked: bool = False, scan: bool = False):
        query = select(ArchiveUpload).where(
            ArchiveUpload.tenant_id == self.tenant_id,
            ArchiveUpload.resource_id == resource_id,
            ArchiveUpload.user_id == self.user_id,
            ArchiveUpload.token == token,
        )
        if locked:
            query = query.with_for_update().execution_options(populate_existing=True)
        upload = await self.db.scalar(query)
        if upload is None or (upload.scan_manifest is not None) != scan:
            raise HTTPException(404, "未找到上传会话")
        self.check_upload_expiry(upload)
        if upload.object_id is None and upload.bucket != self.storage.bucket:
            raise ArchiveStorageError()
        return upload

    @staticmethod
    def check_upload_expiry(upload: ArchiveUpload) -> None:
        if upload.object_id is None and upload.expires_at <= utcnow():
            raise HTTPException(410, "上传会话已过期")

    async def put_upload(self, resource_id: int, token: str, chunks: AsyncIterable[bytes]) -> None:
        # Check authorization before reading the request body, then lock only for storage I/O.
        await self.resource_version(resource_id, "archive:edit")
        upload = await self.get_upload(resource_id, token)
        if upload.byte_size > settings.MAX_FILE_SIZE:
            raise HTTPException(413, "档案原件超过允许大小")
        content = await read_upload(chunks, upload)

        version, state = await self.resource_version(resource_id, "archive:edit", locked=True)
        upload = await self.get_upload(resource_id, token, locked=True)
        if upload.object_id is not None:
            return
        if await self.draft_state(version.id, state) != "draft" or await self.original(version.id) is not None:
            raise HTTPException(409, "档案版本已登记原件或不可上传")
        key = upload_key(upload)
        existing = await self.storage.read(key, limit=upload.byte_size)
        if existing is not None:
            verify(existing.content, upload, status=409)
            return
        await self.storage.write(key, content, upload.media_type)
        self.audit("archive.upload.store", resource_id, version_id=version.id)

    async def confirm_upload(self, resource_id: int, token: str):
        version, state = await self.resource_version(resource_id, "archive:edit", locked=True)
        upload = await self.get_upload(resource_id, token, locked=True)
        if upload.object_id is not None:
            return {"id": upload.object_id, "resource_id": resource_id, "version_id": version.id}
        if await self.draft_state(version.id, state) != "draft" or await self.original(version.id) is not None:
            raise HTTPException(409, "档案版本已登记原件或不可上传")
        if upload.byte_size > settings.MAX_FILE_SIZE:
            raise HTTPException(413, "档案原件超过允许大小")
        key = upload_key(upload)
        stored = await self.storage.read(key, limit=upload.byte_size)
        if stored is None:
            raise HTTPException(409, "尚未上传档案文件")
        verify(stored.content, upload, status=422)
        self.check_upload_expiry(upload)
        upload.object_id = await self.register_original(
            version.id,
            ConfirmedOriginal(
                bucket=self.storage.bucket,
                object_key=key,
                storage_version=stored.version_id,
                sha256=upload.sha256,
                byte_size=upload.byte_size,
                media_type=upload.media_type,
            ),
        )
        return {"id": upload.object_id, "resource_id": resource_id, "version_id": version.id}

    async def verified_file(self, metadata) -> StoredBytes:
        size_limit = MAX_RENDITION_BYTES if isinstance(metadata, ArchiveRendition) else settings.MAX_FILE_SIZE
        if metadata.bucket != self.storage.bucket or metadata.byte_size > size_limit:
            raise ArchiveStorageError()
        result = await self.storage.read(metadata.object_key, limit=metadata.byte_size, version_id=metadata.storage_version)
        if result is None or (metadata.storage_version is not None and result.version_id != metadata.storage_version):
            raise HTTPException(409, "档案文件暂不可读取")
        verify(result.content, metadata, status=409)
        return result

    async def read_original_for_processing(self, resource_id: int) -> tuple[bytes, str]:
        version, _ = await self.resource_version(resource_id, "archive:edit")
        original = await self.original(version.id)
        if original is None:
            raise HTTPException(409, "档案原件尚未确认")
        result = await self.verified_file(original)
        await self.resource_version(resource_id, "archive:edit")
        return result.content, original.media_type

    async def delivery_source(self, resource_id: int, action: str, *, locked: bool = False):
        if action not in DELIVERY_ACTIONS:
            raise ValueError("unsupported archive delivery operation")
        version, _ = await self.resource_version(resource_id, action, locked=locked)
        if not await self.authorize("archive:view", resource_id):
            raise HTTPException(404, "未找到可操作的档案资源版本")
        original = await self.original(version.id)
        if original is None:
            raise HTTPException(409, "档案原件尚未确认")
        return original

    async def read_original_for_rendition(self, resource_id: int, action: str) -> tuple[bytes, str]:
        original = await self.delivery_source(resource_id, action)
        result = await self.verified_file(original)
        await self.delivery_source(resource_id, action)
        return result.content, original.media_type

    async def register_rendition(self, resource_id: int, action: str, content: bytes, media_type: str, *, expires_at: datetime) -> int:
        """Accept a watermarked derivative from the trusted processor for this recipient."""
        signature = MEDIA_SIGNATURES.get(media_type)
        if signature is None or not content.startswith(signature) or len(content) > MAX_RENDITION_BYTES:
            raise HTTPException(422, "不支持的档案利用副本")
        if expires_at.tzinfo is None:
            raise ValueError("rendition expiry must include a timezone")
        expiry = expires_at.astimezone(UTC).replace(tzinfo=None)
        if expiry <= utcnow():
            raise HTTPException(422, "档案利用副本已到期")
        original = await self.delivery_source(resource_id, action)
        checksum = sha256(content).hexdigest()
        if checksum == original.sha256:
            raise HTTPException(422, "原件不能作为档案利用副本")
        key = f"renditions/{self.tenant_id}/{resource_id}/{self.user_id}/{uuid4().hex}"
        storage_version = await self.storage.write(key, content, media_type)
        await self.delivery_source(resource_id, action, locked=True)
        rendition = ArchiveRendition(
            tenant_id=self.tenant_id,
            original_id=original.id,
            user_id=self.user_id,
            action=action,
            bucket=self.storage.bucket,
            object_key=key,
            storage_version=storage_version,
            sha256=checksum,
            byte_size=len(content),
            media_type=media_type,
            expires_at=expiry,
        )
        self.db.add(rendition)
        await self.flush()
        return rendition.id

    async def deliver(self, resource_id: int, action: str, *, purpose: str | None = None):
        original = await self.delivery_source(resource_id, action)
        rendition = await self.db.scalar(
            select(ArchiveRendition)
            .where(
                ArchiveRendition.tenant_id == self.tenant_id,
                ArchiveRendition.original_id == original.id,
                ArchiveRendition.user_id == self.user_id,
                ArchiveRendition.action == action,
                ArchiveRendition.expires_at > utcnow(),
            )
            .order_by(ArchiveRendition.id.desc())
            .limit(1)
        )
        if rendition is None:
            raise HTTPException(409, "带水印副本尚未就绪")
        signature = MEDIA_SIGNATURES.get(rendition.media_type)
        if signature is None or rendition.sha256 == original.sha256 or not rendition.object_key.startswith(f"renditions/{self.tenant_id}/{resource_id}/{self.user_id}/"):
            raise HTTPException(409, "档案利用副本无效")
        result = await self.verified_file(rendition)
        if not result.content.startswith(signature) or rendition.expires_at <= utcnow():
            raise HTTPException(409, "档案利用副本无效或已到期")
        await self.delivery_source(resource_id, action)
        self.audit(action, resource_id, rendition_id=rendition.id, purpose=purpose)
        return result.content, rendition.media_type


def upload_status(upload: ArchiveUpload) -> dict:
    return dict(public(upload, "resource_id", "expires_at", "object_id"), upload_id=upload.token)
