"""MinIO 对象存储客户端。

MinIO Python SDK 是同步库；本模块通过 ``asyncio.to_thread`` 调用，避免在
FastAPI 的事件循环中执行阻塞网络 I/O。对象默认保持私有，读取通过预签名 URL 完成。
"""

import asyncio
import io
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import UploadFile
from minio import Minio
from minio.error import S3Error

from app.config.setting import settings
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.utils.upload_util import UploadUtil


@dataclass(frozen=True)
class MinioUploadResult:
    """一次 MinIO 上传的对象标识与访问地址。"""

    bucket_name: str
    object_name: str
    url: str

    @property
    def file_path(self) -> str:
        """稳定的内部对象引用，供下载、删除和数据库持久化使用。"""
        return f"minio://{self.bucket_name}/{self.object_name}"


class MinioClient:
    """项目级 MinIO 异步门面。"""

    @staticmethod
    def _get_client() -> Minio:
        if not settings.MINIO_ENABLE:
            raise CustomException(msg="MinIO 未启用，请设置 MINIO_ENABLE=True")
        if not settings.MINIO_ENDPOINT or "://" in settings.MINIO_ENDPOINT:
            raise CustomException(msg="MINIO_ENDPOINT 必须是 host:port，且不能包含协议")
        if not settings.MINIO_ACCESS_KEY or not settings.MINIO_SECRET_KEY:
            raise CustomException(msg="MinIO 访问密钥未配置")
        if not settings.MINIO_BUCKET:
            raise CustomException(msg="MINIO_BUCKET 未配置")
        return Minio(
            endpoint=settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_SECURE,
        )

    @staticmethod
    def _normalise_object_name(object_name: str) -> str:
        name = object_name.strip().lstrip("/")
        if not name or ".." in Path(name).parts or "\\" in name:
            raise CustomException(msg="MinIO 对象路径非法")
        prefix = settings.MINIO_OBJECT_PREFIX.strip().strip("/")
        if prefix:
            if ".." in Path(prefix).parts or "\\" in prefix:
                raise CustomException(msg="MINIO_OBJECT_PREFIX 配置非法")
            return f"{prefix}/{name}"
        return name

    @staticmethod
    def _parse_file_path(file_path: str) -> tuple[str, str]:
        parsed = urlparse(file_path)
        if parsed.scheme != "minio" or not parsed.netloc or not parsed.path:
            raise CustomException(msg="非法的 MinIO 文件路径")
        if parsed.netloc != settings.MINIO_BUCKET:
            raise CustomException(msg="不允许访问其他 MinIO 存储桶")
        object_name = parsed.path.lstrip("/")
        if ".." in Path(object_name).parts or "\\" in object_name:
            raise CustomException(msg="非法的 MinIO 文件路径")
        return parsed.netloc, object_name

    async def _ensure_bucket(self, client: Minio, bucket_name: str) -> None:
        try:
            exists = await asyncio.to_thread(client.bucket_exists, bucket_name)
            if not exists:
                if not settings.MINIO_AUTO_CREATE_BUCKET:
                    raise CustomException(msg=f"MinIO 存储桶不存在: {bucket_name}")
                await asyncio.to_thread(client.make_bucket, bucket_name)
                logger.info("✅ MinIO 存储桶已创建: {}", bucket_name)
        except CustomException:
            raise
        except S3Error as exc:
            # 并发首次上传时，另一个请求可能已经创建同名 bucket。
            if exc.code not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                logger.error("MinIO 存储桶检查失败: {}", exc)
                raise CustomException(msg="MinIO 存储桶不可用") from exc
        except Exception as exc:
            logger.error("MinIO 存储桶检查失败: {}", exc)
            raise CustomException(msg="MinIO 存储桶不可用") from exc

    async def aupload_file(
        self,
        bucket_name: str,
        object_name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> MinioUploadResult:
        """上传字节数据，供业务服务和知识库图片处理复用。"""
        if not data:
            raise CustomException(msg="不允许上传空文件")
        if bucket_name != settings.MINIO_BUCKET:
            raise CustomException(msg="不允许写入非配置的 MinIO 存储桶")

        client = self._get_client()
        normalised_name = self._normalise_object_name(object_name)
        await self._ensure_bucket(client, bucket_name)
        try:
            await asyncio.to_thread(
                client.put_object,
                bucket_name,
                normalised_name,
                io.BytesIO(data),
                len(data),
                content_type=content_type,
            )
            url = await self.get_object_url(bucket_name, normalised_name, client=client)
            return MinioUploadResult(bucket_name=bucket_name, object_name=normalised_name, url=url)
        except CustomException:
            raise
        except S3Error as exc:
            logger.error("MinIO 文件上传失败: {}", exc)
            raise CustomException(msg="MinIO 文件上传失败") from exc
        except Exception as exc:
            logger.error("MinIO 文件上传失败: {}", exc)
            raise CustomException(msg="MinIO 文件上传失败") from exc

    async def upload_upload_file(
        self,
        file: UploadFile,
        upload_type: str = "file",
        target_path: str | None = None,
    ) -> MinioUploadResult:
        """按项目既有上传校验和目录规则上传 ``UploadFile``。"""
        if not file or not file.filename:
            raise CustomException(msg="请选择要上传的文件")
        if not UploadUtil.check_path_traversal(file.filename):
            raise CustomException(msg="文件名包含非法字符", data=file.filename)

        extension = UploadUtil.get_extension_from_filename(file.filename)
        if not extension:
            raise CustomException(msg="无法识别文件类型")
        UploadUtil.validate_file_extension(extension)
        UploadUtil.check_file_size(file)

        content = await file.read()
        await file.seek(0)
        UploadUtil.validate_file_content_type(content, extension)
        filename = UploadUtil.generate_safe_filename(file.filename, extension)

        subdir = {"avatar": "avatar", "param": "param", "resource": "resource"}.get(upload_type, "file")
        if upload_type == "resource" and target_path:
            target = UploadUtil._sanitize_target_path(target_path)
            object_name = f"{subdir}/{target}/{filename}"
        elif upload_type == "resource":
            object_name = f"{subdir}/{filename}"
        else:
            object_name = f"{subdir}/{datetime.now().strftime('%Y/%m/%d')}/{filename}"

        return await self.aupload_file(
            bucket_name=settings.MINIO_BUCKET,
            object_name=object_name,
            data=content,
            content_type=file.content_type or "application/octet-stream",
        )

    async def get_object_url(self, bucket_name: str, object_name: str, client: Minio | None = None) -> str:
        """返回公开地址（如已配置）或私有对象的预签名下载地址。"""
        public_endpoint = settings.MINIO_PUBLIC_ENDPOINT.strip().rstrip("/")
        if public_endpoint:
            if urlparse(public_endpoint).scheme not in {"http", "https"}:
                raise CustomException(msg="MINIO_PUBLIC_ENDPOINT 必须以 http:// 或 https:// 开头")
            return f"{public_endpoint}/{quote(bucket_name, safe='')}/{quote(object_name, safe='/')}"

        expires = settings.MINIO_PRESIGNED_URL_EXPIRES_SECONDS
        if expires <= 0:
            raise CustomException(msg="MINIO_PRESIGNED_URL_EXPIRES_SECONDS 必须大于 0")
        minio = client or self._get_client()
        try:
            return await asyncio.to_thread(
                minio.presigned_get_object,
                bucket_name,
                object_name,
                expires=timedelta(seconds=expires),
            )
        except Exception as exc:
            logger.error("生成 MinIO 预签名 URL 失败: {}", exc)
            raise CustomException(msg="生成 MinIO 下载地址失败") from exc

    async def get_download_url(self, file_path: str) -> str:
        """由内部 ``minio://bucket/object`` 引用生成可下载地址。"""
        bucket_name, object_name = self._parse_file_path(file_path)
        return await self.get_object_url(bucket_name, object_name)

    async def delete_file(self, file_path: str) -> None:
        """删除内部引用对应的对象。"""
        bucket_name, object_name = self._parse_file_path(file_path)
        client = self._get_client()
        try:
            await asyncio.to_thread(client.remove_object, bucket_name, object_name)
        except S3Error as exc:
            if exc.code not in {"NoSuchKey", "NoSuchObject"}:
                logger.error("删除 MinIO 对象失败: {}", exc)
                raise CustomException(msg="删除 MinIO 文件失败") from exc
        except Exception as exc:
            logger.error("删除 MinIO 对象失败: {}", exc)
            raise CustomException(msg="删除 MinIO 文件失败") from exc


minio_client = MinioClient()
