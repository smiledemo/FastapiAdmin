"""Add hospital meeting plans, attendance and field records."""

import sqlalchemy as sa

from alembic import op

revision = "20261128_hospital_meeting"
down_revision = "20261128_hospital_assess_rounds"
branch_labels = None
depends_on = None

MEETING = "hospital_meeting"
PARTICIPANT = MEETING + "_participant"
RECORD = MEETING + "_record"
ROLES = (
    ("meeting_organizer", "会议统筹员", '["meeting:view","meeting:attend","meeting:manage"]'),
    ("meeting_attendee", "会议参会人", '["meeting:view","meeting:attend"]'),
    ("meeting_recorder", "会议记录员", '["meeting:view","meeting:attend","meeting:record"]'),
)


def table(name, *columns):
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        *columns,
    )
    op.create_index("ix_" + name + "_tenant_id", name, ["tenant_id"])


def owner(name, nullable=False):
    return sa.Column(name, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=nullable)


def meeting_parent():
    return sa.ForeignKeyConstraint(["tenant_id", "meeting_id"], [MEETING + ".tenant_id", MEETING + ".id"])


def upgrade():
    table(
        MEETING,
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("hospital_resource.id"), nullable=False, unique=True),
        sa.Column("project_id", sa.Integer()),
        sa.Column("location", sa.String(200), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("agenda", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        owner("created_by"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("opened_at", sa.DateTime()),
        sa.Column("ended_at", sa.DateTime()),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_hospital_meeting_tenant"),
        sa.UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_hospital_meeting_request"),
        sa.ForeignKeyConstraint(["tenant_id", "project_id"], ["hospital_assessment_project.tenant_id", "hospital_assessment_project.id"]),
    )
    op.create_index("ix_hospital_meeting_schedule", MEETING, ["tenant_id", "status", "starts_at", "id"])
    table(
        PARTICIPANT,
        sa.Column("meeting_id", sa.Integer(), nullable=False),
        owner("user_id"),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("checked_at", sa.DateTime()),
        owner("recorded_by", nullable=True),
        sa.Column("reason", sa.String(250)),
        sa.Column("revision", sa.Integer(), nullable=False),
        meeting_parent(),
        sa.UniqueConstraint("meeting_id", "user_id", name="uq_hospital_meeting_person"),
    )
    op.create_index("ix_hospital_meeting_person_queue", PARTICIPANT, ["tenant_id", "user_id", "meeting_id"])
    table(
        RECORD,
        sa.Column("meeting_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("location", sa.String(200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("round_id", sa.Integer(), sa.ForeignKey("hospital_assessment_round.id")),
        sa.Column("node_id", sa.Integer(), sa.ForeignKey("hospital_assessment_node.id")),
        sa.Column("issue_id", sa.Integer(), sa.ForeignKey("hospital_assessment_issue.id")),
        owner("created_by"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        meeting_parent(),
        sa.UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_hospital_meeting_record_request"),
    )
    op.create_index("ix_hospital_meeting_record_history", RECORD, ["tenant_id", "meeting_id", "id"])
    for code, name, actions in ROLES:
        # Static role templates also seed installations upgraded from earlier versions.
        op.execute(
            f"INSERT INTO hospital_role (tenant_id, code, name, actions) "
            f"SELECT tenant_id, '{code}', '{name}', '{actions}'::json FROM (SELECT DISTINCT tenant_id FROM hospital_organisation) AS hospitals "
            f"ON CONFLICT (tenant_id, code) DO NOTHING"
        )


def downgrade():
    op.execute("DELETE FROM hospital_evidence_reference WHERE target_kind IN ('meeting', 'meeting_record')")
    op.drop_table(RECORD)
    op.drop_table(PARTICIPANT)
    op.drop_table(MEETING)
