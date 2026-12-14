"""Store frozen provincial release manifests and their metric access links."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_bundle"
down_revision = "20261208_hospital_std_govern"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_release_bundle"
METRIC = "hospital_standard_release_metric"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("hospital_standard_dataset.id"), nullable=False),
        sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("hospital_standard_dataset_version.id"), nullable=False),
        sa.Column("previous_id", sa.Integer(), sa.ForeignKey(f"{TABLE}.id")),
        sa.Column("scope_code", sa.String(120), nullable=False),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("version", sa.String(120), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "dataset_id", "scope_code", "code", "version", name="uq_standard_release_bundle_version"),
    )
    op.create_table(
        METRIC,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("bundle_id", sa.Integer(), sa.ForeignKey(f"{TABLE}.id"), nullable=False),
        sa.Column("metric_definition_id", sa.Integer(), sa.ForeignKey("hospital_metric_definition.id"), nullable=False),
        sa.UniqueConstraint("bundle_id", "metric_definition_id", name="uq_standard_release_metric"),
    )
    for table in (TABLE, METRIC):
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved standard release bundles")
    op.drop_table(METRIC)
    op.drop_table(TABLE)
