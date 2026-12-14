"""Store effective-release decisions and immutable execution pins."""

import sqlalchemy as sa

from alembic import op

revision = "20261209_hospital_std_effect"
down_revision = "20261208_hospital_std_trial"
branch_labels = None
depends_on = None
EVENT = "hospital_standard_effective_event"
PIN = "hospital_standard_execution_pin"
BUNDLE = "hospital_standard_release_bundle"


def scope_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("hospital_standard_dataset.id"), nullable=False),
        sa.Column("scope_code", sa.String(120), nullable=False),
        sa.Column("bundle_id", sa.Integer(), sa.ForeignKey(f"{BUNDLE}.id"), nullable=False),
        sa.Column("bundle_sha256", sa.String(64), nullable=False),
        sa.Column("execution_at", sa.DateTime(), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
    )


def upgrade():
    op.create_table(
        EVENT,
        *scope_columns(),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("approval_id", sa.Integer(), sa.ForeignKey("hospital_standard_release_review_event.id"), nullable=False),
        sa.Column("trial_id", sa.Integer(), sa.ForeignKey("hospital_standard_release_trial.id"), nullable=False),
        sa.Column("trial_sha256", sa.String(64), nullable=False),
        sa.Column("data_from", sa.Date(), nullable=False),
        sa.Column("data_until", sa.Date()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("evidence_ref", sa.String(120), nullable=False),
        sa.UniqueConstraint("tenant_id", "dataset_id", "scope_code", "revision", name="uq_standard_effective_revision"),
        sa.UniqueConstraint("tenant_id", "dataset_id", "scope_code", "actor_id", "request_key", name="uq_standard_effective_request"),
        sa.CheckConstraint("data_until IS NULL OR data_from <= data_until", name="ck_standard_effective_period"),
        sa.CheckConstraint("action IN ('publish','rollback','disable')", name="ck_standard_effective_action"),
    )
    op.create_table(
        PIN,
        *scope_columns(),
        sa.Column("effective_id", sa.Integer(), sa.ForeignKey(f"{EVENT}.id"), nullable=False),
        sa.Column("business_on", sa.Date(), nullable=False),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("input_ref", sa.String(120), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "dataset_id", "scope_code", "actor_id", "request_key", name="uq_standard_execution_pin_request"),
    )


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {EVENT} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved release effective decisions")
    op.drop_table(PIN)
    op.drop_table(EVENT)
