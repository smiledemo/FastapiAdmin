"""Manage published quality-rule versions and retain protected finding indexes."""

import sqlalchemy as sa

from alembic import op

revision = "20261205_hospital_quality_rules"
down_revision = "20261205_hospital_quality"
branch_labels = None
depends_on = None
TABLE = "hospital_integration_quality_rules"
RUN = "hospital_integration_quality_run"


def upgrade():
    op.add_column(RUN, sa.Column("findings", sa.JSON(), nullable=True))
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("stream_id", sa.Integer(), sa.ForeignKey("hospital_integration_collection_stream.id"), nullable=False),
        sa.Column("version", sa.String(120), nullable=False),
        sa.Column("profile", sa.JSON(), nullable=False),
        sa.Column("profile_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("published_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("published_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_id", "stream_id", "version", name="uq_quality_rules_stream_version"),
        sa.CheckConstraint("status IN ('draft', 'active', 'retired')", name="ck_quality_rules_status"),
    )
    op.create_index("ix_hospital_integration_quality_rules_tenant_id", TABLE, ["tenant_id"])
    op.create_index("uq_quality_rules_active", TABLE, ["tenant_id", "stream_id"], unique=True, postgresql_where=sa.text("status = 'active'"))


def downgrade():
    connection = op.get_bind()
    if connection.execute(sa.text(f"SELECT id FROM {TABLE} UNION ALL SELECT id FROM {RUN} WHERE findings::text NOT IN ('null') LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved quality rules or findings")
    op.drop_table(TABLE)
    op.drop_column(RUN, "findings")
