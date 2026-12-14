"""Record phase 6A interface and standards discovery metadata."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_inventory"
down_revision = "20261201_hospital_knowledge_home"
branch_labels = None
depends_on = None

TABLE = "hospital_integration_inventory"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("group_code", sa.String(32), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("exclusion", sa.Boolean(), nullable=False),
        sa.Column("last_editor_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("submitted_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("note", sa.String(250)),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "kind", "code", name="uq_integration_inventory_code"),
        sa.CheckConstraint("kind IN ('interface', 'standard')", name="ck_integration_inventory_kind"),
        sa.CheckConstraint("status IN ('draft', 'submitted', 'confirmed', 'excluded')", name="ck_integration_inventory_status"),
    )
    op.create_index("ix_hospital_integration_inventory_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_integration_inventory_group", TABLE, ["tenant_id", "kind", "group_code", "status"])


def downgrade():
    op.execute(sa.text("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM hospital_integration_inventory) THEN
                RAISE EXCEPTION 'Cannot downgrade with saved integration discovery records';
            END IF;
        END $$;
    """))
    op.drop_table(TABLE)
