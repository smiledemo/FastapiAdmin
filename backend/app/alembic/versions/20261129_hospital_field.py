"""Add field arrivals, dispatch receipts and controlled offline packages."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_hospital_field"
down_revision = "20261129_hospital_schedule"
branch_labels = None
depends_on = None

ARRIVAL = "hospital_field_arrival"
PACKET = "hospital_field_packet"
NOTICE = "hospital_field_schedule_notice"


def tenant():
    return sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False)


def user(name):
    return sa.Column(name, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False)


def parent(column, table):
    return sa.ForeignKeyConstraint(["tenant_id", column], [f"{table}.tenant_id", f"{table}.id"])


def upgrade():
    for name, field_type in (
        ("response", sa.String(12)),
        ("response_note", sa.String(250)),
        ("responded_at", sa.DateTime()),
        ("reminded_at", sa.DateTime()),
        ("escalated_at", sa.DateTime()),
        ("followup_read_at", sa.DateTime()),
    ):
        op.add_column(NOTICE, sa.Column(name, field_type))
    op.create_table(
        ARRIVAL,
        sa.Column("id", sa.Integer(), primary_key=True),
        tenant(),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("task_key", sa.String(48), nullable=False),
        user("user_id"),
        sa.Column("arrived_at", sa.DateTime(), nullable=False),
        parent("version_id", "hospital_field_schedule"),
        sa.UniqueConstraint("version_id", "task_key", "user_id", name="uq_field_arrival"),
    )
    op.create_index("ix_" + ARRIVAL + "_tenant_id", ARRIVAL, ["tenant_id"])
    op.create_table(
        PACKET,
        sa.Column("id", sa.Integer(), primary_key=True),
        tenant(),
        sa.Column("meeting_id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("dossier_id", sa.Integer(), sa.ForeignKey("hospital_assessment_event.id"), nullable=False),
        user("recipient_id"),
        sa.Column("source_ids", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        user("created_by"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("claim_count", sa.Integer(), nullable=False),
        sa.Column("last_claimed_at", sa.DateTime()),
        sa.Column("revoked_at", sa.DateTime()),
        sa.Column("revoked_reason", sa.String(250)),
        sa.Column("cleaned_at", sa.DateTime()),
        parent("meeting_id", "hospital_meeting"),
        parent("round_id", "hospital_assessment_round"),
        sa.UniqueConstraint("meeting_id", "created_by", "request_key", name="uq_field_packet_request"),
    )
    op.create_index("ix_" + PACKET + "_tenant_id", PACKET, ["tenant_id"])
    op.create_index("ix_field_packet_recipient", PACKET, ["tenant_id", "recipient_id", "id"])


def downgrade():
    op.drop_table(PACKET)
    op.drop_table(ARRIVAL)
    for name in ("followup_read_at", "escalated_at", "reminded_at", "responded_at", "response_note", "response"):
        op.drop_column(NOTICE, name)
