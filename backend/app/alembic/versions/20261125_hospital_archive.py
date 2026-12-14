"""Create hospital archive catalogs, immutable versions and original metadata."""

import sqlalchemy as sa

from alembic import op

revision = "20261125_hospital_archive"
down_revision = "20261125_hospital_grant_req"
branch_labels = None
depends_on = None


def hospital_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
    )


def upgrade():
    op.create_table(
        "hospital_resource_campus",
        *hospital_columns(),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("hospital_resource.id"), nullable=False),
        sa.Column("campus_id", sa.Integer(), sa.ForeignKey("hospital_campus.id"), nullable=False),
        sa.UniqueConstraint("resource_id", "campus_id", name="uq_hospital_resource_campus"),
    )
    op.create_table(
        "hospital_archive_directory",
        *hospital_columns(),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("parent_id", sa.Integer()),
        sa.UniqueConstraint("tenant_id", "id", name="uq_archive_directory_tenant_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_archive_directory_code"),
        sa.ForeignKeyConstraint(["tenant_id", "parent_id"], ["hospital_archive_directory.tenant_id", "hospital_archive_directory.id"]),
    )
    op.create_table(
        "hospital_archive_category",
        *hospital_columns(),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_archive_category_tenant_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_archive_category_code"),
    )
    op.create_table(
        "hospital_archive",
        *hospital_columns(),
        sa.UniqueConstraint("tenant_id", "id", name="uq_archive_tenant_id"),
    )
    op.create_table(
        "hospital_archive_version",
        *hospital_columns(),
        sa.Column("archive_id", sa.Integer(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("base_version_id", sa.Integer(), sa.ForeignKey("hospital_archive_version.id")),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("hospital_resource.id"), nullable=False, unique=True),
        sa.Column("directory_id", sa.Integer(), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=False),
        sa.Column("document_number", sa.String(100)),
        sa.Column("formed_on", sa.Date()),
        sa.Column("valid_from", sa.Date()),
        sa.Column("valid_until", sa.Date()),
        sa.Column("responsible_user_id", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("retention_years", sa.Integer()),
        sa.Column("retention_permanent", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("paper_location", sa.String(250)),
        sa.Column("organisation_snapshot", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_archive_version_tenant_id"),
        sa.UniqueConstraint("tenant_id", "archive_id", "version_no", name="uq_archive_version_number"),
        sa.UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_archive_version_request"),
        sa.ForeignKeyConstraint(["tenant_id", "archive_id"], ["hospital_archive.tenant_id", "hospital_archive.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "directory_id"], ["hospital_archive_directory.tenant_id", "hospital_archive_directory.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "category_id"], ["hospital_archive_category.tenant_id", "hospital_archive_category.id"]),
        sa.CheckConstraint("version_no > 0", name="ck_archive_version_positive"),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_archive_version_validity"),
        sa.CheckConstraint("retention_years IS NULL OR retention_years > 0", name="ck_archive_version_retention"),
        sa.CheckConstraint("NOT retention_permanent OR retention_years IS NULL", name="ck_archive_version_retention_kind"),
    )
    op.create_table(
        "hospital_archive_object",
        *hospital_columns(),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("bucket", sa.String(63), nullable=False),
        sa.Column("object_key", sa.String(1024), nullable=False),
        sa.Column("location_digest", sa.String(64), nullable=False),
        sa.Column("storage_version", sa.String(255)),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("version_id", name="uq_archive_object_version"),
        sa.UniqueConstraint("location_digest", name="uq_archive_object_location"),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.CheckConstraint("byte_size > 0", name="ck_archive_object_size"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_archive_object_sha256_length"),
    )
    for table in (
        "hospital_resource_campus",
        "hospital_archive_directory",
        "hospital_archive_category",
        "hospital_archive",
        "hospital_archive_version",
        "hospital_archive_object",
    ):
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def downgrade():
    # Hide retired archive resources while preserving audit and grant references.
    op.execute(sa.text("UPDATE hospital_resource SET state = 'voided' WHERE id IN (SELECT resource_id FROM hospital_archive_version)"))
    for table in (
        "hospital_archive_object",
        "hospital_archive_version",
        "hospital_archive",
        "hospital_archive_category",
        "hospital_archive_directory",
        "hospital_resource_campus",
    ):
        op.drop_table(table)
