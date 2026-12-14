"""Add private archive uploads, rendition metadata and preview authorization."""

import sqlalchemy as sa

from alembic import op

revision = "20261125_hospital_files"
down_revision = "20261125_hospital_archive"
branch_labels = None
depends_on = None

PREVIEW_ROLES = ("archive_contributor", "archive_reviewer", "review_coordinator", "external_expert")


def hospital_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("platform_tenant.id"), nullable=False),
    )


def preview_actions(enabled: bool):
    roles = sa.table("hospital_role", sa.column("id", sa.Integer()), sa.column("code", sa.String()), sa.column("actions", sa.JSON()))
    if op.get_context().as_sql:
        # Keep the PostgreSQL offline upgrade equivalent to the online data migration.
        if op.get_context().dialect.name != "postgresql":
            raise RuntimeError("Generate the preview role migration online for databases other than PostgreSQL")
        if enabled:
            op.execute(
                sa.text(
                    "UPDATE hospital_role SET actions = (actions::jsonb || '[\"archive:preview\"]'::jsonb)::json "
                    "WHERE code IN ('archive_contributor', 'archive_reviewer', 'review_coordinator', 'external_expert') "
                    "AND actions::jsonb @> '[\"archive:view\"]'::jsonb AND NOT actions::jsonb @> '[\"archive:preview\"]'::jsonb"
                )
            )
        else:
            op.execute(sa.text("UPDATE hospital_role SET actions = (actions::jsonb - 'archive:preview')::json"))
        return
    connection = op.get_bind()
    for row in connection.execute(sa.select(roles)).all():
        actions = row.actions
        if enabled and row.code in PREVIEW_ROLES and "archive:view" in actions and "archive:preview" not in actions:
            actions = [*actions, "archive:preview"]
        elif not enabled and "archive:preview" in actions:
            actions = [action for action in actions if action != "archive:preview"]
        else:
            continue
        connection.execute(roles.update().where(roles.c.id == row.id).values(actions=actions))


def upgrade():
    op.create_table(
        "hospital_archive_upload",
        *hospital_columns(),
        sa.Column("token", sa.String(32), nullable=False, unique=True),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("hospital_resource.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("bucket", sa.String(63), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(128), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("object_id", sa.Integer(), sa.ForeignKey("hospital_archive_object.id"), unique=True),
        sa.Column("cleaned_at", sa.DateTime()),
        sa.UniqueConstraint("tenant_id", "resource_id", "user_id", "request_key", name="uq_archive_upload_request"),
    )
    op.create_index("ix_hospital_archive_upload_tenant_id", "hospital_archive_upload", ["tenant_id"])
    op.create_table(
        "hospital_archive_rendition",
        *hospital_columns(),
        sa.Column("original_id", sa.Integer(), sa.ForeignKey("hospital_archive_object.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("sys_user.id"), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("bucket", sa.String(63), nullable=False),
        sa.Column("object_key", sa.String(180), nullable=False, unique=True),
        sa.Column("storage_version", sa.String(255)),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(128), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_hospital_archive_rendition_tenant_id", "hospital_archive_rendition", ["tenant_id"])
    op.create_index("ix_hospital_archive_rendition_original_id", "hospital_archive_rendition", ["original_id"])
    preview_actions(True)


def downgrade():
    preview_actions(False)
    op.drop_table("hospital_archive_rendition")
    op.drop_table("hospital_archive_upload")
