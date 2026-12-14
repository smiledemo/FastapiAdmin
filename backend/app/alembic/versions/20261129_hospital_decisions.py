"""Track delegated meeting decisions, review history and in-app notices."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_hospital_decisions"
down_revision = "20261128_hospital_minutes"
branch_labels = None
depends_on = None

TASK = "hospital_meeting_decision"
EVENT = TASK + "_event"
NOTICE = TASK + "_notice"


def col(name, typ, nullable=False):
    return sa.Column(name, typ, nullable=nullable)


def user(name):
    return sa.Column(name, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False)


def parent(column, table):
    return sa.ForeignKeyConstraint(["tenant_id", column], [f"{table}.tenant_id", f"{table}.id"])


def table(name, *columns):
    op.create_table(name, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False), *columns)
    op.create_index(f"ix_{name}_tenant_id", name, ["tenant_id"])


def upgrade():
    table(
        TASK,
        col("meeting_id", sa.Integer()),
        col("minutes_id", sa.Integer()),
        col("decision_index", sa.Integer()),
        col("segment_index", sa.Integer(), True),
        col("title", sa.String(150)),
        col("instruction", sa.Text()),
        user("assignee_id"),
        user("reviewer_id"),
        user("created_by"),
        col("due_on", sa.Date()),
        col("status", sa.String(20)),
        col("revision", sa.Integer()),
        col("attempt", sa.Integer()),
        col("deadline_cycle", sa.Integer()),
        col("last_due_notice", sa.Integer()),
        col("created_at", sa.DateTime()),
        col("closed_at", sa.DateTime(), True),
        col("request_key", sa.String(128)),
        col("request_digest", sa.String(64)),
        parent("meeting_id", "hospital_meeting"),
        parent("minutes_id", "hospital_meeting_minutes"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_meeting_decision_tenant"),
        sa.UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_decision_request"),
    )
    op.create_index("ix_meeting_decision_list", TASK, ["tenant_id", "meeting_id", "status", "due_on"])
    op.create_index("ix_meeting_decision_due", TASK, ["status", "due_on", "id"])
    table(
        EVENT,
        col("task_id", sa.Integer()),
        col("revision", sa.Integer()),
        col("action", sa.String(24)),
        user("actor_id"),
        col("note", sa.Text()),
        col("snapshot", sa.JSON()),
        col("created_at", sa.DateTime()),
        parent("task_id", TASK),
        sa.UniqueConstraint("task_id", "revision", name="uq_meeting_decision_event"),
    )
    table(
        NOTICE,
        col("task_id", sa.Integer()),
        user("recipient_id"),
        col("kind", sa.String(24)),
        col("delivery_key", sa.String(64)),
        col("delivered_at", sa.DateTime()),
        col("read_at", sa.DateTime(), True),
        parent("task_id", TASK),
        sa.UniqueConstraint("task_id", "recipient_id", "delivery_key", name="uq_meeting_decision_delivery"),
    )
    op.create_index("ix_meeting_decision_inbox", NOTICE, ["tenant_id", "recipient_id", "id"])


def downgrade():
    op.execute("DELETE FROM hospital_evidence_reference WHERE target_kind = 'meeting_decision'")
    for name in (NOTICE, EVENT, TASK):
        op.drop_table(name)
