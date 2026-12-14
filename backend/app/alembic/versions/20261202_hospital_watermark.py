"""Track incremental collection streams and batch watermark outcomes."""

import sqlalchemy as sa

from alembic import op

revision = "20261202_hospital_watermark"
down_revision = "20261202_hospital_collector"
branch_labels = None
depends_on = None
STREAM = "hospital_integration_collection_stream"
BATCH = "hospital_integration_collection_batch"


def upgrade():
    op.create_table(
        STREAM,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("interface_id", sa.Integer(), sa.ForeignKey("hospital_integration_inventory.id"), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("template", sa.String(120), nullable=False),
        sa.Column("template_version", sa.String(120), nullable=False),
        sa.Column("binding_hash", sa.String(64), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("baseline", sa.JSON(), nullable=False),
        sa.Column("baseline_evidence", sa.String(120), nullable=False),
        sa.Column("watermark", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("advanced_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_id", "interface_id", "template", "source_revision", "template_version", name="uq_collection_stream_version"),
    )
    op.create_index("ix_hospital_integration_collection_stream_tenant_id", STREAM, ["tenant_id"])
    op.create_table(
        BATCH,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("stream_id", sa.Integer(), sa.ForeignKey(f"{STREAM}.id"), nullable=False),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("hospital_integration_collector_run.id"), nullable=False),
        sa.Column("upper_evidence", sa.String(120), nullable=False),
        sa.Column("disposition", sa.String(16), nullable=False),
        sa.Column("source_count", sa.BigInteger()),
        sa.Column("finalized_at", sa.DateTime()),
        sa.UniqueConstraint("run_id", name="uq_collection_batch_run"),
        sa.CheckConstraint(
            "disposition IN ('open', 'committed', 'read_limit', 'count_mismatch', 'failed', 'canceled', 'superseded')",
            name="ck_collection_batch_disposition",
        ),
    )
    op.create_index("ix_hospital_integration_collection_batch_tenant_id", BATCH, ["tenant_id"])
    op.create_index("ix_collection_batch_stream", BATCH, ["tenant_id", "stream_id", "id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {STREAM} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved collection watermarks")
    op.drop_table(BATCH)
    op.drop_table(STREAM)
