"""Pin sealed metric batches and track rule backcasts separately from their source."""

import sqlalchemy as sa

from alembic import op

revision = "20261201_hospital_metric_close"
down_revision = "20261130_hospital_metric_access"
branch_labels = None
depends_on = None

BATCH = "hospital_metric_batch"
RUN = "hospital_metric_run"


def upgrade():
    op.add_column(BATCH, sa.Column("sealed_at", sa.DateTime(), nullable=True))
    op.add_column(BATCH, sa.Column("sealed_run_id", sa.Integer(), nullable=True))
    op.add_column(BATCH, sa.Column("revision_kind", sa.String(16), nullable=True))
    op.create_foreign_key("fk_metric_batch_sealed_run", BATCH, RUN, ["tenant_id", "sealed_run_id"], ["tenant_id", "id"])
    op.add_column(RUN, sa.Column("evaluation", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column(RUN, "evaluation")
    op.drop_constraint("fk_metric_batch_sealed_run", BATCH, type_="foreignkey")
    for name in ("revision_kind", "sealed_run_id", "sealed_at"):
        op.drop_column(BATCH, name)
