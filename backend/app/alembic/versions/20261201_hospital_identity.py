"""Track hospital OIDC identities and their revocation generation."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_identity"
down_revision = "20261201_hospital_report"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "hospital_identity",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("sys_user.id", ondelete="CASCADE"), unique=True, nullable=False),
        sa.Column("issuer", sa.String(255), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("tenant_id", "issuer", "subject", name="uq_hospital_identity_subject"),
        sa.CheckConstraint("kind IN ('staff', 'expert')", name="ck_hospital_identity_kind"),
    )
    op.create_index("ix_hospital_identity_tenant_id", "hospital_identity", ["tenant_id"])


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM hospital_identity) THEN
                RAISE EXCEPTION 'Cannot downgrade with managed hospital identities';
            END IF;
        END $$;
    """)
    op.drop_table("hospital_identity")
