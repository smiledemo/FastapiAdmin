"""Reuse assessment issues and preserve reconciliation remediation evidence."""

import sqlalchemy as sa

from alembic import op

revision = "20261210_hospital_remediation"
down_revision = "20261210_hospital_attribution"
branch_labels = None
depends_on = None
ISSUE = "hospital_assessment_issue"
WORK = "hospital_standard_remediation"
SOURCE = "hospital_standard_remediation_source"
ATTRIBUTION = "hospital_standard_attribution"


def keys():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey(f"{ISSUE}.id"), nullable=False),
    )


def upgrade():
    op.alter_column(ISSUE, "item_id", existing_type=sa.Integer(), nullable=True)
    op.create_check_constraint(
        "ck_assess_issue_source", ISSUE,
        "(kind = 'integration_gap' AND item_id IS NULL) OR (kind <> 'integration_gap' AND item_id IS NOT NULL)",
    )
    op.create_table(
        WORK,
        *keys(),
        sa.Column("root_attribution_id", sa.Integer(), sa.ForeignKey(f"{ATTRIBUTION}.id"), nullable=False),
        sa.Column("severity", sa.String(12), nullable=False),
        sa.Column("escalated_to", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("escalated_at", sa.DateTime()),
        sa.Column("outcome", sa.String(20)),
        sa.UniqueConstraint("issue_id", name="uq_standard_remediation_issue"),
        sa.UniqueConstraint("root_attribution_id", name="uq_standard_remediation_root"),
        sa.CheckConstraint("severity IN ('normal','high','urgent')", name="ck_standard_remediation_severity"),
    )
    op.create_table(
        SOURCE,
        *keys(),
        sa.Column("attribution_id", sa.Integer(), sa.ForeignKey(f"{ATTRIBUTION}.id"), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("attribution_id", name="uq_standard_remediation_attribution"),
    )
    op.create_index("ix_standard_remediation_source_issue", SOURCE, ["tenant_id", "issue_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {ISSUE} WHERE kind = 'integration_gap' LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved reconciliation remediation tasks")
    op.drop_table(SOURCE)
    op.drop_table(WORK)
    op.drop_constraint("ck_assess_issue_source", ISSUE, type_="check")
    op.alter_column(ISSUE, "item_id", existing_type=sa.Integer(), nullable=False)
