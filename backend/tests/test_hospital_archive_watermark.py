import asyncio
import os
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_hospital_archive_extraction import native_pdf
from test_hospital_archive_files import MemoryStorage
from test_hospital_archive_workflow import StorageProbe
from test_hospital_foundation import SessionStore

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel
from app.core import dependencies
from app.core.base_model import MappedBase
from app.core.exceptions import handle_exception
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter, archive_storage
from app.plugin.module_hospital.archive.extraction_schema import OFFICE_TYPES
from app.plugin.module_hospital.archive.model import ArchiveExemption, ArchiveExemptionClaim, ArchiveObject
from app.plugin.module_hospital.archive.schema import CatalogInput, DirectoryInput
from app.plugin.module_hospital.archive.service import ArchiveCategory, ArchiveDirectory, ArchiveService
from app.plugin.module_hospital.archive.storage import S3Storage
from app.plugin.module_hospital.archive.watermark_render import Watermark, render_watermarked
from app.plugin.module_hospital.model import Audit, Grant, HospitalRole, Resource
from app.plugin.module_hospital.seed import DEMO_CODE, initialize_hospital


def test_renders_pdf_images_and_office_as_personal_copies():
    mark = Watermark("陈晓明 (chen)", "医院档案室", "2026-11-27 16:28:54 +0800", "52f079b28e904287a94fd45cf68d03de", "下载")
    raw = native_pdf()
    rendered, kind = render_watermarked(raw, "application/pdf", mark)
    reader = PdfReader(BytesIO(rendered))
    assert kind == "application/pdf" and rendered != raw
    assert len(reader.pages) == 2 and reader.metadata["/ArchiveTrace"] == mark.trace
    assert all(len(page.images) == 1 and not page.extract_text() for page in reader.pages)
    if sample_dir := os.environ.get("HOSPITAL_MARK_SAMPLE_DIR"):
        Path(sample_dir, "watermarked.pdf").write_bytes(rendered)

    source = BytesIO()
    with Image.new("RGB", (720, 450), "white") as image:
        image.save(source, "JPEG")
    png, kind = render_watermarked(source.getvalue(), "image/jpeg", mark)
    assert kind == "image/png"
    with Image.open(BytesIO(png)) as bitmap:
        assert bitmap.width == 950 and bitmap.height > round(450 * 950 / 720)
        assert bitmap.getpixel((0, bitmap.height - 1)) != (255, 255, 255)

    doc = Document()
    doc.add_heading("档案水印测试", level=1)
    doc.add_paragraph("此文档用于验证带追踪编号的办公转换版。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "责任科室"
    table.cell(0, 1).text = "数量"
    table.cell(1, 0).text = "护理部"
    table.cell(1, 1).text = "12"
    word = BytesIO()
    doc.save(word)
    workbook = Workbook()
    workbook.active.title = "指标"
    workbook.active.append(["科室", "数量"])
    workbook.active.append(["护理部", 12])
    excel = BytesIO()
    workbook.save(excel)
    for suffix, content in ((".docx", word), (".xlsx", excel)):
        mime = next(key for key, value in OFFICE_TYPES.items() if value == suffix)
        office, kind = render_watermarked(content.getvalue(), mime, mark)
        assert kind == "application/pdf"
        converted = PdfReader(BytesIO(office))
        assert len(converted.pages) == 1 and converted.metadata["/ArchiveTrace"] == mark.trace
        if sample_dir:
            Path(sample_dir, suffix[1:] + "-watermarked.pdf").write_bytes(office)


@pytest.mark.asyncio
async def test_watermark_exemption_claim_is_scoped_atomic_and_single_delivery(tmp_path, monkeypatch):
    database = os.environ.get("HOSPITAL_MARK_TEST_DATABASE_URL")
    engine = create_async_engine(database or f"sqlite+aiosqlite:///{tmp_path / 'mark.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dependencies, "async_db_session", sessions)
    storage = StorageProbe(S3Storage() if database else MemoryStorage())
    app = FastAPI()
    handle_exception(app)
    app.include_router(ArchiveRouter, prefix="/hospital")
    app.dependency_overrides[archive_storage] = lambda: storage
    app.state.redis = store = SessionStore()
    raw = native_pdf()
    now = utcnow()

    async def prepare(client, headers, draft, key):
        version = (await client.post("/hospital/archives", headers=headers | {"Idempotency-Key": key}, json=draft)).json()["data"]
        resource = f"/hospital/resources/{version['resource_id']}"
        metadata = {"sha256": sha256(raw).hexdigest(), "byte_size": len(raw), "media_type": "application/pdf"}
        token = (await client.post(resource + "/uploads", headers=headers | {"Idempotency-Key": key}, json=metadata)).json()["data"]["upload_id"]
        assert (await client.put(f"{resource}/uploads/{token}/content", headers=headers, content=raw)).status_code == 200
        response = await client.post(f"{resource}/uploads/{token}/confirm", headers=headers)
        assert response.status_code == 200, response.text
        original_id = response.json()["data"]["id"]
        async with sessions.begin() as db:
            await db.execute(update(Resource).where(Resource.id == version["resource_id"]).values(state="published"))
            original_key = (await db.get(ArchiveObject, original_id)).object_key
        return version, resource, original_key

    try:
        async with engine.begin() as connection:
            tables = [table for table in MappedBase.metadata.tables.values() if table.name.startswith(("platform_", "sys_", "hospital_"))]
            await connection.run_sync(lambda bind: MappedBase.metadata.create_all(bind, tables=tables))
        async with sessions.begin() as db:
            tenant = await initialize_hospital(db, DEMO_CODE, "mark_admin", demo=True, passwords={})
            admin = await db.scalar(select(UserModel).where(UserModel.username == "mark_admin"))
            requester = await db.scalar(select(UserModel).where(UserModel.username == "hospital_demo_staff"))
            department = await db.scalar(select(Resource.owner_dept_id).where(Resource.key == "demo-cardio-v1"))
            other = TenantModel(code="MARKOTHER", name="另一医院")
            db.add(other)
            await db.flush()
            reviewer = UserModel(tenant_id=tenant, username="mark_reviewer", name="审批员", password="unused")
            peer = UserModel(tenant_id=tenant, username="mark_peer", name="其他下载员", password="unused")
            outsider = UserModel(tenant_id=other.id, username="mark_other", name="外院人员", password="unused")
            db.add_all([reviewer, peer, outsider])
            await db.flush()
            roles = {item.code: item.id for item in await db.scalars(select(HospitalRole).where(HospitalRole.tenant_id == tenant))}
            db.add_all(
                [
                    Grant(tenant_id=tenant, user_id=user.id, role_id=roles[role], scope="department", scope_id=department, effect="allow", max_classification=1, reason="验收", starts_at=now)
                    for user, role in (
                        (requester, "archive_reviewer"),
                        (requester, "archive_custodian"),
                        (peer, "archive_reviewer"),
                        (reviewer, "archive_watermark_approver"),
                    )
                ]
            )
            catalog = ArchiveService(db, tenant, admin.id)
            directory = await catalog.create_catalog(ArchiveDirectory, DirectoryInput(name="水印目录", code="MARK"))
            category = await catalog.create_catalog(ArchiveCategory, CatalogInput(name="水印分类", code="MARK"))
        request_auth, review_auth, peer_auth = [store.headers(user, tenant) for user in (requester, reviewer, peer)]
        outsider_auth = store.headers(outsider, other.id)
        draft = {"title": "水印验收", "owner_dept_id": department, "directory_id": directory, "category_id": category}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            version, resource, original_key = await prepare(client, request_auth, draft, "document-1")
            _, resource2, _ = await prepare(client, request_auth, draft, "document-2")
            downloads = resource + "/downloads"
            requests = resource + "/watermark-exemptions"
            inbox = "/hospital/archive-watermark-exemptions/inbox"
            notices = "/hospital/archive-notifications"

            async def apply(request_key, purpose="院内存档", auth=request_auth, assignee=reviewer.id):
                return await client.post(
                    requests,
                    headers=auth | {"Idempotency-Key": request_key},
                    json={"purpose": purpose, "reviewer_id": assignee, "hours": 24, "uses": 1},
                )

            async def decide(approval_id, key, decision, revision, auth=review_auth, **terms):
                return await client.post(
                    f"/hospital/archive-watermark-exemptions/{approval_id}/decisions",
                    headers=auth | {"Idempotency-Key": key},
                    json=dict(decision=decision, revision=revision, reason="核对用途", **terms),
                )

            person = (await client.get(requests + "/reviewers", headers=request_auth)).json()["data"]["items"]
            assert [item["id"] for item in person] == [reviewer.id]
            assert (await apply("denied", auth=outsider_auth)).status_code == 404
            assert (await apply("self", assignee=requester.id)).status_code == 403
            asserted = await apply("application")
            assert asserted.status_code == 200, asserted.text
            application = asserted.json()["data"]
            approval_id = application["id"]
            assert (await apply("application")).json()["data"] == application
            assert (await apply("application", purpose="其他用途")).status_code == 409
            assert not (await client.get(inbox, headers=peer_auth)).json()["data"]
            assert (await client.get(inbox, headers=review_auth)).json()["data"][0]["id"] == approval_id
            assert (await client.get(notices, headers=review_auth)).json()["data"][0]["kind"] == "watermark_requested"
            assert (await decide(approval_id, "approve", "approve", 0, auth=peer_auth)).status_code == 404
            assert (await decide(approval_id, "over", "approve", 0, uses=2)).status_code == 422
            approved = (await decide(approval_id, "approval", "approve", 0)).json()["data"]
            assert approved["status"] == "approved" and approved["remaining"] == 1
            assert (await decide(approval_id, "approval", "approve", 0)).json()["data"] == approved
            assert (await decide(approval_id, "approval", "approve", 0, hours=1)).status_code == 409
            assert (await client.get(notices, headers=request_auth)).json()["data"][0]["kind"] == "watermark_approved"

            body = {"approval_id": approval_id, "purpose": application["purpose"]}

            async def claim(key, *, url=downloads, auth=request_auth, data=body):
                return await client.post(url, headers=auth | {"Idempotency-Key": key}, json=data)

            assert (await client.post(downloads, headers=request_auth, json=body)).status_code == 422
            assert (await claim("other", auth=peer_auth)).status_code == 404
            assert (await claim("other", url=resource2 + "/downloads")).status_code == 404
            assert (await claim("different", data=dict(body, purpose="其他途径"))).status_code == 409
            storage.corrupt_key = original_key
            assert (await claim("claim-1")).status_code == 409
            storage.corrupt_key = None
            if database:
                response, replay = await asyncio.gather(claim("claim-1"), claim("claim-1"))
                if response.headers["content-type"].startswith("application/json"):
                    response, replay = replay, response
            else:
                response, replay = await claim("claim-1"), await claim("claim-1")
            assert response.status_code == 200 and response.content == raw and "location" not in response.headers
            assert response.headers["content-disposition"].startswith("attachment")
            receipt = replay.json()["data"]
            assert receipt["trace"] == response.headers["x-archive-trace"] and receipt["remaining"] == 0
            assert (await claim("claim-2")).status_code == 409

            async with sessions.begin() as db:
                assert await db.scalar(select(func.count(ArchiveExemptionClaim.id))) == 1
                stored = await storage.read(original_key, limit=len(raw))
                assert stored.content == raw
                audit = await db.scalar(select(Audit).where(Audit.action == "archive:download", Audit.target_id == version["resource_id"]))
                assert audit.details["mode"] == "exempt" and audit.details["trace"] == receipt["trace"]

            concurrent = (await apply("concurrent")).json()["data"]
            assert (await decide(concurrent["id"], "concurrent-approve", "approve", 0)).status_code == 200
            other_body = dict(body, approval_id=concurrent["id"])
            if database:
                first, second = await asyncio.gather(claim("key-a", data=other_body), claim("key-b", data=other_body))
            else:
                first = await claim("key-a", data=other_body)
                second = await claim("key-b", data=other_body)
            assert sorted([first.status_code, second.status_code]) == [200, 409]

            expired = (await apply("expires")).json()["data"]
            assert (await decide(expired["id"], "exp-ok", "approve", 0)).status_code == 200
            async with sessions.begin() as db:
                await db.execute(update(ArchiveExemption).where(ArchiveExemption.id == expired["id"]).values(expires_at=utcnow() - timedelta(seconds=1)))
            assert (await claim("expired", data=dict(body, approval_id=expired["id"]))).status_code == 409
            revoked = (await apply("revokes")).json()["data"]
            assert (await decide(revoked["id"], "rev-approve", "approve", 0)).status_code == 200
            assert (await decide(revoked["id"], "revoke", "revoke", 1)).json()["data"]["status"] == "revoked"
            assert (await claim("revoked", data=dict(body, approval_id=revoked["id"]))).status_code == 409

            # The uploader still gets a new recipient watermark for each default delivery.
            marks = [await client.post(downloads, headers=request_auth, json={"purpose": application["purpose"]}) for _ in range(2)]
            assert all(response.status_code == 200 and response.content != raw for response in marks)
            assert marks[0].headers["x-archive-trace"] != marks[1].headers["x-archive-trace"]
            assert PdfReader(BytesIO(marks[0].content)).metadata["/ArchiveTrace"] == marks[0].headers["x-archive-trace"]

            pending = (await apply("void-application")).json()["data"]
            void_path = f"/hospital/archive-versions/{version['id']}/void"
            assert (await client.post(void_path, headers=request_auth, json={"revision": 0, "reason": "测试作废"})).status_code == 200
            assert (await claim("claim-1")).status_code == 404
            assert (await decide(pending["id"], "approve", "approve", 0)).status_code == 404
            assert all(not item["title"] for item in (await client.get(notices, headers=review_auth)).json()["data"])
            async with sessions.begin() as db:
                assert (await db.get(ArchiveExemption, pending["id"])).status == "invalidated"
    finally:
        await engine.dispose()
