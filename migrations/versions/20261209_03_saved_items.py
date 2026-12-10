"""Persist reusable queries and explicitly saved result snapshots.

Revision ID: 20261209_03
Revises: 20261209_02
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261209_03"
down_revision = "20261209_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("resolved_question", sa.Text(), nullable=True),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sql", sa.Text(), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("snapshot_generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('query', 'insight')", name="ck_saved_items_kind"),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="SET NULL",
            name="fk_saved_items_conversation_id_conversations",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_saved_items"),
    )
    op.create_index("ix_saved_items_updated_id", "saved_items", ["updated_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_saved_items_updated_id", table_name="saved_items")
    op.drop_table("saved_items")
