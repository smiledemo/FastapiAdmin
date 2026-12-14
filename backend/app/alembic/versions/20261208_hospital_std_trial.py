"""Retain versioned, non-promotable release trial evidence."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_trial"
down_revision = "20261208_hospital_std_impact"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_release_trial"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("bundle_id", sa.Integer(), sa.ForeignKey("hospital_standard_release_bundle.id"), nullable=False),
        sa.Column("baseline_id", sa.Integer(), sa.ForeignKey("hospital_standard_release_bundle.id"), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint("bundle_id", "created_by", "request_key", name="uq_standard_release_trial_request"),
    )


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved release trial evidence")
    op.drop_table(TABLE)
