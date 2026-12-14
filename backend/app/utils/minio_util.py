"""MinIO 对象存储客户端。

MinIO Python SDK 是同步库；本模块通过 ``asyncio.to_thread`` 调用，避免在
FastAPI 的事件循环中执行阻塞网络 I/O。对象默认保持私有，读取通过预签名 URL 完成。
"""

import os
import asyncio
import io
from io import BytesIO
from dataclasses import dataclass
from datetime import datetime, timedelta
import mimetypes
from pathlib import Path
from urllib.parse import quote, urlparse, urlsplit

from fastapi import UploadFile
from minio import Minio
from minio.error import S3Error

from app.config.setting import settings
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.utils.upload_util import UploadUtil

class StorageError(Exception):
    """存储相关异常基类"""

    pass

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

def normalize_public_minio_url(value: str | None) -> str | None:
    if not value or value.startswith("/minio/public/"):
        return value
    try:
        parsed = urlsplit(value)
        if parsed.port != 9000 or not parsed.path.startswith("/public/"):
            return value
    except ValueError:
        return value
    public_base_url = (os.getenv("MINIO_PUBLIC_URL") or "/minio").rstrip("/")
    normalized = f"{public_base_url}{parsed.path}"
    if parsed.query:
        normalized = f"{normalized}?{parsed.query}"
    if parsed.fragment:
        normalized = f"{normalized}#{parsed.fragment}"
    return normalized

class MinioClient:
    """项目级 MinIO 异步门面。"""

    PUBLIC_READ_BUCKETS = {"public"}

    # 知识库相关的 bucket 名称
    KB_BUCKETS = {
        "documents": "knowledgebases",
        "parsed": "knowledgebases",
        "images": "public",
    }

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
    def _check_common_bucket(bucket_name: str) -> None:
        if settings.HOSPITAL_ARCHIVE_S3_BUCKET and bucket_name == settings.HOSPITAL_ARCHIVE_S3_BUCKET:
            raise CustomException(msg="医院档案须通过资源授权接口访问")

    @staticmethod
    def _parse_file_path(file_path: str) -> tuple[str, str]:
        parsed = urlparse(file_path)
        if parsed.scheme != "minio" or not parsed.netloc or not parsed.path:
            raise CustomException(msg="非法的 MinIO 文件路径")
        MinioClient._check_common_bucket(parsed.netloc)
        if parsed.netloc != settings.MINIO_BUCKET:
            raise CustomException(msg="不允许访问其他 MinIO 存储桶")
        object_name = parsed.path.lstrip("/")
        if ".." in Path(object_name).parts or "\\" in object_name:
            raise CustomException(msg="非法的 MinIO 文件路径")
        return parsed.netloc, object_name

    def _guess_content_type(self, object_name: str) -> str:
        """根据文件名猜测 MIME 类型"""
        guessed_type, _ = mimetypes.guess_type(object_name)
        if guessed_type:
            return guessed_type

        ext = object_name.split(".")[-1].lower()
        content_types = {
            "md": "text/markdown",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "xls": "application/vnd.ms-excel",
            "zip": "application/zip",
            "webp": "image/webp",
            "bmp": "image/bmp",
            "tif": "image/tiff",
            "tiff": "image/tiff",
        }
        return content_types.get(ext, "application/octet-stream")

    def ensure_bucket(self, bucket_name: str, client: Minio | None = None) -> None:
        self._check_common_bucket(bucket_name)
        try:
            if client is None:
                client = client = self._get_client()
            exists = client.bucket_exists(bucket_name=bucket_name)
            if not exists:
                if not settings.MINIO_AUTO_CREATE_BUCKET:
                    raise CustomException(msg=f"MinIO 存储桶不存在: {bucket_name}")
                client.make_bucket(bucket_name=bucket_name)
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
        await asyncio.to_thread(self.ensure_bucket, bucket_name, client)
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

    def upload_file(
        self, bucket_name: str, object_name: str, data: bytes, content_type: str | None = None
    ) -> MinioUploadResult:
        """上传文件到 MinIO"""
        try:
            self.ensure_bucket_exists(bucket_name=bucket_name)

            resolved_content_type = content_type or self._guess_content_type(object_name)
            data_stream = BytesIO(data)
            result = self._get_client().put_object(
                bucket_name=bucket_name,
                object_name=object_name,
                data=data_stream,
                length=len(data),
                content_type=resolved_content_type,
            )

            assert result is not None
            if bucket_name in self.PUBLIC_READ_BUCKETS:
                url = f"{self.public_base_url}/{bucket_name}/{quote(object_name, safe='/')}"
            else:
                url = f"http://{self.public_endpoint}/{bucket_name}/{object_name}"

            return MinioUploadResult(url, bucket_name, object_name)

        except S3Error as e:
            error_msg = f"上传文件 '{object_name}' 失败: {e}"
            logger.error(error_msg)
            raise StorageError(error_msg)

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

    async def get_object_url(
        self,
        bucket_name: str,
        object_name: str,
        client: Minio | None = None,
        presigned: bool = False,
    ) -> str:
        """根据 ``presigned`` 返回对象的预签名地址或外部直链。"""
        self._check_common_bucket(bucket_name)
        if not presigned:
            endpoint = settings.EXTERNAL_MINIO_ENDPOINT.rstrip("/")
            return f"{endpoint}/{bucket_name}/{object_name}"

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
        return await self.get_object_url(bucket_name, object_name, presigned=True)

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

    def stat_file(self, bucket_name: str, object_name: str) -> int | None:
        """获取文件大小（字节），文件不存在时返回 None"""
        self._check_common_bucket(bucket_name)
        try:
            client = self._get_client()
            stat = client.stat_object(bucket_name=bucket_name, object_name=object_name)
            return stat.size
        except S3Error as e:
            if e.code == "NoSuchKey":
                return None
            raise CustomException(msg=f"获取文件信息失败: {e}")

    async def astat_file(self, bucket_name: str, object_name: str) -> int | None:
        """异步获取文件大小（字节），文件不存在时返回 None"""
        return await asyncio.to_thread(self.stat_file, bucket_name, object_name)

    async def adownload_file(self, bucket_name: str, object_name: str) -> bytes:
        """异步下载文件"""
        self._check_common_bucket(bucket_name)
        response = None
        try:
            response = await asyncio.to_thread(self._get_client().get_object, bucket_name=bucket_name, object_name=object_name)
            data = await asyncio.to_thread(response.read)
            logger.info(f"成功下载 '{object_name}' 从存储桶 '{bucket_name}'")
            return data

        except S3Error as e:
            if e.code == "NoSuchKey":
                raise StorageError(f"对象 '{object_name}' 在存储桶 '{bucket_name}' 中不存在")
            raise StorageError(f"下载文件失败: {e}")
        finally:
            if response is not None:
                response.close()
                response.release_conn()


minio_client = MinioClient()
