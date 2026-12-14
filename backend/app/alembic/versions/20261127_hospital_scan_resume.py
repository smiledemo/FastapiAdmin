"""Persist resumable scan receipts and page reception times."""

import sqlalchemy as sa

from alembic import op

revision = "20261127_hospital_scan_resume"
down_revision = "20261127_hospital_custody"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("hospital_archive_upload", sa.Column("scan_progress", sa.JSON()))


def downgrade():
    op.drop_column("hospital_archive_upload", "scan_progress")
