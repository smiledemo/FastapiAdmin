"""Store field schedules, resource reservations and change notifications."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_hospital_schedule"
down_revision = "20261129_hospital_decisions"
branch_labels = None
depends_on = None

VERSION = "hospital_field_schedule"
SLOT = VERSION + "_slot"
NOTICE = VERSION + "_notice"


def col(name, type_, nullable=False):
    return sa.Column(name, type_, nullable=nullable)


def parent(column, table):
    return sa.ForeignKeyConstraint(["tenant_id", column], [f"{table}.tenant_id", f"{table}.id"])


def table(name, *columns):
    op.create_table(name, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False), *columns)
    op.create_index("ix_" + name + "_tenant_id", name, ["tenant_id"])


def upgrade():
    table(
        VERSION,
        col("meeting_id", sa.Integer()),
        col("number", sa.Integer()),
        col("active", sa.Boolean()),
        col("plan", sa.JSON()),
        col("reason", sa.String(250)),
        col("request_key", sa.String(128)),
        col("request_digest", sa.String(64)),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        col("created_at", sa.DateTime()),
        parent("meeting_id", "hospital_meeting"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_field_schedule_tenant"),
        sa.UniqueConstraint("meeting_id", "number", name="uq_field_schedule_number"),
        sa.UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_field_schedule_request"),
    )
    op.create_index("uq_field_schedule_active", VERSION, ["meeting_id"], unique=True, postgresql_where=sa.text("active"))
    table(
        SLOT,
        col("version_id", sa.Integer()),
        col("task_key", sa.String(48)),
        col("resource_key", sa.String(110)),
        sa.Column("campus_id", sa.Integer(), sa.ForeignKey("hospital_campus.id")),
        col("starts_at", sa.DateTime()),
        col("ends_at", sa.DateTime()),
        parent("version_id", VERSION),
    )
    op.create_index("ix_field_schedule_slot_lookup", SLOT, ["tenant_id", "resource_key", "starts_at", "ends_at"])
    table(
        NOTICE,
        col("version_id", sa.Integer()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        col("created_at", sa.DateTime()),
        col("read_at", sa.DateTime(), True),
        parent("version_id", VERSION),
        sa.UniqueConstraint("version_id", "user_id", name="uq_field_schedule_notice"),
    )
    op.create_index("ix_field_schedule_notice_inbox", NOTICE, ["tenant_id", "user_id", "id"])


def downgrade():
    for name in (NOTICE, SLOT, VERSION):
        op.drop_table(name)
