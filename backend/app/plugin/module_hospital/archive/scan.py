import asyncio
import re
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from math import dist
from types import SimpleNamespace
from typing import Annotated, Literal

from fastapi import HTTPException
from PIL import ExifTags, Image, ImageFilter, ImageMath, ImageOps, UnidentifiedImageError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.config.setting import settings

from ..access import utcnow
from .files import ArchiveFileService, read_upload, upload_key, upload_status, verify
from .schema import ConfirmedOriginal, UploadInput
from .service import digest
from .storage import ArchiveStorageError

MAX_PAGES = 12
PART_BYTES = 1024 * 1024
MAX_SCAN_BYTES = 30 * 1024 * 1024
MAX_PIXELS = 24_000_000
OUTPUT_EDGE = 1800
IMAGE_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
Coordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Point = tuple[Coordinate, Coordinate]


class ScanTreatment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shadow: bool = False
    rotation: Literal[0, 90, 180, 270] = 0
    seam: tuple[Annotated[float, Field(ge=0.15, le=0.85, allow_inf_nan=False)],
                Annotated[float, Field(ge=0.15, le=0.85, allow_inf_nan=False)]] | None = None


class ScanPage(UploadInput):
    media_type: Literal["image/jpeg", "image/png", "image/webp"]
    corners: tuple[Point, Point, Point, Point]
    device_at: AwareDatetime | None = None
    treatment: ScanTreatment | None = None
    part_hashes: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]] | None = Field(default=None, max_length=MAX_SCAN_BYTES // PART_BYTES)

    @model_validator(mode="after")
    def check_part_count(self):
        if self.part_hashes is not None and len(self.part_hashes) != (self.byte_size + PART_BYTES - 1) // PART_BYTES:
            raise ValueError("扫描分片数量与页大小不符")
        return self

    @field_validator("corners")
    @classmethod
    def convex_clockwise(cls, points):
        for index, (ax, ay) in enumerate(points):
            bx, by = points[(index + 1) % 4]
            cx, cy = points[(index + 2) % 4]
            if (bx - ax) * (cy - by) - (by - ay) * (cx - bx) < 0.0001:
                raise ValueError("四角须按左上、右上、右下、左下顺序围成凸四边形")
        return points


class ScanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pages: list[ScanPage] = Field(min_length=1, max_length=MAX_PAGES)

    @model_validator(mode="after")
    def check_output_pages(self):
        if len(self.pages) + sum(bool(page.treatment and page.treatment.seam) for page in self.pages) > MAX_PAGES:
            raise ValueError("扫描 PDF 最多 12 页，跨页按两页计")
        return self


def scan_page_key(upload, position: int) -> str:
    return f"{upload_key(upload)}/pages/{position}"


def scan_part_key(upload, position: int, part: int) -> str:
    return f"{upload_key(upload)}/parts/{position}/{part}"


def scan_status(upload):
    return dict(upload_status(upload), pages=upload.scan_progress or {})


def scan_pdf_key(upload) -> str:
    return f"{upload_key(upload)}/scan.pdf"


def straighten(image: Image.Image, corners) -> Image.Image:
    a, b, c, d = [(x * image.width, y * image.height) for x, y in corners]
    width = max(dist(a, b), dist(d, c))
    height = max(dist(a, d), dist(b, c))
    scale = min(1, OUTPUT_EDGE / max(width, height))
    w, h = max(1, round(width * scale)), max(1, round(height * scale))

    # Map the output rectangle back to the source quadrilateral by a homography.
    dx1, dy1 = b[0] - c[0], b[1] - c[1]
    dx2, dy2 = d[0] - c[0], d[1] - c[1]
    sx, sy = a[0] - b[0] + c[0] - d[0], a[1] - b[1] + c[1] - d[1]
    determinant = dx1 * dy2 - dx2 * dy1
    g = (sx * dy2 - dx2 * sy) / determinant
    k = (dx1 * sy - sx * dy1) / determinant
    coefficients = (
        (b[0] - a[0] + g * b[0]) / w,
        (d[0] - a[0] + k * d[0]) / h,
        a[0],
        (b[1] - a[1] + g * b[1]) / w,
        (d[1] - a[1] + k * d[1]) / h,
        a[1],
        g / w,
        k / h,
    )
    return image.transform((w, h), Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.BICUBIC, fillcolor="white")


def capture_time(source):
    try:
        exif = source.getexif()
        tags = exif.get_ifd(ExifTags.IFD.Exif)
        clock = tags.get(36867) or exif.get(36867)  # DateTimeOriginal
        if not isinstance(clock, str):
            return None
        captured = datetime.strptime(clock, "%Y:%m:%d %H:%M:%S").isoformat()
        offset = tags.get(36881) or exif.get(36881)  # OffsetTimeOriginal
        if isinstance(offset, str) and re.fullmatch(r"[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]", offset):
            captured += offset
        return captured
    except (AttributeError, KeyError, TypeError, ValueError, OSError, OverflowError, SyntaxError, ZeroDivisionError):
        return None


def remove_shadow(image: Image.Image) -> Image.Image:
    with ImageOps.grayscale(image) as gray:
        gray.thumbnail((128, 128), Image.Resampling.BOX)
        with gray.filter(ImageFilter.MaxFilter(7)) as bright, bright.filter(ImageFilter.GaussianBlur(4)) as smooth:
            with smooth.resize(image.size, Image.Resampling.BILINEAR) as background, background.point(lambda value: max(value, 72)) as light:
                channels = []
                try:
                    for index in range(3):
                        with image.getchannel(index) as channel, ImageMath.lambda_eval(
                            lambda pixels: pixels["channel"] * 245 / pixels["light"], channel=channel, light=light,
                        ) as normalized:
                            channels.append(normalized.convert("L"))
                    return Image.merge("RGB", tuple(channels))
                finally:
                    for channel in channels:
                        channel.close()


def page_regions(page):
    if not page.treatment or not page.treatment.seam:
        return [page.corners]
    a, b, c, d = page.corners
    top, bottom = page.treatment.seam
    spine_top = tuple(x + (y - x) * top for x, y in zip(a, b, strict=True))
    spine_bottom = tuple(x + (y - x) * bottom for x, y in zip(d, c, strict=True))
    return [(a, spine_top, spine_bottom, d), (spine_top, b, c, spine_bottom)]


def corrected_regions(content: bytes, page: ScanPage, position: int, *, acquisition=None) -> list[Image.Image]:
    regions = page_regions(page)
    images = []
    try:
        with Image.open(BytesIO(content), formats=[IMAGE_FORMATS[page.media_type]]) as source:
            if source.width * source.height > MAX_PIXELS or getattr(source, "n_frames", 1) != 1:
                raise HTTPException(422, f"第 {position} 页须为不超过 2400 万像素的单帧照片")
            if acquisition is not None:
                acquisition["captured_at"] = capture_time(source)
            with ImageOps.exif_transpose(source) as oriented:
                with oriented.convert("RGB") as rgb:
                    if "A" in oriented.getbands() or "transparency" in oriented.info:
                        with oriented.convert("RGBA") as rgba, rgba.getchannel("A") as alpha:
                            rgb.paste("white", (0, 0, rgb.width, rgb.height))
                            rgb.paste(rgba, mask=alpha)
                    for region in regions:
                        image = straighten(rgb, region)
                        try:
                            if page.treatment and page.treatment.shadow:
                                normalized = remove_shadow(image)
                                image.close()
                                image = normalized
                            if page.treatment and page.treatment.rotation:
                                rotated = image.rotate(-page.treatment.rotation, expand=True)
                                image.close()
                                image = rotated
                            images.append(image)
                        except BaseException:
                            image.close()
                            raise
        return images
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(422, f"第 {position} 页图片损坏或格式不支持") from exc
    finally:
        if len(images) != len(regions):
            for image in images:
                image.close()


def encode_pdf(images: list[Image.Image]) -> bytes:
    output = BytesIO()
    images[0].save(
        output,
        "PDF",
        save_all=True,
        append_images=images[1:],
        resolution=150,
        quality=80,
        creationDate=None,
        modDate=None,
    )
    result = output.getvalue()
    if len(result) > settings.MAX_FILE_SIZE:
        raise HTTPException(413, "合并后的扫描 PDF 超过档案文件大小限制，请拆分提交")
    return result


def part_metadata(page, part):
    return SimpleNamespace(
        byte_size=min(PART_BYTES, page.byte_size - (part - 1) * PART_BYTES),
        sha256=page.part_hashes[part - 1],
    )


class ArchiveScanService(ArchiveFileService):
    async def begin_scan(self, resource_id: int, data: ScanInput, request_key: str):
        total = sum(page.byte_size for page in data.pages)
        if total > MAX_SCAN_BYTES or any(page.byte_size > settings.MAX_FILE_SIZE for page in data.pages):
            raise HTTPException(413, "扫描原图超过单页或整份大小限制")
        manifest = [page.model_dump(mode="json", exclude_none=True) for page in data.pages]
        metadata = UploadInput(sha256=digest(manifest), byte_size=total, media_type="application/pdf")
        return await self.begin_intake(resource_id, metadata, request_key, scan_manifest=manifest)

    async def progress(self, resource_id: int, token: str):
        await self.resource_version(resource_id, "archive:edit")
        return scan_status(await self.get_upload(resource_id, token, scan=True))

    async def put_page(self, resource_id: int, token: str, position: int, chunks, *, part: int | None = None):
        await self.resource_version(resource_id, "archive:edit")
        upload = await self.get_upload(resource_id, token, scan=True)
        if position > len(upload.scan_manifest):
            raise HTTPException(404, "扫描页码不在清单中")
        page = ScanPage.model_validate(upload.scan_manifest[position - 1])
        key, metadata = scan_page_key(upload, position), page
        if part is not None:
            if not page.part_hashes or part > len(page.part_hashes):
                raise HTTPException(404, "分片不在扫描页清单中")
            key = scan_part_key(upload, position, part)
            metadata = part_metadata(page, part)
        content = await read_upload(chunks, metadata)
        version, state = await self.resource_version(resource_id, "archive:edit", locked=True)
        upload = await self.get_upload(resource_id, token, scan=True, locked=True)
        if upload.object_id is not None:
            return
        if await self.draft_state(version.id, state) != "draft" or await self.original(version.id) is not None:
            raise HTTPException(409, "档案版本已登记原件或不可上传")

        progress = dict(upload.scan_progress or {})
        receipt = progress.get(str(position), {})
        if part is not None and receipt.get("complete"):
            return
        existing = await self.storage.read(key, limit=metadata.byte_size)
        if existing is None:
            await self.storage.write(key, content, page.media_type if part is None else "application/octet-stream")
        else:
            verify(existing.content, metadata, status=409)
        parts = set(receipt.get("parts", []))
        if part is not None:
            parts.add(part)
        received_at = receipt.get("received_at")
        if not received_at and (part is None or len(parts) == len(page.part_hashes)):
            received_at = utcnow().replace(tzinfo=UTC).isoformat()
        progress[str(position)] = {"parts": sorted(parts), "complete": part is None or receipt.get("complete", False), "received_at": received_at}
        upload.scan_progress = progress

    async def staged_page(self, upload, position, page):
        key = scan_page_key(upload, position)
        stored = await self.storage.read(key, limit=page.byte_size)
        if stored is None and page.part_hashes:
            content = bytearray()
            for part in range(1, len(page.part_hashes) + 1):
                metadata = part_metadata(page, part)
                chunk = await self.storage.read(scan_part_key(upload, position, part), limit=metadata.byte_size)
                if chunk is None:
                    raise HTTPException(409, f"尚未上传第 {position} 页的第 {part} 个分片")
                verify(chunk.content, metadata, status=422)
                content.extend(chunk.content)
            verify(content, page, status=422)
            storage_version = await self.storage.write(key, bytes(content), page.media_type)
            stored = await self.storage.read(key, limit=page.byte_size, version_id=storage_version)
        if stored is None:
            raise HTTPException(409, f"尚未上传第 {position} 页")
        verify(stored.content, page, status=422)
        return stored

    async def confirm_scan(self, resource_id: int, token: str):
        version, state = await self.resource_version(resource_id, "archive:edit", locked=True)
        upload = await self.get_upload(resource_id, token, scan=True, locked=True)
        if upload.object_id is not None:
            return {"id": upload.object_id, "resource_id": resource_id, "version_id": version.id}
        if await self.draft_state(version.id, state) != "draft" or await self.original(version.id) is not None:
            raise HTTPException(409, "档案版本已登记原件或不可上传")

        images = []
        originals = []
        try:
            for position, entry in enumerate(upload.scan_manifest, 1):
                page = ScanPage.model_validate(entry)
                stored = await self.staged_page(upload, position, page)
                acquisition = {
                    "device_at": page.device_at.astimezone(UTC).isoformat() if page.device_at else None,
                    "server_received_at": (upload.scan_progress or {}).get(str(position), {}).get("received_at"),
                }
                start = len(images) + 1
                outputs = await asyncio.to_thread(corrected_regions, stored.content, page, position, acquisition=acquisition)
                images.extend(outputs)
                originals.append(
                    dict(
                        page.model_dump(mode="json", exclude={"part_hashes", "device_at"}, exclude_none=True),
                        **acquisition,
                        position=position,
                        bucket=self.storage.bucket,
                        object_key=scan_page_key(upload, position),
                        storage_version=stored.version_id,
                        **({"pdf_pages": list(range(start, start + len(outputs)))} if start != position or len(outputs) != 1 else {}),
                    )
                )
            pdf = await asyncio.to_thread(encode_pdf, images)
        finally:
            for image in images:
                image.close()

        key = scan_pdf_key(upload)
        stored_pdf = await self.storage.read(key, limit=len(pdf))
        if stored_pdf is None:
            storage_version = await self.storage.write(key, pdf, "application/pdf")
            stored_pdf = await self.storage.read(key, limit=len(pdf), version_id=storage_version)
        if stored_pdf is None:
            raise ArchiveStorageError()
        if stored_pdf.content != pdf:
            raise HTTPException(409, "已暂存的扫描 PDF 与本次生成结果不一致")
        self.check_upload_expiry(upload)
        upload.object_id = await self.register_original(
            version.id,
            ConfirmedOriginal(
                bucket=self.storage.bucket,
                object_key=key,
                storage_version=stored_pdf.version_id,
                sha256=sha256(pdf).hexdigest(),
                byte_size=len(pdf),
                media_type="application/pdf",
            ),
        )
        original = await self.original(version.id)
        original.scan_pages = originals
        self.audit("archive.scan.confirm", resource_id, version_id=version.id, pages=len(originals))
        return {"id": upload.object_id, "resource_id": resource_id, "version_id": version.id}
