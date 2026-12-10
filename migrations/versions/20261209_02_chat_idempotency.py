"""Add durable chat request idempotency records.

Revision ID: 20261209_02
Revises: 20261209_01
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261209_02"
down_revision = "20261209_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Composite keyset order index for activity-time pagination with an ID tie-breaker.
    op.create_index("ix_conversations_activity_id", "conversations", ["last_activity_at", "id"])
    op.create_table(
        "chat_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("response_message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("failure_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("http_status", sa.Integer(), server_default="200", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('processing', 'completed', 'failed')", name="ck_chat_requests_status"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE", name="fk_chat_requests_conversation_id_conversations"),
        sa.ForeignKeyConstraint(["response_message_id"], ["conversation_messages.id"], ondelete="SET NULL", name="fk_chat_requests_response_message_id_conversation_messages"),
        sa.PrimaryKeyConstraint("id", name="pk_chat_requests"),
        sa.UniqueConstraint("conversation_id", "request_id", name="uq_chat_requests_conversation_request"),
    )
    op.create_index(
        "uq_chat_requests_processing_conversation",
        "chat_requests",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'processing'"),
    )


def downgrade() -> None:
    op.drop_index("uq_chat_requests_processing_conversation", table_name="chat_requests")
    op.drop_table("chat_requests")
    op.drop_index("ix_conversations_activity_id", table_name="conversations")
