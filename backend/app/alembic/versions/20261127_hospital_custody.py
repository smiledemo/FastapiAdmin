"""Add archive loan, paper transfer and validity review records."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_custody"
down_revision = "20261127_hospital_evidence"
branch_labels = None
depends_on = None

TABLE = "hospital_archive_custody"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("medium", sa.String(16)),
        sa.Column("paper_location", sa.String(250)),
        sa.Column("destination", sa.String(250)),
        sa.Column("due_on", sa.Date()),
        sa.Column("next_review_on", sa.Date()),
        sa.Column("review_outcome", sa.String(16)),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime()),
        sa.Column("decision_note", sa.String(250)),
        sa.Column("issued_at", sa.DateTime()),
        sa.Column("closed_at", sa.DateTime()),
        sa.Column("closed_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.UniqueConstraint("version_id", "requested_by", "request_key", name="uq_archive_custody_request"),
        sa.CheckConstraint("requested_by <> reviewer_id", name="ck_archive_custody_separate"),
        sa.CheckConstraint("kind IN ('loan', 'transfer', 'review')", name="ck_archive_custody_kind"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'active', 'completed', 'rejected', 'cancelled')", name="ck_archive_custody_status"),
    )
    op.create_index("ix_hospital_archive_custody_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_archive_custody_version", TABLE, ["tenant_id", "version_id", "kind", "status"])
    op.create_index("ix_archive_custody_reviewers", TABLE, ["tenant_id", "reviewer_id", "status"])
    op.create_index("ix_archive_custody_due", TABLE, ["kind", "status", "due_on"])
    op.create_index("uq_archive_custody_active_paper", TABLE, ["version_id"], unique=True, postgresql_where=sa.text("kind = 'loan' AND medium = 'paper' AND status = 'active'"))
    op.execute(
        sa.text("""
        UPDATE hospital_role SET actions = (actions::jsonb || '["archive:custody"]'::jsonb)::json
        WHERE code = 'archive_custodian' AND actions::jsonb @> '["archive:view", "archive:archive"]'::jsonb
        AND NOT actions::jsonb @> '["archive:custody"]'::jsonb
    """)
    )


def downgrade():
    op.drop_table(TABLE)
