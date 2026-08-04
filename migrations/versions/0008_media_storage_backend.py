"""Persist the storage backend selected for each media object.

Revision ID: 0008_media_storage_backend
Revises: 0007_media_tombstones
"""

from alembic import op
import sqlalchemy as sa

revision = "0008_media_storage_backend"
down_revision = "0007_media_tombstones"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "media_library",
        sa.Column("storage_backend", sa.String(20), nullable=False, server_default="local"),
    )


def downgrade() -> None:
    op.drop_column("media_library", "storage_backend")
