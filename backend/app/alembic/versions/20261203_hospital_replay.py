"""Link replay attempts to original batches and retain reconciliation evidence."""

import sqlalchemy as sa

from alembic import op

revision = "20261203_hospital_replay"
down_revision = "20261202_hospital_watermark"
branch_labels = None
depends_on = None
TABLE = "hospital_integration_collection_batch"
OLD_STATES = "disposition IN ('open', 'committed', 'read_limit', 'count_mismatch', 'failed', 'canceled', 'superseded')"
NEW_STATES = "disposition IN ('open', 'committed', 'read_limit', 'count_mismatch', 'failed', 'canceled', 'superseded', 'verified', 'invalid_snapshot')"
CHECK = "ck_collection_batch_disposition"


def upgrade():
    op.add_column(TABLE, sa.Column("replay_of_id", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("replay_reason", sa.String(250), nullable=True))
    op.add_column(TABLE, sa.Column("reconciliation", sa.JSON(), nullable=True))
    op.create_foreign_key("fk_collection_batch_replay", TABLE, TABLE, ["replay_of_id"], ["id"])
    op.create_index("ix_collection_batch_replay", TABLE, ["tenant_id", "replay_of_id", "id"])
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.create_check_constraint(CHECK, TABLE, NEW_STATES)


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} WHERE replay_of_id IS NOT NULL LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved collection replays")
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.create_check_constraint(CHECK, TABLE, OLD_STATES)
    op.drop_index("ix_collection_batch_replay", TABLE)
    op.drop_constraint("fk_collection_batch_replay", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "reconciliation")
    op.drop_column(TABLE, "replay_reason")
    op.drop_column(TABLE, "replay_of_id")
