"""Worker liveness markers, shared across replicas using the existing ARQ Redis."""

import asyncio

from app.core.logger import logger

HEARTBEAT = "hospital:operations:worker:"
WORKERS = ("metric_run", "meeting_decision", "archive_extraction", "archive_workflow", "archive_index", "meeting_speech")


def monitored_workers(storage_configured):
    return WORKERS if storage_configured else WORKERS[:2]


async def publish_worker_health(ctx):
    redis = ctx["redis"]
    pipeline = redis.pipeline(transaction=False)
    for name in WORKERS:
        task = ctx.get(name)
        if task is not None and not task.done():
            pipeline.set(HEARTBEAT + name, "1", ex=35)
    await pipeline.execute()


async def worker_health_loop(ctx):
    while True:
        try:
            async with asyncio.timeout(5):
                await publish_worker_health(ctx)
        except Exception:
            logger.warning("医院 Worker 心跳暂不可写入 Redis")
        await asyncio.sleep(10)
