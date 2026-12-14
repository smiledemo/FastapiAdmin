"""Retain detail-match evidence and bounded, identifier-free findings."""

import sqlalchemy as sa

from alembic import op

revision = "20261210_hospital_detail_match"
down_revision = "20261210_hospital_submission"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_match_run"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("receipt_id", sa.Integer(), sa.ForeignKey("hospital_standard_submission_event.id")),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "submission_id"], ["hospital_standard_submission.tenant_id", "hospital_standard_submission.id"]),
        sa.UniqueConstraint("submission_id", "created_by", "request_key", name="uq_standard_match_request"),
        sa.CheckConstraint("mode IN ('warehouse_only','province_detail')", name="ck_standard_match_mode"),
    )


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved detail matches")
    op.drop_table(TABLE)
