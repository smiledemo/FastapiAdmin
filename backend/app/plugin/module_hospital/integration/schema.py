from datetime import UTC, date
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, StringConstraints, model_validator

SYSTEMS = {
    "HIS": "医院信息系统",
    "EMR": "电子病历",
    "LIS": "检验信息系统",
    "PACS": "影像系统",
    "RECORDS": "病案",
    "FINANCE": "财务",
    "HR": "人力",
    "OA": "办公自动化",
    "DATA_CENTER": "数据中心",
}
System = Literal["HIS", "EMR", "LIS", "PACS", "RECORDS", "FINANCE", "HR", "OA", "DATA_CENTER"]
StandardPurpose = Literal["assessment_reference", "provincial_dataset", "national_reference"]
Kind = Literal["interface", "standard"]
Status = Literal["draft", "submitted", "confirmed", "excluded"]
Code = Annotated[str, StringConstraints(to_upper=True, pattern=r"^[A-Z0-9][A-Z0-9_-]{0,47}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=250)]
Title = Annotated[str, StringConstraints(min_length=1, max_length=120)]
FieldName = Annotated[str, StringConstraints(min_length=1, max_length=80)]
Checksum = Annotated[str, StringConstraints(to_lower=True, pattern=r"^[a-fA-F0-9]{64}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SourceField(Input):
    name: FieldName
    data_type: Title
    meaning: Text
    code_reference: Text | None = None


class InterfaceDetails(Input):
    system: System
    product: Title | None = None
    vendor: Title | None = None
    source_version: Title | None = None
    protocol: Literal["database", "api", "file", "message", "other"] | None = None
    topology: Literal["data_center", "read_replica", "approved_source", "offline_extract"] | None = None
    interface_reference: Text | None = None
    grain: Text | None = None
    encoding: Text | None = None
    fields: list[SourceField] = Field(default_factory=list, max_length=200)
    primary_key: list[FieldName] = Field(default_factory=list, max_length=20)
    change_mode: Literal["snapshot", "watermark", "cdc"] | None = None
    watermark_field: FieldName | None = None
    deletion: Literal["snapshot_diff", "tombstone", "soft_delete", "no_deletes"] | None = None
    frequency: Title | None = None
    service_window: Title | None = None
    owner_id: PositiveInt | None = None
    department_id: PositiveInt | None = None
    failure_policy: Text | None = None
    protection: Literal["metadata", "aggregate", "masked_record", "sensitive_record"] | None = None
    sample_reference: Text | None = None

    @model_validator(mode="after")
    def verify_fields(self):
        names = {field.name for field in self.fields}
        if len(names) != len(self.fields) or len(set(self.primary_key)) != len(self.primary_key):
            raise ValueError("字段或主键重复")
        if set(self.primary_key) - names or (self.watermark_field and self.watermark_field not in names):
            raise ValueError("主键和水位字段须来自已登记字段")
        if self.watermark_field and self.change_mode != "watermark":
            raise ValueError("仅水位增量采集可填写水位字段")
        return self


class StandardDetails(Input):
    purpose: StandardPurpose
    publisher: Title | None = None
    version: Title | None = None
    source_reference: Text | None = None
    sha256: Checksum | None = None
    published_on: date | None = None
    effective_from: date | None = None
    effective_until: date | None = None
    scope: Text | None = None

    @model_validator(mode="after")
    def verify_dates(self):
        if self.effective_from and self.effective_until and self.effective_until < self.effective_from:
            raise ValueError("有效期结束须不早于起始日")
        return self


class InterfaceInput(Input):
    kind: Literal["interface"]
    code: Code
    title: Title
    details: InterfaceDetails


class StandardInput(Input):
    kind: Literal["standard"]
    code: Code
    title: Title
    details: StandardDetails


class InventoryInput(Input):
    entry: Annotated[InterfaceInput | StandardInput, Field(discriminator="kind")]
    revision: NonNegativeInt | None = None


class InventoryAction(Input):
    action: Literal["submit", "submit_exclusion", "approve", "return", "reopen", "withdraw"]
    revision: NonNegativeInt
    reason: Text


AccessReference = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")]
CredentialReference = Annotated[str, StringConstraints(pattern=r"^cred:[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")]


class ReadAuthorizationInput(Input):
    interface_id: PositiveInt
    source_revision: NonNegativeInt
    target_ref: AccessReference
    fields: list[FieldName] = Field(min_length=1, max_length=200)
    credential_ref: CredentialReference | None = None
    network_ref: AccessReference | None = None
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    timeout_seconds: int = Field(ge=1, le=120)
    max_rows_per_request: int = Field(ge=1, le=100_000)
    min_interval_seconds: int = Field(ge=1, le=86_400)
    reason: Text

    @model_validator(mode="after")
    def verify_scope(self):
        self.starts_at = self.starts_at.astimezone(UTC)
        self.ends_at = self.ends_at.astimezone(UTC)
        if self.ends_at <= self.starts_at:
            raise ValueError("截止时间须晚于开始时间")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("授权字段不得重复")
        return self


class ReadAuthorizationAction(Input):
    action: Literal["approve", "reject", "withdraw", "revoke"]
    revision: NonNegativeInt
    reason: Text
    evidence_ref: AccessReference | None = None

    @model_validator(mode="after")
    def verify_evidence(self):
        if (self.action == "approve") != (self.evidence_ref is not None):
            raise ValueError("通过审批时须提供院方授权与只读权限核查凭据编号")
        return self
