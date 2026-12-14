"""Add ordered archive collaborators and an explicit alternate reviewer."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_work"
down_revision = "20261127_hospital_scan_resume"
branch_labels = None
depends_on = None

APPROVAL = "hospital_archive_approval"
COLLABORATOR = "hospital_archive_collaborator"


def upgrade():
    op.add_column(APPROVAL, sa.Column("substitute_id", sa.Integer(), sa.ForeignKey("sys_user.id", name="fk_archive_approval_substitute")))
    op.add_column(APPROVAL, sa.Column("escalated_at", sa.DateTime()))
    op.create_check_constraint(
        "ck_archive_approval_substitute",
        APPROVAL,
        "(substitute_id IS NULL AND escalated_at IS NULL) OR (substitute_id IS NOT NULL AND substitute_id <> submitted_by AND substitute_id <> reviewer_id)",
    )
    op.create_unique_constraint("uq_archive_approval_tenant_id", APPROVAL, ["tenant_id", "id"])
    op.create_table(
        COLLABORATOR,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("approval_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("completed_at", sa.DateTime()),
        sa.ForeignKeyConstraint(["tenant_id", "approval_id"], [f"{APPROVAL}.tenant_id", f"{APPROVAL}.id"]),
        sa.UniqueConstraint("approval_id", "user_id", name="uq_archive_collaborator_user"),
        sa.UniqueConstraint("approval_id", "position", name="uq_archive_collaborator_position"),
        sa.CheckConstraint("position BETWEEN 1 AND 10", name="ck_archive_collaborator_position"),
    )
    op.create_index("ix_hospital_archive_collaborator_tenant_id", COLLABORATOR, ["tenant_id"])
    op.create_index("ix_archive_collaborator_user", COLLABORATOR, ["tenant_id", "user_id", "approval_id"])
    op.create_index("ix_archive_approval_substitute", APPROVAL, ["tenant_id", "substitute_id", "status"])


def downgrade():
    op.drop_table(COLLABORATOR)
    op.drop_index("ix_archive_approval_substitute", table_name=APPROVAL)
    op.drop_constraint("uq_archive_approval_tenant_id", APPROVAL, type_="unique")
    op.drop_constraint("ck_archive_approval_substitute", APPROVAL, type_="check")
    op.drop_constraint("fk_archive_approval_substitute", APPROVAL, type_="foreignkey")
    op.drop_column(APPROVAL, "escalated_at")
    op.drop_column(APPROVAL, "substitute_id")
