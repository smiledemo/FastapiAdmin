"""Persist hospital batch quality execution results and release evidence."""

import sqlalchemy as sa

from alembic import op

revision = "20261205_hospital_quality"
down_revision = "20261203_hospital_replay"
branch_labels = None
depends_on = None
TABLE = "hospital_integration_quality_run"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("batch_id", sa.Integer(), sa.ForeignKey("hospital_integration_collection_batch.id"), nullable=False),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("rules_version", sa.String(120), nullable=False),
        sa.Column("rules_hash", sa.String(64), nullable=False),
        sa.Column("rules_snapshot", sa.JSON(), nullable=False),
        sa.Column("snapshot_hash", sa.String(64)),
        sa.Column("engine_version", sa.String(24)),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("diagnostic", sa.String(64)),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "batch_id", "request_key", name="uq_integration_quality_request"),
        sa.CheckConstraint("status IN ('passed', 'rejected', 'error')", name="ck_integration_quality_status"),
    )
    op.create_index("ix_hospital_integration_quality_run_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_integration_quality_batch", TABLE, ["tenant_id", "batch_id", "id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved quality runs")
    op.drop_table(TABLE)
