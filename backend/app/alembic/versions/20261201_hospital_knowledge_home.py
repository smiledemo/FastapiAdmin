"""Persist personal knowledge bookmarks, subscriptions and saved filters."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_knowledge_home"
down_revision = "20261201_hospital_disposal"
branch_labels = None
depends_on = None

FAVORITE = "hospital_knowledge_favorite"
SUBSCRIPTION = "hospital_knowledge_subscription"
SEARCH = "hospital_knowledge_saved_search"


def common_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def upgrade():
    op.create_table(
        FAVORITE, *common_columns(),
        sa.Column("entry_id", sa.Integer(), sa.ForeignKey("hospital_assessment_event.id"), nullable=False),
        sa.UniqueConstraint("tenant_id", "user_id", "entry_id", name="uq_hospital_knowledge_favorite"),
    )
    op.create_table(
        SUBSCRIPTION, *common_columns(),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("after_revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"], ["hospital_assessment_project.tenant_id", "hospital_assessment_project.id"],
        ),
        sa.UniqueConstraint("tenant_id", "user_id", "project_id", name="uq_hospital_knowledge_subscription"),
    )
    op.create_table(
        SEARCH, *common_columns(),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("name_key", sa.String(180), nullable=False),
        sa.Column("filters", sa.JSON(), nullable=False),
        sa.UniqueConstraint("tenant_id", "user_id", "name_key", name="uq_hospital_knowledge_saved_search"),
    )
    for table in (FAVORITE, SUBSCRIPTION, SEARCH):
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def downgrade():
    op.execute(sa.text("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM hospital_knowledge_favorite)
                OR EXISTS (SELECT 1 FROM hospital_knowledge_subscription)
                OR EXISTS (SELECT 1 FROM hospital_knowledge_saved_search) THEN
                RAISE EXCEPTION 'Cannot downgrade with saved personal knowledge preferences';
            END IF;
        END $$;
    """))
    op.drop_table(SEARCH)
    op.drop_table(SUBSCRIPTION)
    op.drop_table(FAVORITE)
