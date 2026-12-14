"""Persist hospital resource access requests and one-operation grants."""

import sqlalchemy as sa

from alembic import op

revision = "20261125_hospital_grant_req"
down_revision = "20261123_hospital_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("hospital_grant", sa.Column("action", sa.String(64)))
    op.create_table(
        "hospital_grant_request",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("hospital_resource.id"), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("decided_at", sa.DateTime()),
        sa.Column("decision_reason", sa.String(250)),
        sa.Column("grant_id", sa.Integer(), sa.ForeignKey("hospital_grant.id"), unique=True),
    )
    op.create_index("ix_hospital_grant_request_tenant_id", "hospital_grant_request", ["tenant_id"])
    op.create_index("ix_hospital_grant_request_user_id", "hospital_grant_request", ["user_id"])


def downgrade():
    # The previous schema would interpret restricted grants as whole-role grants.
    op.execute(
        sa.text(
            "UPDATE hospital_grant SET revoked_at = CURRENT_TIMESTAMP "
            "WHERE action IS NOT NULL AND revoked_at IS NULL"
        )
    )
    op.drop_table("hospital_grant_request")
    op.drop_column("hospital_grant", "action")
