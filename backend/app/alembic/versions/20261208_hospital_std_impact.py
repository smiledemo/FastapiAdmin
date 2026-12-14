"""Persist the formal metric runs cited by newly generated reports."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_impact"
down_revision = "20261208_hospital_std_review"
branch_labels = None
depends_on = None
LINK = "hospital_report_metric_run"


def upgrade():
    op.create_table(
        LINK,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "run_id"], ["hospital_metric_run.tenant_id", "hospital_metric_run.id"]),
        sa.UniqueConstraint("version_id", "run_id", name="uq_report_metric_run_version"),
    )
    op.create_index("ix_report_metric_run_lookup", LINK, ["tenant_id", "run_id", "version_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {LINK} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved report metric lineage")
    op.drop_table(LINK)
