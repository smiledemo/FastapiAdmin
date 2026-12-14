"""Register provincial datasets and immutable dictionary versions."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_dataset"
down_revision = "20261205_hospital_quality_rules"
branch_labels = None
depends_on = None
DATASET = "hospital_standard_dataset"
VERSION = "hospital_standard_dataset_version"


def upgrade():
    op.create_table(
        DATASET,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hospital_standard_dataset_code"),
    )
    op.create_table(
        VERSION,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey(f"{DATASET}.id"), nullable=False),
        sa.Column("previous_id", sa.Integer(), sa.ForeignKey(f"{VERSION}.id")),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("hospital_integration_inventory.id"), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(120), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("dataset_id", "version", name="uq_hospital_standard_dataset_version"),
    )
    for table in (DATASET, VERSION):
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {DATASET} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved standard datasets")
    op.drop_table(VERSION)
    op.drop_table(DATASET)
