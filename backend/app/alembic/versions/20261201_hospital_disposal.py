"""Record archive disposition, suspensions and controlled transfer."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_disposal"
down_revision = "20261201_hospital_rollout"
branch_labels = None
depends_on = None

TABLE = "hospital_archive_disposition"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("archive_id", sa.Integer(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("basis", sa.String(250), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("history", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "archive_id"], ["hospital_archive.tenant_id", "hospital_archive.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.UniqueConstraint("version_id", "requested_by", "request_key", name="uq_archive_disposition_request"),
        sa.CheckConstraint("requested_by <> reviewer_id", name="ck_archive_disposition_separate"),
        sa.CheckConstraint(
            "(kind = 'hold' AND status IN ('held', 'released')) OR "
            "(kind IN ('destroy', 'transfer') AND status IN ('pending', 'approved', 'rejected', 'cancelled', 'completed'))",
            name="ck_archive_disposition_state",
        ),
    )
    op.create_index("ix_hospital_archive_disposition_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_archive_disposition_scope", TABLE, ["tenant_id", "archive_id", "status"])
    op.create_index("ix_archive_disposition_list", TABLE, ["tenant_id", "status", "id"])
    op.create_index(
        "uq_archive_disposition_open", TABLE, ["version_id"], unique=True,
        postgresql_where=sa.text("kind IN ('destroy', 'transfer') AND status IN ('pending', 'approved')"),
    )


def downgrade():
    op.execute(sa.text("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM hospital_archive_disposition) THEN
                RAISE EXCEPTION 'Cannot downgrade with recorded archive dispositions';
            END IF;
        END $$;
    """))
    op.drop_table(TABLE)
