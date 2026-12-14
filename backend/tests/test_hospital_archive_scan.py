import asyncio
import os
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from PIL import Image, ImageDraw
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_files import MemoryStorage
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.cleanup import cleanup_expired
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.model import ArchiveObject, ArchiveUpload
from app.plugin.module_hospital.archive.scan import PART_BYTES, ArchiveScanService, ScanPage, corrected_regions
from app.plugin.module_hospital.archive.schema import ArchiveVersionInput, CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveCategory, ArchiveDirectory, ArchiveService
from app.plugin.module_hospital.archive.storage import S3Storage
from app.plugin.module_hospital.model import Grant, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital

FRAME = [[0, 0], [1, 0], [1, 1], [0, 1]]
CROP = [[0.18, 0.12], [0.89, 0.21], [0.79, 0.9], [0.12, 0.82]]


def source_page(number, color, corners, orientation=1):
    image = Image.new("RGB", (360, 480), "white")
    draw = ImageDraw.Draw(image)
    draw.polygon([(x * 360, y * 480) for x, y in CROP], fill=color)
    draw.text((140, 215), f"SAMPLE {number}", fill="black", font_size=28)
    output = BytesIO()
    exif = image.getexif()
    exif[274] = orientation
    image.save(output, "PNG", exif=exif)
    raw = output.getvalue()
    return raw, {"sha256": sha256(raw).hexdigest(), "byte_size": len(raw), "media_type": "image/png", "corners": corners}


def multipart_page():
    with Image.effect_noise((1200, 1200), 95) as image:
        exif = image.getexif()
        exif[36867] = "2026:11:26 10:11:12"
        exif[36881] = "+08:00"
        output = BytesIO()
        image.save(output, "PNG", exif=exif, compress_level=0)
    raw = output.getvalue()
    parts = [raw[start : start + PART_BYTES] for start in range(0, len(raw), PART_BYTES)]
    return (
        raw,
        parts,
        {
            "sha256": sha256(raw).hexdigest(),
            "byte_size": len(raw),
            "media_type": "image/png",
            "corners": FRAME,
            "part_hashes": [sha256(part).hexdigest() for part in parts],
            "device_at": "2026-11-26T10:30:00+08:00",
        },
    )


def test_scan_page_correction_and_orientation():
    raw, metadata = source_page(1, "red", CROP)
    with corrected_regions(raw, ScanPage.model_validate(metadata), 1)[0] as corrected:
        assert corrected.size == (259, 337)
        assert corrected.getpixel((35, 35)) == (255, 0, 0)
    raw, metadata = source_page(2, "blue", FRAME, orientation=6)
    with corrected_regions(raw, ScanPage.model_validate(metadata), 2)[0] as corrected:
        assert corrected.size == (480, 360)


def test_shadow_correction_keeps_ink_and_splits_rotates():
    with Image.new("RGB", (600, 390)) as image:
        draw = ImageDraw.Draw(image)
        for x in range(image.width):
            shade = 116 + x * 115 // image.width
            draw.line((x, 0, x, image.height), fill=(shade,) * 3)
        draw.rectangle((48, 85, 82, 118), fill=(18, 18, 18))
        draw.rectangle((96, 185, 126, 220), fill=(110, 27, 26))
        output = BytesIO()
        image.save(output, "PNG")
    raw = output.getvalue()
    metadata = {"sha256": sha256(raw).hexdigest(), "byte_size": len(raw), "media_type": "image/png", "corners": FRAME}
    images = corrected_regions(raw, ScanPage.model_validate(dict(metadata, treatment={"shadow": True})), 1)
    with images[0] as enhanced:
        assert abs(enhanced.getpixel((25, 140))[0] - enhanced.getpixel((550, 140))[0]) < 25
        assert enhanced.getpixel((65, 98))[0] < 65
        red, green, blue = enhanced.getpixel((110, 200))
        assert red > green * 2 and red > blue * 2
    left, right = corrected_regions(
        raw, ScanPage.model_validate(dict(metadata, treatment={"seam": [0.4, 0.4], "rotation": 90})), 1,
    )
    with left, right:
        assert left.size == (390, 240) and right.size == (390, 360)


@pytest.mark.asyncio
async def test_archive_scan_intake(tmp_path, monkeypatch):
    database_url = os.environ.get("HOSPITAL_SCAN_TEST_DATABASE_URL")
    engine = create_async_engine(database_url or f"sqlite+aiosqlite:///{tmp_path / 'scans.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    storage = S3Storage() if database_url else MemoryStorage()
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    first, metadata1 = source_page(1, "lightblue", CROP)
    second, parts, metadata2 = multipart_page()
    manifest = {"pages": [metadata2, dict(metadata1, treatment={"seam": [0.47, 0.55], "shadow": True, "rotation": 90})]}
    try:
        async with engine.begin() as connection:
            # PostgreSQL migrations assume an existing platform; fill in the platform test prerequisites.
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "scan_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "scan_admin"))
            staff = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="SCANOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            outsider = UserModel(tenant_id=other.id, username="scan_other", name="外院人员", password="unused")
            peer = UserModel(tenant_id=tenant, username="scan_peer", name="同科室同事", password="unused")
            db.add_all([outsider, peer])
            await db.flush()
            staff_grant = await db.scalar(select(Grant).where(Grant.user_id == staff.id, Grant.scope == "department").limit(1))
            db.add(
                Grant(
                    tenant_id=tenant,
                    user_id=peer.id,
                    role_id=staff_grant.role_id,
                    scope="department",
                    scope_id=owner,
                    effect="allow",
                    max_classification=1,
                    reason="扫描验收",
                    starts_at=utcnow(),
                )
            )
            manager = ArchiveService(db, tenant, admin.id)
            directory = await manager.create_catalog(ArchiveDirectory, DirectoryInput(name="扫描目录", code="SCAN"))
            category = await manager.create_catalog(ArchiveCategory, CatalogInput(name="扫描分类", code="SCAN"))
            fields = ArchiveVersionInput(title="两页扫描", directory_id=directory, category_id=category, owner_dept_id=owner)

        staff_auth = store.headers(staff, tenant)
        peer_auth = store.headers(peer, tenant)
        other_auth = store.headers(outsider, other.id)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            options = (await client.get("/hospital/archives/intake-options", headers=staff_auth)).json()["data"]
            assert options["can_create"] and owner in [item["id"] for item in options["departments"]]
            creation = await client.post("/hospital/archives", headers=staff_auth | {"Idempotency-Key": "draft"}, json=fields.model_dump(mode="json"))
            assert creation.status_code == 200, creation.text
            version = creation.json()["data"]
            resource = f"/hospital/resources/{version['resource_id']}"
            scans = resource + "/scans"
            scan_auth = staff_auth | {"Idempotency-Key": "scan"}
            invalid = await client.post(scans, headers=scan_auth, json={"pages": [dict(metadata1, corners=list(reversed(CROP)))]})
            assert invalid.status_code == 422
            assert (await client.post(scans, headers=scan_auth, json={"pages": [manifest["pages"][1]] * 7})).status_code == 422
            assert (await client.post(scans, headers=other_auth | {"Idempotency-Key": "scan"}, json=manifest)).status_code == 404
            started = await client.post(scans, headers=scan_auth, json=manifest)
            assert started.status_code == 200, started.text
            token = started.json()["data"]["upload_id"]
            scan = f"{scans}/{token}"
            assert (await client.post(scans, headers=scan_auth, json={"pages": manifest["pages"][::-1]})).status_code == 409
            assert (await client.put(scan + "/pages/1", headers=peer_auth, content=second)).status_code == 404
            assert (await client.put(scan + "/pages/1", headers=other_auth, content=second)).status_code == 404
            assert (await client.put(scan + "/pages/3", headers=staff_auth, content=second)).status_code == 404
            assert (await client.put(scan + "/pages/1", headers=staff_auth, content=second + b"x")).status_code == 413
            assert (await client.put(scan + "/pages/1", headers=staff_auth, content=b"x" * len(second))).status_code == 422
            assert (await client.post(f"{resource}/uploads/{token}/confirm", headers=staff_auth)).status_code == 404
            assert (await client.put(scan + "/pages/2", headers=staff_auth, content=first)).status_code == 200
            assert (await client.post(scan + "/confirm", headers=staff_auth)).status_code == 409
            part_path = scan + "/pages/1/parts/"
            assert len(parts) == 2
            assert (await client.put(part_path + "3", headers=staff_auth, content=parts[1])).status_code == 404
            assert (await client.put(part_path + "1", headers=staff_auth, content=parts[0][:-1])).status_code == 422
            assert (await client.put(part_path + "1", headers=staff_auth, content=parts[0])).status_code == 200
            status = await client.get(scan, headers=staff_auth)
            assert status.headers["cache-control"] == "private, no-store"
            receipts = status.json()["data"]["pages"]
            assert receipts["2"]["complete"] and receipts["2"]["received_at"]
            assert receipts["1"] == {"parts": [1], "complete": False, "received_at": None}
            assert (await client.get(scan, headers=peer_auth)).status_code == 404
            assert (await client.get(scan, headers=other_auth)).status_code == 404
            assert (await client.put(part_path + "2", headers=peer_auth, content=parts[1])).status_code == 404
            assert (await client.post(scan + "/confirm", headers=staff_auth)).status_code == 409
            if database_url:
                repeated = await asyncio.gather(*(client.put(part_path + str(position), headers=staff_auth, content=part) for position, part in enumerate(parts, 1)))
                assert all(result.status_code == 200 for result in repeated)
            else:
                assert (await client.put(part_path + "2", headers=staff_auth, content=parts[1])).status_code == 200
            received = (await client.post(scans, headers=scan_auth, json=manifest)).json()["data"]["pages"]
            assert received["1"]["parts"] == [1, 2] and received["1"]["received_at"]
            assert (await client.put(part_path + "2", headers=staff_auth, content=parts[1])).status_code == 200
            assert (await client.get(scan, headers=staff_auth)).json()["data"]["pages"] == received

            register = ArchiveScanService.register_original

            async def fail_register(*_):
                raise HTTPException(503, "模拟存储写入后登记中断")

            monkeypatch.setattr(ArchiveScanService, "register_original", fail_register)
            assert (await client.post(scan + "/confirm", headers=staff_auth)).status_code == 503
            monkeypatch.setattr(ArchiveScanService, "register_original", register)
            if database_url:
                confirmed, concurrent = await asyncio.gather(*(client.post(scan + "/confirm", headers=staff_auth) for _ in range(2)))
            else:
                confirmed = await client.post(scan + "/confirm", headers=staff_auth)
                concurrent = await client.post(scan + "/confirm", headers=staff_auth)
            assert confirmed.status_code == concurrent.status_code == 200, (confirmed.text, concurrent.text)
            assert confirmed.json()["data"] == concurrent.json()["data"]
            preview = await client.get(resource + "/preview", headers=staff_auth)
            assert preview.status_code == 200 and "x-archive-trace" in preview.headers
            listing = (await client.get("/hospital/archives", headers=staff_auth)).json()["data"]
            original = next(row for row in listing if row["id"] == version["id"])["original"]
            assert original["scan_page_count"] == 3
            assert original["scan_acquisition"] == [
                {"position": 1, "captured_at": "2026-11-26T10:11:12+08:00", "device_at": "2026-11-26T02:30:00+00:00", "server_received_at": received["1"]["received_at"]},
                {"position": 2, "captured_at": None, "device_at": None, "server_received_at": received["2"]["received_at"], "pdf_pages": [2, 3]},
            ]
            assert (await client.get("/hospital/archives", headers=other_auth)).json()["data"] == []

            expired_draft = (
                await client.post(
                    "/hospital/archives",
                    headers=staff_auth | {"Idempotency-Key": "expired-draft"},
                    json=fields.model_dump(mode="json"),
                )
            ).json()["data"]
            expired_base = f"/hospital/resources/{expired_draft['resource_id']}/scans"
            expired = (await client.post(expired_base, headers=scan_auth, json={"pages": [metadata2]})).json()["data"]["upload_id"]
            assert (await client.put(f"{expired_base}/{expired}/pages/1/parts/1", headers=staff_auth, content=parts[0])).status_code == 200

        async with sessions.begin() as db:
            stored = await db.scalar(select(ArchiveObject).where(ArchiveObject.version_id == version["id"]))
            assert stored.media_type == "application/pdf"
            assert [page["sha256"] for page in stored.scan_pages] == [metadata2["sha256"], metadata1["sha256"]]
            for page, raw in zip(stored.scan_pages, [second, first], strict=True):
                assert (await storage.read(page["object_key"], limit=len(raw), version_id=page["storage_version"])).content == raw
            pdf = await storage.read(stored.object_key, limit=stored.byte_size, version_id=stored.storage_version)
            assert sha256(pdf.content).hexdigest() == stored.sha256
            assert pdf.content.count(b"/Type /Page\n") == 3
            sample = os.environ.get("HOSPITAL_SCAN_SAMPLE")
            if sample:
                Path(sample).write_bytes(pdf.content)
            await db.execute(update(ArchiveUpload).where(ArchiveUpload.token.in_([token, expired])).values(expires_at=utcnow() - timedelta(minutes=1)))
            assert await cleanup_expired(db, storage) == 1
            expired_prefix = f"originals/{tenant}/{expired_draft['resource_id']}/{expired}/parts/1"
            assert await storage.read(expired_prefix + "/1", limit=len(parts[0])) is None
            assert await storage.read(stored.scan_pages[0]["object_key"].rsplit("/pages/", 1)[0] + "/parts/1/1", limit=len(parts[0])) is None
            assert (await storage.read(stored.scan_pages[0]["object_key"], limit=len(second))).content == second
    finally:
        await engine.dispose()
