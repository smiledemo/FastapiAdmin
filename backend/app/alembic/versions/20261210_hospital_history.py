"""Freeze historical provincial replay evidence and report sources."""

import sqlalchemy as sa

from alembic import op

revision = "20261210_hospital_history"
down_revision = "20261210_hospital_amendment"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_historical_run"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "submission_id"], ["hospital_standard_submission.tenant_id", "hospital_standard_submission.id"]),
        sa.UniqueConstraint("submission_id", "created_by", "request_key", name="uq_standard_historical_request"),
    )
    op.create_index("ix_standard_historical_batch", TABLE, ["tenant_id", "submission_id", "id"])
    op.add_column("hospital_report", sa.Column("reconciliation_snapshot", sa.JSON()))


def downgrade():
    connection = op.get_bind()
    if connection.execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() or connection.execute(
        sa.text("SELECT 1 FROM hospital_report WHERE reconciliation_snapshot IS NOT NULL LIMIT 1")
    ).first():
        raise RuntimeError("Cannot downgrade with saved standard history or reconciliation reports")
    op.drop_column("hospital_report", "reconciliation_snapshot")
    op.drop_table(TABLE)
