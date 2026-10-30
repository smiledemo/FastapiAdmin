"""已持久化 Agent Run 的队列投递入口。"""

from __future__ import annotations

from app.ai_services.run_queue_service import get_arq_pool


async def enqueue_agent_run(run_id: str) -> None:
    queue = await get_arq_pool()
    await queue.enqueue_job("process_agent_run", run_id, _job_id=f"run:{run_id}")
