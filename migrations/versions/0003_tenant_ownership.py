"""Convert all business ownership columns to user UUID foreign keys.

Revision ID: 0003_tenant_ownership
Revises: 0002_authentication
Create Date: 2026-08-03

This migration intentionally refuses a populated pre-release PostgreSQL
baseline. Legacy SQLite rows are imported with an explicit owner by the P10
migration command; silently inventing an owner here would break that contract.
"""

from alembic import op
import sqlalchemy as sa


revision = "0003_tenant_ownership"
down_revision = "0002_authentication"
branch_labels = None
depends_on = None


TABLES = ("conversations", "tasks", "chat_messages", "media_library")


def upgrade() -> None:
    connection = op.get_bind()
    for table in TABLES:
        count = connection.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
        if count:
            raise RuntimeError(
                "0003_tenant_ownership requires empty PostgreSQL business tables; "
                "use the SQLite migration command with an explicit legacy owner"
            )

    op.drop_constraint("uq_tasks_submission_key", "tasks", type_="unique")
    for table in TABLES:
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.alter_column(
            table,
            "user_id",
            existing_type=sa.String(length=64),
            type_=sa.Uuid(),
            postgresql_using="user_id::uuid",
            existing_nullable=False,
        )
        op.create_foreign_key(
            f"fk_{table}_user_id_users",
            table,
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])
    op.create_unique_constraint(
        "uq_tasks_user_submission_key", "tasks", ["user_id", "submission_key"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_tasks_user_submission_key", "tasks", type_="unique")
    for table in reversed(TABLES):
        op.drop_constraint(f"fk_{table}_user_id_users", table, type_="foreignkey")
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.alter_column(
            table,
            "user_id",
            existing_type=sa.Uuid(),
            type_=sa.String(length=64),
            postgresql_using="user_id::text",
            existing_nullable=False,
        )
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])
    op.create_unique_constraint("uq_tasks_submission_key", "tasks", ["submission_key"])
