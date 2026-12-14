from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from app.config.setting import settings
from app.plugin.module_hospital.operations import controller
from app.plugin.module_hospital.operations.heartbeat import HEARTBEAT, publish_worker_health
from app.plugin.module_hospital.operations.load import sample
from app.plugin.module_hospital.operations.telemetry import observe


@pytest.mark.asyncio
async def test_operations_scrape_is_private_and_degrades_by_dependency(monkeypatch):
    app = FastAPI()
    app.include_router(controller.OperationsRouter, prefix="/hospital")
    url = "/hospital/operations/metrics"
    token = "s" * 32
    redis = AsyncMock()
    redis.ping.return_value = True
    redis.mget.return_value = ["1", None]
    app.state.redis = redis
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(settings, "HOSPITAL_ARCHIVE_S3_BUCKET", "")
    monkeypatch.setattr(settings, "HOSPITAL_OPS_TOKEN", "")
    queues = AsyncMock(return_value=['hospital_queue_queued{queue="archive_ocr"} 4'])
    monkeypatch.setattr(controller, "queue_samples", queues)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        assert (await client.get(url)).status_code == 404
        monkeypatch.setattr(settings, "HOSPITAL_OPS_TOKEN", token)
        assert (await client.get(url, headers={"Authorization": "Bearer wrong"})).status_code == 401
        queues.assert_not_awaited()
        with pytest.raises(TimeoutError), observe("clause_model"):
            raise TimeoutError
        stats = await client.get(url, headers={"Authorization": "Bearer " + token})
        assert stats.status_code == 200 and stats.headers["cache-control"] == "private, no-store"
        assert 'hospital_dependency_up{dependency="database"} 1' in stats.text
        assert 'hospital_queue_queued{queue="archive_ocr"} 4' in stats.text
        assert 'hospital_worker_up{worker="metric_run"} 1' in stats.text
        assert 'hospital_worker_up{worker="meeting_decision"} 0' in stats.text
        assert 'hospital_operation_duration_seconds_count{operation="clause_model",outcome="error"} 1' in stats.text
        assert token not in stats.text and "tenant_id" not in stats.text
        queues.side_effect = TimeoutError
        redis.ping.side_effect = RuntimeError
        degraded = (await client.get(url, headers={"Authorization": "Bearer " + token})).text
        assert 'hospital_dependency_up{dependency="database"} 0' in degraded
        assert 'hospital_dependency_up{dependency="redis"} 0' in degraded
        assert 'hospital_worker_up{worker="metric_run"} 0' in degraded
        assert "hospital_queue_queued" not in degraded

        monkeypatch.setattr(settings, "REDIS_URL", "redis://worker-fixture/0")
        worker_redis = AsyncMock()
        worker_redis.mget.return_value = ["1", None]
        monkeypatch.setattr(controller, "get_async_redis_client", AsyncMock(return_value=worker_redis))
        separate = (await client.get(url, headers={"Authorization": "Bearer " + token})).text
        assert 'hospital_dependency_up{dependency="redis"} 0' in separate
        assert 'hospital_dependency_up{dependency="worker_redis"} 1' in separate
        assert 'hospital_worker_up{worker="metric_run"} 1' in separate


@pytest.mark.asyncio
async def test_worker_health_expires_inactive_loops():
    pipeline = Mock()
    pipeline.execute = AsyncMock()
    redis = Mock()
    redis.pipeline.return_value = pipeline
    await publish_worker_health({"redis": redis, "metric_run": Mock(done=lambda: False), "meeting_decision": Mock(done=lambda: True)})
    pipeline.set.assert_called_once_with(HEARTBEAT + "metric_run", "1", ex=35)
    pipeline.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_search_rehearsal_fails_on_leaked_or_missing_results():
    def transport(rows):
        return httpx.MockTransport(lambda request: httpx.Response(200, json={"data": {"items": rows}}))

    async with (
        httpx.AsyncClient(transport=transport([{"id": 7}]), base_url="http://fixture") as allowed,
        httpx.AsyncClient(transport=transport([]), base_url="http://fixture") as denied,
    ):
        success = await sample(allowed, {"q": "test"}, 7, 3000, 4, 20, denied_client=denied)
        assert success["ok"] and success["requests"] == 20
        failed = await sample(allowed, {"q": "test"}, 8, 3000, 4, 20, denied_client=allowed)
        assert not failed["ok"]
        assert failed["failures"] == {"expected_version_missing": 20, "unexpected_unauthorized_results": 1}
