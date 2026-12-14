from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import PositiveInt

from app.core import dependencies

from ..archive.controller import RequestKey, private_payload, private_result
from ..controller import Offset, Service
from .analysis_result import Dimension
from .analysis_service import AnalysisService
from .batch_input import MAX_BYTES
from .batch_schema import BatchAction, Correction, CreateBatch, Reassign, SaveEntry, SealBatch
from .batch_service import BatchService
from .run_schema import BackcastRun, RunReason, StartRun
from .run_service import RunService
from .schema import NewMetric, NewVersion, Rollback, UpdateVersion, Workflow
from .service import MetricService

MetricRouter = APIRouter(prefix="/metrics", tags=["医院指标中心"])


def workspace(service: Service):
    return MetricService(service.db, service.tenant_id, service.user_id)


Workspace = Annotated[MetricService, Depends(workspace)]
Keyword = Annotated[str, Query(max_length=150)]
VersionPath = "/{definition_id}/versions"
DetailPath = VersionPath + "/{version_id}"


def batch_workspace(service: Service):
    return BatchService(service.db, service.tenant_id, service.user_id)


Batches = Annotated[BatchService, Depends(batch_workspace)]
BatchPath = "/{definition_id}/batches"
BatchDetailPath = BatchPath + "/{batch_id}"
Filename = Annotated[str, Query(min_length=1, max_length=150, pattern=r"^[^/\\\x00-\x1f]+$")]


def run_workspace(service: Service):
    return RunService(service.db, service.tenant_id, service.user_id)


Runs = Annotated[RunService, Depends(run_workspace)]
RunPath = "/{definition_id}/runs"


def analysis_workspace(service: Service):
    return AnalysisService(service.db, service.tenant_id, service.user_id)


Analysis = Annotated[AnalysisService, Depends(analysis_workspace)]
AnalysisPath = "/{definition_id}/analysis"
Group = Annotated[str, Query(max_length=25, pattern=r"^[0-9]+:[0-9]+$")]


@MetricRouter.get("/options")
async def options(service: Workspace):
    return private_result(await service.options())


@MetricRouter.get("/people")
async def people(service: Workspace, keyword: Keyword = ""):
    return private_result(await service.people(keyword.strip()))


@MetricRouter.get("")
async def catalogue(service: Workspace, keyword: Keyword = "", offset: Offset = 0, pending: bool = False):
    return private_result(await service.catalogue(keyword.strip(), offset, pending))


@MetricRouter.post("")
async def create(service: Workspace, request: Request, key: RequestKey):
    return private_result(await service.create(await private_payload(request, NewMetric, 49152), key))


@MetricRouter.get("/{definition_id}")
async def detail(definition_id: PositiveInt, service: Workspace, offset: Offset = 0):
    return private_result(await service.detail(definition_id, offset))


@MetricRouter.post(VersionPath)
async def draft(definition_id: PositiveInt, service: Workspace, request: Request, key: RequestKey):
    return private_result(await service.next_version(definition_id, await private_payload(request, NewVersion, 49152), key))


@MetricRouter.post("/{definition_id}/rollback")
async def rollback(definition_id: PositiveInt, service: Workspace, request: Request, key: RequestKey):
    data = await private_payload(request, Rollback, 4096)
    return private_result(await service.next_version(definition_id, None, key, rollback=data))


@MetricRouter.get(DetailPath)
async def version(definition_id: PositiveInt, version_id: PositiveInt, service: Workspace, offset: Offset = 0):
    return private_result(await service.read_version(definition_id, version_id, offset))


@MetricRouter.put(DetailPath)
async def edit(definition_id: PositiveInt, version_id: PositiveInt, service: Workspace, request: Request, key: RequestKey):
    return private_result(await service.edit(definition_id, version_id, await private_payload(request, UpdateVersion, 49152), key))


@MetricRouter.post(DetailPath + "/actions")
async def action(definition_id: PositiveInt, version_id: PositiveInt, service: Workspace, request: Request, key: RequestKey):
    return private_result(await service.workflow(definition_id, version_id, await private_payload(request, Workflow, 4096), key))


@MetricRouter.get(BatchPath + "/organisations")
async def batch_organisations(definition_id: PositiveInt, service: Batches):
    return private_result(await service.batch_organisations(definition_id))


@MetricRouter.get(BatchPath + "/people")
async def batch_people(definition_id: PositiveInt, service: Batches, after: Offset = 0, keyword: Keyword = ""):
    return private_result(await service.batch_people(definition_id, after, keyword.strip()))


@MetricRouter.get(BatchPath)
async def batches(definition_id: PositiveInt, service: Batches, offset: Offset = 0):
    return private_result(await service.batch_list(definition_id, offset))


@MetricRouter.post(BatchPath)
async def create_batch(definition_id: PositiveInt, service: Batches, request: Request, key: RequestKey):
    return private_result(await service.create_batch(definition_id, await private_payload(request, CreateBatch, 32768), key))


@MetricRouter.get(BatchDetailPath)
async def batch_detail(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches):
    return private_result(await service.batch_detail(definition_id, batch_id))


@MetricRouter.post(BatchDetailPath + "/correction")
async def correct_batch(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches, request: Request, key: RequestKey):
    return private_result(await service.correct_batch(definition_id, batch_id, await private_payload(request, Correction, 4096), key))


@MetricRouter.get(BatchDetailPath + "/seal-options")
async def batch_seal_options(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches, offset: Offset = 0):
    return private_result(await service.seal_options(definition_id, batch_id, offset))


@MetricRouter.post(BatchDetailPath + "/seal")
async def batch_seal(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches, request: Request, key: RequestKey):
    return private_result(await service.seal(definition_id, batch_id, await private_payload(request, SealBatch, 4096), key))


@MetricRouter.put(BatchDetailPath + "/rows/{row_id}")
async def fill_batch_row(definition_id: PositiveInt, batch_id: PositiveInt, row_id: PositiveInt, service: Batches, request: Request):
    return private_result(await service.save_entry(definition_id, batch_id, row_id, await private_payload(request, SaveEntry, 4096)))


@MetricRouter.put(BatchDetailPath + "/rows/{row_id}/assignee")
async def reassign_batch_row(definition_id: PositiveInt, batch_id: PositiveInt, row_id: PositiveInt, service: Batches, request: Request):
    return private_result(await service.reassign(definition_id, batch_id, row_id, await private_payload(request, Reassign, 4096)))


@MetricRouter.post(BatchDetailPath + "/actions")
async def act_on_batch(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches, request: Request, key: RequestKey):
    return private_result(await service.batch_action(definition_id, batch_id, await private_payload(request, BatchAction, 4096), key))


@MetricRouter.get(BatchDetailPath + "/template", response_class=Response)
async def batch_template(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches):
    content = await service.csv_template(definition_id, batch_id)
    return Response(content, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="metric-batch-{batch_id}.csv"', "Cache-Control": "private, no-store"})


async def csv_payload(request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "text/csv":
        raise HTTPException(415, "请上传 CSV 文件")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "CSV 不可超过 256 KiB")
        content.extend(chunk)
    return bytes(content)


@MetricRouter.post(BatchDetailPath + "/import/check")
async def check_batch_import(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches, request: Request, filename: Filename):
    return private_result(await service.import_csv(definition_id, batch_id, await csv_payload(request), filename, None))


@MetricRouter.post(BatchDetailPath + "/import")
async def commit_batch_import(definition_id: PositiveInt, batch_id: PositiveInt, service: Batches, request: Request, filename: Filename, key: RequestKey):
    return private_result(await service.import_csv(definition_id, batch_id, await csv_payload(request), filename, key))


@MetricRouter.get(RunPath + "/sources")
async def run_sources(definition_id: PositiveInt, service: Runs, offset: Offset = 0):
    return private_result(await service.sources(definition_id, offset))


@MetricRouter.get(RunPath)
async def run_history(definition_id: PositiveInt, service: Runs, offset: Offset = 0):
    return private_result(await service.history(definition_id, offset))


@MetricRouter.post(RunPath)
async def start_run(definition_id: PositiveInt, service: Runs, request: Request, key: RequestKey):
    return private_result(await service.enqueue(definition_id, await private_payload(request, StartRun, 4096), key))


@MetricRouter.get(RunPath + "/compare")
async def compare_runs(definition_id: PositiveInt, service: Runs, left_id: PositiveInt, right_id: PositiveInt):
    return private_result(await service.compare_runs(definition_id, left_id, right_id))


@MetricRouter.get(RunPath + "/{run_id}")
async def run_detail(definition_id: PositiveInt, run_id: PositiveInt, service: Runs):
    return private_result(await service.detail_run(definition_id, run_id))


@MetricRouter.post(RunPath + "/{run_id}/replay")
async def replay_run(definition_id: PositiveInt, run_id: PositiveInt, service: Runs, request: Request, key: RequestKey):
    return private_result(await service.enqueue(definition_id, await private_payload(request, RunReason, 4096), key, replay_of=run_id))


@MetricRouter.post(RunPath + "/{run_id}/backcast")
async def backcast_run(definition_id: PositiveInt, run_id: PositiveInt, service: Runs, request: Request, key: RequestKey):
    return private_result(await service.enqueue(definition_id, await private_payload(request, BackcastRun, 4096), key, replay_of=run_id, backcast=True))


@MetricRouter.get(AnalysisPath + "/runs")
async def analysis_runs(definition_id: PositiveInt, service: Analysis, offset: Offset = 0):
    return private_result(await service.analysis_runs(definition_id, offset))


@MetricRouter.get(AnalysisPath + "/runs/{run_id}")
async def analysis_summary(definition_id: PositiveInt, run_id: PositiveInt, service: Analysis, dimension: Dimension = "overall"):
    return private_result(await service.analysis_summary(definition_id, run_id, dimension))


@MetricRouter.get(AnalysisPath + "/runs/{run_id}/details")
async def analysis_details(definition_id: PositiveInt, run_id: PositiveInt, service: Analysis, dimension: Dimension, group: Group, offset: Offset = 0):
    return private_result(await service.analysis_details(definition_id, run_id, dimension, group, offset))


@MetricRouter.post(AnalysisPath + "/runs/{run_id}/export", response_class=Response)
async def analysis_export(definition_id: PositiveInt, run_id: PositiveInt, service: Service, dimension: Dimension, group: Group, request: Request):
    data = await private_payload(request, RunReason, 4096)
    async with dependencies.async_db_session() as db, db.begin():
        analysis = AnalysisService(db, service.tenant_id, service.user_id)
        content = await analysis.analysis_export(definition_id, run_id, dimension, group, data.reason)
    return Response(
        content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="metric-details-{run_id}.csv"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
