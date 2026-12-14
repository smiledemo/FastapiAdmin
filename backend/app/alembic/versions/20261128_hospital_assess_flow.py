"""Add departmental review, round review, metrics and issue closure."""

import sqlalchemy as sa

from alembic import op

revision = "20261128_hospital_assess_flow"
down_revision = "20261128_hospital_assessment"
branch_labels = None
depends_on = None

PREFIX = "hospital_assessment_"


def table(suffix, *columns):
    name = PREFIX + suffix
    op.create_table(name, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False), *columns)
    op.create_index(f"ix_{name}_tenant_id", name, ["tenant_id"])


def user(column, *, nullable=False):
    return sa.Column(column, sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=nullable)


def item_parent():
    return sa.ForeignKeyConstraint(["tenant_id", "item_id"], [PREFIX + "item.tenant_id", PREFIX + "item.id"])


def upgrade():
    op.add_column(PREFIX + "round", sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")))
    op.add_column(PREFIX + "round", sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("sys_user.id", name="fk_assess_round_reviewer")))
    op.add_column(PREFIX + "item", sa.Column("workflow_state", sa.String(24), nullable=False, server_default="draft"))
    table(
        "event",
        sa.Column("target_kind", sa.String(12), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        user("actor_id"),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "target_kind", "target_id", "revision", name="uq_assess_event_revision"),
    )
    op.create_index("ix_assess_event_history", PREFIX + "event", ["tenant_id", "target_kind", "target_id", "action", "revision"])
    table(
        "metric",
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("value", sa.Numeric(20, 6), nullable=False),
        sa.Column("unit", sa.String(40), nullable=False),
        sa.Column("definition", sa.String(100), nullable=False),
        sa.Column("cutoff", sa.Date(), nullable=False),
        sa.Column("origin", sa.String(12), nullable=False),
        sa.Column("source_version_id", sa.Integer(), nullable=False),
        sa.Column("source_approval_id", sa.Integer(), sa.ForeignKey("hospital_archive_approval.id"), nullable=False),
        sa.Column("location", sa.JSON()),
        user("created_by"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        user("reviewed_by", nullable=True),
        sa.Column("reviewed_at", sa.DateTime()),
        item_parent(),
        sa.ForeignKeyConstraint(["tenant_id", "source_version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.UniqueConstraint("item_id", "code", "version", name="uq_assess_metric_version"),
    )
    op.create_index("ix_assess_metric_item", PREFIX + "metric", ["tenant_id", "item_id", "code", "version"])
    table(
        "issue",
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("finding", sa.Text(), nullable=False),
        sa.Column("measure", sa.Text(), nullable=False),
        user("assignee_id"),
        user("reviewer_id"),
        user("created_by"),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("closed_at", sa.DateTime()),
        item_parent(),
        sa.UniqueConstraint("item_id", "created_by", "request_key", name="uq_assess_issue_request"),
    )
    op.create_index("ix_assess_issue_item", PREFIX + "issue", ["tenant_id", "item_id", "status", "due_on"])
    op.execute(
        sa.text("""
        INSERT INTO hospital_role (tenant_id, code, name, actions)
        SELECT tenant_id, 'assessment_round_reviewer', '巡查评审院级复核人',
               CAST('["assessment:view","assessment:review_round"]' AS json)
        FROM hospital_role WHERE code = 'access_admin'
        ON CONFLICT (tenant_id, code) DO NOTHING
    """)
    )


def downgrade():
    op.execute(sa.text("DELETE FROM hospital_evidence_reference WHERE target_kind = 'assessment_fix'"))
    op.execute(sa.text("UPDATE hospital_assessment_round SET status = 'preparation' WHERE status IN ('hospital_review','reviewed')"))
    for suffix in ("issue", "metric", "event"):
        op.drop_table(PREFIX + suffix)
    op.drop_column(PREFIX + "item", "workflow_state")
    op.drop_constraint("fk_assess_round_reviewer", PREFIX + "round", type_="foreignkey")
    op.drop_column(PREFIX + "round", "reviewer_id")
    op.drop_column(PREFIX + "round", "revision")
