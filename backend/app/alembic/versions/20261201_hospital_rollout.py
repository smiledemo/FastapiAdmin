"""Record ordered rollout batches, training evidence and independent operations handoff."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_rollout"
down_revision = "20261201_hospital_archive_import"
branch_labels = None
depends_on = None

ROLLOUT = "hospital_rollout"
BATCH = "hospital_rollout_batch"


def upgrade():
    op.create_table(
        ROLLOUT,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("scope_kind", sa.String(8), nullable=False),
        sa.Column("scope_id", sa.Integer(), nullable=False),
        sa.Column("scope_name", sa.String(100), nullable=False),
        sa.Column("departments", sa.JSON(), nullable=False),
        sa.Column("pilot_department_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("receiver_id", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("submitted_by", sa.Integer(), sa.ForeignKey("sys_user.id")),
        sa.Column("handoff", sa.JSON()),
        sa.Column("accepted_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hospital_rollout_code"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_hospital_rollout_tenant"),
    )
    op.create_index("ix_hospital_rollout_tenant_id", ROLLOUT, ["tenant_id"])
    op.create_table(
        BATCH,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("rollout_id", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("department_ids", sa.JSON(), nullable=False),
        sa.Column("roster", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "rollout_id"], [f"{ROLLOUT}.tenant_id", f"{ROLLOUT}.id"]),
        sa.UniqueConstraint("tenant_id", "rollout_id", "sequence", name="uq_hospital_rollout_batch_sequence"),
    )
    op.create_index("ix_hospital_rollout_batch_tenant_id", BATCH, ["tenant_id"])


def downgrade():
    op.execute(sa.text("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM hospital_rollout) THEN
                RAISE EXCEPTION 'Cannot downgrade with recorded hospital rollouts';
            END IF;
        END $$;
    """))
    op.drop_table(BATCH)
    op.drop_table(ROLLOUT)
