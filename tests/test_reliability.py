"""Focused reliability tests that use isolated in-memory SQLite, never the retail DB."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DBSession
from sqlalchemy.pool import StaticPool

from app.conversation_store import (
    Base, ChatRequestRecord, ConversationRecord, ConversationStore, MessageRecord,
)
from app.schemas import ChatResponse
from app.session import Session


@pytest.fixture
def store():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield ConversationStore(engine=engine)
    engine.dispose()


def response(message="It worked"):
    return ChatResponse(type="answer", message=message, sql="SELECT 1", columns=["value"], rows=[[1]], truncated=False)


def test_request_key_replays_success_and_rejects_different_content(store):
    conversation = store.create()
    request_id = uuid4()
    assert store.begin_chat_request(conversation.id, request_id, "Show revenue").state == "started"
    assert store.begin_chat_request(conversation.id, request_id, "Show revenue").state == "processing"
    store.save_chat(Session(str(conversation.id)), "Show revenue", response(), request_id=request_id)

    replay = store.begin_chat_request(conversation.id, request_id, "Show revenue")
    assert replay.state == "replay"
    assert replay.response_data["message"] == "It worked"
    assert store.begin_chat_request(conversation.id, request_id, "Show orders").state == "conflict"
    assert len(store.get(conversation.id).messages) == 2


def test_failed_request_is_replayed_and_transaction_does_not_append_messages(store):
    conversation = store.create()
    request_id = uuid4()
    store.begin_chat_request(conversation.id, request_id, "question")
    store.fail_chat_request(conversation.id, request_id, {"detail": "temporary failure"}, 502)
    replay = store.begin_chat_request(conversation.id, request_id, "question")
    assert replay.state == "replay" and replay.http_status == 502
    assert replay.response_data == {"detail": "temporary failure"}
    assert store.get(conversation.id).messages == []


def test_page_cursor_has_stable_activity_and_uuid_tiebreak_order(store):
    timestamp = datetime(2026, 1, 2, tzinfo=timezone.utc)
    records = [ConversationRecord(id=uuid4(), title=f"Conversation {index}", last_activity_at=timestamp) for index in range(5)]
    expected = [str(record.id) for record in sorted(records, key=lambda item: item.id.hex, reverse=True)]
    with DBSession(store.engine) as db, db.begin():
        db.add_all(records)

    first = store.list(limit=2)
    second = store.list(limit=2, cursor=first.next_cursor)
    third = store.list(limit=2, cursor=second.next_cursor)
    ids = [str(item.id) for page in (first, second, third) for item in page.items]
    assert ids == expected
    assert len(ids) == len(set(ids)) == 5
    assert first.has_more and second.has_more and not third.has_more
    assert third.next_cursor is None


def test_page_rejects_invalid_cursor(store):
    with pytest.raises(ValueError, match="Invalid conversation cursor"):
        store.list(cursor="not-a-cursor")


def test_failed_message_flush_rolls_back_without_advancing_idempotency(store):
    conversation = store.create()
    request_id = uuid4()
    store.begin_chat_request(conversation.id, request_id, "question")
    with pytest.raises(IntegrityError):
        with DBSession(store.engine) as db, db.begin():
            db.add(MessageRecord(conversation_id=conversation.id, role="invalid", content="bad", position=1))
            db.flush()
    assert store.get(conversation.id).messages == []
    with DBSession(store.engine) as db:
        request = db.scalar(select(ChatRequestRecord).where(ChatRequestRecord.request_id == request_id))
        assert request.status == "processing"


def test_executor_connects_read_only_with_statement_timeout(monkeypatch):
    import app.executor as executor_module

    captured = {}

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(executor_module, "create_engine", fake_create_engine)
    executor_module.PostgresExecutor("postgresql+psycopg://readonly@example.invalid/analytics")
    options = captured["connect_args"]["options"]
    assert "statement_timeout=" in options
    assert "default_transaction_read_only=on" in options
    assert "readonly@example.invalid" in captured["url"]
