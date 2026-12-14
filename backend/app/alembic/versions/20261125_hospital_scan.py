"""Store scan manifests and the private original pages of scanned PDFs."""

import sqlalchemy as sa

from alembic import op

revision = "20261125_hospital_scan"
down_revision = "20261125_hospital_files"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("hospital_archive_upload", sa.Column("scan_manifest", sa.JSON(none_as_null=True)))
    op.add_column("hospital_archive_object", sa.Column("scan_pages", sa.JSON(none_as_null=True)))


def downgrade():
    op.drop_column("hospital_archive_object", "scan_pages")
    op.drop_column("hospital_archive_upload", "scan_manifest")
