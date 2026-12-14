"""Register provincial code sets and immutable value versions."""

import sqlalchemy as sa

from alembic import op

revision = "20261208_hospital_std_codeset"
down_revision = "20261208_hospital_std_dataset"
branch_labels = None
depends_on = None
CODESET = "hospital_standard_code_set"
VERSION = "hospital_standard_code_set_version"


def upgrade():
    op.create_table(
        CODESET,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_hospital_standard_codeset_code"),
    )
    op.create_table(
        VERSION,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("code_set_id", sa.Integer(), sa.ForeignKey(f"{CODESET}.id"), nullable=False),
        sa.Column("previous_id", sa.Integer(), sa.ForeignKey(f"{VERSION}.id")),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("hospital_integration_inventory.id"), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(120), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("code_set_id", "version", name="uq_hospital_standard_codeset_version"),
    )
    for table in (CODESET, VERSION):
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {CODESET} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved standard code sets")
    op.drop_table(VERSION)
    op.drop_table(CODESET)
