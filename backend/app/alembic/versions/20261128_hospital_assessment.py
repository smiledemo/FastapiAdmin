"""Store assessment standards, projects and round-specific material preparation."""

import sqlalchemy as sa

from alembic import op

revision = "20261128_hospital_assessment"
down_revision = "20261127_hospital_work"
branch_labels = None
depends_on = None

PREFIX = "hospital_assessment_"


def table(suffix, *columns):
    name = PREFIX + suffix
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        *columns,
    )
    op.create_index(f"ix_{name}_tenant_id", name, ["tenant_id"])


def parent(column, suffix):
    return sa.ForeignKeyConstraint(["tenant_id", column], [f"{PREFIX}{suffix}.tenant_id", f"{PREFIX}{suffix}.id"])


def user(column, *, nullable=False):
    return sa.Column(column, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=nullable)


def upgrade():
    table(
        "standard",
        sa.Column("business_type", sa.String(40), nullable=False),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("source_name", sa.String(200), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("source_note", sa.String(500), nullable=False),
        sa.Column("diagnostics", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("released_at", sa.DateTime()),
        sa.Column("release_note", sa.String(500)),
        sa.UniqueConstraint("tenant_id", "id", name="uq_assess_standard_tenant"),
        sa.UniqueConstraint("tenant_id", "business_type", "version", name="uq_assess_standard_version"),
    )
    table(
        "node",
        sa.Column("standard_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("parent_key", sa.String(80)),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("actionable", sa.Boolean(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("source", sa.JSON(), nullable=False),
        parent("standard_id", "standard"),
        sa.UniqueConstraint("standard_id", "key", name="uq_assess_node_key"),
    )
    op.create_index("ix_assess_node_tree", PREFIX + "node", ["tenant_id", "standard_id", "parent_key", "position"])
    table(
        "project",
        sa.Column("standard_id", sa.Integer(), nullable=False),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("hospital_resource.id"), nullable=False, unique=True),
        sa.Column("trial", sa.Boolean(), nullable=False),
        user("created_by"),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        parent("standard_id", "standard"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_assess_project_tenant"),
        sa.UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_assess_project_request"),
    )
    table(
        "round",
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("cutoff", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        parent("project_id", "project"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_assess_round_tenant"),
        sa.UniqueConstraint("project_id", "number", name="uq_assess_round_number"),
    )
    table(
        "item",
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("node_id", sa.Integer(), sa.ForeignKey(PREFIX + "node.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("responsibilities", sa.JSON()),
        sa.Column("conclusion", sa.String(24)),
        sa.Column("conclusion_note", sa.String(500)),
        user("concluded_by", nullable=True),
        sa.Column("concluded_at", sa.DateTime()),
        parent("round_id", "round"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_assess_item_tenant"),
        sa.UniqueConstraint("round_id", "node_id", name="uq_assess_round_item"),
    )
    table(
        "material",
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("choice_group", sa.String(80)),
        sa.Column("valid_from", sa.Date()),
        sa.Column("valid_until", sa.Date()),
        sa.Column("campus_id", sa.Integer(), sa.ForeignKey("hospital_campus.id")),
        parent("item_id", "item"),
    )
    op.create_index("ix_assess_material_item", PREFIX + "material", ["tenant_id", "item_id", "id"])
    table(
        "reminder",
        sa.Column("item_id", sa.Integer(), nullable=False),
        user("actor_id"),
        user("recipient_id"),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("delivered_at", sa.DateTime(), nullable=False),
        sa.Column("read_at", sa.DateTime()),
        parent("item_id", "item"),
        sa.UniqueConstraint("item_id", "actor_id", "recipient_id", "request_key", name="uq_assess_reminder_delivery"),
    )
    op.create_index("ix_assess_reminder_recipient", PREFIX + "reminder", ["tenant_id", "recipient_id", "id"])
    op.execute(
        sa.text("""
        UPDATE hospital_role SET actions = (actions::jsonb || '["assessment:manage"]'::jsonb)::json
        WHERE code = 'review_coordinator' AND actions::jsonb @> '["assessment:view","assessment:edit"]'::jsonb
        AND NOT actions::jsonb @> '["assessment:manage"]'::jsonb
    """)
    )

    op.execute(
        sa.text("""
        INSERT INTO hospital_role (tenant_id, code, name, actions)
        SELECT tenants.tenant_id, templates.code, templates.name, CAST(templates.actions AS json)
        FROM (SELECT DISTINCT tenant_id FROM hospital_role WHERE code = 'access_admin') AS tenants
        CROSS JOIN (VALUES
          ('assessment_contributor', '巡查评审办理人', '["assessment:view","assessment:edit"]'),
          ('assessment_standard_manager', '巡查评审标准管理员', '["assessment:standard"]')
        ) AS templates(code, name, actions)
        ON CONFLICT (tenant_id, code) DO NOTHING
    """)
    )


def downgrade():
    op.execute(sa.text("DELETE FROM hospital_evidence_reference WHERE target_kind = 'assessment_material'"))
    for suffix in ("reminder", "material", "item", "round", "project", "node", "standard"):
        op.drop_table(PREFIX + suffix)
