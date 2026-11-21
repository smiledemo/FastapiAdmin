"""Add user-owned agent schedules and immutable occurrence snapshots."""

import sqlalchemy as sa

from alembic import op

revision = "20261118_scheduled_agents"
down_revision = "20261027_agent_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("uq_projects_id_uid", "projects", ["id", "uid"], unique=True)
    op.create_table(
        "scheduled_agent_jobs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False, index=True),
        sa.Column("creation_request_id", sa.String(64), nullable=False),
        sa.Column("creation_intent_hash", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(64), nullable=False, index=True),
        sa.Column("agent_slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("prompt", sa.Text, nullable=False),
        sa.Column("tool_approval_mode", sa.String(32), nullable=False),
        sa.Column("model_spec", sa.String(512), nullable=True),
        sa.Column("cron_expression", sa.String(100), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("deleted_at", sa.DateTime, nullable=True, index=True),
        sa.Column("next_run_at", sa.DateTime, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
        sa.UniqueConstraint("uid", "creation_request_id", name="uq_scheduled_agent_jobs_uid_creation_request"),
        sa.ForeignKeyConstraint(["project_id", "uid"], ["projects.id", "projects.uid"], name="fk_scheduled_agent_jobs_project_uid", ondelete="CASCADE"),
        sa.CheckConstraint("tool_approval_mode IN ('default', 'always_trust')", name="ck_scheduled_agent_jobs_tool_approval_mode"),
    )
    op.create_table(
        "scheduled_agent_runs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("job_id", sa.String(64), sa.ForeignKey("scheduled_agent_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("thread_id", sa.String(64), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("occurrence_key", sa.String(128), nullable=False),
        sa.Column("scheduled_for", sa.DateTime, nullable=False),
        sa.Column("project_id", sa.String(64), nullable=False),
        sa.Column("agent_slug", sa.String(64), nullable=False),
        sa.Column("conversation_title", sa.String(255), nullable=False),
        sa.Column("prompt", sa.Text, nullable=False),
        sa.Column("tool_approval_mode", sa.String(32), nullable=False),
        sa.Column("model_spec", sa.String(512), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error_message", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.UniqueConstraint("job_id", "occurrence_key", name="uq_scheduled_agent_runs_job_occurrence"),
        sa.UniqueConstraint("request_id", name="uq_scheduled_agent_runs_request"),
        sa.UniqueConstraint("thread_id", name="uq_scheduled_agent_runs_thread"),
        sa.Index("ix_scheduled_agent_runs_job_created", "job_id", "created_at"),
        sa.Index("ix_scheduled_agent_runs_dispatching", "status", "created_at"),
    )
    op.add_column("agent_runs", sa.Column("error_message", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("agent_runs", "error_message")
    op.drop_table("scheduled_agent_runs")
    op.drop_table("scheduled_agent_jobs")
    op.drop_index("uq_projects_id_uid", table_name="projects")
