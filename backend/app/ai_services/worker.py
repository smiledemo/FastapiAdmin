"""ARQ 持久任务 worker 入口。

启动命令：``python main.py worker --env=dev``，或直接使用
``arq app.ai_services.worker.WorkerSettings``。
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from importlib import import_module
from typing import Any

from app.ai_services.run_queue_service import close_queue_clients
from app.ai_services.task_queue_service import TASK_RECONCILIATION_SECONDS, reconcile_and_publish_tasks
from app.ai_services.task_service import DURABLE_TASK_MAX_RUNNING, TASKER_DEFAULT_TIMEOUT_SECONDS, process_task
from app.core.arq_queue_redis import get_arq_redis_settings
from app.core.logger import logger


async def _reconciliation_loop() -> None:
    while True:
        try:
            reconciled = await reconcile_and_publish_tasks()
            if reconciled:
                logger.info("持久任务对账完成: {}", reconciled)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("持久任务对账失败")
        await asyncio.sleep(TASK_RECONCILIATION_SECONDS)


async def startup(ctx: dict[str, Any]) -> None:
    """worker 启动时重发 pending 任务，并启动周期对账。"""
    # FastAPI lifespan 会通过 InitializeData 导入 UserModel、TenantModel 等全部
    # 基础 ORM 模型；独立 worker 不经过 lifespan，必须先完成同样的 mapper 注册。
    import_module("app.scripts.initialize")
    await reconcile_and_publish_tasks()
    ctx["task_reconciliation"] = asyncio.create_task(
        _reconciliation_loop(),
        name="durable-task-reconciliation",
    )
    logger.info("✅ ARQ 持久任务 worker 已启动")


async def shutdown(ctx: dict[str, Any]) -> None:
    """停止对账协程并释放 Redis 客户端。"""
    reconciliation = ctx.get("task_reconciliation")
    if reconciliation is not None:
        reconciliation.cancel()
        with suppress(asyncio.CancelledError):
            await reconciliation
    await close_queue_clients()
    logger.info("✅ ARQ 持久任务 worker 已关闭")


class WorkerSettings:
    """ARQ CLI 读取的 worker 配置。"""

    functions = [process_task]
    redis_settings = get_arq_redis_settings()
    max_jobs = DURABLE_TASK_MAX_RUNNING
    job_timeout = TASKER_DEFAULT_TIMEOUT_SECONDS + 60
    keep_result = 0
    retry_jobs = False
    on_startup = startup
    on_shutdown = shutdown

