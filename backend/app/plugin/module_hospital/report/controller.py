from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import PositiveInt

from ..archive.controller import RequestKey, Storage, private_payload, private_result
from ..controller import Offset, Service
from .schema import ReportInput
from .service import ReportService

ReportRouter = APIRouter(prefix="/reports", tags=["医院统计报告"])


def report_service(service: Service, storage: Storage):
    return ReportService(service.db, service.tenant_id, service.user_id, storage)


Reports = Annotated[ReportService, Depends(report_service)]


@ReportRouter.get("")
async def reports(service: Reports, offset: Offset = 0):
    return private_result(await service.list_reports(offset))


@ReportRouter.post("")
async def prepare_report(request: Request, key: RequestKey, service: Reports):
    return private_result(await service.prepare(await private_payload(request, ReportInput, 32768), key))


@ReportRouter.post("/{version_id}/attach")
async def attach_report(version_id: PositiveInt, service: Reports):
    return private_result(await service.attach(version_id))
