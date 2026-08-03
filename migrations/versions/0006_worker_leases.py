"""Add worker leases, retry scheduling, and generated-media idempotency.

Revision ID: 0006_worker_leases
Revises: 0005_provider_task_ownership
"""

from alembic import op
import sqlalchemy as sa

revision = "0006_worker_leases"
down_revision = "0005_provider_task_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("lease_owner", sa.String(100)))
    op.add_column("tasks", sa.Column("lease_expires_at", sa.DateTime(timezone=True)))
    op.add_column("tasks", sa.Column("next_poll_at", sa.DateTime(timezone=True)))
    op.add_column("tasks", sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("tasks", sa.Column("last_provider_error", sa.String(200)))
    op.create_index("ix_tasks_worker_due", "tasks", ["status", "next_poll_at", "lease_expires_at"])
    op.create_index("uq_media_generated_task", "media_library", ["task_id"], unique=True, postgresql_where=sa.text("task_id IS NOT NULL AND source_type = 'generated'"))


def downgrade() -> None:
    op.drop_index("uq_media_generated_task", table_name="media_library")
    op.drop_index("ix_tasks_worker_due", table_name="tasks")
    for column in ("last_provider_error", "attempt_count", "next_poll_at", "lease_expires_at", "lease_owner"):
        op.drop_column("tasks", column)
