"""Persist collector dispatch identity, external state and staging references."""

import sqlalchemy as sa

from alembic import op

revision = "20261202_hospital_collector"
down_revision = "20261202_hospital_read_auth"
branch_labels = None
depends_on = None
TABLE = "hospital_integration_collector_run"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("interface_id", sa.Integer(), sa.ForeignKey("hospital_integration_inventory.id"), nullable=False),
        sa.Column("authorization_id", sa.Integer(), sa.ForeignKey("hospital_integration_read_authorization.id"), nullable=False),
        sa.Column("submitted_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("external_id", sa.String(19), nullable=False),
        sa.Column("engine_ref", sa.String(120), nullable=False),
        sa.Column("template_version", sa.String(120), nullable=False),
        sa.Column("binding_hash", sa.String(64), nullable=False),
        sa.Column("snapshot_ref", sa.String(130), nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("row_limit", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer()),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("diagnostic", sa.String(64)),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("dispatched_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_integration_collector_request"),
        sa.UniqueConstraint("external_id", name="uq_integration_collector_external_id"),
        sa.CheckConstraint(
            "status IN ('submitting', 'unknown', 'pending', 'running', 'canceling', 'canceled', 'failed', 'succeeded')",
            name="ck_integration_collector_status",
        ),
    )
    op.create_index("ix_hospital_integration_collector_run_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_integration_collector_source", TABLE, ["tenant_id", "interface_id", "created_at"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved collector runs")
    op.drop_table(TABLE)
