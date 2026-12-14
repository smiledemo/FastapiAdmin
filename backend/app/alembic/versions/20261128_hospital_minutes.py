"""Persist human-confirmed meeting minutes, source suggestions and archive links."""

import sqlalchemy as sa

from alembic import op

revision = "20261128_hospital_minutes"
down_revision = "20261128_hospital_speech"
branch_labels = None
depends_on = None

SUGGESTION = "hospital_meeting_minutes_suggestion"
MINUTES = "hospital_meeting_minutes"


def parent(column, table):
    return sa.ForeignKeyConstraint(["tenant_id", column], [f"{table}.tenant_id", f"{table}.id"])


def field(name, type_, nullable=False):
    return sa.Column(name, type_, nullable=nullable)


def user(name, nullable=False):
    return sa.Column(name, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=nullable)


def table(name, *columns):
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        *columns,
    )
    op.create_index("ix_" + name + "_tenant_id", name, ["tenant_id"])


def upgrade():
    table(
        SUGGESTION,
        field("meeting_id", sa.Integer()),
        field("transcript_id", sa.Integer()),
        field("source", sa.JSON()),
        field("title", sa.String(150)),
        field("summary", sa.Text()),
        field("decisions", sa.JSON()),
        field("model", sa.String(150)),
        field("prompt_version", sa.String(48)),
        user("created_by"),
        field("created_at", sa.DateTime()),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        parent("meeting_id", "hospital_meeting"),
        parent("transcript_id", "hospital_meeting_transcript"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_meeting_suggestion_tenant"),
        sa.UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_suggestion_request"),
    )
    op.create_index("ix_meeting_suggestion_meeting", SUGGESTION, ["tenant_id", "meeting_id", "id"])
    table(
        MINUTES,
        field("meeting_id", sa.Integer()),
        field("number", sa.Integer()),
        field("parent_id", sa.Integer(), True),
        field("transcript_id", sa.Integer(), True),
        field("suggestion_id", sa.Integer(), True),
        field("source", sa.JSON()),
        field("body", sa.JSON()),
        user("created_by"),
        field("created_at", sa.DateTime()),
        user("confirmed_by", True),
        field("confirmed_at", sa.DateTime(), True),
        field("confirmation_note", sa.String(250), True),
        field("archive_version_id", sa.Integer(), True),
        field("archive_sha256", sa.String(64), True),
        field("archive_upload_token", sa.String(32), True),
        user("archive_created_by", True),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        parent("meeting_id", "hospital_meeting"),
        parent("transcript_id", "hospital_meeting_transcript"),
        parent("suggestion_id", SUGGESTION),
        parent("parent_id", MINUTES),
        parent("archive_version_id", "hospital_archive_version"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_meeting_minutes_tenant"),
        sa.UniqueConstraint("meeting_id", "number", name="uq_meeting_minutes_number"),
        sa.UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_minutes_request"),
    )
    op.create_index("ix_meeting_minutes_meeting", MINUTES, ["tenant_id", "meeting_id", "number"])


def downgrade():
    op.drop_table(MINUTES)
    op.drop_table(SUGGESTION)
