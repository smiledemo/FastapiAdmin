"""Keep append-only supplementary and corrective submission relationships."""

import sqlalchemy as sa

from alembic import op

revision = "20261210_hospital_amendment"
down_revision = "20261210_hospital_remediation"
branch_labels = None
depends_on = None
TABLE = "hospital_standard_submission"


def upgrade():
    op.add_column(TABLE, sa.Column("predecessor_id", sa.Integer()))
    op.add_column(TABLE, sa.Column("root_submission_id", sa.Integer()))
    op.add_column(TABLE, sa.Column("amendment_kind", sa.String(12)))
    op.add_column(TABLE, sa.Column("amendment_evidence", sa.String(120)))
    op.create_foreign_key("fk_standard_submission_predecessor", TABLE, TABLE, ["predecessor_id"], ["id"])
    op.create_foreign_key("fk_standard_submission_root", TABLE, TABLE, ["root_submission_id"], ["id"])
    op.create_check_constraint(
        "ck_standard_submission_amendment",
        TABLE,
        "(predecessor_id IS NULL AND root_submission_id IS NULL AND amendment_kind IS NULL AND amendment_evidence IS NULL) OR "
        "(predecessor_id IS NOT NULL AND root_submission_id IS NOT NULL AND amendment_kind IS NOT NULL "
        "AND amendment_kind IN ('supplement','correction') AND amendment_evidence IS NOT NULL)",
    )
    op.create_index("ix_standard_submission_predecessor", TABLE, ["tenant_id", "predecessor_id"])
    op.create_index("uq_standard_submission_dispatched_child", TABLE, ["predecessor_id"], unique=True, postgresql_where=sa.text("dispatch_ref IS NOT NULL"))


def downgrade():
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} WHERE predecessor_id IS NOT NULL LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved submission amendments")
    op.drop_index("uq_standard_submission_dispatched_child", table_name=TABLE)
    op.drop_index("ix_standard_submission_predecessor", table_name=TABLE)
    op.drop_constraint("ck_standard_submission_amendment", TABLE, type_="check")
    op.drop_constraint("fk_standard_submission_root", TABLE, type_="foreignkey")
    op.drop_constraint("fk_standard_submission_predecessor", TABLE, type_="foreignkey")
    for column in ("amendment_evidence", "amendment_kind", "root_submission_id", "predecessor_id"):
        op.drop_column(TABLE, column)
