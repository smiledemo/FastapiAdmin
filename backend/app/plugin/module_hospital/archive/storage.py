import asyncio
from contextlib import suppress
from dataclasses import dataclass
from functools import cached_property
from io import BytesIO
from typing import Protocol

from fastapi import HTTPException
from minio import Minio
from minio.error import S3Error
from urllib3 import PoolManager, Timeout

from app.config.setting import settings


class ArchiveStorageError(HTTPException):
    def __init__(self):
        super().__init__(503, "医院档案对象存储暂不可用")


@dataclass(frozen=True)
class StoredBytes:
    content: bytes
    version_id: str | None


class StorageAdapter(Protocol):
    @property
    def bucket(self) -> str: ...

    async def read(self, key: str, *, limit: int, version_id: str | None = None) -> StoredBytes | None: ...

    async def write(self, key: str, content: bytes, media_type: str) -> str | None: ...

    async def remove(self, key: str, *, version_id: str | None = None) -> None: ...


class S3Storage:
    @property
    def bucket(self) -> str:
        bucket = settings.HOSPITAL_ARCHIVE_S3_BUCKET
        if not bucket or bucket in {settings.MINIO_BUCKET, "public", "knowledgebases"}:
            raise ArchiveStorageError()
        return bucket

    @cached_property
    def client(self) -> Minio:
        access_key = settings.HOSPITAL_ARCHIVE_S3_ACCESS_KEY
        secret_key = settings.HOSPITAL_ARCHIVE_S3_SECRET_KEY
        if not access_key or not secret_key or access_key == settings.MINIO_ACCESS_KEY:
            raise ArchiveStorageError()
        return Minio(
            settings.MINIO_ENDPOINT,
            access_key=access_key,
            secret_key=secret_key,
            secure=settings.MINIO_SECURE,
            http_client=PoolManager(timeout=Timeout(connect=5, read=15), retries=False),
        )

    async def read(self, key: str, *, limit: int, version_id: str | None = None) -> StoredBytes | None:
        def get() -> StoredBytes:
            response = self.client.get_object(self.bucket, key, version_id=version_id)
            try:
                return StoredBytes(response.read(limit + 1), response.headers.get("x-amz-version-id"))
            finally:
                response.close()
                response.release_conn()

        try:
            return await asyncio.to_thread(get)
        except S3Error as exc:
            if exc.code in {"NoSuchBucket", "NoSuchKey", "NoSuchObject", "NoSuchVersion"}:
                return None
            raise ArchiveStorageError() from exc
        except Exception as exc:
            raise ArchiveStorageError() from exc

    async def write(self, key: str, content: bytes, media_type: str) -> str | None:
        def put() -> str | None:
            if settings.HOSPITAL_ARCHIVE_S3_AUTO_CREATE_BUCKET and not self.client.bucket_exists(self.bucket):
                try:
                    self.client.make_bucket(self.bucket)
                except S3Error as exc:
                    if exc.code != "BucketAlreadyOwnedByYou":
                        raise
            result = self.client.put_object(self.bucket, key, BytesIO(content), len(content), content_type=media_type)
            return result.version_id

        operation = asyncio.create_task(asyncio.to_thread(put))
        try:
            return await asyncio.shield(operation)
        except asyncio.CancelledError:
            # S3 writes run in a thread. Keep the caller's resource lock until I/O stops.
            with suppress(Exception):
                await operation
            raise
        except Exception as exc:
            raise ArchiveStorageError() from exc

    async def remove(self, key: str, *, version_id: str | None = None) -> None:
        def delete() -> None:
            stored_version = version_id or self.client.stat_object(self.bucket, key).version_id
            self.client.remove_object(self.bucket, key, version_id=stored_version)

        try:
            await asyncio.to_thread(delete)
        except S3Error as exc:
            if exc.code not in {"NoSuchBucket", "NoSuchKey", "NoSuchObject", "NoSuchVersion"}:
                raise ArchiveStorageError() from exc
        except Exception as exc:
            raise ArchiveStorageError() from exc
