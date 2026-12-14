"""Add fixed evidence references and approval work item progress."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_evidence"
down_revision = "20261127_hospital_index"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("hospital_archive_approval", sa.Column("started_at", sa.DateTime()))
    op.add_column("hospital_archive_approval", sa.Column("reminded_at", sa.DateTime()))
    op.create_table(
        "hospital_evidence_reference",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("target_kind", sa.String(32), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("target_revision", sa.Integer(), nullable=False),
        sa.Column("source_version_id", sa.Integer(), nullable=False),
        sa.Column("source_approval_id", sa.Integer(), sa.ForeignKey("hospital_archive_approval.id"), nullable=False),
        sa.Column("location", sa.JSON()),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("reviewed_at", sa.DateTime()),
        sa.ForeignKeyConstraint(["tenant_id", "source_version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.UniqueConstraint("tenant_id", "target_kind", "target_id", "created_by", "request_key", name="uq_hospital_evidence_request"),
        sa.CheckConstraint("status IN ('candidate', 'confirmed', 'discarded')", name="ck_hospital_evidence_status"),
    )
    op.create_index("ix_hospital_evidence_reference_tenant_id", "hospital_evidence_reference", ["tenant_id"])
    op.create_index("ix_hospital_evidence_target", "hospital_evidence_reference", ["tenant_id", "target_kind", "target_id", "target_revision", "id"])


def downgrade():
    op.drop_table("hospital_evidence_reference")
    op.drop_column("hospital_archive_approval", "reminded_at")
    op.drop_column("hospital_archive_approval", "started_at")
