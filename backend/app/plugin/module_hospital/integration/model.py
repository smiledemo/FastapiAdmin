from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, LargeBinary, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ..model import HospitalRow


class IntegrationInventory(HospitalRow):
    __tablename__ = "hospital_integration_inventory"
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "code", name="uq_integration_inventory_code"),
        CheckConstraint("kind IN ('interface', 'standard')", name="ck_integration_inventory_kind"),
        CheckConstraint("status IN ('draft', 'submitted', 'confirmed', 'excluded')", name="ck_integration_inventory_status"),
        Index("ix_integration_inventory_group", "tenant_id", "kind", "group_code", "status"),
    )

    kind: Mapped[str] = mapped_column(String(12))
    code: Mapped[str] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(String(120))
    group_code: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(12))
    revision: Mapped[int]
    payload: Mapped[dict] = mapped_column(JSON)
    exclusion: Mapped[bool]
    last_editor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    note: Mapped[str | None] = mapped_column(String(250))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class IntegrationReadAuthorization(HospitalRow):
    __tablename__ = "hospital_integration_read_authorization"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'withdrawn', 'revoked')",
            name="ck_integration_read_auth_status",
        ),
        CheckConstraint("ends_at > starts_at", name="ck_integration_read_auth_period"),
        Index("ix_integration_read_auth_source", "tenant_id", "interface_id", "status", "ends_at"),
    )

    interface_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_inventory.id"))
    source_revision: Mapped[int]
    revision: Mapped[int]
    status: Mapped[str] = mapped_column(String(12))
    terms: Mapped[dict] = mapped_column(JSON)
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    submitted_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    evidence_ref: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(250))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class IntegrationCollectorRun(HospitalRow):
    __tablename__ = "hospital_integration_collector_run"
    __table_args__ = (
        UniqueConstraint("tenant_id", "request_key", name="uq_integration_collector_request"),
        UniqueConstraint("external_id", name="uq_integration_collector_external_id"),
        CheckConstraint(
            "status IN ('submitting', 'unknown', 'pending', 'running', 'canceling', 'canceled', 'failed', 'succeeded')",
            name="ck_integration_collector_status",
        ),
        Index("ix_integration_collector_source", "tenant_id", "interface_id", "created_at"),
    )

    interface_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_inventory.id"))
    authorization_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_read_authorization.id"))
    submitted_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(120))
    external_id: Mapped[str] = mapped_column(String(19))
    engine_ref: Mapped[str] = mapped_column(String(120))
    template_version: Mapped[str] = mapped_column(String(120))
    binding_hash: Mapped[str] = mapped_column(String(64))
    snapshot_ref: Mapped[str] = mapped_column(String(130))
    request: Mapped[dict] = mapped_column(JSON)
    row_limit: Mapped[int]
    row_count: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(12))
    diagnostic: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime)


class IntegrationCollectionStream(HospitalRow):
    __tablename__ = "hospital_integration_collection_stream"
    __table_args__ = (
        UniqueConstraint("tenant_id", "interface_id", "template", "source_revision", "template_version", name="uq_collection_stream_version"),
    )

    interface_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_inventory.id"))
    source_revision: Mapped[int]
    template: Mapped[str] = mapped_column(String(120))
    template_version: Mapped[str] = mapped_column(String(120))
    binding_hash: Mapped[str] = mapped_column(String(64))
    fields: Mapped[list] = mapped_column(JSON)
    baseline: Mapped[dict] = mapped_column(JSON)
    baseline_evidence: Mapped[str] = mapped_column(String(120))
    watermark: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    advanced_at: Mapped[datetime | None] = mapped_column(DateTime)


class IntegrationCollectionBatch(HospitalRow):
    __tablename__ = "hospital_integration_collection_batch"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_collection_batch_run"),
        CheckConstraint(
            "disposition IN ('open', 'committed', 'read_limit', 'count_mismatch', 'failed', 'canceled', 'superseded', 'verified', 'invalid_snapshot')",
            name="ck_collection_batch_disposition",
        ),
        Index("ix_collection_batch_stream", "tenant_id", "stream_id", "id"),
        Index("ix_collection_batch_replay", "tenant_id", "replay_of_id", "id"),
    )

    stream_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_collection_stream.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_collector_run.id"))
    upper_evidence: Mapped[str] = mapped_column(String(120))
    disposition: Mapped[str] = mapped_column(String(16))
    source_count: Mapped[int | None] = mapped_column(BigInteger)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime)
    replay_of_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_integration_collection_batch.id", name="fk_collection_batch_replay"))
    replay_reason: Mapped[str | None] = mapped_column(String(250))
    reconciliation: Mapped[dict | None] = mapped_column(JSON)


class IntegrationQualityRun(HospitalRow):
    __tablename__ = "hospital_integration_quality_run"
    __table_args__ = (
        UniqueConstraint("tenant_id", "batch_id", "request_key", name="uq_integration_quality_request"),
        CheckConstraint("status IN ('passed', 'rejected', 'error')", name="ck_integration_quality_status"),
        Index("ix_integration_quality_batch", "tenant_id", "batch_id", "id"),
    )

    batch_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_collection_batch.id"))
    request_key: Mapped[str] = mapped_column(String(120))
    rules_version: Mapped[str] = mapped_column(String(120))
    rules_hash: Mapped[str] = mapped_column(String(64))
    rules_snapshot: Mapped[dict] = mapped_column(JSON)
    snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    engine_version: Mapped[str | None] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(12))
    diagnostic: Mapped[str | None] = mapped_column(String(64))
    results: Mapped[list] = mapped_column(JSON)
    findings: Mapped[dict | None] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class IntegrationQualityRules(HospitalRow):
    __tablename__ = "hospital_integration_quality_rules"
    __table_args__ = (
        UniqueConstraint("tenant_id", "stream_id", "version", name="uq_quality_rules_stream_version"),
        CheckConstraint("status IN ('draft', 'active', 'retired')", name="ck_quality_rules_status"),
        Index("uq_quality_rules_active", "tenant_id", "stream_id", unique=True, postgresql_where=text("status = 'active'"), sqlite_where=text("status = 'active'")),
    )

    stream_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_collection_stream.id"))
    version: Mapped[str] = mapped_column(String(120))
    profile: Mapped[dict] = mapped_column(JSON)
    profile_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    published_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime)


class StandardDataset(HospitalRow):
    __tablename__ = "hospital_standard_dataset"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_hospital_standard_dataset_code"),)

    code: Mapped[str] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class StandardDatasetVersion(HospitalRow):
    __tablename__ = "hospital_standard_dataset_version"
    __table_args__ = (UniqueConstraint("dataset_id", "version", name="uq_hospital_standard_dataset_version"),)

    dataset_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset.id"))
    previous_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_dataset_version.id"))
    source_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_inventory.id"))
    source_revision: Mapped[int]
    version: Mapped[str] = mapped_column(String(120))
    snapshot: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class StandardCodeSet(HospitalRow):
    __tablename__ = "hospital_standard_code_set"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_hospital_standard_codeset_code"),)

    code: Mapped[str] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class StandardCodeSetVersion(HospitalRow):
    __tablename__ = "hospital_standard_code_set_version"
    __table_args__ = (UniqueConstraint("code_set_id", "version", name="uq_hospital_standard_codeset_version"),)

    code_set_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_code_set.id"))
    previous_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_code_set_version.id"))
    source_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_inventory.id"))
    source_revision: Mapped[int]
    version: Mapped[str] = mapped_column(String(120))
    snapshot: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class StandardMappingVersion(HospitalRow):
    __tablename__ = "hospital_standard_mapping_version"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source_id", "dataset_id", "table_key", "version", name="uq_standard_mapping_version"),
    )

    source_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_inventory.id"))
    source_revision: Mapped[int]
    dataset_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset.id"))
    dataset_version_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset_version.id"))
    previous_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_mapping_version.id"))
    table_key: Mapped[str] = mapped_column(String(120))
    version: Mapped[str] = mapped_column(String(120))
    snapshot: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class StandardGovernanceVersion(HospitalRow):
    __tablename__ = "hospital_standard_governance_version"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dataset_id", "kind", "code", "version", name="uq_standard_governance_version"),
        CheckConstraint(
            "(kind = 'quality' AND metric_definition_id IS NULL AND metric_version_id IS NULL) OR "
            "(kind = 'caliber' AND metric_definition_id IS NOT NULL AND metric_version_id IS NOT NULL)",
            name="ck_standard_governance_kind",
        ),
    )

    dataset_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset.id"))
    dataset_version_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset_version.id"))
    previous_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_governance_version.id"))
    metric_definition_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_metric_definition.id"))
    metric_version_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_metric_version.id"))
    kind: Mapped[str] = mapped_column(String(12))
    code: Mapped[str] = mapped_column(String(48))
    version: Mapped[str] = mapped_column(String(120))
    snapshot: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class StandardReleaseBundle(HospitalRow):
    __tablename__ = "hospital_standard_release_bundle"
    __table_args__ = (UniqueConstraint("tenant_id", "dataset_id", "scope_code", "code", "version", name="uq_standard_release_bundle_version"),)

    dataset_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset.id"))
    dataset_version_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset_version.id"))
    previous_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    scope_code: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(48))
    version: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(default=0, server_default="0")
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id", name="fk_standard_release_submitter"))
    snapshot: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class StandardReleaseMetric(HospitalRow):
    __tablename__ = "hospital_standard_release_metric"
    __table_args__ = (UniqueConstraint("bundle_id", "metric_definition_id", name="uq_standard_release_metric"),)

    bundle_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    metric_definition_id: Mapped[int] = mapped_column(ForeignKey("hospital_metric_definition.id"))


class StandardReleaseReviewEvent(HospitalRow):
    __tablename__ = "hospital_standard_release_review_event"
    __table_args__ = (
        UniqueConstraint("bundle_id", "revision", name="uq_standard_release_review_revision"),
        UniqueConstraint("bundle_id", "actor_id", "request_key", name="uq_standard_release_review_request"),
    )

    bundle_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    revision: Mapped[int]
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    action: Mapped[str] = mapped_column(String(16))
    from_status: Mapped[str] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    bundle_sha256: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(250))
    evidence_ref: Mapped[str | None] = mapped_column(String(120))
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime)


class StandardReleaseTrial(HospitalRow):
    __tablename__ = "hospital_standard_release_trial"
    __table_args__ = (
        UniqueConstraint("bundle_id", "created_by", "request_key", name="uq_standard_release_trial_request"),
    )

    bundle_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    baseline_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    parameters: Mapped[dict] = mapped_column(JSON)
    evidence: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))


class StandardEffectiveEvent(HospitalRow):
    __tablename__ = "hospital_standard_effective_event"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dataset_id", "scope_code", "revision", name="uq_standard_effective_revision"),
        UniqueConstraint("tenant_id", "dataset_id", "scope_code", "actor_id", "request_key", name="uq_standard_effective_request"),
        CheckConstraint("data_until IS NULL OR data_from <= data_until", name="ck_standard_effective_period"),
        CheckConstraint("action IN ('publish','rollback','disable')", name="ck_standard_effective_action"),
    )

    dataset_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset.id"))
    scope_code: Mapped[str] = mapped_column(String(120))
    revision: Mapped[int]
    action: Mapped[str] = mapped_column(String(12))
    bundle_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    approval_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_review_event.id"))
    trial_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_trial.id"))
    bundle_sha256: Mapped[str] = mapped_column(String(64))
    trial_sha256: Mapped[str] = mapped_column(String(64))
    data_from: Mapped[date]
    data_until: Mapped[date | None]
    execution_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    reason: Mapped[str] = mapped_column(String(250))
    evidence_ref: Mapped[str] = mapped_column(String(120))
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class StandardExecutionPin(HospitalRow):
    __tablename__ = "hospital_standard_execution_pin"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dataset_id", "scope_code", "actor_id", "request_key", name="uq_standard_execution_pin_request"),
    )

    dataset_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_dataset.id"))
    scope_code: Mapped[str] = mapped_column(String(120))
    effective_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_effective_event.id"))
    bundle_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    bundle_sha256: Mapped[str] = mapped_column(String(64))
    business_on: Mapped[date]
    purpose: Mapped[str] = mapped_column(String(16))
    input_ref: Mapped[str] = mapped_column(String(120))
    input_sha256: Mapped[str] = mapped_column(String(64))
    execution_at: Mapped[datetime] = mapped_column(DateTime)
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class StandardWarehouseBatch(HospitalRow):
    __tablename__ = "hospital_standard_warehouse_batch"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_standard_warehouse_batch_tenant"),
        UniqueConstraint("pin_id", "mapping_id", name="uq_standard_warehouse_operation"),
        UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_standard_warehouse_request"),
        CheckConstraint("status IN ('ready','rejected')", name="ck_standard_warehouse_status"),
        CheckConstraint("0 <= row_count AND row_count <= source_count", name="ck_standard_warehouse_counts"),
        CheckConstraint("(status = 'ready' AND output_sha256 IS NOT NULL) OR (status = 'rejected' AND row_count = 0 AND output_sha256 IS NULL)", name="ck_standard_warehouse_output"),
    )

    pin_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_execution_pin.id"))
    bundle_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_release_bundle.id"))
    bundle_sha256: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_mapping_version.id"))
    mapping_sha256: Mapped[str] = mapped_column(String(64))
    collection_batch_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_collection_batch.id"))
    source_quality_id: Mapped[int] = mapped_column(ForeignKey("hospital_integration_quality_run.id"))
    source_sha256: Mapped[str] = mapped_column(String(64))
    table_key: Mapped[str] = mapped_column(String(120))
    business_on: Mapped[date]
    status: Mapped[str] = mapped_column(String(12))
    source_count: Mapped[int]
    row_count: Mapped[int]
    output_sha256: Mapped[str | None] = mapped_column(String(64))
    evidence: Mapped[dict] = mapped_column(JSON)
    findings: Mapped[list] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class StandardWarehouseRow(HospitalRow):
    __tablename__ = "hospital_standard_warehouse_row"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["hospital_standard_warehouse_batch.tenant_id", "hospital_standard_warehouse_batch.id"]),
        UniqueConstraint("batch_id", "ordinal", name="uq_standard_warehouse_row"),
    )

    batch_id: Mapped[int]
    ordinal: Mapped[int]
    source_locator: Mapped[list] = mapped_column(JSON)
    values: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))


class StandardSubmissionBatch(HospitalRow):
    __tablename__ = "hospital_standard_submission"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["hospital_standard_warehouse_batch.tenant_id", "hospital_standard_warehouse_batch.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_standard_submission_tenant"),
        UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_standard_submission_request"),
        CheckConstraint("revision >= 0", name="ck_standard_submission_revision"),
        CheckConstraint(
            "(predecessor_id IS NULL AND root_submission_id IS NULL AND amendment_kind IS NULL AND amendment_evidence IS NULL) OR "
            "(predecessor_id IS NOT NULL AND root_submission_id IS NOT NULL AND amendment_kind IS NOT NULL "
            "AND amendment_kind IN ('supplement','correction') AND amendment_evidence IS NOT NULL)",
            name="ck_standard_submission_amendment",
        ),
        Index("ix_standard_submission_predecessor", "tenant_id", "predecessor_id"),
        Index("uq_standard_submission_dispatched_child", "predecessor_id", unique=True, postgresql_where=text("dispatch_ref IS NOT NULL"), sqlite_where=text("dispatch_ref IS NOT NULL")),
        CheckConstraint("status IN ('draft','returned','approved','submitted','accepted','rejected','completed','processing_failed')", name="ck_standard_submission_status"),
    )

    warehouse_id: Mapped[int]
    predecessor_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_submission.id"))
    root_submission_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_submission.id"))
    amendment_kind: Mapped[str | None] = mapped_column(String(12))
    amendment_evidence: Mapped[str | None] = mapped_column(String(120))
    channel_ref: Mapped[str] = mapped_column(String(120))
    organisation_ref: Mapped[str] = mapped_column(String(120))
    warehouse_snapshot: Mapped[dict] = mapped_column(JSON)
    package_name: Mapped[str] = mapped_column(String(120))
    package_sha256: Mapped[str] = mapped_column(String(64))
    package_size: Mapped[int]
    package: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(24))
    revision: Mapped[int]
    dispatch_ref: Mapped[str | None] = mapped_column(String(120))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    reason: Mapped[str] = mapped_column(String(250))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class StandardSubmissionEvent(HospitalRow):
    __tablename__ = "hospital_standard_submission_event"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["hospital_standard_submission.tenant_id", "hospital_standard_submission.id"]),
        UniqueConstraint("batch_id", "revision", name="uq_standard_submission_event_revision"),
        UniqueConstraint("batch_id", "actor_id", "request_key", name="uq_standard_submission_event_request"),
        UniqueConstraint("tenant_id", "channel_ref", "kind", "external_ref", name="uq_standard_submission_external_ref"),
    )

    batch_id: Mapped[int]
    revision: Mapped[int]
    channel_ref: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))
    from_status: Mapped[str] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    external_ref: Mapped[str | None] = mapped_column(String(120))
    evidence: Mapped[dict] = mapped_column(JSON)
    artifact: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    artifact_sha256: Mapped[str | None] = mapped_column(String(64))
    artifact_size: Mapped[int | None]
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    recorded_at: Mapped[datetime] = mapped_column(DateTime)
    actor_id: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class StandardHistoricalRun(HospitalRow):
    __tablename__ = "hospital_standard_historical_run"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "submission_id"], ["hospital_standard_submission.tenant_id", "hospital_standard_submission.id"]),
        UniqueConstraint("submission_id", "created_by", "request_key", name="uq_standard_historical_request"),
        Index("ix_standard_historical_batch", "tenant_id", "submission_id", "id"),
    )

    submission_id: Mapped[int]
    evidence: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class StandardMatchRun(HospitalRow):
    __tablename__ = "hospital_standard_match_run"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "submission_id"], ["hospital_standard_submission.tenant_id", "hospital_standard_submission.id"]),
        UniqueConstraint("submission_id", "created_by", "request_key", name="uq_standard_match_request"),
        CheckConstraint("mode IN ('warehouse_only','province_detail')", name="ck_standard_match_mode"),
    )

    submission_id: Mapped[int]
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("hospital_standard_submission_event.id"))
    mode: Mapped[str] = mapped_column(String(20))
    parameters: Mapped[dict] = mapped_column(JSON)
    summary: Mapped[dict] = mapped_column(JSON)
    findings: Mapped[list] = mapped_column(JSON, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class StandardAttribution(HospitalRow):
    __tablename__ = "hospital_standard_attribution"
    __table_args__ = (
        UniqueConstraint("run_id", "created_by", "request_key", name="uq_standard_attribution_request"),
        CheckConstraint("status IN ('pending','confirmed','returned')", name="ck_standard_attribution_status"),
        Index("ix_standard_attribution_scope", "tenant_id", "scope_sha256", "status"),
    )

    run_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_match_run.id"), index=True)
    run_sha256: Mapped[str] = mapped_column(String(64))
    scope_sha256: Mapped[str] = mapped_column(String(64))
    finding_nos: Mapped[list[int]] = mapped_column(JSON)
    category: Mapped[str] = mapped_column(String(24))
    evidence_ref: Mapped[str] = mapped_column(String(120))
    reason: Mapped[str] = mapped_column(String(250))
    assessment: Mapped[dict] = mapped_column(JSON)
    applies_from: Mapped[date | None]
    applies_until: Mapped[date | None]
    status: Mapped[str] = mapped_column(String(12))
    revision: Mapped[int]
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    review_note: Mapped[str | None] = mapped_column(String(250))
    review_key: Mapped[str | None] = mapped_column(String(128))
    review_hash: Mapped[str | None] = mapped_column(String(64))


class StandardRemediation(HospitalRow):
    __tablename__ = "hospital_standard_remediation"
    __table_args__ = (
        UniqueConstraint("issue_id", name="uq_standard_remediation_issue"),
        UniqueConstraint("root_attribution_id", name="uq_standard_remediation_root"),
        CheckConstraint("severity IN ('normal','high','urgent')", name="ck_standard_remediation_severity"),
    )

    issue_id: Mapped[int] = mapped_column(ForeignKey("hospital_assessment_issue.id"))
    root_attribution_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_attribution.id"))
    severity: Mapped[str] = mapped_column(String(12))
    escalated_to: Mapped[int | None] = mapped_column(ForeignKey("sys_user.id"))
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime)
    outcome: Mapped[str | None] = mapped_column(String(20))


class StandardRemediationSource(HospitalRow):
    __tablename__ = "hospital_standard_remediation_source"
    __table_args__ = (
        UniqueConstraint("attribution_id", name="uq_standard_remediation_attribution"),
        Index("ix_standard_remediation_source_issue", "tenant_id", "issue_id"),
    )

    issue_id: Mapped[int] = mapped_column(ForeignKey("hospital_assessment_issue.id"))
    attribution_id: Mapped[int] = mapped_column(ForeignKey("hospital_standard_attribution.id"))
    evidence: Mapped[dict] = mapped_column(JSON)
    request_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(ForeignKey("sys_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime)
