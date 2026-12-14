import asyncio
import os
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_files import MemoryStorage
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive import extraction_worker
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.extraction_parser import fragment, parse_archive
from app.plugin.module_hospital.archive.extraction_schema import OFFICE_TYPES, PDF
from app.plugin.module_hospital.archive.extraction_worker import claim_extraction, finish, process_extraction
from app.plugin.module_hospital.archive.model import ArchiveExtraction, ArchiveObject, ArchiveProofread
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveCategory, ArchiveDirectory, ArchiveService
from app.plugin.module_hospital.archive.storage import S3Storage
from app.plugin.module_hospital.model import Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


def native_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(400, 400)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    ),
                }
            ),
        }
    )
    stream = DecodedStreamObject()
    stream.set_data(
        b"1 w 40 170 320 130 re S 200 170 m 200 300 l S 40 235 m 360 235 l S "
        b"BT /F1 17 Tf 50 350 Td (Archive check) Tj ET "
        b"BT /F1 14 Tf 62 260 Td (Department) Tj ET "
        b"BT /F1 14 Tf 220 260 Td (Total) Tj ET "
        b"BT /F1 14 Tf 62 190 Td (Nursing) Tj ET "
        b"BT /F1 14 Tf 220 190 Td (12) Tj ET"
    )
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_page(page)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_archive_pdf_and_quality_signals():
    raw = native_pdf()
    result = parse_archive(raw, PDF, expected_pages=3)
    assert result["warnings"] == ["missing_pages"]
    first, second = result["pages"]
    assert first["fragments"][0]["text"] == "Archive check"
    x1, y1, x2, y2 = first["fragments"][0]["bbox"]
    assert 0.10 < x1 < x2 < 0.45 and 0.06 < y1 < y2 < 0.14
    assert first["tables"][0]["rows"] == [["Department", "Total"], ["Nursing", "12"]]
    assert first["tables"][0]["bbox"] == pytest.approx([0.1, 0.25, 0.9, 0.575], abs=0.002)
    assert second["duplicate_of"] == 1 and second["warnings"] == ["duplicate_page"]
    sample = os.environ.get("HOSPITAL_OCR_PDF_SAMPLE")
    if sample:
        Path(sample).write_bytes(raw)

    image = Image.linear_gradient("L").resize((600, 650))
    data = BytesIO()
    image.save(data, "PNG")
    result = parse_archive(data.getvalue(), "image/png", recognize=lambda _: [fragment("核对", [0.2, 0.2, 0.5, 0.3], 0.6)])
    page = result["pages"][0]
    assert page["engine"] == "rapid_ocr"
    assert page["warnings"] == ["low_confidence", "blurry"]


def test_archive_docling_sheet_structure():
    workbook = Workbook()
    workbook.active.title = "科室"
    workbook.active.append(["科室", "合计"])
    workbook.active.append(["护理", 12])
    sheet = workbook.create_sheet("记录")
    sheet.append(["月份", "人数"])
    sheet.append(["六月", 8])
    long_sheet = workbook.create_sheet("续页")
    for row in range(1, 203):
        long_sheet.append([f"项目 {row}", row])
    data = BytesIO()
    workbook.save(data)
    media_type = next(kind for kind, suffix in OFFICE_TYPES.items() if suffix == ".xlsx")
    first, second, start, end = parse_archive(data.getvalue(), media_type)["pages"]
    assert "科室" in first["label"] and "记录" in second["label"]
    assert first["tables"][0]["rows"] == [["科室", "合计"], ["护理", "12"]]
    assert second["tables"][0]["rows"][-1] == ["六月", "8"]
    assert first["tables"][0]["bbox"] == [0, 0, 1, 1]
    assert start["source_number"] == end["source_number"] == 3
    assert start["tables"][0]["rows"][-1] == ["项目 200", "200"]
    assert end["tables"][0]["source_row_start"] == 201
    assert end["tables"][0]["rows"][-1] == ["项目 202", "202"]


@pytest.mark.asyncio
async def test_archive_extraction_queue_authorization_and_proofread(tmp_path, monkeypatch):
    database_url = os.environ.get("HOSPITAL_OCR_TEST_DATABASE_URL")
    engine = create_async_engine(database_url or f"sqlite+aiosqlite:///{tmp_path / 'ocr.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    storage = S3Storage() if database_url else MemoryStorage()
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    raw = native_pdf()
    metadata = {"sha256": sha256(raw).hexdigest(), "byte_size": len(raw), "media_type": PDF}

    async def upload(client, headers, draft, key):
        creation = await client.post("/hospital/archives", headers=headers | {"Idempotency-Key": key}, json=draft)
        assert creation.status_code == 200, creation.text
        result = creation.json()["data"]
        resource = f"/hospital/resources/{result['resource_id']}"
        opened = await client.post(resource + "/uploads", headers=headers | {"Idempotency-Key": key}, json=metadata)
        assert opened.status_code == 200, opened.text
        path = resource + "/uploads/" + opened.json()["data"]["upload_id"]
        assert (await client.put(path + "/content", headers=headers, content=raw)).status_code == 200
        assert (await client.post(path + "/confirm", headers=headers)).status_code == 200
        return result, resource + "/extraction"

    try:
        async with engine.begin() as connection:
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "ocr_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "ocr_admin"))
            staff = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            owner = await db.scalar(select(Resource.owner_dept_id).where(Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="OCROTHER", name="另一医院")
            db.add(other)
            await db.flush()
            outsider = UserModel(tenant_id=other.id, username="ocr_other", name="外院人员", password="unused")
            reader = UserModel(tenant_id=tenant, username="ocr_reader", name="只读人员", password="unused")
            db.add_all([outsider, reader])
            await db.flush()
            role = await db.scalar(select(HospitalRole).where(HospitalRole.tenant_id == tenant, HospitalRole.code == "archive_reviewer"))
            db.add(
                Grant(
                    tenant_id=tenant,
                    user_id=reader.id,
                    role_id=role.id,
                    scope="department",
                    scope_id=owner,
                    effect="allow",
                    max_classification=1,
                    reason="验收",
                    starts_at=utcnow(),
                )
            )
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(name="校对目录", code="OCR"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(name="校对分类", code="OCR"))
        staff_auth = store.headers(staff, tenant)
        other_auth = store.headers(outsider, other.id)
        reader_auth = store.headers(reader, tenant)
        draft = {"title": "识别验收", "directory_id": directory, "category_id": category, "owner_dept_id": owner}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            version, endpoint = await upload(client, staff_auth, draft, "ocr-1")
            _, another = await upload(client, staff_auth, draft, "ocr-2")
            initial = (await client.get(endpoint, headers=staff_auth)).json()["data"]
            assert initial["status"] == "idle" and initial["duplicate_original"]
            assert (await client.get(endpoint, headers=reader_auth)).status_code == 404
            assert (await client.post(endpoint, headers=other_auth, json={})).status_code == 404

            async def start(path, fields):
                response = await client.post(path, headers=staff_auth, json=fields)
                assert response.status_code == 200, response.text
                return response.json()["data"]

            if database_url:
                first, second = await asyncio.gather(*(start(endpoint, {"expected_pages": 3}) for _ in range(2)))
                assert first["id"] == second["id"]
                claims = await asyncio.gather(claim_extraction(sessions), claim_extraction(sessions))
                assert sum(claim is not None for claim in claims) == 1
                original_claim = next(claim for claim in claims if claim is not None)
            else:
                first = await start(endpoint, {"expected_pages": 3})
                assert (await start(endpoint, {"expected_pages": 3}))["id"] == first["id"]
                original_claim = await claim_extraction(sessions)
            async with sessions.begin() as db:
                await db.execute(update(ArchiveExtraction).where(ArchiveExtraction.id == original_claim.job_id).values(lease_until=utcnow() - timedelta(seconds=1)))
            claim = await claim_extraction(sessions)
            assert claim.lease_token != original_claim.lease_token

            def fail_parser(*_):
                raise ValueError("synthetic failure")

            await finish(sessions, storage, original_claim, None, "parse_failed")
            await process_extraction(sessions, storage, claim, parser=fail_parser)
            assert (await client.get(endpoint, headers=staff_auth)).json()["data"]["status"] == "failed"
            assert (await start(endpoint, {"retry_attempt": 1}))["attempt"] == 2
            assert (await start(endpoint, {"retry_attempt": 1}))["attempt"] == 2
            monkeypatch.setattr(extraction_worker, "async_db_session", sessions)
            monkeypatch.setattr(extraction_worker, "S3Storage", lambda: storage)
            worker = asyncio.create_task(extraction_worker.archive_extraction_loop())
            try:
                async with asyncio.timeout(15):
                    while True:
                        pending = (await client.get(endpoint, headers=staff_auth)).json()["data"]
                        if pending["status"] in {"ready", "failed"}:
                            break
                        await asyncio.sleep(0.05)
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
            status = await client.get(endpoint, headers=staff_auth)
            result = status.json()["data"]
            assert status.headers["cache-control"] == "private, no-store"
            assert result["status"] == "ready" and result["warnings"] == ["missing_pages"]
            assert result["pages"][1]["flagged"] is True

            page_url = endpoint + "/pages/1"
            page = (await client.get(page_url, headers=staff_auth)).json()["data"]["page"]
            assert (await client.get(page_url, headers=other_auth)).status_code == 404
            assert (await client.put(page_url, headers=reader_auth, json={})).status_code == 404
            assert (await client.put(page_url, headers=staff_auth, json={})).status_code == 422
            fragments = [piece["text"] for piece in page["fragments"]]
            fragments[0] = "人工校正标题"
            review = {"revision": 0, "fragments": fragments, "tables": [[["科室", "合计"], ["护理", "13"]]], "note": "复核原件"}

            if database_url:
                saved, stale = await asyncio.gather(
                    client.put(page_url, headers=staff_auth, json=review),
                    client.put(page_url, headers=staff_auth, json=dict(review, note="并发改动")),
                )
                assert sorted((saved.status_code, stale.status_code)) == [200, 409]
                if stale.status_code == 200:
                    saved, review = stale, dict(review, note="并发改动")
            else:
                saved = await client.put(page_url, headers=staff_auth, json=review)
                assert (await client.put(page_url, headers=staff_auth, json=dict(review, note="并发改动"))).status_code == 409
            assert saved.json()["data"]["revision"] == 1
            assert (await client.put(page_url, headers=staff_auth, json=review)).json()["data"]["revision"] == 1
            second_review = await client.put(page_url, headers=staff_auth, json=dict(review, revision=1, supplement="补录"))
            assert second_review.json()["data"]["revision"] == 2
            prior = (await client.get(page_url, headers=staff_auth, params={"revision": 1})).json()["data"]
            assert not prior["can_review"] and prior["review"]["revision"] == 1 and prior["review"]["supplement"] == ""
            assert (await client.get(page_url, headers=staff_auth, params={"revision": 3})).status_code == 404
            assert (await client.get(endpoint, headers=staff_auth)).json()["data"]["reviewed_pages"] == 1
            assert (await client.get(page_url, headers=staff_auth)).json()["data"]["page"] == page

            await start(another, {})
            claim = await claim_extraction(sessions)
            entered = asyncio.Event()
            proceed = asyncio.Event()
            loop = asyncio.get_running_loop()

            def slow_parser(content, media_type, expected):
                loop.call_soon_threadsafe(entered.set)
                asyncio.run_coroutine_threadsafe(proceed.wait(), loop).result(timeout=10)
                return parse_archive(content, media_type, expected)

            task = asyncio.create_task(process_extraction(sessions, storage, claim, parser=slow_parser))
            try:
                await asyncio.wait_for(entered.wait(), timeout=10)
                async with sessions.begin() as db:
                    await db.execute(update(Grant).where(Grant.user_id == staff.id).values(revoked_at=utcnow()))
            finally:
                proceed.set()
                await task
            assert (await client.get(another, headers=staff_auth)).status_code == 404

        async with sessions.begin() as db:
            job = await db.get(ArchiveExtraction, claim.job_id)
            assert job.status == "failed" and job.error_code == "access_changed" and job.result is None
            assert await db.scalar(select(func.count(ArchiveProofread.id))) == 2
            original = await db.scalar(select(ArchiveObject).where(ArchiveObject.version_id == version["id"]))
            assert sha256((await storage.read(original.object_key, limit=len(raw))).content).hexdigest() == metadata["sha256"]
    finally:
        await engine.dispose()
