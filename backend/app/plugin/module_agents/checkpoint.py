"""Agent 的 PostgreSQL checkpoint 连接池与表初始化。"""

import asyncio

from app.config.setting import settings

_pool = None
_lock = asyncio.Lock()


async def get_checkpointer():
    """按需初始化持久化存储，为每次构图创建独立 saver。"""
    global _pool
    if settings.DATABASE_TYPE != "postgres":
        raise RuntimeError("Agent checkpoint 需要 PostgreSQL，请配置 DATABASE_TYPE=postgres")

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg_pool import AsyncConnectionPool
    from sqlalchemy.engine import make_url

    async with _lock:
        if _pool is None:
            conninfo = make_url(settings.DB_URI).set(drivername="postgresql").render_as_string(hide_password=False)
            pool = AsyncConnectionPool(
                conninfo=conninfo, open=False, min_size=1,
                max_size=max(2, settings.POOL_SIZE),
                kwargs={"autocommit": True, "prepare_threshold": 0},
                check=AsyncConnectionPool.check_connection,
            )
            try:
                await pool.open(wait=True)
                async with pool.connection() as connection:
                    await connection.execute("SELECT pg_advisory_lock(94721802)")
                    try:
                        await AsyncPostgresSaver(connection).setup()
                    finally:
                        await connection.execute("SELECT pg_advisory_unlock(94721802)")
            except BaseException:
                await pool.close()
                raise
            _pool = pool
    return AsyncPostgresSaver(_pool)


async def close_checkpointer() -> None:
    """关闭进程持有的 checkpoint 连接池。"""
    global _pool
    async with _lock:
        if _pool is not None:
            await _pool.close()
            _pool = None
