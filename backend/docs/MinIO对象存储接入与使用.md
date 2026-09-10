# MinIO 对象存储接入与使用

本项目已集成 MinIO（兼容 S3 API）用于文件对象存储。默认仍使用本地 `static/upload`；仅当 `MINIO_ENABLE=True` 时，通用文件、头像和参数配置文件会上传到 MinIO。

## 实现概览

```text
POST /api/v1/common/file/upload
             |
             v
        FileService
             |
     MINIO_ENABLE=True
             |
             v
 app.utils.minio_util.minio_client
             |
             v
 MinIO bucket / object
             |
             +-- 返回 minio://bucket/object（应持久化的内部引用）
             +-- 返回预签名 URL（供前端即时访问）

POST /api/v1/common/file/download
             |
             v
     303 跳转至新生成的预签名 GET URL
```

客户端依赖为 `minio==7.2.20`。SDK 是同步库，项目封装层会通过 `asyncio.to_thread` 执行所有网络 I/O，不阻塞 FastAPI 的事件循环。

## 1. 部署 MinIO

开发环境可以使用 Docker 启动单节点 MinIO：

```bash
docker run --name fastapiadmin-minio \
  -p 9000:9000 -p 9001:9001 \
  -e MINIO_ROOT_USER=minioadmin \
  -e MINIO_ROOT_PASSWORD='替换为至少 8 位的强密码' \
  -v minio-data:/data \
  minio/minio:RELEASE.2025-04-22T22-12-26Z server /data --console-address ":9001"
```

- S3 API：`http://127.0.0.1:9000`
- 管理控制台：`http://127.0.0.1:9001`

生产环境建议以反向代理暴露 HTTPS，使用专用非 root 服务账号，并将 MinIO 数据卷放在持久化存储上。不要将 root 密钥或 `.env.prod` 提交到仓库。

## 2. 安装后端依赖

在 `backend/` 目录安装或同步依赖：

```bash
uv sync
```

如果部署使用 `requirements.txt`：

```bash
pip install -r requirements.txt
```

## 3. 配置环境变量

复制并修改对应环境文件，例如 `backend/env/.env.dev`：

```dotenv
# 启用 MinIO 后，/common/file/upload 的 file、avatar、param 类型写入对象存储。
MINIO_ENABLE=True

# 仅 host:port，不要填写 http:// 或 https://。
MINIO_ENDPOINT="127.0.0.1:9000"
MINIO_ACCESS_KEY="minioadmin"
MINIO_SECRET_KEY="替换为 MinIO 密码"
MINIO_SECURE=False

# 默认仅使用该 bucket；首次上传可自动创建。
MINIO_BUCKET="fastapiadmin"
MINIO_AUTO_CREATE_BUCKET=True

# 留空时，接口返回 1 小时有效的预签名 URL（推荐，bucket 无需公开读）。
MINIO_PUBLIC_ENDPOINT=""
MINIO_PRESIGNED_URL_EXPIRES_SECONDS=3600

# 可选。让所有对象位于固定前缀下，例如 prod/file/...。
MINIO_OBJECT_PREFIX=""
```

生产环境的典型差异：

```dotenv
MINIO_ENABLE=True
MINIO_ENDPOINT="minio.internal.example.com:9000"
MINIO_SECURE=True
MINIO_ACCESS_KEY="专用服务账号"
MINIO_SECRET_KEY="强随机密钥"
MINIO_BUCKET="fastapiadmin"
MINIO_AUTO_CREATE_BUCKET=False
MINIO_OBJECT_PREFIX="prod"
```

当 `MINIO_AUTO_CREATE_BUCKET=False` 时，需先在控制台或通过运维流程创建 `MINIO_BUCKET`，并给服务账号授予该 bucket 的读写权限。

### 配置项说明

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `MINIO_ENABLE` | `False` | 是否将公共文件接口切换到 MinIO |
| `MINIO_ENDPOINT` | `127.0.0.1:9000` | MinIO API 地址，格式为 `host:port` |
| `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY` | 空 | 服务账号访问密钥 |
| `MINIO_SECURE` | `False` | API 是否使用 HTTPS |
| `MINIO_BUCKET` | `fastapiadmin` | 项目允许访问的唯一 bucket |
| `MINIO_AUTO_CREATE_BUCKET` | `True` | bucket 不存在时是否自动创建 |
| `MINIO_OBJECT_PREFIX` | 空 | 对象统一前缀；可用于区分 `dev`、`prod` |
| `MINIO_PRESIGNED_URL_EXPIRES_SECONDS` | `3600` | 未配置公开地址时，下载 URL 的有效期（秒） |
| `MINIO_PUBLIC_ENDPOINT` | 空 | 已通过 CDN/反代公开读时的外部地址；私有 bucket 请保持为空 |

`MINIO_PUBLIC_ENDPOINT` 必须以 `http://` 或 `https://` 开头。只有在该地址确实能以路径风格访问公开对象（`<endpoint>/<bucket>/<object>`）时才应设置它；私有存储桶保持为空，由项目签发预签名 URL 更安全。

## 4. 公共文件接口示例

接口沿用已有权限：

- 上传：`POST /api/v1/common/file/upload`
- 下载：`POST /api/v1/common/file/download`

### 上传

```bash
curl -X POST 'http://127.0.0.1:8001/api/v1/common/file/upload?upload_type=file' \
  -H 'Authorization: Bearer <access_token>' \
  -F 'file=@./example.png'
```

成功响应的核心数据如下：

```json
{
  "file_path": "minio://fastapiadmin/file/2026/09/10/example_...png",
  "file_name": "example_...png",
  "origin_name": "example.png",
  "file_url": "http://127.0.0.1:9000/fastapiadmin/...X-Amz-Signature=..."
}
```

- `file_path` 是稳定的内部对象引用，应保存到数据库；不要把会过期的 `file_url` 持久化。
- `file_url` 是即时可访问地址：未设置 `MINIO_PUBLIC_ENDPOINT` 时是预签名 URL，会在配置时间后失效。
- `file`、`avatar`、`param` 三种类型会写入 MinIO，并按日期组织。
- `resource` 类型仍使用本地 `static/upload/resource`，因为系统监控的资源管理模块还需要对本地目录进行列表、移动、复制、重命名等操作；其可用 `target_path` 指定子目录。
- 文件大小、扩展名和内容校验继续复用 `UploadUtil`，受 `ALLOWED_EXTENSIONS` 与 `MAX_FILE_SIZE` 限制。

### 下载

```bash
curl -L -X POST 'http://127.0.0.1:8001/api/v1/common/file/download' \
  -H 'Authorization: Bearer <access_token>' \
  -H 'Content-Type: application/json' \
  -d '{"file_path":"minio://fastapiadmin/file/2026/09/10/example_...png"}' \
  --output example.png
```

接口会验证对象引用所属 bucket，并返回 `303 See Other` 到新签发的下载 URL。使用 `curl` 时需要 `-L` 跟随跳转。为了避免重定向后对象过早删除，MinIO 模式不支持 `delete=true`；请在客户端确认下载成功后按业务流程删除对象。

下载接口根据 `file_path` 自动判断存储位置：以 `minio://` 开头的引用走 MinIO，原有本地绝对路径仍走本地下载逻辑。因此启用 MinIO 后，历史本地文件可继续访问，无需立即迁移。

## 5. 在业务代码中使用

封装实例为 `app.utils.minio_util.minio_client`。下面例子上传内存中的 PDF（若直接走公共上传接口，仍会受其扩展名白名单限制）：

```python
from app.config.setting import settings
from app.utils.minio_util import minio_client

result = await minio_client.aupload_file(
    bucket_name=settings.MINIO_BUCKET,
    object_name="invoices/2026/001.pdf",
    data=pdf_bytes,
    content_type="application/pdf",
)

# 建议存数据库：稳定的对象引用
file_ref = result.file_path  # minio://fastapiadmin/invoices/2026/001.pdf

# 返回给当前请求：公开 URL 或限时预签名 URL
temporary_url = result.url
```

需要生成一个新的下载链接或删除对象时：

```python
download_url = await minio_client.get_download_url(file_ref)
await minio_client.delete_file(file_ref)
```

封装仅允许操作 `MINIO_BUCKET`，并拒绝包含 `..` 或反斜杠的对象路径，避免跨 bucket 与路径穿越问题。

## 6. 知识库 ZIP 图片

`app/plugin/module_knowledge/parser/zip_utils.py` 已接入相同的 `minio_client`。处理知识库 ZIP 文件时，图片会上传至：

```text
<MINIO_OBJECT_PREFIX>/unknown/kb-images/<时间戳>_<原文件名>
```

该模块与公共上传接口共用 `MINIO_BUCKET`。因此启用知识库 ZIP 图片上传前，也需要先完成以上 MinIO 配置；未启用 MinIO 时，该模块会记录单张图片上传失败，但不会中断 ZIP 的 Markdown 处理。

## 7. 常见问题

| 现象 | 排查方式 |
| --- | --- |
| `MINIO_ENDPOINT 必须是 host:port` | 去掉 `http://` / `https://`；协议由 `MINIO_SECURE` 控制。 |
| `MinIO 访问密钥未配置` | 检查环境文件与启动进程的 `ENVIRONMENT` 是否对应。 |
| `MinIO 存储桶不存在` | 打开 `MINIO_AUTO_CREATE_BUCKET`，或预先创建 bucket 并授予权限。 |
| 前端使用上传响应一段时间后无法加载图片 | 这是预签名 URL 到期；保存 `file_path`，在需要时向后端请求新 URL，或配置受控的 CDN/代理地址。 |
| 上传提示文件类型不允许 | 按业务需要调整 `ALLOWED_EXTENSIONS`，并同步评估内容校验与安全风险。 |

## 相关文件

| 职责 | 文件 |
| --- | --- |
| MinIO 配置 | `backend/app/config/setting.py` |
| SDK 异步封装 | `backend/app/utils/minio_util.py` |
| 公共文件服务切换 | `backend/app/api/v1/module_common/file/service.py` |
| 公共文件上传、下载接口 | `backend/app/api/v1/module_common/file/controller.py` |
| 知识库 ZIP 图片上传 | `backend/app/plugin/module_knowledge/parser/zip_utils.py` |
| 环境变量模板 | `backend/env/.env.dev.example`、`backend/env/.env.prod.example` |
