"""ARQ 后台队列的 Redis 异步客户端与连接池管理。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from redis.asyncio import Redis

from app.config.setting import settings

_async_redis_client: Redis | None = None
_async_redis_lock: asyncio.Lock | None = None


def get_redis_url() -> str:
    """返回 Redis 连接地址，优先使用完整连接串配置。"""
    return settings.REDIS_URL or settings.REDIS_URI


def get_arq_redis_settings() -> Any:
    """创建 ARQ 使用的 RedisSettings。"""
    try:
        from arq.connections import RedisSettings
    except Exception as e:
        raise RuntimeError("arq dependency is required") from e

    return replace(
        RedisSettings.from_dsn(get_redis_url()),
        max_connections=settings.POOL_SIZE,
    )


async def create_arq_redis_pool() -> Any:
    """创建 ARQ Redis 连接池。"""
    try:
        from arq.connections import create_pool
    except Exception as e:
        raise RuntimeError("arq dependency is required") from e

    return await create_pool(get_arq_redis_settings())


async def create_async_redis_client() -> Redis:
    """创建异步 Redis 客户端。"""
    return Redis.from_url(
        get_redis_url(),
        encoding="utf-8",
        decode_responses=True,
        health_check_interval=20,
        max_connections=settings.POOL_SIZE,
        socket_timeout=settings.POOL_TIMEOUT,
    )


def _get_async_redis_lock() -> asyncio.Lock:
    global _async_redis_lock
    if _async_redis_lock is None:
        _async_redis_lock = asyncio.Lock()
    return _async_redis_lock


async def get_async_redis_client() -> Redis:
    """获取共享异步 Redis 客户端。"""
    global _async_redis_client
    if _async_redis_client is not None:
        return _async_redis_client

    async with _get_async_redis_lock():
        if _async_redis_client is None:
            _async_redis_client = await create_async_redis_client()
        return _async_redis_client


async def _close_async_client(client: Redis) -> None:
    try:
        await client.aclose()
    except Exception:
        pass


async def close_async_redis_client() -> None:
    """关闭共享异步 Redis 客户端。"""
    global _async_redis_client
    if _async_redis_client is None:
        return
    await _close_async_client(_async_redis_client)
    _async_redis_client = None
