"""Freeze provincial field mapping and conversion versions."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_mapping"
down_revision = "20261208_hospital_std_codeset"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_mapping_version"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("hospital_integration_inventory.id"), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("hospital_standard_dataset.id"), nullable=False),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("hospital_standard_dataset_version.id"), nullable=False),
        sa.Column("previous_id", sa.Integer(), sa.ForeignKey(f"{TABLE}.id")),
        sa.Column("table_key", sa.String(120), nullable=False),
        sa.Column("version", sa.String(120), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "source_id", "dataset_id", "table_key", "version", name="uq_standard_mapping_version"),
    )
    op.create_index(f"ix_{TABLE}_tenant_id", TABLE, ["tenant_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved standard mappings")
    op.drop_table(TABLE)
