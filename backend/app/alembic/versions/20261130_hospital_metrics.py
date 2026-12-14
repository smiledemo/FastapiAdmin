"""Create the hospital indicator registry and definition review history."""

import sqlalchemy as sa

from alembic import op

revision = "20261130_hospital_metrics"
down_revision = "20261129_hospital_field"
branch_labels = None
depends_on = None

DEFINITION = "hospital_metric_definition"
VERSION = "hospital_metric_version"
EVENT = "hospital_metric_version_event"
ROLES = (
    ("metric_editor", "指标口径编制员", "metric:define"),
    ("metric_reviewer", "指标口径复核员", "metric:review"),
    ("metric_publisher", "指标口径发布员", "metric:publish"),
)


def table(name, *fields):
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        *fields,
    )
    op.create_index(f"ix_{name}_tenant_id", name, ["tenant_id"])


def field(name, kind, nullable=False):
    return sa.Column(name, kind, nullable=nullable)


def user(name):
    return sa.Column(name, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False)


def upgrade():
    table(
        DEFINITION,
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("hospital_resource.id"), nullable=False, unique=True),
        field("code", sa.String(64)),
        user("responsible_id"),
        user("created_by"),
        field("created_at", sa.DateTime()),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        sa.UniqueConstraint("tenant_id", "id", name="uq_metric_definition_tenant"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_metric_definition_code"),
        sa.UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_metric_definition_request"),
    )
    table(
        VERSION,
        field("definition_id", sa.Integer()),
        field("number", sa.Integer()),
        field("status", sa.String(16)),
        field("revision", sa.Integer()),
        field("active", sa.Boolean()),
        field("formula", sa.JSON()),
        field("reason", sa.Text()),
        field("important", sa.Boolean()),
        field("rollback_from", sa.Integer(), nullable=True),
        field("submission_revision", sa.Integer(), nullable=True),
        user("created_by"),
        field("created_at", sa.DateTime()),
        field("published_at", sa.DateTime(), nullable=True),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["tenant_id", "definition_id"], [f"{DEFINITION}.tenant_id", f"{DEFINITION}.id"]),
        sa.ForeignKeyConstraint(["definition_id", "rollback_from"], [f"{VERSION}.definition_id", f"{VERSION}.id"]),
        sa.UniqueConstraint("tenant_id", "id", name="uq_metric_version_tenant"),
        sa.UniqueConstraint("definition_id", "id", name="uq_metric_version_parent"),
        sa.UniqueConstraint("definition_id", "number", name="uq_metric_version_number"),
        sa.UniqueConstraint("definition_id", "created_by", "request_key", name="uq_metric_version_request"),
        sa.CheckConstraint("status IN ('draft','pending_review','approved','published','discarded')", name="ck_metric_version_status"),
        sa.CheckConstraint("NOT active OR status = 'published'", name="ck_metric_version_active"),
    )
    active = sa.text("active")
    working = sa.text("status IN ('draft','pending_review','approved')")
    op.create_index("uq_metric_version_active", VERSION, ["definition_id"], unique=True, postgresql_where=active, sqlite_where=active)
    op.create_index("uq_metric_version_open", VERSION, ["definition_id"], unique=True, postgresql_where=working, sqlite_where=working)
    table(
        EVENT,
        field("version_id", sa.Integer()),
        field("revision", sa.Integer()),
        field("action", sa.String(16)),
        user("actor_id"),
        field("occurred_at", sa.DateTime()),
        field("reason", sa.Text()),
        field("request_key", sa.String(128), nullable=True),
        field("request_digest", sa.String(64), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], [f"{VERSION}.tenant_id", f"{VERSION}.id"]),
        sa.UniqueConstraint("version_id", "revision", name="uq_metric_event_revision"),
        sa.UniqueConstraint("version_id", "actor_id", "request_key", name="uq_metric_event_request"),
    )
    for code, name, action in ROLES:
        actions = f"""'["metric:summary","{action}"]'"""
        if op.get_context().dialect.name == "postgresql":
            actions = f"CAST({actions} AS JSON)"
        op.execute(
            sa.text(
                f"""
            INSERT INTO hospital_role (tenant_id, code, name, actions)
            SELECT tenant_id, '{code}', '{name}', {actions}
            FROM (SELECT DISTINCT tenant_id FROM hospital_role) AS tenants
            ON CONFLICT (tenant_id, code) DO NOTHING
            """
            )
        )


def downgrade():
    op.execute(sa.text(f"UPDATE hospital_resource SET state = 'voided' WHERE id IN (SELECT resource_id FROM {DEFINITION})"))
    for name in (EVENT, VERSION, DEFINITION):
        op.drop_table(name)
    # Keep role assignments so a rollback followed by an upgrade keeps explicit grants.
