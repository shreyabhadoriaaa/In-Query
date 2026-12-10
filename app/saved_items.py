"""Durable saved query requests and result snapshots."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, Uuid, create_engine, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session as DBSession, mapped_column
from sqlalchemy.types import JSON

from app.config import settings
from app.conversation_store import Base
from app.schemas import SavedItemCreate, SavedItemUpdate

saved_json = JSON().with_variant(JSONB, "postgresql")


class SavedItemRecord(Base):
    __tablename__ = "saved_items"
    __table_args__ = (
        CheckConstraint("kind IN ('query', 'insight')", name="ck_saved_items_kind"),
        Index("ix_saved_items_updated_id", "updated_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    resolved_question: Mapped[str | None] = mapped_column(Text, nullable=True)
    conversation_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True,
    )
    # Stored for provenance and inspection only. Saved queries are always rerun through /chat.
    sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Only insights preserve the explicitly saved, row-limited result snapshot.
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(saved_json, nullable=True)
    snapshot_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SavedItemNotFound(Exception):
    pass


class SavedItemStore:
    """Repository on the existing admin/conversation database engine."""

    def __init__(self, engine=None, database_url: str | None = None):
        self.engine = engine or create_engine(database_url or settings.runtime_persistence_database_url, pool_pre_ping=True)

    @staticmethod
    def _data(record: SavedItemRecord) -> dict[str, Any]:
        return {
            "id": record.id,
            "kind": record.kind,
            "title": record.title,
            "description": record.description,
            "question": record.question,
            "resolved_question": record.resolved_question,
            "conversation_id": record.conversation_id,
            "sql": record.sql,
            "snapshot": record.snapshot,
            "snapshot_generated_at": record.snapshot_generated_at,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    def list(self, kind: Literal["query", "insight"] | None = None) -> list[dict[str, Any]]:
        with DBSession(self.engine) as db:
            # Do not fetch potentially large insight rows for sidebar/library summaries.
            query = select(
                SavedItemRecord.id, SavedItemRecord.kind, SavedItemRecord.title,
                SavedItemRecord.description, SavedItemRecord.question,
                SavedItemRecord.conversation_id, SavedItemRecord.created_at,
                SavedItemRecord.updated_at,
            )
            if kind is not None:
                query = query.where(SavedItemRecord.kind == kind)
            records = db.execute(query.order_by(SavedItemRecord.updated_at.desc(), SavedItemRecord.id.desc()).limit(500))
            return [dict(record._mapping) for record in records]

    def get(self, item_id: UUID) -> dict[str, Any] | None:
        with DBSession(self.engine) as db:
            record = db.get(SavedItemRecord, item_id)
            return self._data(record) if record is not None else None

    def create(self, request: SavedItemCreate) -> dict[str, Any]:
        data = request.model_dump()
        data["snapshot"] = request.snapshot.model_dump(mode="json") if request.snapshot else None
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            record = SavedItemRecord(**data)
            db.add(record)
            db.flush()
            db.refresh(record)
            return self._data(record)

    def update(self, item_id: UUID, request: SavedItemUpdate) -> dict[str, Any] | None:
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            record = db.get(SavedItemRecord, item_id)
            if record is None:
                return None
            record.title = request.title
            record.description = request.description
            record.updated_at = func.now()
            db.flush()
            db.refresh(record)
            return self._data(record)

    def delete(self, item_id: UUID) -> bool:
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            record = db.get(SavedItemRecord, item_id)
            if record is None:
                return False
            db.delete(record)
            return True
