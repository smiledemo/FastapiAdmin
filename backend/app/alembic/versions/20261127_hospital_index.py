"""Add an archive-specific knowledge index and independently scoped search permission."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_index"
down_revision = "20261127_hospital_mark"
branch_labels = None
depends_on = None

SEARCH_ROLES = ("archive_contributor", "archive_reviewer", "archive_custodian", "review_coordinator", "external_expert")


def hospital_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
    )


def upgrade():
    op.create_table(
        "hospital_archive_index",
        *hospital_columns(),
        sa.Column("version_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("approval_id", sa.Integer(), sa.ForeignKey("hospital_archive_approval.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(32)),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("projection", sa.String(16), nullable=False),
        sa.Column("projected_ordinal", sa.Integer(), nullable=False),
        sa.Column("retry_at", sa.DateTime()),
        sa.Column("projection_error", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_archive_index_tenant_id"),
        sa.ForeignKeyConstraint(["tenant_id", "version_id"], ["hospital_archive_version.tenant_id", "hospital_archive_version.id"]),
        sa.CheckConstraint("status IN ('queued','ready','metadata_only','failed','withdrawn')", name="ck_archive_index_status"),
        sa.CheckConstraint("projection IN ('pending','ready','remove_pending','removed')", name="ck_archive_index_projection"),
    )
    op.create_index("ix_hospital_archive_index_tenant_id", "hospital_archive_index", ["tenant_id"])
    op.create_index("ix_archive_index_work", "hospital_archive_index", ["status", "updated_at"])
    op.create_index("ix_archive_index_sync", "hospital_archive_index", ["projection", "retry_at"])
    op.create_table(
        "hospital_archive_knowledge_chunk",
        *hospital_columns(),
        sa.Column("index_id", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("chunk_key", sa.String(40), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("page_label", sa.String(200), nullable=False),
        sa.Column("review_revision", sa.Integer(), nullable=False),
        sa.Column("section", sa.String(24), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("normalized", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "index_id"], ["hospital_archive_index.tenant_id", "hospital_archive_index.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", "chunk_key", name="uq_archive_knowledge_chunk_key"),
        sa.UniqueConstraint("index_id", "ordinal", name="uq_archive_knowledge_chunk_order"),
    )
    op.create_index("ix_hospital_archive_knowledge_chunk_tenant_id", "hospital_archive_knowledge_chunk", ["tenant_id"])

    roles = ", ".join(f"'{role}'" for role in SEARCH_ROLES)
    op.execute(
        sa.text(
            "UPDATE hospital_role SET actions = (actions::jsonb || '[\"archive:search\"]'::jsonb)::json "
            f'WHERE code IN ({roles}) AND actions::jsonb @> \'["archive:view", "archive:preview"]\'::jsonb '
            "AND NOT actions::jsonb @> '[\"archive:search\"]'::jsonb"
        )
    )


def downgrade():
    op.drop_table("hospital_archive_knowledge_chunk")
    op.drop_table("hospital_archive_index")
