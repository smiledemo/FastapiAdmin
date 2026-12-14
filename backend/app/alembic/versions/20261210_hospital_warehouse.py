"""Add isolated, append-only standard warehouse batches and rows."""

import sqlalchemy as sa

from alembic import op

revision = "20261210_hospital_warehouse"
down_revision = "20261209_hospital_std_effect"
branch_labels = None
depends_on = None
BATCH = "hospital_standard_warehouse_batch"
ROW = "hospital_standard_warehouse_row"


def key_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
    )


def upgrade():
    op.create_table(
        BATCH,
        *key_columns(),
        sa.Column("pin_id", sa.Integer(), sa.ForeignKey("hospital_standard_execution_pin.id"), nullable=False),
        sa.Column("bundle_id", sa.Integer(), sa.ForeignKey("hospital_standard_release_bundle.id"), nullable=False),
        sa.Column("bundle_sha256", sa.String(64), nullable=False),
        sa.Column("mapping_id", sa.Integer(), sa.ForeignKey("hospital_standard_mapping_version.id"), nullable=False),
        sa.Column("mapping_sha256", sa.String(64), nullable=False),
        sa.Column("collection_batch_id", sa.Integer(), sa.ForeignKey("hospital_integration_collection_batch.id"), nullable=False),
        sa.Column("source_quality_id", sa.Integer(), sa.ForeignKey("hospital_integration_quality_run.id"), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("table_key", sa.String(120), nullable=False),
        sa.Column("business_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("source_count", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("output_sha256", sa.String(64)),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_standard_warehouse_batch_tenant"),
        sa.UniqueConstraint("pin_id", "mapping_id", name="uq_standard_warehouse_operation"),
        sa.UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_standard_warehouse_request"),
        sa.CheckConstraint("status IN ('ready','rejected')", name="ck_standard_warehouse_status"),
        sa.CheckConstraint("0 <= row_count AND row_count <= source_count", name="ck_standard_warehouse_counts"),
        sa.CheckConstraint("(status = 'ready' AND output_sha256 IS NOT NULL) OR (status = 'rejected' AND row_count = 0 AND output_sha256 IS NULL)", name="ck_standard_warehouse_output"),
    )
    op.create_table(
        ROW,
        *key_columns(),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("source_locator", sa.JSON(), nullable=False),
        sa.Column("values", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "batch_id"], [f"{BATCH}.tenant_id", f"{BATCH}.id"]),
        sa.UniqueConstraint("batch_id", "ordinal", name="uq_standard_warehouse_row"),
    )


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {BATCH} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved standard warehouse batches")
    op.drop_table(ROW)
    op.drop_table(BATCH)
