"""Track review revisions and retain release approval decisions."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_review"
down_revision = "20261208_hospital_std_bundle"
branch_labels = None
depends_on = None
BUNDLE = "hospital_standard_release_bundle"
EVENT = "hospital_standard_release_review_event"


def upgrade():
    op.add_column(BUNDLE, sa.Column("revision", sa.Integer(), server_default="0", nullable=False))
    op.add_column(BUNDLE, sa.Column("submitted_by", sa.Integer()))
    op.create_foreign_key("fk_standard_release_submitter", BUNDLE, "sys_user", ["submitted_by"], ["id"])
    op.create_table(
        EVENT,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("bundle_id", sa.Integer(), sa.ForeignKey(f"{BUNDLE}.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("from_status", sa.String(16), nullable=False),
        sa.Column("to_status", sa.String(16), nullable=False),
        sa.Column("bundle_sha256", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("evidence_ref", sa.String(120)),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("bundle_id", "revision", name="uq_standard_release_review_revision"),
        sa.UniqueConstraint("bundle_id", "actor_id", "request_key", name="uq_standard_release_review_request"),
    )
    op.create_index(f"ix_{EVENT}_tenant_id", EVENT, ["tenant_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {EVENT} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved release reviews")
    op.drop_table(EVENT)
    op.drop_constraint("fk_standard_release_submitter", BUNDLE, type_="foreignkey")
    op.drop_column(BUNDLE, "submitted_by")
    op.drop_column(BUNDLE, "revision")
