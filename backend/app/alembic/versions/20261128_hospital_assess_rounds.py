"""Store assessment round lineage and explicit reassessment scope."""

import sqlalchemy as sa

from alembic import op

revision = "20261128_hospital_assess_rounds"
down_revision = "20261128_hospital_assess_flow"
branch_labels = None
depends_on = None

TABLE = "hospital_assessment_round"


def upgrade():
    op.add_column(TABLE, sa.Column("mode", sa.String(16), nullable=False, server_default="blank"))
    op.add_column(TABLE, sa.Column("source_round_id", sa.Integer()))
    op.create_foreign_key("fk_assess_round_source", TABLE, TABLE, ["source_round_id"], ["id"])
    op.add_column(TABLE, sa.Column("scope_node_ids", sa.JSON()))
    op.add_column(TABLE, sa.Column("request_key", sa.String(128)))
    op.add_column(TABLE, sa.Column("request_digest", sa.String(64)))
    op.create_unique_constraint("uq_assess_round_request", TABLE, ["project_id", "request_key"])


def downgrade():
    op.drop_constraint("uq_assess_round_request", TABLE, type_="unique")
    op.drop_constraint("fk_assess_round_source", TABLE, type_="foreignkey")
    for column in ("request_digest", "request_key", "scope_node_ids", "source_round_id", "mode"):
        op.drop_column(TABLE, column)
