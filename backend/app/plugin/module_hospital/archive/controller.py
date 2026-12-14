from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, PositiveInt, ValidationError
from sqlalchemy import select

from app.common.response import SuccessResponse
from app.config.setting import settings
from app.core import dependencies

from ..access import CUSTODY
from ..controller import Offset, Service
from ..model import Resource
from ..operations.telemetry import observe
from ..service import public
from .custody import ArchiveCustodyService
from .custody_schema import CustodyAction, CustodyInput
from .disposition import ArchiveDispositionService
from .disposition_schema import DispositionAction, DispositionExport, DispositionInput
from .evidence import EvidenceInput, EvidenceReview, EvidenceService
from .exemptions import ArchiveExemptionService
from .extraction import ArchiveExtractionService
from .extraction_schema import MAX_REVIEW_BODY, OFFICE_TYPES, ExtractionInput, ProofreadInput
from .files import DOWNLOAD, MEDIA_EXTENSIONS, PREVIEW, ArchiveFileService, upload_status
from .model import ArchiveCategory, ArchiveDirectory
from .scan import MAX_PAGES, MAX_SCAN_BYTES, ArchiveScanService, ScanInput, scan_status
from .schema import AppendVersionInput, ArchiveVersionInput, CatalogInput, DirectoryInput, UploadInput
from .search import ArchiveSearchService
from .search_schema import ArchiveSearchInput
from .service import ArchiveService
from .storage import S3Storage, StorageAdapter
from .watermark import ArchiveWatermarkService
from .watermark_schema import ArchiveDownloadInput, ExemptionDecisionInput, ExemptionInput
from .work_items import ArchiveWorkService, Responsibility, WorkAction, WorkKind, WorkState
from .workflow import ArchiveWorkflowService
from .workflow_schema import ApprovalDecision, SubmitApproval, WorkflowReason

ArchiveRouter = APIRouter(tags=["医院档案元数据"])


def archive_service(foundation: Service) -> ArchiveService:
    return ArchiveService(foundation.db, foundation.tenant_id, foundation.user_id)


ArchiveAccess = Annotated[ArchiveService, Depends(archive_service)]


def archive_search_service(foundation: Service) -> ArchiveSearchService:
    return ArchiveSearchService(foundation.db, foundation.tenant_id, foundation.user_id)


ArchiveSearch = Annotated[ArchiveSearchService, Depends(archive_search_service)]
RequestKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$")]
UploadToken = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]


def archive_storage() -> StorageAdapter:
    return S3Storage()


def file_service(foundation: Service, storage: Annotated[StorageAdapter, Depends(archive_storage)]) -> ArchiveFileService:
    return ArchiveFileService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


ArchiveFiles = Annotated[ArchiveFileService, Depends(file_service)]


def scan_service(foundation: Service, storage: Annotated[StorageAdapter, Depends(archive_storage)]) -> ArchiveScanService:
    return ArchiveScanService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


ArchiveScans = Annotated[ArchiveScanService, Depends(scan_service)]


def extraction_service(foundation: Service, storage: Annotated[StorageAdapter, Depends(archive_storage)]) -> ArchiveExtractionService:
    return ArchiveExtractionService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


ArchiveExtractions = Annotated[ArchiveExtractionService, Depends(extraction_service)]


def workflow_service(foundation: Service, storage: Annotated[StorageAdapter, Depends(archive_storage)]) -> ArchiveWorkflowService:
    return ArchiveWorkflowService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


ArchiveWorkflow = Annotated[ArchiveWorkflowService, Depends(workflow_service)]
Storage = Annotated[StorageAdapter, Depends(archive_storage)]


def custody_service(foundation: Service, storage: Storage) -> ArchiveCustodyService:
    return ArchiveCustodyService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


Custody = Annotated[ArchiveCustodyService, Depends(custody_service)]


def disposition_service(foundation: Service, storage: Storage) -> ArchiveDispositionService:
    return ArchiveDispositionService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


Disposition = Annotated[ArchiveDispositionService, Depends(disposition_service)]


def evidence_service(foundation: Service, storage: Storage) -> EvidenceService:
    return EvidenceService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


def work_service(foundation: Service, storage: Storage) -> ArchiveWorkService:
    return ArchiveWorkService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


Evidence = Annotated[EvidenceService, Depends(evidence_service)]
WorkItems = Annotated[ArchiveWorkService, Depends(work_service)]


def exemption_service(foundation: Service, storage: Storage) -> ArchiveExemptionService:
    return ArchiveExemptionService(foundation.db, foundation.tenant_id, foundation.user_id, storage)


Exemptions = Annotated[ArchiveExemptionService, Depends(exemption_service)]


def private_result(data) -> SuccessResponse:
    response = SuccessResponse(data=data)
    response.headers["Cache-Control"] = "private, no-store"
    return response


async def private_payload[PrivateInput: BaseModel](request: Request, schema: type[PrivateInput], limit: int) -> PrivateInput:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise HTTPException(413, "请求内容超过大小限制")
        body.extend(chunk)
    # The shared validation handler logs invalid request bodies.
    try:
        return schema.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(422, "请求内容格式无效或超过限制") from exc


@ArchiveRouter.get("/archive-custody")
async def custody_queue(service: Custody, mode: Literal["work", "reviews"] = "work", offset: Offset = 0):
    return private_result(await service.queue(mode, offset))


@ArchiveRouter.get("/archive-versions/{version_id}/custody")
async def archive_custody(version_id: PositiveInt, service: Custody, offset: Offset = 0, record_id: PositiveInt | None = None):
    return private_result(await service.list_version(version_id, offset, record_id))


@ArchiveRouter.get("/archive-versions/{version_id}/custody/reviewers")
async def custody_reviewers(version_id: PositiveInt, service: Custody, after: Offset = 0, keyword: Annotated[str, Query(max_length=64)] = ""):
    return private_result(await service.reviewers(version_id, after, keyword.strip()))


@ArchiveRouter.post("/archive-versions/{version_id}/custody")
async def create_custody(version_id: PositiveInt, request: Request, key: RequestKey, service: Custody):
    return private_result(await service.create(version_id, await private_payload(request, CustodyInput, 4096), key))


@ArchiveRouter.post("/archive-custody/{record_id}/actions")
async def act_on_custody(record_id: PositiveInt, request: Request, service: Custody):
    return private_result(await service.act(record_id, await private_payload(request, CustodyAction, 4096)))


@ArchiveRouter.get("/archive-dispositions")
async def list_dispositions(service: Disposition, mode: Literal["due", "open", "closed"] = "due", offset: Offset = 0, version_id: PositiveInt | None = None):
    return private_result(await service.list_items(mode, offset, version_id))


@ArchiveRouter.post("/archive-dispositions/manifest")
async def disposition_manifest(service: Disposition, request: Request, mode: Literal["due", "open", "closed"] = "due", offset: Offset = 0, version_id: PositiveInt | None = None):
    data = await private_payload(request, DispositionExport, 4096)
    content = await service.manifest(mode, offset, version_id, data.purpose)
    return Response(content, media_type="text/csv", headers={
        "Cache-Control": "private, no-store", "Content-Disposition": f'attachment; filename="archive-disposition-{mode}.csv"',
    })


@ArchiveRouter.get("/archive-versions/{version_id}/disposition")
async def disposition_details(version_id: PositiveInt, service: Disposition):
    return private_result(await service.details(version_id))


@ArchiveRouter.get("/archive-versions/{version_id}/disposition/reviewers")
async def disposition_reviewers(version_id: PositiveInt, service: Disposition, after: Offset = 0, keyword: Annotated[str, Query(max_length=64)] = ""):
    return private_result(await service.reviewers(version_id, after, keyword.strip()))


@ArchiveRouter.post("/archive-versions/{version_id}/disposition")
async def submit_disposition(version_id: PositiveInt, request: Request, key: RequestKey, service: Disposition):
    return private_result(await service.submit(version_id, await private_payload(request, DispositionInput, 4096), key))


@ArchiveRouter.post("/archive-dispositions/{record_id}/actions")
async def act_on_disposition(record_id: PositiveInt, request: Request, service: Disposition):
    return private_result(await service.act(record_id, await private_payload(request, DispositionAction, 4096)))


@ArchiveRouter.get("/evidence-references")
async def evidence_references(
    service: Evidence,
    target_kind: Literal["archive"],
    target_id: PositiveInt,
    target_revision: Annotated[int | None, Query(ge=0)] = None,
    offset: Offset = 0,
):
    return private_result(await service.references(target_id, target_revision, offset))


@ArchiveRouter.post(
    "/evidence-references",
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": EvidenceInput.model_json_schema()}}}},
)
async def create_evidence_reference(request: Request, key: RequestKey, service: Evidence):
    data = await private_payload(request, EvidenceInput, 4096)
    return private_result(await service.create_reference(data, key))


@ArchiveRouter.get("/evidence-references/{evidence_id}")
async def get_evidence_reference(evidence_id: PositiveInt, service: Evidence):
    return private_result(await service.evidence(evidence_id))


@ArchiveRouter.post("/evidence-references/{evidence_id}/confirm")
async def review_evidence_reference(evidence_id: PositiveInt, data: EvidenceReview, service: Evidence):
    return private_result(await service.review_reference(evidence_id, data))


@ArchiveRouter.get("/work-items")
async def work_items(service: WorkItems, offset: Offset = 0, responsibility: Responsibility = "assigned", status: WorkState = "active", kind: WorkKind = "all"):
    return private_result(await service.work_items(offset, responsibility, status, kind))


@ArchiveRouter.post(
    "/work-items/{work_item_id}/actions",
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": WorkAction.model_json_schema()}}}},
)
async def act_on_work_item(work_item_id: PositiveInt, request: Request, service: WorkItems):
    return private_result(await service.act(work_item_id, await private_payload(request, WorkAction, 4096)))


@ArchiveRouter.get("/archives")
async def archives(service: ArchiveAccess, offset: Offset = 0):
    return SuccessResponse(data=await service.list_intake(offset))


@ArchiveRouter.post(
    "/archives/search",
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": ArchiveSearchInput.model_json_schema()}}}},
)
async def search_archives(request: Request, service: ArchiveSearch):
    data = await private_payload(request, ArchiveSearchInput, 4096)
    with observe("archive_search"):
        return private_result(await service.search(data))


@ArchiveRouter.get("/archives/search/options")
async def archive_search_options(service: ArchiveSearch):
    return private_result(await service.options())


@ArchiveRouter.get("/archive-knowledge-chunks/{chunk_key}")
async def get_archive_chunk(chunk_key: Annotated[str, Path(pattern=r"^[a-f0-9]{40}$")], service: ArchiveSearch):
    return private_result(await service.chunk(chunk_key))


@ArchiveRouter.get("/archive-versions/{version_id}/index")
async def archive_index_status(version_id: PositiveInt, service: ArchiveSearch):
    return private_result(await service.status(version_id))


@ArchiveRouter.post("/archive-versions/{version_id}/index/rebuild")
async def rebuild_archive_index(version_id: PositiveInt, service: ArchiveSearch):
    return private_result(await service.rebuild(version_id))


@ArchiveRouter.get("/archives/intake-options")
async def intake_options(service: ArchiveAccess):
    options = await service.intake_options()
    can_dispose = any(grant.effect == "allow" for grant in await service.grants(CUSTODY))
    can_export_disposition = can_dispose and any(grant.effect == "allow" for grant in await service.grants("archive:export"))
    return SuccessResponse(data=dict(options, can_dispose=can_dispose, can_export_disposition=can_export_disposition,
                                     max_file_bytes=settings.MAX_FILE_SIZE, max_scan_bytes=MAX_SCAN_BYTES, max_scan_pages=MAX_PAGES))


@ArchiveRouter.get("/archives/approval-inbox")
async def archive_approval_inbox(service: ArchiveWorkflow, offset: Offset = 0):
    return private_result(await service.inbox(offset))


@ArchiveRouter.get("/notifications")
@ArchiveRouter.get("/archive-notifications")
async def archive_notices(service: ArchiveWorkflow, offset: Offset = 0, unread: bool = False):
    return private_result(await service.notices(offset, unread))


@ArchiveRouter.get("/notifications/{notice_id}")
async def notice_detail(notice_id: PositiveInt, service: ArchiveWorkflow):
    return private_result(await service.notice(notice_id))


@ArchiveRouter.post("/notifications/{notice_id}/read")
@ArchiveRouter.post("/archive-notifications/{notice_id}/read")
async def read_archive_notice(notice_id: PositiveInt, service: ArchiveWorkflow):
    return private_result(await service.mark_notice_read(notice_id))


@ArchiveRouter.get("/archives/directories")
async def directories(service: ArchiveAccess, offset: Offset = 0):
    return SuccessResponse(data=await service.catalog(ArchiveDirectory, offset))


@ArchiveRouter.post("/archives/directories")
async def create_directory(data: DirectoryInput, service: ArchiveAccess):
    return SuccessResponse(data={"id": await service.create_catalog(ArchiveDirectory, data)})


@ArchiveRouter.get("/archives/categories")
async def categories(service: ArchiveAccess, offset: Offset = 0):
    return SuccessResponse(data=await service.catalog(ArchiveCategory, offset))


@ArchiveRouter.post("/archives/categories")
async def create_category(data: CatalogInput, service: ArchiveAccess):
    return SuccessResponse(data={"id": await service.create_catalog(ArchiveCategory, data)})


@ArchiveRouter.post("/archives")
async def create_archive(data: ArchiveVersionInput, key: RequestKey, service: ArchiveAccess):
    version = await service.create_version(data, key)
    return SuccessResponse(data=public(version, "id", "archive_id", "version_no", "resource_id"))


@ArchiveRouter.get("/archives/{archive_id}/versions")
async def versions(archive_id: PositiveInt, service: ArchiveAccess, offset: Offset = 0):
    return SuccessResponse(data=await service.versions(archive_id, offset))


@ArchiveRouter.post("/archives/{archive_id}/versions")
async def create_version(archive_id: PositiveInt, data: AppendVersionInput, key: RequestKey, service: ArchiveAccess):
    version = await service.create_version(data, key, archive_id=archive_id)
    return SuccessResponse(data=public(version, "id", "archive_id", "version_no", "resource_id"))


@ArchiveRouter.get("/archive-versions/{version_id}")
async def version(version_id: PositiveInt, service: ArchiveAccess):
    data = await service.version(version_id)
    resource_id = data["resource_id"]
    can_edit = await service.authorize("archive:edit", resource_id)
    can_append = can_edit or (
        data["state"] == "frozen" and await service.db.scalar(select(Resource.id).where(
            Resource.id == resource_id, await service.scope_query("archive:edit", include_archived_base=True),
        )) is not None
    )
    return private_result(dict(
        data, can_proofread=can_edit or await service.can_read_workflow_extraction(version_id, resource_id), can_append=can_append,
        can_preview=await service.authorize(PREVIEW, resource_id), can_download=await service.authorize(DOWNLOAD, resource_id),
        can_dispose=await service.authorize(CUSTODY, resource_id),
    ))


@ArchiveRouter.get("/archive-versions/{version_id}/workflow")
async def workflow_status(version_id: PositiveInt, service: ArchiveWorkflow, approval_id: PositiveInt | None = None):
    return private_result(await service.status(version_id, approval_id))


@ArchiveRouter.get("/archive-versions/{version_id}/approvals")
async def workflow_history(version_id: PositiveInt, service: ArchiveWorkflow, offset: Offset = 0):
    return private_result(await service.approval_history(version_id, offset))


@ArchiveRouter.get("/archive-versions/{version_id}/reviewers")
async def workflow_reviewers(version_id: PositiveInt, service: ArchiveWorkflow, after: Offset = 0, keyword: Annotated[str, Query(max_length=64)] = "", role: Literal["reviewer", "collaborator"] = "reviewer"):
    return private_result(await service.reviewers(version_id, after, keyword.strip(), role))


@ArchiveRouter.post("/archive-versions/{version_id}/submit")
async def submit_archive_approval(version_id: PositiveInt, data: SubmitApproval, service: ArchiveWorkflow):
    return private_result(await service.submit(version_id, data))


@ArchiveRouter.post("/archive-approvals/{approval_id}/decisions")
async def decide_archive_approval(approval_id: PositiveInt, data: ApprovalDecision, service: ArchiveWorkflow):
    return private_result(await service.decide(approval_id, data))


@ArchiveRouter.post("/archive-versions/{version_id}/{action}")
async def transition_archive(version_id: PositiveInt, action: Literal["publish", "archive", "void"], data: WorkflowReason, service: ArchiveWorkflow):
    return private_result(await service.transition(version_id, action, data))


@ArchiveRouter.post("/resources/{resource_id}/uploads")
async def begin_upload(resource_id: PositiveInt, data: UploadInput, key: RequestKey, service: ArchiveFiles):
    return SuccessResponse(data=upload_status(await service.begin_upload(resource_id, data, key)))


@ArchiveRouter.put(
    "/resources/{resource_id}/uploads/{upload_id}/content",
    openapi_extra={"requestBody": {"required": True, "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def put_upload(resource_id: PositiveInt, upload_id: UploadToken, request: Request, service: ArchiveFiles):
    await service.put_upload(resource_id, upload_id, request.stream())
    return SuccessResponse()


@ArchiveRouter.post("/resources/{resource_id}/uploads/{upload_id}/confirm")
async def confirm_upload(resource_id: PositiveInt, upload_id: UploadToken, service: ArchiveFiles):
    return SuccessResponse(data=await service.confirm_upload(resource_id, upload_id))


@ArchiveRouter.post("/resources/{resource_id}/scans")
async def begin_scan(resource_id: PositiveInt, data: ScanInput, key: RequestKey, service: ArchiveScans):
    return private_result(scan_status(await service.begin_scan(resource_id, data, key)))


@ArchiveRouter.get("/resources/{resource_id}/scans/{upload_id}")
async def scan_progress(resource_id: PositiveInt, upload_id: UploadToken, service: ArchiveScans):
    return private_result(await service.progress(resource_id, upload_id))


@ArchiveRouter.put("/resources/{resource_id}/scans/{upload_id}/pages/{position}/parts/{part}")
async def put_scan_part(resource_id: PositiveInt, upload_id: UploadToken, position: PositiveInt, part: PositiveInt, request: Request, service: ArchiveScans):
    await service.put_page(resource_id, upload_id, position, request.stream(), part=part)
    return SuccessResponse()


@ArchiveRouter.put("/resources/{resource_id}/scans/{upload_id}/pages/{position}")
async def put_scan_page(resource_id: PositiveInt, upload_id: UploadToken, position: PositiveInt, request: Request, service: ArchiveScans):
    await service.put_page(resource_id, upload_id, position, request.stream())
    return SuccessResponse()


@ArchiveRouter.post("/resources/{resource_id}/scans/{upload_id}/confirm")
async def confirm_scan(resource_id: PositiveInt, upload_id: UploadToken, service: ArchiveScans):
    return SuccessResponse(data=await service.confirm_scan(resource_id, upload_id))


@ArchiveRouter.get("/resources/{resource_id}/extraction")
async def extraction_status(resource_id: PositiveInt, service: ArchiveExtractions):
    return private_result(await service.status(resource_id))


@ArchiveRouter.post("/resources/{resource_id}/extraction")
async def start_extraction(resource_id: PositiveInt, data: ExtractionInput, service: ArchiveExtractions):
    return private_result(await service.start(resource_id, data))


@ArchiveRouter.get("/resources/{resource_id}/extraction/pages/{page_number}")
async def extraction_page(resource_id: PositiveInt, page_number: PositiveInt, service: ArchiveExtractions, revision: PositiveInt | None = None):
    return private_result(await service.page(resource_id, page_number, revision))


@ArchiveRouter.put(
    "/resources/{resource_id}/extraction/pages/{page_number}",
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": ProofreadInput.model_json_schema()}}}},
)
async def proofread_page(resource_id: PositiveInt, page_number: PositiveInt, request: Request, service: ArchiveExtractions):
    await service.context(resource_id)
    data = await private_payload(request, ProofreadInput, MAX_REVIEW_BODY)
    return private_result(await service.save_page(resource_id, page_number, data))


ORIGINAL_EXTENSIONS = dict(MEDIA_EXTENSIONS, **{media: suffix[1:] for media, suffix in OFFICE_TYPES.items()})
ORIGINAL_EXTENSIONS.update({"image/webp": "webp", "text/plain": "txt", "application/msword": "doc",
    "application/vnd.ms-excel": "xls", "application/vnd.ms-powerpoint": "ppt"})


def file_response(resource_id: int, content: bytes, media_type: str, *, inline: bool, trace: str, original: bool = False) -> Response:
    disposition = "inline" if inline else "attachment"
    extension = (ORIGINAL_EXTENSIONS if original else MEDIA_EXTENSIONS).get(media_type, "bin")
    return Response(
        content,
        media_type=media_type if extension != "bin" else "application/octet-stream",
        headers={
            "Content-Disposition": f'{disposition}; filename="archive-{resource_id}.{extension}"',
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "sandbox",
            "X-Content-Type-Options": "nosniff",
            "X-Archive-Trace": trace,
        },
    )


async def watermarked_delivery(foundation, storage, resource_id, action, *, purpose=None):
    async with dependencies.async_db_session() as db, db.begin():
        service = ArchiveWatermarkService(db, foundation.tenant_id, foundation.user_id, storage)
        return await service.deliver_watermarked(resource_id, action, purpose=purpose)


@ArchiveRouter.get("/resources/{resource_id}/preview", response_class=Response)
async def preview(resource_id: PositiveInt, foundation: Service, storage: Storage):
    content, media_type, trace = await watermarked_delivery(foundation, storage, resource_id, PREVIEW)
    return file_response(resource_id, content, media_type, inline=True, trace=trace)


@ArchiveRouter.post("/resources/{resource_id}/downloads", response_class=Response)
async def download(
    resource_id: PositiveInt, data: ArchiveDownloadInput, foundation: Service, storage: Storage,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$")] = None,
):
    if data.approval_id is None:
        content, media_type, trace = await watermarked_delivery(foundation, storage, resource_id, DOWNLOAD, purpose=data.purpose)
        return file_response(resource_id, content, media_type, inline=False, trace=trace)
    if key is None:
        raise HTTPException(422, "领取原件必须提供 Idempotency-Key")
    # Commit the debit and its receipt before starting to send an original to the client.
    async with dependencies.async_db_session() as db, db.begin():
        exemptions = ArchiveExemptionService(db, foundation.tenant_id, foundation.user_id, storage)
        receipt, content, media_type = await exemptions.claim(resource_id, data.approval_id, data.purpose, key)
    if content is None:
        return private_result(receipt)
    return file_response(resource_id, content, media_type, inline=False, trace=receipt["trace"], original=True)


@ArchiveRouter.get("/resources/{resource_id}/watermark-exemptions")
async def watermark_requests(resource_id: PositiveInt, service: Exemptions, offset: Offset = 0, exemption_id: PositiveInt | None = None):
    return private_result(await service.requests(resource_id, offset, exemption_id))


@ArchiveRouter.get("/resources/{resource_id}/watermark-exemptions/reviewers")
async def watermark_reviewers(resource_id: PositiveInt, service: Exemptions, after: Offset = 0, keyword: Annotated[str, Query(max_length=64)] = ""):
    return private_result(await service.reviewers(resource_id, after, keyword.strip()))


@ArchiveRouter.post("/resources/{resource_id}/watermark-exemptions")
async def submit_watermark_request(resource_id: PositiveInt, data: ExemptionInput, key: RequestKey, service: Exemptions):
    return private_result(await service.submit(resource_id, data, key))


@ArchiveRouter.get("/archive-watermark-exemptions/inbox")
async def watermark_inbox(service: Exemptions, offset: Offset = 0, exemption_id: PositiveInt | None = None):
    return private_result(await service.inbox(offset, exemption_id))


@ArchiveRouter.post("/archive-watermark-exemptions/{exemption_id}/decisions")
async def watermark_decision(exemption_id: PositiveInt, data: ExemptionDecisionInput, key: RequestKey, service: Exemptions):
    return private_result(await service.decide(exemption_id, data, key))
