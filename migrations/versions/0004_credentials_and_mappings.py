"""Add encrypted user credentials, models, and versioned provider mappings.

Revision ID: 0004_credentials_and_mappings
Revises: 0003_tenant_ownership
Create Date: 2026-08-03
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0004_credentials_and_mappings"
down_revision = "0003_tenant_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_api_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("provider_type", sa.String(50), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=False),
        sa.Column("encryption_key_version", sa.String(20), nullable=False),
        sa.Column("extra_config", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_test_status", sa.String(30)),
        sa.Column("last_test_message", sa.String(200)),
        sa.Column("last_tested_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_credentials_user_active", "user_api_credentials", ["user_id", "deleted_at"])
    op.create_index("uq_credentials_user_active_name", "user_api_credentials", ["user_id", "name"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("uq_credentials_user_default", "user_api_credentials", ["user_id"], unique=True, postgresql_where=sa.text("is_default AND deleted_at IS NULL"))

    op.create_table(
        "user_api_models",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("credential_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column("upstream_model", sa.String(200), nullable=False),
        sa.Column("capability_overrides", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["credential_id"], ["user_api_credentials.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("credential_id", "upstream_model", name="uq_api_models_credential_upstream"),
    )
    op.create_index("ix_user_api_models_credential_id", "user_api_models", ["credential_id"])

    op.create_table(
        "provider_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid()),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("protocol_key", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("mapping_schema_version", sa.String(20), nullable=False),
        sa.Column("mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_type", sa.String(30), server_default="manual", nullable=False),
        sa.Column("validation_status", sa.String(30), server_default="draft", nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_provider_mappings_user_protocol", "provider_mappings", ["user_id", "protocol_key"])
    op.create_index("uq_provider_mappings_user_version", "provider_mappings", ["user_id", "protocol_key", "version"], unique=True, postgresql_where=sa.text("user_id IS NOT NULL"))
    op.create_index("uq_provider_mappings_public_version", "provider_mappings", ["protocol_key", "version"], unique=True, postgresql_where=sa.text("user_id IS NULL"))


def downgrade() -> None:
    op.drop_table("provider_mappings")
    op.drop_table("user_api_models")
    op.drop_table("user_api_credentials")
