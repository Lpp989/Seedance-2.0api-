"""Freeze provider ownership and redacted payloads on tasks.

Revision ID: 0005_provider_task_ownership
Revises: 0004_credentials_and_mappings
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_provider_task_ownership"
down_revision = "0004_credentials_and_mappings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("credential_id", sa.Uuid()))
    op.add_column("tasks", sa.Column("provider_type", sa.String(50)))
    op.add_column("tasks", sa.Column("upstream_model", sa.String(200)))
    op.add_column("tasks", sa.Column("upstream_task_id", sa.Text()))
    op.add_column("tasks", sa.Column("provider_snapshot", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("tasks", sa.Column("request_payload_redacted", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("tasks", sa.Column("response_payload_redacted", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("tasks", sa.Column("mapping_id", sa.Uuid()))
    op.add_column("tasks", sa.Column("mapping_version", sa.Integer()))
    op.create_foreign_key("fk_tasks_credential_id_user_api_credentials", "tasks", "user_api_credentials", ["credential_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_tasks_mapping_id_provider_mappings", "tasks", "provider_mappings", ["mapping_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_tasks_upstream_task_id", "tasks", ["upstream_task_id"])
    op.create_index("ix_tasks_user_credential_created", "tasks", ["user_id", "credential_id", "created_at"])
    op.drop_index("ix_tasks_volcano_task_id", table_name="tasks")
    op.drop_column("tasks", "volcano_task_id")
    op.drop_column("tasks", "api_request_raw")
    op.drop_column("tasks", "api_response_raw")


def downgrade() -> None:
    op.add_column("tasks", sa.Column("api_response_raw", postgresql.JSONB()))
    op.add_column("tasks", sa.Column("api_request_raw", postgresql.JSONB()))
    op.add_column("tasks", sa.Column("volcano_task_id", sa.Text()))
    op.create_index("ix_tasks_volcano_task_id", "tasks", ["volcano_task_id"])
    op.drop_index("ix_tasks_user_credential_created", table_name="tasks")
    op.drop_index("ix_tasks_upstream_task_id", table_name="tasks")
    op.drop_constraint("fk_tasks_mapping_id_provider_mappings", "tasks", type_="foreignkey")
    op.drop_constraint("fk_tasks_credential_id_user_api_credentials", "tasks", type_="foreignkey")
    for column in ("mapping_version", "mapping_id", "response_payload_redacted", "request_payload_redacted", "provider_snapshot", "upstream_task_id", "upstream_model", "provider_type", "credential_id"):
        op.drop_column("tasks", column)
