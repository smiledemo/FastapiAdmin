"""Record immutable source read scopes and their approval lifecycle."""

import sqlalchemy as sa

from alembic import op

revision = "20261202_hospital_read_auth"
down_revision = "20261201_hospital_inventory"
branch_labels = None
depends_on = None

TABLE = "hospital_integration_read_authorization"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("interface_id", sa.Integer(), sa.ForeignKey("hospital_integration_inventory.id"), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("terms", sa.JSON(), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("submitted_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("evidence_ref", sa.String(120)),
        sa.Column("note", sa.String(250)),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'withdrawn', 'revoked')",
            name="ck_integration_read_auth_status",
        ),
        sa.CheckConstraint("ends_at > starts_at", name="ck_integration_read_auth_period"),
    )
    op.create_index("ix_hospital_integration_read_authorization_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_integration_read_auth_source", TABLE, ["tenant_id", "interface_id", "status", "ends_at"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved source read authorizations")
    op.drop_table(TABLE)
