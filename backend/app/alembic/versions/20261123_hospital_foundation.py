"""Create hospital organisation and authorization foundation."""

import sqlalchemy as sa

from alembic import op

revision = "20261123_hospital_foundation"
down_revision = "20261118_scheduled_agents"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "hospital_campus",
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hospital_campus_code"),
    )
    op.create_index(op.f("ix_hospital_campus_tenant_id"), "hospital_campus", ["tenant_id"], unique=False)
    op.create_table(
        "hospital_organisation",
        sa.Column("dept_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["dept_id"],
            ["sys_dept.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "dept_id", name="uq_hospital_organisation_dept"),
    )
    op.create_index(op.f("ix_hospital_organisation_tenant_id"), "hospital_organisation", ["tenant_id"], unique=False)
    op.create_table(
        "hospital_business_unit",
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("campus_id", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["campus_id"],
            ["hospital_campus.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hospital_unit_code"),
    )
    op.create_index(op.f("ix_hospital_business_unit_tenant_id"), "hospital_business_unit", ["tenant_id"], unique=False)
    op.create_table(
        "hospital_unit_department",
        sa.Column("unit_id", sa.Integer(), nullable=False),
        sa.Column("dept_id", sa.Integer(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["dept_id"],
            ["sys_dept.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.ForeignKeyConstraint(
            ["unit_id"],
            ["hospital_business_unit.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("unit_id", "dept_id", name="uq_hospital_unit_dept"),
    )
    op.create_index(op.f("ix_hospital_unit_department_tenant_id"), "hospital_unit_department", ["tenant_id"], unique=False)
    op.create_table(
        "hospital_appointment",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("dept_id", sa.Integer(), nullable=False),
        sa.Column("campus_id", sa.Integer(), nullable=True),
        sa.Column("post", sa.String(length=64), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["campus_id"],
            ["hospital_campus.id"],
        ),
        sa.ForeignKeyConstraint(
            ["dept_id"],
            ["sys_dept.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["sys_user.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_hospital_appointment_tenant_id"), "hospital_appointment", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_hospital_appointment_user_id"), "hospital_appointment", ["user_id"], unique=False)
    op.create_table(
        "hospital_role",
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("actions", sa.JSON(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hospital_role_code"),
    )
    op.create_index(op.f("ix_hospital_role_tenant_id"), "hospital_role", ["tenant_id"], unique=False)
    op.create_table(
        "hospital_grant",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("role_id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=24), nullable=False),
        sa.Column("scope_id", sa.Integer(), nullable=True),
        sa.Column("effect", sa.String(length=8), nullable=False),
        sa.Column("max_classification", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=250), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["appointment_id"],
            ["hospital_appointment.id"],
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["hospital_role.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["sys_user.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_hospital_grant_tenant_id"), "hospital_grant", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_hospital_grant_user_id"), "hospital_grant", ["user_id"], unique=False)
    op.create_table(
        "hospital_resource",
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("owner_dept_id", sa.Integer(), nullable=False),
        sa.Column("campus_id", sa.Integer(), nullable=True),
        sa.Column("classification", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["campus_id"],
            ["hospital_campus.id"],
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["sys_user.id"],
        ),
        sa.ForeignKeyConstraint(
            ["owner_dept_id"],
            ["sys_dept.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "kind", "key", name="uq_hospital_resource_key"),
    )
    op.create_index(op.f("ix_hospital_resource_owner_dept_id"), "hospital_resource", ["owner_dept_id"], unique=False)
    op.create_index(op.f("ix_hospital_resource_tenant_id"), "hospital_resource", ["tenant_id"], unique=False)
    op.create_table(
        "hospital_audit",
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["sys_user.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["platform_tenant.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_hospital_audit_tenant_id"), "hospital_audit", ["tenant_id"], unique=False)


def downgrade():
    op.drop_table("hospital_audit")
    op.drop_table("hospital_resource")
    op.drop_table("hospital_grant")
    op.drop_table("hospital_role")
    op.drop_table("hospital_appointment")
    op.drop_table("hospital_unit_department")
    op.drop_table("hospital_business_unit")
    op.drop_table("hospital_organisation")
    op.drop_table("hospital_campus")
