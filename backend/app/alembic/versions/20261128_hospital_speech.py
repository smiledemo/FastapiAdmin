"""Persist meeting recordings, leased speech jobs and corrected transcript versions."""

import sqlalchemy as sa

from alembic import op

revision = "20261128_hospital_speech"
down_revision = "20261128_hospital_meeting"
branch_labels = None
depends_on = None

RECORDING = "hospital_meeting_recording"
JOB = "hospital_meeting_speech_job"
TRANSCRIPT = "hospital_meeting_transcript"


def table(name, *columns):
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        *columns,
    )
    op.create_index("ix_" + name + "_tenant_id", name, ["tenant_id"])


def parent(column, target):
    return sa.ForeignKeyConstraint(["tenant_id", column], [target + ".tenant_id", target + ".id"])


def field(name, type_, nullable=False):
    return sa.Column(name, type_, nullable=nullable)


def user(name):
    return sa.Column(name, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False)


def upgrade():
    table(
        RECORDING,
        field("meeting_id", sa.Integer()),
        sa.Column("record_id", sa.Integer(), sa.ForeignKey("hospital_meeting_record.id")),
        field("title", sa.String(150)),
        field("media_type", sa.String(32)),
        field("byte_size", sa.Integer()),
        field("sha256", sa.String(64)),
        field("bucket", sa.String(120)),
        field("object_key", sa.String(200)),
        field("storage_version", sa.String(250), True),
        field("status", sa.String(12)),
        field("revision", sa.Integer()),
        field("retention_days", sa.Integer()),
        field("expires_at", sa.DateTime()),
        user("created_by"),
        field("created_at", sa.DateTime()),
        field("received_at", sa.DateTime(), True),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        parent("meeting_id", "hospital_meeting"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_meeting_recording_tenant"),
        sa.UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_meeting_recording_request"),
    )
    op.create_index("ix_meeting_recording_expiry", RECORDING, ["status", "expires_at"])
    op.create_index("ix_meeting_recording_list", RECORDING, ["tenant_id", "meeting_id", "id"])
    table(
        JOB,
        field("recording_id", sa.Integer()),
        user("requested_by"),
        field("requested_at", sa.DateTime()),
        field("updated_at", sa.DateTime()),
        field("provider", sa.String(20)),
        field("model", sa.String(120)),
        field("model_version", sa.String(150)),
        field("language", sa.String(12)),
        field("hotwords", sa.JSON()),
        field("status", sa.String(12)),
        field("attempts", sa.Integer()),
        field("lease_token", sa.String(32), True),
        field("lease_until", sa.DateTime(), True),
        field("external_id", sa.String(160), True),
        field("error_code", sa.String(32), True),
        field("request_key", sa.String(128)),
        field("request_digest", sa.String(64)),
        parent("recording_id", RECORDING),
        sa.UniqueConstraint("tenant_id", "id", name="uq_meeting_speech_job_tenant"),
        sa.UniqueConstraint("recording_id", "requested_by", "request_key", name="uq_meeting_speech_job_request"),
    )
    op.create_index("ix_meeting_speech_queue", JOB, ["status", "updated_at", "id"])
    table(
        TRANSCRIPT,
        field("recording_id", sa.Integer()),
        field("job_id", sa.Integer()),
        field("parent_id", sa.Integer(), True),
        field("number", sa.Integer()),
        field("segments", sa.JSON()),
        field("segment_count", sa.Integer()),
        field("reason", sa.String(250), True),
        user("created_by"),
        field("created_at", sa.DateTime()),
        field("request_key", sa.String(128), True),
        field("request_digest", sa.String(64), True),
        parent("recording_id", RECORDING),
        parent("job_id", JOB),
        parent("parent_id", TRANSCRIPT),
        sa.UniqueConstraint("tenant_id", "id", name="uq_meeting_transcript_tenant"),
        sa.UniqueConstraint("recording_id", "number", name="uq_meeting_transcript_number"),
        sa.UniqueConstraint("recording_id", "created_by", "request_key", name="uq_meeting_transcript_request"),
    )
    op.execute("""
        UPDATE hospital_role SET actions = (actions::jsonb || '["meeting:transcribe"]'::jsonb)::json
        WHERE code = 'meeting_organizer' AND actions::jsonb @> '["meeting:view","meeting:manage"]'::jsonb
        AND NOT actions::jsonb @> '["meeting:transcribe"]'::jsonb
    """)
    op.execute("""
        INSERT INTO hospital_role (tenant_id, code, name, actions)
        SELECT tenant_id, 'meeting_transcriber', '会议录音转写员', '["meeting:view","meeting:attend","meeting:transcribe"]'::json
        FROM (SELECT DISTINCT tenant_id FROM hospital_organisation) AS hospitals
        ON CONFLICT (tenant_id, code) DO NOTHING
    """)


def downgrade():
    for name in (TRANSCRIPT, JOB, RECORDING):
        op.drop_table(name)
