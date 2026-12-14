"""Add the durable OCR queue and versioned archive proofreading."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_ocr"
down_revision = "20261125_hospital_scan"
branch_labels = None
depends_on = None


def hospital_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
    )


def upgrade():
    op.create_table(
        "hospital_archive_extraction",
        *hospital_columns(),
        sa.Column("version_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("original_id", sa.Integer(), sa.ForeignKey("hospital_archive_object.id"), nullable=False),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("expected_pages", sa.Integer()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("claims", sa.Integer(), nullable=False),
        sa.Column("lease_token", sa.String(32)),
        sa.Column("lease_until", sa.DateTime()),
        sa.Column("error_code", sa.String(32)),
        sa.Column("result", sa.JSON(none_as_null=True)),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_archive_extraction_tenant_id"),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.CheckConstraint("status IN ('queued', 'running', 'ready', 'failed')", name="ck_archive_extraction_status"),
    )
    op.create_index("ix_hospital_archive_extraction_tenant_id", "hospital_archive_extraction", ["tenant_id"])
    op.create_index("ix_hospital_archive_extraction_status", "hospital_archive_extraction", ["status"])
    op.create_table(
        "hospital_archive_proofread",
        *hospital_columns(),
        sa.Column("extraction_id", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("editor_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "extraction_id"], ["hospital_archive_extraction.tenant_id", "hospital_archive_extraction.id"]),
        sa.UniqueConstraint("extraction_id", "page_number", "revision", name="uq_archive_proofread_revision"),
        sa.CheckConstraint("page_number > 0 AND revision > 0", name="ck_archive_proofread_positive"),
    )
    op.create_index("ix_hospital_archive_proofread_tenant_id", "hospital_archive_proofread", ["tenant_id"])


def downgrade():
    op.drop_table("hospital_archive_proofread")
    op.drop_table("hospital_archive_extraction")
