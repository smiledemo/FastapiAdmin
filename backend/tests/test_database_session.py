from sqlalchemy import Column, Integer, MetaData, Table, insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import AutoCommitAsyncSession


async def _create_test_sessionmaker():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    metadata = MetaData()
    records = Table("records", metadata, Column("id", Integer, primary_key=True))
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, class_=AutoCommitAsyncSession, expire_on_commit=False), records


async def test_async_session_context_commits_on_success():
    engine, session_factory, records = await _create_test_sessionmaker()
    try:
        async with session_factory() as session:
            await session.execute(insert(records).values(id=1))

        async with session_factory() as session:
            assert await session.scalar(select(records.c.id)) == 1
    finally:
        await engine.dispose()


async def test_async_session_context_rolls_back_on_error():
    engine, session_factory, records = await _create_test_sessionmaker()
    try:
        try:
            async with session_factory() as session:
                await session.execute(insert(records).values(id=1))
                raise RuntimeError("rollback")
        except RuntimeError:
            pass

        async with session_factory() as session:
            assert await session.scalar(select(records.c.id)) is None
    finally:
        await engine.dispose()


async def test_sessionmaker_begin_remains_compatible():
    engine, session_factory, records = await _create_test_sessionmaker()
    try:
        async with session_factory.begin() as session:
            await session.execute(insert(records).values(id=1))

        async with session_factory() as session:
            assert await session.scalar(select(records.c.id)) == 1
    finally:
        await engine.dispose()
