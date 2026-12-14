"""Provide independent metric drill-down and export grant roles."""

import sqlalchemy as sa

from alembic import op

revision = "20261130_hospital_metric_access"
down_revision = "20261130_hospital_metric_runs"
branch_labels = None
depends_on = None


def upgrade():
    for code, name, action in (
        ("metric_detail_reader", "指标钻取查看员", "metric:detail"),
        ("metric_result_exporter", "指标明细导出员", "metric:export"),
    ):
        actions = f"""'["metric:summary","{action}"]'"""
        if op.get_context().dialect.name == "postgresql":
            actions = f"CAST({actions} AS JSON)"
        op.execute(
            sa.text(f"""
            INSERT INTO hospital_role (tenant_id, code, name, actions)
            SELECT tenant_id, '{code}', '{name}', {actions}
            FROM (SELECT DISTINCT tenant_id FROM hospital_role) AS tenants WHERE 1 = 1
            ON CONFLICT (tenant_id, code) DO NOTHING
        """)
        )


def downgrade():
    # Preserve existing explicit role assignments for a subsequent re-upgrade.
    pass
