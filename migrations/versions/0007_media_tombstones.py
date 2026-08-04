"""Add media cleanup tombstones.

Revision ID: 0007_media_tombstones
Revises: 0006_worker_leases
"""

from alembic import op
import sqlalchemy as sa

revision = "0007_media_tombstones"
down_revision = "0006_worker_leases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_library", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.add_column("media_library", sa.Column("cleanup_status", sa.String(20)))
    op.add_column("media_library", sa.Column("cleanup_attempt_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("media_library", sa.Column("cleanup_next_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("media_library", sa.Column("cleanup_last_error", sa.String(200)))
    op.add_column("media_library", sa.Column("cleanup_lease_owner", sa.String(100)))
    op.add_column("media_library", sa.Column("cleanup_lease_expires_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_media_cleanup_due",
        "media_library",
        ["cleanup_status", "cleanup_next_attempt_at", "cleanup_lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_media_cleanup_due", table_name="media_library")
    for column in (
        "cleanup_last_error",
        "cleanup_lease_expires_at",
        "cleanup_lease_owner",
        "cleanup_next_attempt_at",
        "cleanup_attempt_count",
        "cleanup_status",
        "deleted_at",
    ):
        op.drop_column("media_library", column)
