"""PostgreSQL-backed conversation records and bounded pipeline context."""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String,
    Text, UniqueConstraint, Uuid, and_, create_engine, func, or_, select, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session as DBSession, mapped_column, relationship

from app.config import settings
from app.schemas import ChatResponse
from app.session import Session


class Base(DeclarativeBase):
    pass


json_data = JSON().with_variant(JSONB, "postgresql")


class ConversationRecord(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_activity", "last_activity_at"),
        Index("ix_conversations_activity_id", "last_activity_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="New conversation")
    title_is_custom: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    clarification_rounds: Mapped[int] = mapped_column(nullable=False, default=0)
    awaiting_clarification: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    messages: Mapped[list["MessageRecord"]] = relationship(back_populates="conversation", cascade="all, delete-orphan", passive_deletes=True)


class MessageRecord(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_conversation_messages_role"),
        # This unique index also supports the ordered transcript query and FK lookup.
        UniqueConstraint("conversation_id", "position", name="uq_conversation_messages_position"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    response_data: Mapped[dict[str, Any] | None] = mapped_column(json_data, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    conversation: Mapped[ConversationRecord] = relationship(back_populates="messages")


class ChatRequestRecord(Base):
    __tablename__ = "chat_requests"
    __table_args__ = (
        CheckConstraint("status IN ('processing', 'completed', 'failed')", name="ck_chat_requests_status"),
        UniqueConstraint("conversation_id", "request_id", name="uq_chat_requests_conversation_request"),
        Index(
            "uq_chat_requests_processing_conversation", "conversation_id", unique=True,
            postgresql_where=text("status = 'processing'"),
            sqlite_where=text("status = 'processing'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    request_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    message_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="processing")
    response_message_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("conversation_messages.id", ondelete="SET NULL"), nullable=True)
    failure_data: Mapped[dict[str, Any] | None] = mapped_column(json_data, nullable=True)
    http_status: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


@dataclass(frozen=True)
class ChatRequestClaim:
    state: Literal["started", "processing", "replay", "conflict"]
    response_data: dict[str, Any] | None = None
    http_status: int = 200


@dataclass(frozen=True)
class ConversationPage:
    items: list["ConversationRecord"]
    next_cursor: str | None
    has_more: bool


class InvalidConversationCursor(ValueError):
    pass


def _encode_cursor(record: ConversationRecord) -> str:
    payload = json.dumps([record.last_activity_at.isoformat(), str(record.id)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_cursor(value: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        timestamp, conversation_id = json.loads(raw)
        activity = datetime.fromisoformat(timestamp)
        if activity.tzinfo is None:
            from datetime import timezone
            activity = activity.replace(tzinfo=timezone.utc)
        return activity, UUID(conversation_id)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise InvalidConversationCursor("Invalid conversation cursor") from exc


class ConversationNotFound(Exception):
    pass


class ConversationStore:
    """Repository. The deployment is currently trusted single-user; owner_id can be added later."""

    def __init__(self, engine=None, database_url: str | None = None):
        self.engine = engine or create_engine(database_url or settings.runtime_persistence_database_url, pool_pre_ping=True)

    def create(self, title: str = "New conversation") -> ConversationRecord:
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            record = ConversationRecord(title=title)
            db.add(record)
            db.flush()
            db.refresh(record)
            return record

    def list(self, limit: int = 30, cursor: str | None = None) -> ConversationPage:
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with DBSession(self.engine, expire_on_commit=False) as db:
            query = select(ConversationRecord)
            if cursor:
                before_activity, before_id = _decode_cursor(cursor)
                query = query.where(or_(
                    ConversationRecord.last_activity_at < before_activity,
                    and_(ConversationRecord.last_activity_at == before_activity, ConversationRecord.id < before_id),
                ))
            query = query.order_by(ConversationRecord.last_activity_at.desc(), ConversationRecord.id.desc())
            records = list(db.scalars(query.limit(limit + 1)))
            has_more = len(records) > limit
            page = records[:limit]
            return ConversationPage(page, _encode_cursor(page[-1]) if has_more and page else None, has_more)

    @staticmethod
    def _message_hash(message: str) -> str:
        return hashlib.sha256(message.encode("utf-8")).hexdigest()

    def begin_chat_request(self, conversation_id: UUID, request_id: UUID, message: str) -> ChatRequestClaim:
        digest = self._message_hash(message)
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            conversation = db.scalar(select(ConversationRecord).where(
                ConversationRecord.id == conversation_id
            ).with_for_update())
            if conversation is None:
                raise ConversationNotFound
            record = db.scalar(select(ChatRequestRecord).where(
                ChatRequestRecord.conversation_id == conversation_id,
                ChatRequestRecord.request_id == request_id,
            ).with_for_update())
            if record is not None:
                if record.message_hash != digest:
                    return ChatRequestClaim("conflict")
                if record.status == "processing":
                    return ChatRequestClaim("processing")
                if record.status == "failed":
                    return ChatRequestClaim("replay", record.failure_data, record.http_status)
                message_record = db.get(MessageRecord, record.response_message_id) if record.response_message_id else None
                if message_record is None or not message_record.response_data:
                    return ChatRequestClaim("conflict")
                response = ChatResponse.model_validate(message_record.response_data).model_dump(mode="json")
                return ChatRequestClaim("replay", response, record.http_status)

            active_request = db.scalar(select(ChatRequestRecord.id).where(
                ChatRequestRecord.conversation_id == conversation_id,
                ChatRequestRecord.status == "processing",
            ).limit(1))
            if active_request is not None:
                return ChatRequestClaim("processing")
            db.add(ChatRequestRecord(
                conversation_id=conversation_id, request_id=request_id, message_hash=digest,
                status="processing", http_status=200,
            ))
            db.flush()
            return ChatRequestClaim("started")

    def fail_chat_request(self, conversation_id: UUID, request_id: UUID, failure_data: dict[str, Any], http_status: int) -> None:
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            record = db.scalar(select(ChatRequestRecord).where(
                ChatRequestRecord.conversation_id == conversation_id,
                ChatRequestRecord.request_id == request_id,
            ).with_for_update())
            if record is None or record.status != "processing":
                return
            record.status = "failed"
            record.failure_data = failure_data
            record.http_status = http_status
            record.updated_at = func.now()

    def get(self, conversation_id: UUID) -> ConversationRecord | None:
        with DBSession(self.engine, expire_on_commit=False) as db:
            record = db.get(ConversationRecord, conversation_id)
            if record is None:
                return None
            # Return a complete, explicitly ordered transcript for the conversation view.
            record.messages = list(db.scalars(select(MessageRecord).where(
                MessageRecord.conversation_id == conversation_id
            ).order_by(MessageRecord.position)))
            return record

    def rename(self, conversation_id: UUID, title: str) -> ConversationRecord | None:
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            record = db.get(ConversationRecord, conversation_id)
            if record is None:
                return None
            record.title = title
            record.title_is_custom = True
            record.updated_at = func.now()
            db.flush()
            db.refresh(record)
            return record

    def delete(self, conversation_id: UUID) -> bool:
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            record = db.get(ConversationRecord, conversation_id)
            if record is None:
                return False
            db.delete(record)
            return True

    def load_session(self, conversation_id: str) -> Session:
        try:
            parsed_id = UUID(conversation_id)
        except (ValueError, TypeError) as exc:
            raise ConversationNotFound from exc
        with DBSession(self.engine, expire_on_commit=False) as db:
            conversation = db.get(ConversationRecord, parsed_id)
            if conversation is None:
                raise ConversationNotFound
            rows = list(db.scalars(select(MessageRecord).where(
                MessageRecord.conversation_id == parsed_id
            ).order_by(MessageRecord.position.desc()).limit(20)))
            rows.reverse()
            session = Session(conversation_id)
            session.clarification_rounds = conversation.clarification_rounds
            session.awaiting_clarification = conversation.awaiting_clarification
            for row in rows:
                session.turns.append({"role": row.role, "content": self._context_content(row)})
            return session

    def save_chat(
        self, session: Session, user_message: str, response: ChatResponse,
        context_question: str | None = None, request_id: UUID | None = None,
    ) -> None:
        conversation_id = UUID(session.session_id)
        with DBSession(self.engine, expire_on_commit=False) as db, db.begin():
            conversation = db.scalar(select(ConversationRecord).where(
                ConversationRecord.id == conversation_id
            ).with_for_update())
            if conversation is None:
                raise ConversationNotFound
            request_record = None
            if request_id is not None:
                request_record = db.scalar(select(ChatRequestRecord).where(
                    ChatRequestRecord.conversation_id == conversation_id,
                    ChatRequestRecord.request_id == request_id,
                ).with_for_update())
                if request_record is None or request_record.status != "processing":
                    raise RuntimeError("Chat request is no longer processing")
                if request_record.message_hash != self._message_hash(user_message):
                    raise RuntimeError("Chat request message does not match its idempotency key")
            response_data = response.model_dump(mode="json")
            if context_question:
                response_data["context_question"] = context_question
            next_position = db.scalar(select(func.coalesce(func.max(MessageRecord.position), 0)).where(
                MessageRecord.conversation_id == conversation_id
            )) + 1
            assistant_message = MessageRecord(conversation_id=conversation_id, role="assistant", content=response.message,
                                              position=next_position + 1, response_data=response_data)
            db.add_all([
                MessageRecord(conversation_id=conversation_id, role="user", content=user_message, position=next_position),
                assistant_message,
            ])
            db.flush()
            if not conversation.title_is_custom and conversation.title == "New conversation":
                conversation.title = user_message.strip().replace("\n", " ")[:117] + ("..." if len(user_message.strip()) > 120 else "")
            conversation.clarification_rounds = session.clarification_rounds
            conversation.awaiting_clarification = session.awaiting_clarification
            conversation.updated_at = func.now()
            conversation.last_activity_at = func.now()
            if request_record is not None:
                request_record.status = "completed"
                request_record.response_message_id = assistant_message.id
                request_record.http_status = 200
                request_record.updated_at = func.now()

    @staticmethod
    def _context_content(message: MessageRecord) -> str:
        if message.role == "user" or not message.response_data:
            return message.content
        data = message.response_data
        if data.get("type") == "clarification":
            options = data.get("options") or []
            return f"[Clarification requested] {message.content} Options: {', '.join(options)}"
        if data.get("type") == "answer":
            columns = data.get("columns") or []
            rows = data.get("rows") or []
            truncated = bool(data.get("truncated"))
            returned_count = f"at least {len(rows)}" if truncated else str(len(rows))
            metadata = (f"\n[Prior result metadata: columns={', '.join(str(c) for c in columns)}; "
                        f"rows_returned={returned_count}; truncated={str(truncated).lower()}]")
            return f"[Answered: {data.get('context_question') or message.content}] {message.content}{metadata}"
        return f"[Error] {message.content}"


class PostgresSessionStore:
    """Pipeline session adapter backed by persisted conversation messages."""

    def __init__(self, conversations: ConversationStore):
        self.conversations = conversations

    def get(self, session_id: str) -> Session:
        return self.conversations.load_session(session_id)

    def clear(self, session_id: str):
        # Kept for compatibility with legacy /session reset; durable history is not deleted here.
        return None

    def save_chat(
        self, session: Session, user_message: str, response: ChatResponse,
        context_question: str | None = None, request_id: UUID | None = None,
    ):
        self.conversations.save_chat(session, user_message, response, context_question, request_id)
