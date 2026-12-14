"""Remove a batch of expired, unconfirmed archive uploads and expired renditions."""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_model import MappedBase
from app.core.database import async_db_session, async_engine
from app.utils.import_util import ImportUtil

from ..access import utcnow
from .files import upload_key
from .model import ArchiveRendition, ArchiveUpload
from .scan import scan_page_key, scan_part_key, scan_pdf_key
from .storage import S3Storage, StorageAdapter


async def cleanup_expired(db: AsyncSession, storage: StorageAdapter, *, batch_size: int = 100) -> int:
    now = utcnow()
    bucket = storage.bucket
    uploads = (
        await db.scalars(
            select(ArchiveUpload)
            .where(ArchiveUpload.object_id.is_(None), ArchiveUpload.cleaned_at.is_(None), ArchiveUpload.expires_at <= now, ArchiveUpload.bucket == bucket)
            .order_by(ArchiveUpload.id)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for upload in uploads:
        if upload.scan_manifest is None:
            await storage.remove(upload_key(upload))
        else:
            for position in range(1, len(upload.scan_manifest) + 1):
                await storage.remove(scan_page_key(upload, position))
            await remove_scan_parts(storage, upload)
            await storage.remove(scan_pdf_key(upload))
        upload.cleaned_at = now
    confirmed_scans = (
        await db.scalars(
            select(ArchiveUpload)
            .where(ArchiveUpload.object_id.is_not(None), ArchiveUpload.scan_progress.is_not(None), ArchiveUpload.cleaned_at.is_(None), ArchiveUpload.bucket == bucket)
            .order_by(ArchiveUpload.id)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for upload in confirmed_scans:
        await remove_scan_parts(storage, upload)
        upload.cleaned_at = now
    renditions = (
        await db.scalars(
            select(ArchiveRendition).where(ArchiveRendition.expires_at <= now, ArchiveRendition.bucket == bucket).order_by(ArchiveRendition.id).limit(batch_size).with_for_update(skip_locked=True)
        )
    ).all()
    for rendition in renditions:
        await storage.remove(rendition.object_key, version_id=rendition.storage_version)
        await db.delete(rendition)
    return len(uploads) + len(renditions)


async def remove_scan_parts(storage, upload):
    for position, page in enumerate(upload.scan_manifest, 1):
        for part in range(1, len(page.get("part_hashes") or []) + 1):
            await storage.remove(scan_part_key(upload, position, part))


async def main() -> None:
    ImportUtil.find_models(MappedBase)
    try:
        async with async_db_session() as db, db.begin():
            removed = await cleanup_expired(db, S3Storage())
        print(f"已清理 {removed} 条到期档案上传或利用副本记录。")
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
