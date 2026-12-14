"""Create only the platform tables needed by Alembic on an empty dev database."""

import asyncio

from sqlalchemy import inspect

from app.api.v1.module_platform.package.model import PackageModel
from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel
from app.config.setting import settings
from app.core.base_model import MappedBase
from app.core.database import async_engine


def create_prerequisites(connection) -> None:
    if inspect(connection).get_table_names():
        raise SystemExit("Bootstrap requires an empty database. Check `alembic current` for an existing database.")

    MappedBase.metadata.create_all(
        connection,
        tables=[PackageModel.__table__, TenantModel.__table__, DeptModel.__table__, UserModel.__table__],
    )


async def main() -> None:
    if settings.DATABASE_TYPE != "postgres" or settings.DATABASE_HOST not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("Use this bootstrap only with a local PostgreSQL development database.")

    try:
        async with async_engine.begin() as connection:
            await connection.run_sync(create_prerequisites)
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
