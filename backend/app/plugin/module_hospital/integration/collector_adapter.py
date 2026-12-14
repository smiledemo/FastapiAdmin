"""SeaTunnel Zeta 2.3.12 transport and the allowlisted PostgreSQL job template."""

import asyncio
import json
from datetime import UTC, datetime, time
from os import fstat
from pathlib import Path
from typing import Annotated, Protocol
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from pydantic import AwareDatetime, Field, PositiveInt, SecretStr, StringConstraints, ValidationError, field_validator, model_validator

from .schema import AccessReference, CredentialReference, Input

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z_][a-z0-9_]{0,62}$")]
Host = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$")]
LOOPBACK = {"localhost", "127.0.0.1"}
ACTIVE = {"submitting", "unknown", "pending", "running", "canceling"}
ENGINE_STATUS = {
    "INITIALIZING": "pending",
    "CREATED": "pending",
    "PENDING": "pending",
    "SCHEDULED": "pending",
    "RUNNING": "running",
    "FAILING": "running",
    "CANCELING": "canceling",
    "CANCELED": "canceled",
    "FAILED": "failed",
    "FINISHED": "succeeded",
}


class CollectorError(Exception):
    """The code may be published to authorized operators. Provider bodies stay private."""


def metric_count(metrics, name):
    value = metrics.get(name) if isinstance(metrics, dict) else None
    if type(value) is str and value.isascii() and value.isdecimal() and len(value) < 19:
        value = int(value)
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise CollectorError("engine_result_unavailable")
    return value


class Cursor(Input):
    changed_at: AwareDatetime
    event_id: int = Field(ge=0, le=2**63 - 1)

    @field_validator("changed_at")
    @classmethod
    def normalize_time(cls, value):
        return value.astimezone(UTC)

    def key(self):
        return self.changed_at, self.event_id


class CollectionInput(Input):
    interface_id: PositiveInt
    request_key: AccessReference
    template: AccessReference
    fields: list[Identifier] = Field(min_length=1, max_length=200)
    lower: Cursor | None = None
    upper: Cursor | None = None

    @model_validator(mode="after")
    def verify_bounds(self):
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("字段不得重复")
        if bool(self.lower) != bool(self.upper) or (self.lower and self.lower.key() >= self.upper.key()):
            raise ValueError("增量水位须提供有效的下界及上界")
        return self


class DatabaseEndpoint(Input):
    host: Host
    port: int = Field(ge=1, le=65535)
    database: Identifier
    user: Identifier
    password: SecretStr

    def jdbc(self, timeout, *, read_only=False):
        options = {
            "sslmode": "disable" if self.host in LOOPBACK else "verify-full",
            "connectTimeout": min(5, timeout),
            "socketTimeout": timeout,
        }
        if read_only:
            options["options"] = f"-c default_transaction_read_only=on -c statement_timeout={timeout * 1000}"
        return f"jdbc:postgresql://{self.host}:{self.port}/{self.database}?{urlencode(options)}"

    def connector(self, timeout, *, read_only=False):
        return {
            "url": self.jdbc(timeout, read_only=read_only),
            "driver": "org.postgresql.Driver",
            "user": self.user,
            "password": self.password.get_secret_value(),
        }


class Binding(Input):
    tenant_id: PositiveInt
    interface_id: PositiveInt
    source_revision: int = Field(ge=0)
    template: AccessReference
    version: AccessReference
    target_ref: AccessReference
    credential_ref: CredentialReference
    network_ref: AccessReference
    source: DatabaseEndpoint
    source_schema: Identifier
    source_table: Identifier
    staging: DatabaseEndpoint
    staging_schema: Identifier
    columns: list[Identifier] = Field(min_length=1, max_length=200)
    order_by: list[Identifier] = Field(min_length=1, max_length=20)
    watermark: tuple[Identifier, Identifier] | None = None
    service_window: str = Field(min_length=1, max_length=120)
    timezone: str
    window_start: time
    window_end: time

    @model_validator(mode="after")
    def verify_template(self):
        def identity(endpoint):
            host = endpoint.host.rstrip(".").lower()
            return ("localhost" if host in LOOPBACK else host, endpoint.port, endpoint.database)

        if identity(self.source) == identity(self.staging):
            raise ValueError("源库与暂存库须隔离")
        if len(set(self.columns)) != len(self.columns) or set(self.required_fields) - set(self.columns):
            raise ValueError("排序及水位字段须来自模板")
        if self.watermark and len(set(self.watermark)) != 2:
            raise ValueError("组合水位字段须不同")
        ZoneInfo(self.timezone)
        if self.window_start.tzinfo or self.window_end.tzinfo:
            raise ValueError("服务窗口时间须使用模板时区")
        return self

    @property
    def required_fields(self):
        return {*self.order_by, *(self.watermark or ())}

    def within_window(self, now: datetime):
        local = now.replace(tzinfo=UTC).astimezone(ZoneInfo(self.timezone)).time()
        if self.window_start == self.window_end:
            return True
        if self.window_start < self.window_end:
            return self.window_start <= local < self.window_end
        return local >= self.window_start or local < self.window_end


class CollectorConfig(Input):
    endpoint: str
    engine_ref: AccessReference
    basic_user: SecretStr | None = None
    basic_password: SecretStr | None = None
    bindings: list[Binding] = Field(min_length=1)

    @model_validator(mode="after")
    def verify_endpoint(self):
        url = urlsplit(self.endpoint)
        if (
            not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or (url.scheme != "https" and not (url.scheme == "http" and url.hostname in LOOPBACK))
        ):
            raise ValueError("采集引擎须使用隔离的 HTTPS 入口")
        if (self.basic_user is None) != (self.basic_password is None):
            raise ValueError("引擎账号与密码必须同时配对")
        keys = {(item.tenant_id, item.interface_id, item.template) for item in self.bindings}
        if len(keys) != len(self.bindings):
            raise ValueError("采集模板重复")
        return self


def load_config(path: str):
    if not path:
        raise CollectorError("collector_not_configured")
    try:
        with Path(path).open("rb") as stream:
            if fstat(stream.fileno()).st_mode & 0o077:
                raise CollectorError("collector_configuration_permissions")
            contents = stream.read(256 * 1024 + 1)
        if len(contents) > 256 * 1024:
            raise CollectorError("collector_configuration_invalid")
        return CollectorConfig.model_validate_json(contents)
    except (OSError, ValidationError, ZoneInfoNotFoundError):
        raise CollectorError("collector_configuration_invalid") from None


def snapshot_name(tenant_id: int, external_id: str):
    return f"snapshot_t{tenant_id}_r{external_id}"


def job_config(binding: Binding, request: CollectionInput, *, timeout: int, limit: int, snapshot: str):
    def quoted(column):
        return f'"{column}"'

    # Zeta's JDBC sink stores PostgreSQL timestamps without an offset. Project a
    # UTC wall time so the cursor is independent of the engine's JVM timezone.
    cursor_field = binding.watermark[0] if binding.watermark else None
    fields = ", ".join(f"{quoted(field)} AT TIME ZONE 'UTC' AS {quoted(field)}" if field == cursor_field else quoted(field) for field in request.fields)
    relation = f"{quoted(binding.source_schema)}.{quoted(binding.source_table)}"
    where = ""
    order = binding.order_by
    if binding.watermark:
        column, tie = map(quoted, binding.watermark)
        low_time, low_id = request.lower.key()
        high_time, high_id = request.upper.key()
        where = f" WHERE ({column}, {tie}) > (TIMESTAMPTZ '{low_time.isoformat()}', {low_id}) AND ({column}, {tie}) <= (TIMESTAMPTZ '{high_time.isoformat()}', {high_id})"
        order = list(dict.fromkeys([*binding.watermark, *order]))
    query = f"SELECT {fields} FROM {relation}{where} ORDER BY {', '.join(map(quoted, order))} LIMIT {limit}"
    return {
        "env": {"job.mode": "BATCH", "parallelism": 1, "job.retry.times": 0},
        "source": [
            {
                "plugin_name": "Jdbc",
                **binding.source.connector(timeout, read_only=True),
                "query": query,
                "fetch_size": min(limit, 1000),
            }
        ],
        "sink": [
            {
                "plugin_name": "Jdbc",
                **binding.staging.connector(timeout),
                "database": binding.staging.database,
                "table": f"{binding.staging_schema}.{snapshot}",
                "generate_sink_sql": True,
                "enable_upsert": False,
                "batch_size": min(limit, 1000),
                "schema_save_mode": "CREATE_SCHEMA_WHEN_NOT_EXIST",
                "data_save_mode": "APPEND_DATA",
            }
        ],
    }


class CollectorAdapter(Protocol):
    async def submit(self, external_id: str, config: dict) -> None: ...
    async def status(self, external_id: str) -> dict | None: ...
    async def cancel(self, external_id: str) -> None: ...
    async def result(self, external_id: str) -> int: ...


class SeaTunnelCollector:
    def __init__(self, config: CollectorConfig, transport=None):
        self.config = config
        self.transport = transport

    async def _call(self, method, path, **kwargs):
        auth = None
        if self.config.basic_user is not None:
            auth = (self.config.basic_user.get_secret_value(), self.config.basic_password.get_secret_value())
        try:
            async with (
                asyncio.timeout(20),
                httpx.AsyncClient(
                    timeout=httpx.Timeout(18, connect=4),
                    auth=auth,
                    trust_env=False,
                    transport=self.transport,
                ) as client,
                client.stream(method, self.config.endpoint.rstrip("/") + path, **kwargs) as response,
            ):
                response.raise_for_status()
                buffer = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(buffer) + len(chunk) > 2 * 1024 * 1024:
                        raise CollectorError("engine_invalid_response")
                    buffer.extend(chunk)
            data = json.loads(buffer)
        except (TimeoutError, httpx.HTTPError, ValueError, RecursionError):
            raise CollectorError("engine_unavailable") from None
        if not isinstance(data, dict):
            raise CollectorError("engine_invalid_response")
        return data

    @staticmethod
    def job_name(external_id):
        return f"hospital-collector-{external_id}"

    async def submit(self, external_id, config):
        name = self.job_name(external_id)
        data = await self._call("POST", "/submit-job", params={"jobId": external_id, "jobName": name}, json=config)
        if str(data.get("jobId")) != external_id or data.get("jobName") != name:
            raise CollectorError("engine_invalid_response")

    async def status(self, external_id):
        data = await self._call("GET", f"/job-info/{external_id}")
        if str(data.get("jobId")) != external_id:
            raise CollectorError("engine_invalid_response")
        if set(data) == {"jobId"}:
            return None
        if data.get("jobName") != self.job_name(external_id):
            raise CollectorError("engine_job_mismatch")
        status = data.get("jobStatus")
        if not isinstance(status, str):
            raise CollectorError("engine_invalid_response")
        return {"status": ENGINE_STATUS.get(status, "unknown"), "metrics": data.get("metrics")}

    async def cancel(self, external_id):
        data = await self._call("POST", "/stop-job", json={"jobId": external_id, "isStopWithSavePoint": False})
        if str(data.get("jobId")) != external_id:
            raise CollectorError("engine_invalid_response")

    async def result(self, external_id):
        info = await self.status(external_id)
        if not info or info["status"] != "succeeded":
            raise CollectorError("engine_result_unavailable")
        return metric_count(info["metrics"], "SinkWriteCount")
