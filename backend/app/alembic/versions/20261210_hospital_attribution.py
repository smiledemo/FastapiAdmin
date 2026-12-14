"""Bind reviewed discrepancy causes to frozen matches."""

import sqlalchemy as sa

from alembic import op

revision = "20261210_hospital_attribution"
down_revision = "20261210_hospital_detail_match"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_attribution"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("hospital_standard_match_run.id"), nullable=False, index=True),
        sa.Column("run_sha256", sa.String(64), nullable=False),
        sa.Column("scope_sha256", sa.String(64), nullable=False),
        sa.Column("finding_nos", sa.JSON(), nullable=False),
        sa.Column("category", sa.String(24), nullable=False),
        sa.Column("evidence_ref", sa.String(120), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("assessment", sa.JSON(), nullable=False),
        sa.Column("applies_from", sa.Date()),
        sa.Column("applies_until", sa.Date()),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("reviewed_at", sa.DateTime()),
        sa.Column("review_note", sa.String(250)),
        sa.Column("review_key", sa.String(128)),
        sa.Column("review_hash", sa.String(64)),
        sa.UniqueConstraint("run_id", "created_by", "request_key", name="uq_standard_attribution_request"),
        sa.CheckConstraint("status IN ('pending','confirmed','returned')", name="ck_standard_attribution_status"),
    )
    op.create_index("ix_standard_attribution_scope", TABLE, ["tenant_id", "scope_sha256", "status"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved discrepancy attributions")
    op.drop_table(TABLE)
