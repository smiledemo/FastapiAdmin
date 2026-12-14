"""Track watermark exemptions, their decisions, and single-delivery claims."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_mark"
down_revision = "20261127_hospital_flow"
branch_labels = None
depends_on = None


def base():
    return sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False)


def scoped_exemption():
    return sa.ForeignKeyConstraint(["tenant_id", "exemption_id"], ["hospital_archive_exemption.tenant_id", "hospital_archive_exemption.id"])


def upgrade():
    op.create_table(
        "hospital_archive_exemption",
        *base(),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("original_id", sa.Integer(), sa.ForeignKey("hospital_archive_object.id"), nullable=False),
        sa.Column("requester_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("purpose", sa.String(250), nullable=False),
        sa.Column("requested_hours", sa.Integer(), nullable=False),
        sa.Column("requested_uses", sa.Integer(), nullable=False),
        sa.Column("remaining", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("review_until", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime()),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.UniqueConstraint("tenant_id", "id", name="uq_archive_exemption_tenant"),
        sa.UniqueConstraint("version_id", "requester_id", "request_key", name="uq_archive_exemption_request"),
        sa.CheckConstraint("status IN ('pending','approved','rejected','withdrawn','revoked','exhausted','invalidated')", name="ck_archive_exemption_status"),
        sa.CheckConstraint("remaining >= 0 AND remaining <= requested_uses", name="ck_archive_exemption_remaining"),
        sa.CheckConstraint("requester_id <> reviewer_id", name="ck_archive_exemption_separate"),
    )
    op.create_index("ix_archive_exemption_inbox", "hospital_archive_exemption", ["tenant_id", "reviewer_id", "id"])
    op.create_table(
        "hospital_archive_exemption_decision",
        *base(),
        sa.Column("exemption_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        scoped_exemption(),
        sa.UniqueConstraint("exemption_id", "actor_id", "request_key", name="uq_archive_exemption_decision"),
    )
    op.create_table(
        "hospital_archive_exemption_claim",
        *base(),
        sa.Column("exemption_id", sa.Integer(), nullable=False),
        sa.Column("recipient_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("purpose", sa.String(250), nullable=False),
        sa.Column("trace", sa.String(32), nullable=False, unique=True),
        sa.Column("claimed_at", sa.DateTime(), nullable=False),
        sa.Column("remaining", sa.Integer(), nullable=False),
        scoped_exemption(),
        sa.UniqueConstraint("exemption_id", "recipient_id", "request_key", name="uq_archive_exemption_claim"),
    )
    for name in ("exemption", "exemption_decision", "exemption_claim"):
        table = f"hospital_archive_{name}"
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
    op.execute(
        sa.text("""
        INSERT INTO hospital_role (tenant_id, code, name, actions)
        SELECT role.tenant_id, 'archive_watermark_approver', '无水印审批员',
            CAST('["archive:view","archive:watermark_approve"]' AS json)
        FROM (SELECT DISTINCT tenant_id FROM hospital_role) AS role
        WHERE role.tenant_id > 1 AND NOT EXISTS (
            SELECT 1 FROM hospital_role AS existing
            WHERE existing.tenant_id = role.tenant_id AND existing.code = 'archive_watermark_approver'
        )
    """)
    )


def downgrade():
    # The previous inbox only recognizes workflow notices.
    op.execute(sa.text("DELETE FROM hospital_archive_notice WHERE event_key LIKE 'wm:%'"))
    for name in ("exemption_claim", "exemption_decision", "exemption"):
        op.drop_table(f"hospital_archive_{name}")
