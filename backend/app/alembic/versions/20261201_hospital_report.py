"""Pin formal review metrics and freeze generated statistical reports."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_report"
down_revision = "20261201_hospital_metric_close"
branch_labels = None
depends_on = None

METRIC = "hospital_assessment_metric"
REPORT = "hospital_report"
SOURCE = (
    "(origin = 'run' AND metric_run_id IS NOT NULL AND source_version_id IS NULL AND source_approval_id IS NULL) OR "
    "(origin IN ('manual', 'csv') AND metric_run_id IS NULL AND source_version_id IS NOT NULL AND source_approval_id IS NOT NULL)"
)


def upgrade():
    op.add_column(METRIC, sa.Column("metric_run_id", sa.Integer()))
    op.alter_column(METRIC, "source_version_id", existing_type=sa.Integer(), nullable=True)
    op.alter_column(METRIC, "source_approval_id", existing_type=sa.Integer(), nullable=True)
    op.alter_column(METRIC, "value", existing_type=sa.Numeric(20, 6), type_=sa.Numeric(32, 6))
    op.create_foreign_key("fk_assess_metric_run", METRIC, "hospital_metric_run", ["tenant_id", "metric_run_id"], ["tenant_id", "id"])
    op.create_check_constraint("ck_assess_metric_source", METRIC, SOURCE)
    op.create_table(
        REPORT,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("upload_token", sa.String(32), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
    )
    op.create_index("ix_hospital_report_tenant_id", REPORT, ["tenant_id"])


def downgrade():
    op.execute(sa.text("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM hospital_assessment_metric WHERE metric_run_id IS NOT NULL)
               OR EXISTS (SELECT 1 FROM hospital_report) THEN
                RAISE EXCEPTION 'Cannot downgrade while formal metric references or statistical reports exist';
            END IF;
        END $$;
    """))
    op.drop_table(REPORT)
    op.drop_constraint("ck_assess_metric_source", METRIC, type_="check")
    op.drop_constraint("fk_assess_metric_run", METRIC, type_="foreignkey")
    op.alter_column(METRIC, "value", existing_type=sa.Numeric(32, 6), type_=sa.Numeric(20, 6))
    op.alter_column(METRIC, "source_approval_id", existing_type=sa.Integer(), nullable=False)
    op.alter_column(METRIC, "source_version_id", existing_type=sa.Integer(), nullable=False)
    op.drop_column(METRIC, "metric_run_id")
