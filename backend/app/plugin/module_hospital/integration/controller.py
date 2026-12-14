import json
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, PositiveInt
from starlette.concurrency import run_in_threadpool

from app.config.setting import settings
from app.core import dependencies

from ..access import COLLECTOR_RUN, INVENTORY_EDIT, QUALITY_FINDINGS, QUALITY_RUN, SUBMISSION_OPERATE, SUBMISSION_REVIEW, utcnow
from ..archive.controller import RequestKey, private_payload, private_result
from ..controller import Offset, Service
from .collection_watermark import CollectionBatchInput, CollectionReplayInput, CollectionStreamInput, WatermarkLedger
from .collector_adapter import CollectionInput, CollectorError, SeaTunnelCollector, load_config
from .collector_service import CollectionExecution, CollectorRuns
from .quality_adapter import GXCoreAdapter, QualityError, QualityInput, load_profiles
from .quality_rules import PublishInput, QualityRuleRegistry, RuleSetInput
from .quality_service import QualityExecution, QualityRuns
from .quality_service import describe as describe_quality
from .read_authorization import ReadAuthorizationService
from .schema import AccessReference, InventoryAction, InventoryInput, Kind, ReadAuthorizationAction, ReadAuthorizationInput, Status
from .service import IntegrationInventoryService
from .standard_attribution import AttributionDecision, AttributionInput, StandardAttributions
from .standard_codesets import CodeSetVersionInput, CodeValue, StandardCodeSets
from .standard_codesets import describe as describe_code_set
from .standard_datasets import DatasetInput, DatasetVersionInput, StandardDatasets, require_standard_view
from .standard_effective import EffectiveInput, PinInput, StandardEffective, utc_naive
from .standard_governance import GovernanceInput, StandardGovernance
from .standard_governance import Kind as GovernanceKind
from .standard_history import ReplayInput, StandardHistory
from .standard_impact import StandardImpact
from .standard_mapping import MappingInput, PreviewInput, StandardMappings
from .standard_matching import MAX_DETAILS, MatchInput, MatchKind, StandardMatching
from .standard_metric_check import MetricCheckInput, WarehouseMetricCheck
from .standard_metric_examples import metric_examples
from .standard_release import ReleaseInput, StandardReleases
from .standard_release_review import ReviewInput, StandardReleaseReviews
from .standard_release_review import Status as ReleaseStatus
from .standard_remediation import DispatchRemediation, LinkOccurrence, RemediationAction, StandardRemediations
from .standard_submission import MAX_PACKAGE, MAX_RECEIPT, AmendmentInput, DownloadSubmission, ReceiptInput, StandardSubmissions, SubmissionAction, SubmissionInput
from .standard_trial import StandardTrials, TrialInput
from .standard_warehouse import LoadWarehouse, PrepareWarehouse, StandardWarehouse

InventoryRouter = APIRouter(prefix="/integration/inventory", tags=["医院接入摸底"])
ReadAuthorizationRouter = APIRouter(prefix="/integration/read-authorizations", tags=["医院数据采集只读授权"])
CollectorRouter = APIRouter(prefix="/integration/collector-runs", tags=["医院采集适配器"])
WatermarkRouter = APIRouter(prefix="/integration/collection-streams", tags=["医院采集批次与水位"])
QualityRouter = APIRouter(prefix="/integration/quality", tags=["医院批次质控"])
INVENTORY_BODY_LIMIT = 384 * 1024


def inventory_service(service: Service) -> IntegrationInventoryService:
    return IntegrationInventoryService(service.db, service.tenant_id, service.user_id)


Inventory = Annotated[IntegrationInventoryService, Depends(inventory_service)]


@InventoryRouter.get("/options")
async def options(service: Inventory):
    return private_result(await service.options())


@InventoryRouter.get("/readiness")
async def readiness(service: Inventory):
    return private_result(await service.readiness())


@InventoryRouter.get("/departments")
async def departments(service: Inventory):
    return private_result(await service.departments())


@InventoryRouter.get("/owners")
async def owners(service: Inventory, keyword: Annotated[str, Query(max_length=64)] = "", offset: Offset = 0):
    return private_result(await service.owners(keyword.strip(), offset))


@InventoryRouter.get("")
async def list_records(
    kind: Kind, service: Inventory, group: Annotated[str | None, Query(max_length=32)] = None,
    status: Status | None = None, offset: Offset = 0,
):
    return private_result(await service.list_entries(kind, group, status, offset))


@InventoryRouter.post("")
async def add_record(request: Request, service: Inventory):
    data = await private_payload(request, InventoryInput, INVENTORY_BODY_LIMIT)
    return private_result(await service.save(data))


@InventoryRouter.post("/reference-sample")
async def register_reference_sample(service: Inventory):
    return private_result(await service.register_sample())


@InventoryRouter.get("/{record_id}")
async def record(record_id: PositiveInt, service: Inventory):
    return private_result(await service.detail(record_id))


@InventoryRouter.put("/{record_id}")
async def edit_record(record_id: PositiveInt, request: Request, service: Inventory):
    data = await private_payload(request, InventoryInput, INVENTORY_BODY_LIMIT)
    return private_result(await service.save(data, record_id))


@InventoryRouter.post("/{record_id}/actions")
async def act_record(record_id: PositiveInt, request: Request, service: Inventory):
    data = await private_payload(request, InventoryAction, 4096)
    return private_result(await service.act(record_id, data))


def read_authorization_service(service: Service) -> ReadAuthorizationService:
    return ReadAuthorizationService(service.db, service.tenant_id, service.user_id)


ReadAuthorization = Annotated[ReadAuthorizationService, Depends(read_authorization_service)]


@ReadAuthorizationRouter.get("/options")
async def read_authorization_options(service: ReadAuthorization):
    return private_result(await service.options())


@ReadAuthorizationRouter.get("/sources")
async def read_authorization_sources(
    service: ReadAuthorization, keyword: Annotated[str, Query(max_length=120)] = "", offset: Offset = 0,
):
    return private_result(await service.sources(keyword.strip(), offset))


@ReadAuthorizationRouter.get("")
async def list_read_authorizations(service: ReadAuthorization, offset: Offset = 0):
    return private_result(await service.list(offset))


@ReadAuthorizationRouter.post("")
async def submit_read_authorization(request: Request, service: ReadAuthorization):
    data = await private_payload(request, ReadAuthorizationInput, 64 * 1024)
    return private_result(await service.submit(data))


@ReadAuthorizationRouter.post("/{grant_id}/actions")
async def act_read_authorization(grant_id: PositiveInt, request: Request, service: ReadAuthorization):
    data = await private_payload(request, ReadAuthorizationAction, 4096)
    return private_result(await service.act(grant_id, data))


async def collection_execution(service: Service) -> CollectionExecution:
    await service.require(COLLECTOR_RUN)
    try:
        config = load_config(settings.HOSPITAL_COLLECTOR_CONFIG_FILE)
    except CollectorError:
        raise HTTPException(503, "采集引擎配置不可用") from None
    return CollectionExecution(dependencies.async_db_session, service.tenant_id, service.user_id, SeaTunnelCollector(config), config)


Execution = Annotated[CollectionExecution, Depends(collection_execution)]


@CollectorRouter.get("")
async def list_collector_runs(service: Service, offset: Offset = 0):
    return private_result(await CollectorRuns(service.db, service.tenant_id, service.user_id).list(offset))


@CollectorRouter.post("")
async def submit_collector_run(request: Request, execution: Execution):
    data = await private_payload(request, CollectionInput, 32 * 1024)
    return private_result(await execution.submit(data))


@CollectorRouter.get("/{run_id}")
async def collector_run_status(run_id: PositiveInt, service: Service):
    return private_result(await CollectorRuns(service.db, service.tenant_id, service.user_id).detail(run_id))


@CollectorRouter.post("/{run_id}/sync")
async def sync_collector_run(run_id: PositiveInt, execution: Execution):
    return private_result(await execution.reconcile(run_id))


@CollectorRouter.post("/{run_id}/cancel")
async def cancel_collector_run(run_id: PositiveInt, execution: Execution):
    return private_result(await execution.reconcile(run_id, cancel=True))


@CollectorRouter.get("/{run_id}/result")
async def collector_run_result(run_id: PositiveInt, service: Service):
    return private_result(await CollectorRuns(service.db, service.tenant_id, service.user_id).detail(run_id, result=True))


def watermark_ledger(service: Service) -> WatermarkLedger:
    return WatermarkLedger(service.db, service.tenant_id, service.user_id)


Watermarks = Annotated[WatermarkLedger, Depends(watermark_ledger)]


@WatermarkRouter.get("")
async def list_collection_streams(ledger: Watermarks, offset: Offset = 0):
    return private_result(await ledger.list(offset))


@WatermarkRouter.post("")
async def initialize_collection_stream(request: Request, execution: Execution):
    data = await private_payload(request, CollectionStreamInput, 32 * 1024)
    return private_result(await execution.initialize_stream(data))


@WatermarkRouter.get("/{stream_id}")
async def collection_stream_detail(stream_id: PositiveInt, ledger: Watermarks):
    return private_result(await ledger.detail(stream_id))


@WatermarkRouter.get("/{stream_id}/batches")
async def list_collection_batches(stream_id: PositiveInt, ledger: Watermarks, offset: Offset = 0):
    return private_result(await ledger.list_batches(stream_id, offset))


@WatermarkRouter.post("/{stream_id}/batches")
async def submit_collection_batch(stream_id: PositiveInt, request: Request, execution: Execution):
    data = await private_payload(request, CollectionBatchInput, 4096)
    return private_result(await execution.submit_batch(stream_id, data))


@WatermarkRouter.get("/{stream_id}/batches/{batch_id}")
async def collection_batch_detail(stream_id: PositiveInt, batch_id: PositiveInt, ledger: Watermarks):
    return private_result(await ledger.batch_detail(stream_id, batch_id))


@WatermarkRouter.post("/{stream_id}/batches/{batch_id}/replays")
async def submit_collection_replay(stream_id: PositiveInt, batch_id: PositiveInt, request: Request, execution: Execution):
    data = await private_payload(request, CollectionReplayInput, 4096)
    return private_result(await execution.submit_replay(stream_id, batch_id, data))


@WatermarkRouter.post("/{stream_id}/batches/{batch_id}/reconcile")
async def reconcile_collection_replay(stream_id: PositiveInt, batch_id: PositiveInt, execution: Execution):
    return private_result(await execution.reconcile_replay(stream_id, batch_id))


async def quality_execution(service: Service) -> QualityExecution:
    await service.require(QUALITY_RUN)
    try:
        collector = load_config(settings.HOSPITAL_COLLECTOR_CONFIG_FILE)
        profiles = load_profiles(settings.HOSPITAL_QUALITY_CONFIG_FILE) if settings.HOSPITAL_QUALITY_CONFIG_FILE else None
    except (CollectorError, QualityError):
        raise HTTPException(503, "质控或暂存配置不可用") from None
    return QualityExecution(service.db, service.tenant_id, service.user_id, collector, profiles, GXCoreAdapter(settings.HOSPITAL_QUALITY_PYTHON))


Quality = Annotated[QualityExecution, Depends(quality_execution)]


@QualityRouter.get("/streams")
async def quality_streams(service: Service, offset: Offset = 0):
    return private_result(await QualityRuns(service.db, service.tenant_id, service.user_id).streams(offset))


@QualityRouter.get("/streams/{stream_id}/batches")
async def quality_batches(service: Service, stream_id: PositiveInt, offset: Offset = 0):
    return private_result(await QualityRuns(service.db, service.tenant_id, service.user_id).committed(stream_id, offset))


@QualityRouter.post("/batches/{batch_id}/runs")
async def submit_quality_run(batch_id: PositiveInt, request: Request, execution: Quality):
    data = await private_payload(request, QualityInput, 4096)
    return private_result(await execution.submit(batch_id, data))


@QualityRouter.get("/batches/{batch_id}/runs")
async def list_quality_runs(batch_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await QualityRuns(service.db, service.tenant_id, service.user_id).list(batch_id, offset))


@QualityRouter.get("/batches/{batch_id}/runs/{quality_id}")
async def quality_run_detail(batch_id: PositiveInt, quality_id: PositiveInt, service: Service):
    row = await QualityRuns(service.db, service.tenant_id, service.user_id).record(batch_id, quality_id)
    return private_result(describe_quality(row))


@QualityRouter.get("/batches/{batch_id}/runs/{quality_id}/release")
async def quality_run_release(batch_id: PositiveInt, quality_id: PositiveInt, execution: Quality):
    return private_result(await execution.release(batch_id, quality_id))


@QualityRouter.get("/batches/{batch_id}/runs/{quality_id}/findings")
async def quality_run_findings(batch_id: PositiveInt, quality_id: PositiveInt, rule_id: AccessReference, service: Service, offset: Offset = 0):
    return private_result(await QualityRuns(service.db, service.tenant_id, service.user_id).findings(batch_id, quality_id, rule_id, offset))


@QualityRouter.get("/streams/{stream_id}/rules")
async def list_quality_rules(stream_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await QualityRuleRegistry(service.db, service.tenant_id, service.user_id).list(stream_id, offset))


@QualityRouter.post("/streams/{stream_id}/rules")
async def create_quality_rules(stream_id: PositiveInt, request: Request, service: Service):
    data = await private_payload(request, RuleSetInput, 64 * 1024)
    return private_result(await QualityRuleRegistry(service.db, service.tenant_id, service.user_id).create(stream_id, data))


@QualityRouter.post("/streams/{stream_id}/rules/{rule_set_id}/publish")
async def publish_quality_rules(stream_id: PositiveInt, rule_set_id: PositiveInt, request: Request, service: Service):
    data = await private_payload(request, PublishInput, 4096)
    return private_result(await QualityRuleRegistry(service.db, service.tenant_id, service.user_id).publish(stream_id, rule_set_id, data))


DatasetRouter = APIRouter(prefix="/integration/standard-datasets", tags=["省标数据集与字段"])


def dataset_service(service: Service) -> StandardDatasets:
    return StandardDatasets(service.db, service.tenant_id, service.user_id)


@DatasetRouter.get("")
async def standard_datasets(service: Service, offset: Offset = 0):
    return private_result(await dataset_service(service).records(offset))


@DatasetRouter.get("/sources/shandong-2026")
async def shandong_source_dictionary(service: Service):
    await require_standard_view(dataset_service(service))
    path = Path(__file__).resolve().parents[5] / "outputs" / "山东省2026数据标准来源目录.json"
    try:
        payload = await run_in_threadpool(lambda: json.loads(path.read_bytes()))
    except (OSError, ValueError):
        raise HTTPException(503, "尚未部署山东省 2026 来源目录") from None
    return private_result(payload)


@DatasetRouter.post("")
async def register_standard_dataset(request: Request, service: Service):
    return private_result(await dataset_service(service).create(await private_payload(request, DatasetInput, 4096)))


@DatasetRouter.get("/{dataset_id}/versions")
async def standard_dataset_history(dataset_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await dataset_service(service).history(dataset_id, offset))


@DatasetRouter.get("/{dataset_id}/versions/{version_id}")
async def standard_dataset_version(dataset_id: PositiveInt, version_id: PositiveInt, service: Service):
    return private_result(await dataset_service(service).detail(dataset_id, version_id))


@DatasetRouter.post("/{dataset_id}/versions")
async def register_standard_dataset_version(dataset_id: PositiveInt, request: Request, service: Service):
    data = await private_payload(request, DatasetVersionInput, 4 * 1024 * 1024)
    return private_result(await dataset_service(service).register(dataset_id, data))


CodeSetRouter = APIRouter(prefix="/integration/standard-code-sets", tags=["省标代码集"])


def code_set_service(service: Service) -> StandardCodeSets:
    return StandardCodeSets(service.db, service.tenant_id, service.user_id)


@CodeSetRouter.get("")
async def standard_code_sets(service: Service, offset: Offset = 0):
    return private_result(await code_set_service(service).list(offset))


@CodeSetRouter.get("/sources/shandong-2026")
async def shandong_code_candidates(service: Service):
    await require_standard_view(code_set_service(service))
    directory = Path(__file__).resolve().parents[5] / "outputs"

    def read_verified():
        catalog = json.loads((directory / "山东省2026数据标准来源目录.json").read_bytes())
        result = json.loads((directory / "山东省2026值域复核清单.json").read_bytes())
        sources = {row["file"]: row["sha256"] for row in catalog["value_sets"]}
        records = result["candidates"] + result["pending"]
        if (
            catalog["document"]["sha256"] != result["document_sha256"]
            or len(records) != len(sources)
            or {row["file"]: row["sha256"] for row in records} != sources
        ):
            raise ValueError
        return result

    try:
        payload = await run_in_threadpool(read_verified)
    except (OSError, KeyError, TypeError, ValueError):
        raise HTTPException(503, "山东省值域复核清单缺失或与来源目录不一致") from None
    return private_result(payload)


@CodeSetRouter.post("")
async def create_standard_code_set(request: Request, service: Service):
    return private_result(await code_set_service(service).create(await private_payload(request, DatasetInput, 4096)))


@CodeSetRouter.get("/{code_set_id}/versions")
async def standard_code_set_history(code_set_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await code_set_service(service).history(code_set_id, offset))


@CodeSetRouter.post("/{code_set_id}/versions")
async def register_standard_code_set_version(code_set_id: PositiveInt, request: Request, service: Service):
    data = await private_payload(request, CodeSetVersionInput, 12 * 1024 * 1024)
    return private_result(await code_set_service(service).register(code_set_id, data))


@CodeSetRouter.get("/{code_set_id}/versions/{version_id}")
async def standard_code_set_version(code_set_id: PositiveInt, version_id: PositiveInt, service: Service):
    return private_result(describe_code_set(await code_set_service(service).version(code_set_id, version_id)))


@CodeSetRouter.get("/{code_set_id}/versions/{version_id}/editable-copy")
async def copy_standard_code_version(code_set_id: PositiveInt, version_id: PositiveInt, service: Service):
    await service.require(INVENTORY_EDIT)
    version = await code_set_service(service).version(code_set_id, version_id)
    return private_result({"entries": version.snapshot["definition"]["entries"]})


@CodeSetRouter.get("/{code_set_id}/versions/{version_id}/entries")
async def standard_code_entries(code_set_id: PositiveInt, version_id: PositiveInt, service: Service, keyword: Annotated[str, Query(max_length=80)] = "", offset: Offset = 0):
    return private_result(await code_set_service(service).entries(code_set_id, version_id, keyword.strip(), offset))


@CodeSetRouter.get("/{code_set_id}/versions/{version_id}/validate")
async def validate_standard_code(code_set_id: PositiveInt, version_id: PositiveInt, code: CodeValue, on: date, service: Service):
    return private_result(await code_set_service(service).validate(code_set_id, version_id, code, on))


MappingRouter = APIRouter(prefix="/integration/standard-mappings", tags=["省标字段映射"])


@MappingRouter.get("")
async def standard_mappings(service: Service, offset: Offset = 0, dataset_id: PositiveInt | None = None):
    return private_result(await StandardMappings(service.db, service.tenant_id, service.user_id).list(offset, dataset_id))


@MappingRouter.get("/{version_id}")
async def standard_mapping_detail(version_id: PositiveInt, service: Service):
    return private_result(await StandardMappings(service.db, service.tenant_id, service.user_id).detail(version_id))


@MappingRouter.post("")
async def register_standard_mapping(request: Request, service: Service):
    data = await private_payload(request, MappingInput, 1024 * 1024)
    return private_result(await StandardMappings(service.db, service.tenant_id, service.user_id).register(data))


@MappingRouter.post("/{version_id}/preview")
async def preview_standard_mapping(version_id: PositiveInt, request: Request, service: Service):
    data = await private_payload(request, PreviewInput, 256 * 1024)
    return private_result(await StandardMappings(service.db, service.tenant_id, service.user_id).preview(version_id, data))


GovernanceRouter = APIRouter(prefix="/integration/standard-governance-versions", tags=["省标质控及口径版本"])


@GovernanceRouter.get("")
async def standard_governance_versions(service: Service, offset: Offset = 0, dataset_id: PositiveInt | None = None, kind: GovernanceKind | None = None):
    return private_result(await StandardGovernance(service.db, service.tenant_id, service.user_id).list(offset, dataset_id, kind))


@GovernanceRouter.post("")
async def register_standard_governance(request: Request, service: Service):
    data = await private_payload(request, GovernanceInput, 256 * 1024)
    return private_result(await StandardGovernance(service.db, service.tenant_id, service.user_id).register(data.root))


@GovernanceRouter.get("/{version_id}")
async def standard_governance_detail(version_id: PositiveInt, service: Service):
    return private_result(await StandardGovernance(service.db, service.tenant_id, service.user_id).detail(version_id))


ReleaseRouter = APIRouter(prefix="/integration/standard-release-bundles", tags=["省标发布组合"])
WarehouseRouter = APIRouter(prefix="/integration/standard-warehouse", tags=["省标中间库"])
SubmissionRouter = APIRouter(prefix="/integration/standard-submissions", tags=["省标报送批次与反馈"])
RemediationRouter = APIRouter(prefix="/integration/standard-remediation", tags=["院省整改复核"])


def remediation_service(service: Service) -> StandardRemediations:
    return StandardRemediations(service.db, service.tenant_id, service.user_id)


RemediationService = Annotated[StandardRemediations, Depends(remediation_service)]


@RemediationRouter.get("")
async def list_standard_remediation(service: RemediationService, offset: Offset = 0, mine: bool = False,
                                    status: Literal["active", "closed", "all"] = "active", attribution_id: PositiveInt | None = None):
    return private_result(await service.list_tasks(offset, mine, status, attribution_id))


@RemediationRouter.post("")
async def dispatch_standard_remediation(request: Request, key: RequestKey, service: RemediationService):
    data = await private_payload(request, DispatchRemediation, 8192)
    return private_result(await service.dispatch(data, key))


@RemediationRouter.get("/{issue_id}")
async def detail_standard_remediation(issue_id: PositiveInt, service: RemediationService, offset: Offset = 0):
    return private_result(await service.task_detail(issue_id, offset))


@RemediationRouter.post("/{issue_id}/occurrences")
async def link_standard_remediation(issue_id: PositiveInt, request: Request, key: RequestKey, service: RemediationService):
    data = await private_payload(request, LinkOccurrence, 4096)
    return private_result(await service.link(issue_id, data, key))


@RemediationRouter.post("/{issue_id}/actions")
async def act_standard_remediation(issue_id: PositiveInt, request: Request, key: RequestKey, service: RemediationService):
    data = await private_payload(request, RemediationAction, 4096)
    return private_result(await service.act(issue_id, data, key))


def submission_service(service: Service) -> StandardSubmissions:
    return StandardSubmissions(service.db, service.tenant_id, service.user_id)


SubmissionService = Annotated[StandardSubmissions, Depends(submission_service)]


async def bounded_artifact(request: Request, limit: int):
    result = bytearray()
    async for chunk in request.stream():
        if len(result) + len(chunk) > limit:
            raise HTTPException(413, "原件超过大小限制")
        result.extend(chunk)
    return bytes(result)


@SubmissionRouter.get("")
async def list_submissions(service: SubmissionService, offset: Offset = 0):
    return private_result(await service.submission_list(offset))


@SubmissionRouter.post("")
async def create_submission(request: Request, key: RequestKey, service: SubmissionService):
    data = await private_payload(request, SubmissionInput, 4096)
    return private_result(await service.create_submission(data, key))


@SubmissionRouter.get("/{batch_id}")
async def submission_detail(batch_id: PositiveInt, service: SubmissionService):
    return private_result(await service.submission_detail(batch_id))


@SubmissionRouter.post("/{batch_id}/amendments")
async def create_submission_amendment(batch_id: PositiveInt, request: Request, key: RequestKey, service: SubmissionService):
    data = await private_payload(request, AmendmentInput, 4096)
    return private_result(await service.create_submission(data, key, predecessor_id=batch_id))


@SubmissionRouter.get("/{batch_id}/matches/requirements")
async def match_requirements(batch_id: PositiveInt, service: Service):
    return private_result(await StandardMatching(service.db, service.tenant_id, service.user_id).requirements(batch_id))


@SubmissionRouter.get("/{batch_id}/historical-runs")
async def list_historical_runs(batch_id: PositiveInt, service: Service, offset: Offset = 0):
    history = StandardHistory(service.db, service.tenant_id, service.user_id)
    return private_result(await history.history_list(batch_id, offset))


@SubmissionRouter.post("/{batch_id}/historical-runs")
async def replay_submission(batch_id: PositiveInt, request: Request, key: RequestKey, service: Service):
    history = StandardHistory(service.db, service.tenant_id, service.user_id)
    return private_result(await history.replay(batch_id, await private_payload(request, ReplayInput, 4096), key))


@SubmissionRouter.get("/{batch_id}/matches")
async def list_standard_matches(batch_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await StandardMatching(service.db, service.tenant_id, service.user_id).matching_list(batch_id, offset))


@SubmissionRouter.post("/{batch_id}/matches")
async def create_standard_match(batch_id: PositiveInt, request: Request, key: RequestKey, service: Service, replay_of: PositiveInt | None = None):
    matching = StandardMatching(service.db, service.tenant_id, service.user_id)
    await matching.require(SUBMISSION_REVIEW)
    data = await private_payload(request, MatchInput, MAX_DETAILS)
    return private_result(await matching.create_match(batch_id, data.root, key, replay_of=replay_of))


@SubmissionRouter.get("/{batch_id}/matches/{run_id}/findings")
async def standard_match_findings(batch_id: PositiveInt, run_id: PositiveInt, service: Service, offset: Offset = 0, kind: MatchKind | None = None):
    return private_result(await StandardMatching(service.db, service.tenant_id, service.user_id).match_findings(batch_id, run_id, offset, kind))


@SubmissionRouter.get("/{batch_id}/matches/{run_id}/attribution-hints")
async def standard_attribution_hints(batch_id: PositiveInt, run_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await StandardAttributions(service.db, service.tenant_id, service.user_id).hints(batch_id, run_id, offset))


@SubmissionRouter.get("/{batch_id}/matches/{run_id}/attributions")
async def list_attributions(batch_id: PositiveInt, run_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await StandardAttributions(service.db, service.tenant_id, service.user_id).list_attributions(batch_id, run_id, offset))


@SubmissionRouter.post("/{batch_id}/matches/{run_id}/attributions")
async def create_attribution(batch_id: PositiveInt, run_id: PositiveInt, request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, AttributionInput, 4096)
    return private_result(await StandardAttributions(service.db, service.tenant_id, service.user_id).create_attribution(batch_id, run_id, data, key))


@SubmissionRouter.post("/{batch_id}/matches/{run_id}/attributions/{case_id}/decision")
async def review_attribution(batch_id: PositiveInt, run_id: PositiveInt, case_id: PositiveInt, request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, AttributionDecision, 4096)
    return private_result(await StandardAttributions(service.db, service.tenant_id, service.user_id).decide(batch_id, run_id, case_id, data, key))


@SubmissionRouter.put("/{batch_id}/package")
async def upload_submission_package(batch_id: PositiveInt, request: Request, service: SubmissionService):
    await service.require(SUBMISSION_OPERATE)
    return private_result(await service.upload_package(batch_id, await bounded_artifact(request, MAX_PACKAGE)))


@SubmissionRouter.post("/{batch_id}/actions")
async def act_submission(batch_id: PositiveInt, request: Request, key: RequestKey, service: SubmissionService):
    data = await private_payload(request, SubmissionAction, 4096)
    return private_result(await service.act_submission(batch_id, data, key))


@SubmissionRouter.post("/{batch_id}/receipts/{stage}")
async def receive_submission(batch_id: PositiveInt, stage: Literal["acceptance", "final"], data: Annotated[ReceiptInput, Query()],
                             request: Request, key: RequestKey, service: SubmissionService):
    await service.require(SUBMISSION_REVIEW)
    return private_result(await service.receive(batch_id, stage, data, key, await bounded_artifact(request, MAX_RECEIPT)))


def submission_attachment(payload, digest, filename):
    return Response(payload, media_type="application/octet-stream", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}", "X-Content-SHA256": digest,
    })


@SubmissionRouter.post("/{batch_id}/package/download")
async def download_submission_package(batch_id: PositiveInt, request: Request, service: SubmissionService):
    data = await private_payload(request, DownloadSubmission, 4096)
    return submission_attachment(*await service.download(batch_id, data.reason))


@SubmissionRouter.post("/{batch_id}/receipts/{event_id}/download")
async def download_submission_receipt(batch_id: PositiveInt, event_id: PositiveInt, request: Request, service: SubmissionService):
    data = await private_payload(request, DownloadSubmission, 4096)
    return submission_attachment(*await service.download(batch_id, data.reason, event_id=event_id))


@WarehouseRouter.post("/bindings")
async def prepare_standard_warehouse(request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, PrepareWarehouse, 4096)
    return private_result(await StandardWarehouse(service.db, service.tenant_id, service.user_id).prepare(data, key))


@WarehouseRouter.post("/batches")
async def load_standard_warehouse(request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, LoadWarehouse, 4096)
    return private_result(await StandardWarehouse(service.db, service.tenant_id, service.user_id).submit(data, key))


@WarehouseRouter.get("/batches")
async def list_standard_warehouse(service: Service, offset: Offset = 0):
    return private_result(await StandardWarehouse(service.db, service.tenant_id, service.user_id).warehouse_list(offset))


@WarehouseRouter.get("/batches/{batch_id}")
async def detail_standard_warehouse(batch_id: PositiveInt, service: Service):
    return private_result(await StandardWarehouse(service.db, service.tenant_id, service.user_id).warehouse_detail(batch_id))


@WarehouseRouter.get("/batches/{batch_id}/findings")
async def findings_standard_warehouse(batch_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await StandardWarehouse(service.db, service.tenant_id, service.user_id).warehouse_findings(batch_id, offset))


@WarehouseRouter.get("/metric-examples")
async def warehouse_metric_examples(service: Service):
    await WarehouseMetricCheck(service.db, service.tenant_id, service.user_id).require(QUALITY_FINDINGS)
    return private_result({"items": metric_examples()})


@WarehouseRouter.get("/batches/{batch_id}/metric-fields")
async def warehouse_metric_fields(batch_id: PositiveInt, service: Service):
    checker = WarehouseMetricCheck(service.db, service.tenant_id, service.user_id)
    return private_result(await checker.field_options(batch_id))


@WarehouseRouter.post("/batches/{batch_id}/metric-check")
async def check_warehouse_metric(batch_id: PositiveInt, request: Request, service: Service):
    checker = WarehouseMetricCheck(service.db, service.tenant_id, service.user_id)
    await checker.require(QUALITY_FINDINGS)
    return private_result(await checker.compare(batch_id, await private_payload(request, MetricCheckInput, 128 * 1024)))


@ReleaseRouter.get("/effective/{dataset_id}/{scope_code}/history")
async def standard_effective_history(dataset_id: PositiveInt, scope_code: AccessReference, service: Service, offset: Offset = 0):
    return private_result(await StandardEffective(service.db, service.tenant_id, service.user_id).history(dataset_id, scope_code, offset))


@ReleaseRouter.post("/effective/{dataset_id}/{scope_code}/actions")
async def standard_effective_action(dataset_id: PositiveInt, scope_code: AccessReference, request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, EffectiveInput, 4096)
    return private_result(await StandardEffective(service.db, service.tenant_id, service.user_id).act(dataset_id, scope_code, data, key))


@ReleaseRouter.get("/effective/{dataset_id}/{scope_code}/resolve")
async def standard_effective_resolve(dataset_id: PositiveInt, scope_code: AccessReference, on: date, service: Service, at: AwareDatetime | None = None):
    return private_result(await StandardEffective(service.db, service.tenant_id, service.user_id).resolve(dataset_id, scope_code, on, utc_naive(at) if at else utcnow()))


@ReleaseRouter.post("/effective/{dataset_id}/{scope_code}/pins")
async def standard_effective_pin(dataset_id: PositiveInt, scope_code: AccessReference, request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, PinInput, 4096)
    return private_result(await StandardEffective(service.db, service.tenant_id, service.user_id).pin(dataset_id, scope_code, data, key))


@ReleaseRouter.get("/effective/{dataset_id}/{scope_code}/pins/{pin_id}")
async def standard_effective_pin_detail(dataset_id: PositiveInt, scope_code: AccessReference, pin_id: PositiveInt, service: Service):
    return private_result(await StandardEffective(service.db, service.tenant_id, service.user_id).pin_detail(dataset_id, scope_code, pin_id))


@ReleaseRouter.get("")
async def standard_release_bundles(service: Service, offset: Offset = 0, dataset_id: PositiveInt | None = None, scope_code: AccessReference | None = None, status: ReleaseStatus | None = None):
    return private_result(await StandardReleases(service.db, service.tenant_id, service.user_id).list(offset, dataset_id, scope_code, status))


@ReleaseRouter.post("")
async def register_standard_release(request: Request, service: Service):
    data = await private_payload(request, ReleaseInput, 32 * 1024)
    return private_result(await StandardReleases(service.db, service.tenant_id, service.user_id).register(data))


@ReleaseRouter.get("/{bundle_id}")
async def standard_release_detail(bundle_id: PositiveInt, service: Service):
    return private_result(await StandardReleases(service.db, service.tenant_id, service.user_id).detail(bundle_id))


@ReleaseRouter.get("/{bundle_id}/compare")
async def standard_release_compare(bundle_id: PositiveInt, service: Service, offset: Offset = 0, baseline_id: PositiveInt | None = None):
    return private_result(await StandardImpact(service.db, service.tenant_id, service.user_id).compare(bundle_id, baseline_id, offset))


@ReleaseRouter.get("/{bundle_id}/timeline")
async def standard_release_timeline(bundle_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await StandardImpact(service.db, service.tenant_id, service.user_id).timeline(bundle_id, offset))


@ReleaseRouter.post("/{bundle_id}/trials")
async def standard_release_trial(bundle_id: PositiveInt, request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, TrialInput, 4096)
    return private_result(await StandardTrials(service.db, service.tenant_id, service.user_id).create_trial(bundle_id, data.root, key))


@ReleaseRouter.get("/{bundle_id}/trials")
async def standard_release_trials(bundle_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await StandardTrials(service.db, service.tenant_id, service.user_id).trial_history(bundle_id, offset))


@ReleaseRouter.get("/{bundle_id}/trials/{trial_id}")
async def standard_release_trial_detail(bundle_id: PositiveInt, trial_id: PositiveInt, service: Service):
    return private_result(await StandardTrials(service.db, service.tenant_id, service.user_id).trial_detail(bundle_id, trial_id))


@ReleaseRouter.post("/{bundle_id}/trials/{trial_id}/replay")
async def standard_release_trial_replay(bundle_id: PositiveInt, trial_id: PositiveInt, service: Service):
    return private_result(await StandardTrials(service.db, service.tenant_id, service.user_id).replay_trial(bundle_id, trial_id))


@ReleaseRouter.post("/{bundle_id}/review-actions")
async def standard_release_review_action(bundle_id: PositiveInt, request: Request, key: RequestKey, service: Service):
    data = await private_payload(request, ReviewInput, 4096)
    return private_result(await StandardReleaseReviews(service.db, service.tenant_id, service.user_id).act(bundle_id, data, key))


@ReleaseRouter.get("/{bundle_id}/review-history")
async def standard_release_review_history(bundle_id: PositiveInt, service: Service, offset: Offset = 0):
    return private_result(await StandardReleaseReviews(service.db, service.tenant_id, service.user_id).history(bundle_id, offset))
