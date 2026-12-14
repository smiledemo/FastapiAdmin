"""Check, stage and verify a historical archive manifest as an archive operator."""

import argparse
import asyncio
import json
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.core.database import async_db_session, async_engine

from ...access import active_hospital, utcnow
from ..storage import S3Storage
from .runner import ArchiveMigration
from .schema import MigrationManifest

MAX_MANIFEST_SIZE = 4 * 1024 * 1024


async def run(args):
    with args.manifest.open("rb") as source:
        raw = source.read(MAX_MANIFEST_SIZE + 1)
    if len(raw) > MAX_MANIFEST_SIZE:
        raise ValueError("迁移清单不得超过 4 MiB")
    manifest = MigrationManifest.model_validate_json(raw)
    async with async_db_session() as db:
        tenant_id = await db.scalar(select(TenantModel.id).where(
            TenantModel.code == args.tenant, active_hospital(utcnow()),
        ))
    if tenant_id is None:
        raise ValueError("未找到有效医院租户")
    migration = ArchiveMigration(async_db_session, S3Storage(), tenant_id, args.operator_id)
    if args.command == "verify":
        return await migration.verify(manifest, args.phase)
    root = args.source_dir.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("源目录不可用")
    if args.command == "check":
        return await migration.check(manifest, root, args.phase)
    return await migration.stage(manifest, root, args.phase, args.limit)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--operator-id", required=True, type=int)
    parser.add_argument("--manifest", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "stage", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--phase", default="sample", choices=("sample", "bulk") if name == "stage" else ("sample", "bulk", "all"))
        if name != "verify":
            command.add_argument("--source-dir", required=True, type=Path)
        if name == "stage":
            command.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    if args.command == "stage" and not 1 <= args.limit <= 100:
        parser.error("--limit 须为 1 至 100")
    try:
        result = await run(args)
    except ValidationError as exc:
        result = {"ok": False, "errors": exc.errors(include_input=False, include_context=False, include_url=False)}
    except HTTPException as exc:
        result = {"ok": False, "error": exc.detail}
    except (OSError, ValueError) as exc:
        result = {"ok": False, "error": str(exc) if isinstance(exc, ValueError) else "无法读取迁移清单或源目录"}
    finally:
        await async_engine.dispose()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
