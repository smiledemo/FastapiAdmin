import asyncio
import os
import re
import time
import zipfile
from pathlib import Path

from app.plugin.module_knowledge.utils.kb_utils import build_kb_image_proxy_url
from app.utils.minio_util import minio_client
from app.core.logger import logger

# 此zip方法主要用来处理mineru解析后返回的数据内容

DEFAULT_IMAGE_BUCKET = "kb-images"
DEFAULT_IMAGE_PREFIX = "unknown/kb-images"

def _normalize_object_prefix(prefix: str | None) -> str:
    normalized = (prefix or DEFAULT_IMAGE_PREFIX).strip("/")
    return normalized or DEFAULT_IMAGE_PREFIX


async def process_zip_file(
    zip_path: str,
    image_bucket: str = DEFAULT_IMAGE_BUCKET,
    image_prefix: str = DEFAULT_IMAGE_PREFIX,
) -> str:
    """
    处理ZIP文件，提取markdown内容和图片

    Args:
        zip_path: ZIP文件路径
        image_bucket: 图片上传的目标 bucket
        image_prefix: 图片上传对象前缀

    Returns:
        str: 处理后的 Markdown 文本。
    """
    with zipfile.ZipFile(zip_path, "r") as zf:
        for name in zf.namelist():
            if name.startswith("/") or name.startswith("\\"):
                raise ValueError(f"ZIP 包含不安全路径: {name}")
            if ".." in Path(name).parts:
                raise ValueError(f"ZIP 路径包含上级引用: {name}")

        md_files = [n for n in zf.namelist() if n.lower().endswith(".md")]
        if not md_files:
            raise ValueError("压缩包中未找到 .md 文件")

        md_file = next((n for n in md_files if Path(n).name == "full.md"), md_files[0])

        with zf.open(md_file) as f:
            markdown_content = f.read().decode("utf-8")

        images_info = []
        images_dir = find_images_directory(zf, md_file)
        normalized_prefix = _normalize_object_prefix(image_prefix)

        if images_dir:
            images_info = await process_images(
                zf,
                images_dir,
                image_bucket=image_bucket,
                image_prefix=normalized_prefix,
            )
            markdown_content = replace_image_links(markdown_content, images_info)

    return markdown_content


def process_zip_file_sync(
    zip_path: str,
    image_bucket: str = DEFAULT_IMAGE_BUCKET,
    image_prefix: str = DEFAULT_IMAGE_PREFIX,
) -> str:
    """同步调用 ZIP 处理，供同步解析器使用。"""
    # 探测当前线程是否已经运行在 asyncio 事件循环中
    #   - get_running_loop() 成功 → 说明当前在异步上下文里（如被 async 函数调用）
    #   - 抛 RuntimeError  → 说明当前是同步上下文，没有运行中的事件循环
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # 【同步上下文】直接开一个新事件循环跑协程，阻塞直到完成并返回结果
        # 这是最干净的路径：没有正在运行的 loop，asyncio.run 可以安全创建并关闭自己的 loop
        return asyncio.run(
            process_zip_file(zip_path, image_bucket=image_bucket, image_prefix=image_prefix)
        )

    # ↓↓↓ 走到这里说明当前已有运行中的事件循环，不能再用 asyncio.run（会报错）↓↓↓

    # 用两个 nonlocal 变量在「子线程」和「主线程」之间传递结果/异常
    result: str | None = None   # 存放协程的返回值
    error: Exception | None = None  # 存放协程抛出的异常

    # 子线程要执行的函数：在新线程里开一个新的事件循环跑协程
    def runner() -> None:
        # 声明这两个变量来自外层函数作用域，而不是新建局部变量
        nonlocal result, error
        try:
            # 在子线程中，没有正在运行的事件循环，可以安全用 asyncio.run
            result = asyncio.run(
                process_zip_file(zip_path, image_bucket=image_bucket, image_prefix=image_prefix)
            )
        except Exception as exc:  # pragma: no cover - pass through outer raise
            # 捕获所有异常存起来，不能直接抛——子线程里的异常无法传播到主线程
            error = exc

    # 延迟导入 threading（通常是为了避免顶部无条件导入，或历史遗留写法）
    import threading

    # 创建守护线程执行 runner；daemon=True 表示主线程退出时它会被强制结束
    thread = threading.Thread(target=runner, daemon=True)
    thread.start()   # 启动子线程
    thread.join()    # 主线程阻塞等待，直到子线程跑完

    # 子线程里的异常在这里重新抛出，让调用方以为异常是从本函数直接抛的
    if error is not None:
        raise error

    # 没异常但也没结果，说明出现了意外情况，主动报错
    if result is None:
        raise RuntimeError("ZIP 处理失败: 未返回结果")

    # 返回协程结果
    return result


def find_images_directory(zip_file: zipfile.ZipFile, md_file_path: str) -> str | None:
    """查找images目录"""
    md_parent = Path(md_file_path).parent

    candidates = []
    if str(md_parent) != ".":
        candidates.extend([str(md_parent / "images"), str(md_parent.parent / "images")])
    candidates.append("images")

    for cand in candidates:
        cand_clean = cand.rstrip("/")
        if any(n.startswith(cand_clean + "/") for n in zip_file.namelist()):
            return cand_clean

    return None


async def process_images(
    zip_file: zipfile.ZipFile,
    images_dir: str,
    image_bucket: str,
    image_prefix: str,
) -> list[dict]:
    """处理图片：上传到MinIO并返回信息"""
    supported_extensions = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

    images = []
    image_names = [n for n in zip_file.namelist() if n.startswith(images_dir + "/")]
    normalized_prefix = _normalize_object_prefix(image_prefix)

    await asyncio.to_thread(minio_client.ensure_bucket, bucket_name=image_bucket)

    for img_name in image_names:
        suffix = Path(img_name).suffix.lower()
        if suffix not in supported_extensions:
            continue

        try:
            with zip_file.open(img_name) as f:
                data = f.read()

            timestamp = int(time.time() * 1000000)
            object_name = f"{normalized_prefix}/{timestamp}_{Path(img_name).name}"

            await minio_client.aupload_file(
                bucket_name=image_bucket,
                object_name=object_name,
                data=data,
            )

            img_info = {
                "name": Path(img_name).name,
                "url": build_kb_image_proxy_url(object_name),
                "path": f"images/{Path(img_name).name}",
            }
            images.append(img_info)

            logger.debug(f"图片上传成功: {Path(img_name).name} -> {img_info['url']}")

        except Exception as e:
            logger.error(f"上传图片失败 {Path(img_name).name}: {e}")
            continue

    return images


def replace_image_links(markdown_content: str, images: list[dict]) -> str:
    """替换markdown中的图片链接为MinIO URL"""
    if not images:
        return markdown_content

    image_map = {}
    for img in images:
        path = img["path"]
        url = img["url"]
        image_map[path] = url
        image_map[f"/{path}"] = url
        image_map[img["name"]] = url

    def replace_link(match):
        alt_text = match.group(1) or ""
        img_path = match.group(2)

        for pattern, url in image_map.items():
            if img_path.endswith(pattern) or img_path == pattern:
                return f"![{alt_text}]({url})"

        filename = os.path.basename(img_path)
        if filename in image_map:
            return f"![{alt_text}]({image_map[filename]})"

        return match.group(0)

    pattern = r"!\[([^\]]*)\]\(([^)]+)\)"
    return re.sub(pattern, replace_link, markdown_content)
