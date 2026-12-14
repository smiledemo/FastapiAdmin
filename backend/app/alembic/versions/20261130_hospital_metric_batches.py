"""Collect and review scoped, version-pinned manual metric batches."""

import sqlalchemy as sa

from alembic import op

revision = "20261130_hospital_metric_batches"
down_revision = "20261130_hospital_metrics"
branch_labels = None
depends_on = None

BATCH = "hospital_metric_batch"
ROW = "hospital_metric_batch_row"


def table(name, *fields):
    op.create_table(name, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False), *fields)
    op.create_index(f"ix_{name}_tenant_id", name, ["tenant_id"])


def field(name, kind, nullable=False):
    return sa.Column(name, kind, nullable=nullable)


def user(name):
    return sa.Column(name, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False)


def upgrade():
    table(
        BATCH,
        field("definition_id", sa.Integer()),
        field("version_id", sa.Integer()),
        field("previous_id", sa.Integer(), True),
        field("period", sa.String(8)),
        field("starts_on", sa.Date()),
        field("ends_on", sa.Date()),
        field("cutoff", sa.Date()),
        field("status", sa.String(12)),
        field("revision", sa.Integer()),
        field("reason", sa.String(600)),
        user("created_by"),
        field("created_at", sa.DateTime()),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        field("reviewed_at", sa.DateTime(), True),
        field("workflow", sa.JSON()),
        sa.ForeignKeyConstraint(["tenant_id", "definition_id"], ["hospital_metric_definition.tenant_id", "hospital_metric_definition.id"]),
        sa.ForeignKeyConstraint(["definition_id", "version_id"], ["hospital_metric_version.definition_id", "hospital_metric_version.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "previous_id"], [f"{BATCH}.tenant_id", f"{BATCH}.id"]),
        sa.UniqueConstraint("tenant_id", "id", name="uq_metric_batch_tenant"),
        sa.UniqueConstraint("definition_id", "created_by", "request_key", name="uq_metric_batch_request"),
        sa.UniqueConstraint("previous_id", name="uq_metric_batch_successor"),
        sa.CheckConstraint("starts_on <= ends_on AND ends_on <= cutoff", name="ck_metric_batch_dates"),
        sa.CheckConstraint("status IN ('draft','returned','submitted','approved')", name="ck_metric_batch_status"),
    )
    initial = sa.text("previous_id IS NULL")
    op.create_index("uq_metric_batch_period", BATCH, ["version_id", "period", "starts_on"], unique=True, postgresql_where=initial, sqlite_where=initial)
    table(
        ROW,
        field("batch_id", sa.Integer()),
        field("scope_key", sa.String(48)),
        field("organisation", sa.JSON()),
        user("assignee_id"),
        field("numerator", sa.BigInteger(), True),
        field("denominator", sa.BigInteger(), True),
        field("provenance", sa.JSON(), True),
        field("revision", sa.Integer()),
        sa.ForeignKeyConstraint(["tenant_id", "batch_id"], [f"{BATCH}.tenant_id", f"{BATCH}.id"]),
        sa.UniqueConstraint("batch_id", "scope_key", name="uq_metric_batch_scope"),
    )
    op.create_index("ix_metric_batch_assignee", ROW, ["tenant_id", "assignee_id", "batch_id"])
    for code, name, action in (
        ("metric_collector", "指标填报统筹员", "metric:collect"),
        ("metric_reporter", "指标填报员", "metric:report"),
        ("metric_batch_reviewer", "指标批次审核员", "metric:batch_review"),
    ):
        actions = f"""'["metric:summary","{action}"]'"""
        if op.get_context().dialect.name == "postgresql":
            actions = f"CAST({actions} AS JSON)"
        op.execute(
            sa.text(f"""
                INSERT INTO hospital_role (tenant_id, code, name, actions)
                SELECT tenant_id, '{code}', '{name}', {actions}
                FROM (SELECT DISTINCT tenant_id FROM hospital_role) AS tenants WHERE 1 = 1
                ON CONFLICT (tenant_id, code) DO NOTHING
            """)
        )


def downgrade():
    op.drop_table(ROW)
    op.drop_table(BATCH)
    # Keep approved role assignments across rollback and re-upgrade.
