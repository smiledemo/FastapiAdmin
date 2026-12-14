"""Run versioned GX Core checks in a separate Python runtime."""

import asyncio
import hashlib
import json
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC
from os import fstat
from pathlib import Path
from typing import Literal, Protocol

import asyncpg
from pydantic import Field, FiniteFloat, PositiveInt, StrictBool, StrictInt, StrictStr, ValidationError, model_validator

from .collection_reconciliation import snapshot_relation, snapshot_summary, staging_connection
from .collector_adapter import CollectorError, Identifier
from .schema import AccessReference, Input

ENGINE_VERSION = "1.9.3"
MAX_SNAPSHOT_BYTES = 12 * 1024 * 1024


class QualityError(Exception):
    """Stable diagnostic code without source values or engine output."""


class Rule(Input):
    id: AccessReference
    field: Identifier
    kind: Literal["not_null", "unique", "in_set", "between"]
    max_unexpected: int = Field(default=0, ge=0, le=100_000)
    values: list[StrictStr | StrictInt | StrictBool] | None = Field(default=None, min_length=1, max_length=200)
    minimum: StrictInt | FiniteFloat | None = None
    maximum: StrictInt | FiniteFloat | None = None

    @model_validator(mode="after")
    def validate_parameters(self):
        bounded = self.minimum is not None or self.maximum is not None
        if (self.kind == "between") != bounded or (self.kind == "in_set") != (self.values is not None):
            raise ValueError("规则参数与检查类型不匹配")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("数值下限须小于或等于上限")
        return self


class QualityProfile(Input):
    tenant_id: PositiveInt
    interface_id: PositiveInt
    template: AccessReference
    template_version: AccessReference
    source_revision: int = Field(ge=0)
    rules_version: AccessReference
    allow_empty: bool = False
    rules: list[Rule] = Field(min_length=1, max_length=32)

    def binding_key(self):
        return self.tenant_id, self.interface_id, self.template, self.template_version, self.source_revision

    @property
    def digest(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class QualityProfiles(Input):
    profiles: list[QualityProfile] = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def unique_profiles(self):
        if len({profile.binding_key() for profile in self.profiles}) != len(self.profiles):
            raise ValueError("同一采集模板版本只能使用一套当前质控规则")
        if any(len({rule.id for rule in profile.rules}) != len(profile.rules) for profile in self.profiles):
            raise ValueError("同一版本的规则编号须唯一")
        return self


class QualityInput(Input):
    request_key: AccessReference
    rules_version: AccessReference


class CheckResult(Input):
    id: AccessReference
    element_count: int = Field(strict=True, ge=0)
    unexpected_count: int = Field(strict=True, ge=0)
    failure_mask: str = Field(max_length=16700)


class EngineResult(Input):
    version: Literal["1.9.3"]
    results: list[CheckResult] = Field(min_length=1, max_length=32)


def load_profiles(path):
    if not path:
        raise QualityError("quality_configuration_unavailable")
    try:
        with Path(path).open("rb") as stream:
            if fstat(stream.fileno()).st_mode & 0o077:
                raise QualityError("quality_configuration_permissions")
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise QualityError("quality_configuration_invalid")
        return QualityProfiles.model_validate_json(raw)
    except (OSError, ValidationError):
        raise QualityError("quality_configuration_invalid") from None


class QualityAdapter(Protocol):
    async def evaluate(self, rules: list[Rule], rows: list[bytes]) -> EngineResult: ...


@dataclass(frozen=True)
class QualitySnapshot:
    digest: str
    rows: list[bytes]
    locators: list[tuple[str, str]]


class GXCoreAdapter:
    def __init__(self, python: str):
        self.python = Path(python)

    async def evaluate(self, rules, rows):
        if not self.python.is_absolute():
            raise QualityError("quality_engine_unavailable")
        columns = sorted({rule.field for rule in rules})
        header = json.dumps({"rules": [rule.model_dump() for rule in rules], "columns": columns}, ensure_ascii=False).encode()
        payload = header[:-1] + b',"rows":[' + b",".join(rows) + b"]}"
        try:
            child = await asyncio.create_subprocess_exec(
                str(self.python),
                str(Path(__file__).with_name("quality_gx_runner.py")),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env={"PYTHONIOENCODING": "utf-8", "GX_ANALYTICS_ENABLED": "false"},
            )
        except OSError:
            raise QualityError("quality_engine_unavailable") from None
        try:
            async with asyncio.timeout(45):
                output, _ = await child.communicate(payload)
        except TimeoutError:
            raise QualityError("quality_engine_timeout") from None
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    child.kill()
                await child.wait()
        if child.returncode != 0 or len(output) > 560_000:
            raise QualityError("quality_engine_failed")
        try:
            return EngineResult.model_validate_json(output)
        except ValidationError:
            raise QualityError("quality_engine_invalid_result") from None


async def quality_snapshot(binding, run, rules=None, *, fields=None):
    """Read aggregate evidence and optionally only rule fields in the same snapshot."""
    try:
        async with staging_connection(binding) as db:
            stats = await snapshot_summary(db, binding, run)
            if stats["actual_rows"] != run.row_count or any(stats[key] for key in ("null_keys", "duplicate_keys", "outside_bounds")):
                raise QualityError("quality_snapshot_invalid")
            rows = []
            locators = []
            if rules is not None:
                fields = {rule.field for rule in rules}
            if fields is not None:
                columns = ", ".join(f'"{name}"' for name in sorted(fields | set(binding.watermark)))
                time_field, id_field = (f'"{name}"' for name in binding.watermark)
                size = 0
                async for row in db.cursor(
                    f"""
                    SELECT CASE WHEN sum(octet_length(payload)) OVER () <= $1 THEN payload END, changed_at, event_id
                    FROM (
                        SELECT (to_jsonb(projected) - $2::text[])::text AS payload,
                               {time_field} AS changed_at, {id_field} AS event_id
                        FROM (
                            SELECT {columns} FROM {snapshot_relation(binding, run)}
                            ORDER BY {time_field}, {id_field} LIMIT {run.row_count + 1}
                        ) AS projected
                    ) AS encoded
                    ORDER BY changed_at, event_id
                """,
                    MAX_SNAPSHOT_BYTES,
                    sorted(set(binding.watermark) - fields),
                ):
                    if row[0] is None:
                        raise QualityError("quality_snapshot_too_large")
                    value = row[0].encode()
                    size += len(value)
                    if size > MAX_SNAPSHOT_BYTES:
                        raise QualityError("quality_snapshot_too_large")
                    rows.append(value)
                    locators.append((row[1].replace(tzinfo=UTC).isoformat(), str(row[2])))
            return QualitySnapshot(stats["sha256"], rows, locators)
    except (TimeoutError, OSError, asyncpg.PostgresError, asyncpg.InterfaceError, CollectorError):
        raise QualityError("quality_snapshot_unavailable") from None
