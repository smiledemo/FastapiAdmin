"""Freeze reviewed indicator inputs and persist queued calculation runs."""

import sqlalchemy as sa

from alembic import op

revision = "20261130_hospital_metric_runs"
down_revision = "20261130_hospital_metric_batches"
branch_labels = None
depends_on = None

SNAPSHOT = "hospital_metric_snapshot"
RUN = "hospital_metric_run"


def table(name, *fields):
    op.create_table(name, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False), *fields)
    op.create_index(f"ix_{name}_tenant_id", name, ["tenant_id"])


def field(name, kind, nullable=False):
    return sa.Column(name, kind, nullable=nullable)


def parent(column, table_name):
    return sa.ForeignKeyConstraint(["tenant_id", column], [f"{table_name}.tenant_id", f"{table_name}.id"])


def upgrade():
    table(
        SNAPSHOT,
        field("batch_id", sa.Integer()),
        field("captured_at", sa.DateTime()),
        field("content_digest", sa.String(64)),
        field("mapping_digest", sa.String(64)),
        field("payload", sa.JSON()),
        parent("batch_id", "hospital_metric_batch"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_metric_snapshot_tenant"),
        sa.UniqueConstraint("batch_id", name="uq_metric_snapshot_batch"),
    )
    table(
        RUN,
        field("snapshot_id", sa.Integer()),
        field("replay_of", sa.Integer(), True),
        field("status", sa.String(12)),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        field("reason", sa.String(600)),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        field("rule_engine", sa.String(48)),
        field("attempts", sa.Integer()),
        field("lease_token", sa.String(32), True),
        field("lease_until", sa.DateTime(), True),
        field("queued_at", sa.DateTime()),
        field("updated_at", sa.DateTime()),
        field("started_at", sa.DateTime(), True),
        field("finished_at", sa.DateTime(), True),
        field("environment", sa.JSON(), True),
        field("result", sa.JSON(), True),
        field("error_code", sa.String(32), True),
        parent("snapshot_id", SNAPSHOT),
        parent("replay_of", RUN),
        sa.UniqueConstraint("tenant_id", "id", name="uq_metric_run_tenant"),
        sa.UniqueConstraint("snapshot_id", "requested_by", "request_key", name="uq_metric_run_request"),
        sa.CheckConstraint("status IN ('queued','running','succeeded','failed')", name="ck_metric_run_status"),
    )
    op.create_index("ix_metric_run_queue", RUN, ["status", "updated_at", "id"])
    op.create_index("ix_metric_run_snapshot", RUN, ["tenant_id", "snapshot_id", "id"])
    actions = """'["metric:summary","metric:run"]'"""
    if op.get_context().dialect.name == "postgresql":
        actions = f"CAST({actions} AS JSON)"
    op.execute(
        sa.text(f"""
        INSERT INTO hospital_role (tenant_id, code, name, actions)
        SELECT tenant_id, 'metric_runner', '指标计算员', {actions}
        FROM (SELECT DISTINCT tenant_id FROM hospital_role) AS tenants WHERE 1 = 1
        ON CONFLICT (tenant_id, code) DO NOTHING
    """)
    )


def downgrade():
    for name in (RUN, SNAPSHOT):
        op.drop_table(name)
