"""Retain submitted originals and append the provincial receipt stages."""

import sqlalchemy as sa

from alembic import op

revision = "20261210_hospital_submission"
down_revision = "20261210_hospital_warehouse"
branch_labels = None
depends_on = None
BATCH = "hospital_standard_submission"
EVENT = "hospital_standard_submission_event"
ROLES = (
    ("integration_submission_operator", "省标报送经办员", '["integration:submission_operate"]'),
    ("integration_submission_reviewer", "省标报送复核员", '["integration:submission_review"]'),
)


def identity():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False, index=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("channel_ref", sa.String(120), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
    )


def upgrade():
    op.create_table(
        BATCH,
        *identity(),
        sa.Column("warehouse_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["hospital_standard_warehouse_batch.tenant_id", "hospital_standard_warehouse_batch.id"]),
        sa.Column("organisation_ref", sa.String(120), nullable=False),
        sa.Column("warehouse_snapshot", sa.JSON(), nullable=False),
        sa.Column("package_name", sa.String(120), nullable=False),
        sa.Column("package_sha256", sa.String(64), nullable=False),
        sa.Column("package_size", sa.Integer(), nullable=False),
        sa.Column("package", sa.LargeBinary()),
        sa.Column("uploaded_at", sa.DateTime()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("dispatch_ref", sa.String(120)),
        sa.Column("submitted_at", sa.DateTime()),
        sa.Column("reason", sa.String(250), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_standard_submission_tenant"),
        sa.UniqueConstraint("tenant_id", "created_by", "request_key", name="uq_standard_submission_request"),
        sa.CheckConstraint("revision >= 0", name="ck_standard_submission_revision"),
        sa.CheckConstraint("status IN ('draft','returned','approved','submitted','accepted','rejected','completed','processing_failed')", name="ck_standard_submission_status"),
    )
    op.create_table(
        EVENT,
        *identity(),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "batch_id"], [f"{BATCH}.tenant_id", f"{BATCH}.id"]),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("from_status", sa.String(24), nullable=False),
        sa.Column("to_status", sa.String(24), nullable=False),
        sa.Column("external_ref", sa.String(120)),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("artifact", sa.LargeBinary()),
        sa.Column("artifact_sha256", sa.String(64)),
        sa.Column("artifact_size", sa.Integer()),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.UniqueConstraint("batch_id", "revision", name="uq_standard_submission_event_revision"),
        sa.UniqueConstraint("batch_id", "actor_id", "request_key", name="uq_standard_submission_event_request"),
        sa.UniqueConstraint("tenant_id", "channel_ref", "kind", "external_ref", name="uq_standard_submission_external_ref"),
    )
    for code, name, actions in ROLES:
        op.execute(
            sa.text("""
            INSERT INTO hospital_role (tenant_id, code, name, actions)
            SELECT tenants.tenant_id, :code, :name, CAST(:actions AS json)
            FROM (SELECT DISTINCT tenant_id FROM hospital_role) AS tenants
            ON CONFLICT (tenant_id, code) DO NOTHING
        """).bindparams(code=code, name=name, actions=actions)
        )


def downgrade():
    connection = op.get_bind()
    roles = "('integration_submission_operator','integration_submission_reviewer')"
    if connection.execute(sa.text(f"SELECT 1 FROM {BATCH} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with saved standard submissions")
    if connection.execute(sa.text(f"SELECT 1 FROM hospital_grant g JOIN hospital_role r ON r.id = g.role_id WHERE r.code IN {roles} LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade with granted submission roles")
    op.execute(sa.text(f"DELETE FROM hospital_role WHERE code IN {roles}"))
    op.drop_table(EVENT)
    op.drop_table(BATCH)
