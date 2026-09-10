import os
from pathlib import Path

from fastapi import UploadFile

from app.config.setting import settings
from app.core.base_schema import DownloadFileSchema, UploadResponseSchema
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.utils.minio_util import minio_client
from app.utils.upload_util import UploadUtil


class FileService:
    """
    文件管理服务层
    """

    @classmethod
    async def upload_service(
        cls,
        base_url: str,
        file: UploadFile,
        upload_type: str = "file",
        target_path: str | None = None,
    ) -> UploadResponseSchema:
        """上传文件"""
        # 资源管理模块仍依赖本地目录实现列表、移动、复制和重命名，不能仅替换上传端。
        # 其他公共文件类型在启用 MinIO 后使用对象存储。
        if settings.MINIO_ENABLE and upload_type != "resource":
            result = await minio_client.upload_upload_file(
                file=file,
                upload_type=upload_type,
                target_path=target_path,
            )
            return UploadResponseSchema(
                file_path=result.file_path,
                file_name=Path(result.object_name).name,
                origin_name=file.filename,
                file_url=result.url,
            )

        filename, filepath, file_url = await UploadUtil.upload_file(
            file=file,
            base_url=base_url,
            upload_type=upload_type,
            target_path=target_path,
        )

        return UploadResponseSchema(
            file_path=f"{filepath}",
            file_name=filename,
            origin_name=file.filename,
            file_url=f"{file_url}",
        )

    @classmethod
    async def download_service(cls, file_path: str) -> DownloadFileSchema:
        """下载文件"""

        if not file_path:
            raise CustomException(msg="请选择要下载的文件")

        dangerous_patterns = ["../", "..\\", "\0"]
        for pattern in dangerous_patterns:
            if pattern in file_path:
                logger.error(f"检测到路径穿越攻击: {file_path}")
                raise CustomException(msg="非法的文件路径")

        upload_root = settings.UPLOAD_FILE_PATH.resolve()
        abs_path = os.path.normpath(os.path.abspath(file_path))

        if not abs_path.startswith(str(upload_root)):
            logger.error(f"路径不在上传目录内: {file_path}")
            raise CustomException(msg="非法的文件路径")

        if not UploadUtil.check_file_exists(abs_path):
            raise CustomException(msg="文件不存在")

        file_name = UploadUtil.download_file(abs_path)

        return DownloadFileSchema(
            file_path=abs_path,
            file_name=str(file_name),
        )

    @classmethod
    async def get_minio_download_url(cls, file_path: str) -> str:
        """获取私有 MinIO 对象的预签名下载地址。"""
        if not file_path:
            raise CustomException(msg="请选择要下载的文件")
        return await minio_client.get_download_url(file_path)

    @classmethod
    async def delete_service(cls, file_path: str) -> None:
        """删除 MinIO 对象；仅供下载后删除等异步场景使用。"""
        await minio_client.delete_file(file_path)
