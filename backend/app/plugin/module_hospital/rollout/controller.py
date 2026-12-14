from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import PositiveInt

from ..archive.controller import private_result
from ..controller import Service
from .schema import BatchAction, BatchInput, Confirmation, HandoffAcceptance, HandoffInput, RolloutInput, ScopeKind
from .service import RolloutService

RolloutRouter = APIRouter(prefix="/rollouts", tags=["医院推广与移交"])


def current_rollout(service: Service) -> RolloutService:
    return RolloutService(service.db, service.tenant_id, service.user_id)


Ops = Annotated[RolloutService, Depends(current_rollout)]
Offset = Annotated[int, Query(ge=0)]


@RolloutRouter.get("/capabilities")
async def capabilities(service: Ops):
    return private_result(await service.capabilities())


@RolloutRouter.get("/targets")
async def targets(service: Ops):
    return private_result(await service.targets())


@RolloutRouter.get("/targets/{kind}/{scope_id}/departments")
async def scope_departments(kind: ScopeKind, scope_id: PositiveInt, service: Ops):
    return private_result(await service.scope_departments(kind, scope_id))


@RolloutRouter.get("")
async def list_rollouts(service: Ops, offset: Offset = 0):
    return private_result(await service.list_programs(offset))


@RolloutRouter.post("")
async def create_rollout(data: RolloutInput, service: Ops):
    return private_result(await service.create(data))


@RolloutRouter.get("/{rollout_id}")
async def get_rollout(rollout_id: PositiveInt, service: Ops):
    return private_result(await service.detail(rollout_id))


@RolloutRouter.get("/{rollout_id}/attendees")
async def attendees(
    rollout_id: PositiveInt, service: Ops, keyword: Annotated[str, Query(max_length=64)] = "", offset: Offset = 0,
):
    return private_result(await service.attendees(rollout_id, keyword, offset))


@RolloutRouter.post("/{rollout_id}/batches")
async def create_batch(rollout_id: PositiveInt, data: BatchInput, service: Ops):
    return private_result(await service.save_batch(rollout_id, data))


@RolloutRouter.put("/{rollout_id}/batches/{batch_id}")
async def edit_batch(rollout_id: PositiveInt, batch_id: PositiveInt, data: BatchInput, service: Ops):
    return private_result(await service.save_batch(rollout_id, data, batch_id))


@RolloutRouter.post("/{rollout_id}/batches/{batch_id}/actions")
async def batch_action(rollout_id: PositiveInt, batch_id: PositiveInt, data: BatchAction, service: Ops):
    return private_result(await service.batch_action(rollout_id, batch_id, data))


@RolloutRouter.post("/{rollout_id}/handoff")
async def submit_handoff(rollout_id: PositiveInt, data: HandoffInput, service: Ops):
    return private_result(await service.submit_handoff(rollout_id, data))


@RolloutRouter.post("/{rollout_id}/handoff/accept")
async def accept_handoff(rollout_id: PositiveInt, data: HandoffAcceptance, service: Ops):
    return private_result(await service.accept_handoff(rollout_id, data))


@RolloutRouter.post("/{rollout_id}/handoff/withdraw")
async def withdraw_handoff(rollout_id: PositiveInt, data: Confirmation, service: Ops):
    return private_result(await service.withdraw_handoff(rollout_id, data))
