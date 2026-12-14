"""Freeze standard quality and indicator-caliber versions."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_govern"
down_revision = "20261208_hospital_std_mapping"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_governance_version"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("hospital_standard_dataset.id"), nullable=False),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("hospital_standard_dataset_version.id"), nullable=False),
        sa.Column("previous_id", sa.Integer(), sa.ForeignKey(f"{TABLE}.id")),
        sa.Column("metric_definition_id", sa.Integer(), sa.ForeignKey("hospital_metric_definition.id")),
        sa.Column("metric_version_id", sa.Integer(), sa.ForeignKey("hospital_metric_version.id")),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("version", sa.String(120), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "dataset_id", "kind", "code", "version", name="uq_standard_governance_version"),
        sa.CheckConstraint(
            "(kind = 'quality' AND metric_definition_id IS NULL AND metric_version_id IS NULL) OR (kind = 'caliber' AND metric_definition_id IS NOT NULL AND metric_version_id IS NOT NULL)",
            name="ck_standard_governance_kind",
        ),
    )
    op.create_index(f"ix_{TABLE}_tenant_id", TABLE, ["tenant_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved standard governance versions")
    op.drop_table(TABLE)
