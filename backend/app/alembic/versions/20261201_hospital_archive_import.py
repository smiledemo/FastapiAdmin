"""Keep a frozen inventory and source-to-target archive version mappings."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_archive_import"
down_revision = "20261201_hospital_identity"
branch_labels = None
depends_on = None

BATCH = "hospital_archive_migration_batch"
ENTRY = "hospital_archive_migration_entry"


def upgrade():
    op.create_table(
        BATCH,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("batch_key", sa.String(64), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "source", "batch_key", name="uq_archive_migration_batch"),
        sa.UniqueConstraint("tenant_id", "id", "source", name="uq_archive_migration_batch_source"),
    )
    op.create_index("ix_hospital_archive_migration_batch_tenant_id", BATCH, ["tenant_id"])
    op.create_table(
        ENTRY,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("document_key", sa.String(100), nullable=False),
        sa.Column("source_revision", sa.String(100), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("sample", sa.Boolean(), nullable=False),
        sa.Column("expected", sa.JSON(), nullable=False),
        sa.Column("version_id", sa.Integer(), unique=True),
        sa.Column("upload_token", sa.String(32)),
        sa.Column("stored_at", sa.DateTime()),
        sa.ForeignKeyConstraint(["tenant_id", "batch_id", "source"], [f"{BATCH}.tenant_id", f"{BATCH}.id", f"{BATCH}.source"]),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.UniqueConstraint("tenant_id", "source", "document_key", "source_revision", name="uq_archive_migration_source_revision"),
        sa.UniqueConstraint("tenant_id", "source", "document_key", "sequence", name="uq_archive_migration_source_sequence"),
    )
    op.create_index("ix_hospital_archive_migration_entry_tenant_id", ENTRY, ["tenant_id"])
    op.create_index("ix_archive_migration_batch_entries", ENTRY, ["tenant_id", "batch_id", "document_key", "sequence"])


def downgrade():
    op.execute(sa.text("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM hospital_archive_migration_batch) THEN
                RAISE EXCEPTION 'Cannot downgrade with registered archive migration batches';
            END IF;
        END $$;
    """))
    op.drop_table(ENTRY)
    op.drop_table(BATCH)
