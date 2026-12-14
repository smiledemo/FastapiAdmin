"""Add archive approvals, a current official version and targeted notices."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_flow"
down_revision = "20261127_hospital_ocr"
branch_labels = None
depends_on = None


def hospital_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
    )


def upgrade():
    op.add_column("hospital_archive", sa.Column("current_version_id", sa.Integer()))
    op.create_foreign_key("fk_archive_current_version", "hospital_archive", "hospital_archive_version", ["current_version_id"], ["id"])
    op.add_column("hospital_archive_version", sa.Column("workflow_revision", sa.Integer(), server_default="0", nullable=False))
    op.create_table(
        "hospital_archive_approval",
        *hospital_columns(),
        sa.Column("original_id", sa.Integer(), sa.ForeignKey("hospital_archive_object.id"), nullable=False),
        sa.Column("submitted_revision", sa.Integer(), nullable=False),
        sa.Column("snapshot_digest", sa.String(64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("submitted_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("submission_note", sa.String(250), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False),
        sa.Column("due_at", sa.DateTime(), nullable=False),
        sa.Column("decided_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("decided_at", sa.DateTime()),
        sa.Column("decision_note", sa.String(250)),
        sa.UniqueConstraint("version_id", "submitted_revision", name="uq_archive_approval_submission"),
        sa.CheckConstraint("submitted_by <> reviewer_id", name="ck_archive_approval_separate_users"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'returned', 'withdrawn', 'expired', 'invalidated')", name="ck_archive_approval_status"),
    )
    op.create_index("ix_hospital_archive_approval_tenant_id", "hospital_archive_approval", ["tenant_id"])
    op.create_index("ix_archive_approval_inbox", "hospital_archive_approval", ["tenant_id", "reviewer_id", "status", "due_at"])
    op.create_index("ix_archive_approval_due", "hospital_archive_approval", ["status", "due_at"])
    op.create_table(
        "hospital_archive_notice",
        *hospital_columns(),
        sa.Column("recipient_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("event_key", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("read_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_id", "event_key", "recipient_id", name="uq_archive_notice_delivery"),
    )
    op.create_index("ix_hospital_archive_notice_tenant_id", "hospital_archive_notice", ["tenant_id"])
    op.create_index("ix_archive_notice_recipient", "hospital_archive_notice", ["tenant_id", "recipient_id", "id"])
    op.create_index("ix_archive_notice_version_kind", "hospital_archive_notice", ["tenant_id", "version_id", "kind"])
    op.execute(
        sa.text("""
        INSERT INTO hospital_role (tenant_id, code, name, actions)
        SELECT role.tenant_id, 'archive_custodian', '档案发布归档员',
            CAST('["archive:view","archive:preview","archive:publish","archive:archive","archive:void"]' AS json)
        FROM (SELECT DISTINCT tenant_id FROM hospital_role) AS role
        WHERE role.tenant_id > 1 AND NOT EXISTS (
            SELECT 1 FROM hospital_role AS existing
            WHERE existing.tenant_id = role.tenant_id AND existing.code = 'archive_custodian'
        )
    """)
    )


def downgrade():
    op.drop_table("hospital_archive_notice")
    op.drop_table("hospital_archive_approval")
    op.drop_column("hospital_archive_version", "workflow_revision")
    op.drop_constraint("fk_archive_current_version", "hospital_archive", type_="foreignkey")
    op.drop_column("hospital_archive", "current_version_id")
