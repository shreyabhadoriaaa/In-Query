"""PostgreSQL integration tests. Set INQUERY_TEST_DATABASE_URL to a dedicated *_test database."""
import os
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session as DBSession

from app.conversation_store import (
    ConversationStore, MessageRecord, PostgresSessionStore,
)
from app.pipeline import Pipeline
from app.schemas import ChatResponse


@pytest.fixture(scope="session")
def database_url():
    value = os.getenv("INQUERY_TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set INQUERY_TEST_DATABASE_URL to an isolated PostgreSQL *_test database")
    parsed = make_url(value)
    database_name = (parsed.database or "").lower()
    if database_name != "inquery_test":
        pytest.fail("Refusing PostgreSQL integration tests unless INQUERY_TEST_DATABASE_URL targets exactly 'inquery_test'")
    os.environ["INQUERY_DATABASE_URL"] = value
    config = Config("alembic.ini")
    command.upgrade(config, "head")
    return value


@pytest.fixture
def store(database_url):
    return ConversationStore(database_url=database_url)


def test_migration_is_versioned_and_installs_tables(database_url):
    engine = create_engine(database_url)
    names = set(inspect(engine).get_table_names())
    assert {"conversations", "conversation_messages", "chat_requests", "alembic_version"} <= names
    assert "ix_conversations_activity_id" in {index["name"] for index in inspect(engine).get_indexes("conversations")}
    assert str(engine.connect().exec_driver_sql("SELECT version_num FROM alembic_version").scalar()) == "20261209_02"
    engine.dispose()


def test_create_message_order_rename_and_delete(store):
    conversation = store.create()
    store.save_chat(_session(conversation.id), "first question", ChatResponse(type="clarification", message="Which metric?", options=["Revenue", "Orders"]))
    store.save_chat(_session(conversation.id), "Revenue", ChatResponse(type="answer", message="Revenue was 10", sql="SELECT 10", columns=["revenue"], rows=[[10]], truncated=False), "Revenue for the latest period")
    loaded = store.get(conversation.id)
    assert [message.position for message in loaded.messages] == [1, 2, 3, 4]
    assert [message.role for message in loaded.messages] == ["user", "assistant", "user", "assistant"]
    assert loaded.messages[1].response_data["options"] == ["Revenue", "Orders"]
    assert loaded.messages[3].response_data["rows"] == [[10]]
    renamed = store.rename(conversation.id, "Weekly revenue")
    assert renamed.title == "Weekly revenue" and renamed.title_is_custom
    assert store.delete(conversation.id) is True
    assert store.get(conversation.id) is None


def test_foreign_key_and_transaction_rollback(store, database_url):
    engine = create_engine(database_url)
    with pytest.raises(IntegrityError):
        with DBSession(engine) as db, db.begin():
            db.add(MessageRecord(conversation_id=uuid4(), role="user", content="orphan", position=1))
            db.flush()
    rollback_id = uuid4()
    with pytest.raises(IntegrityError):
        with DBSession(engine) as db, db.begin():
            from app.conversation_store import ConversationRecord
            db.add(ConversationRecord(id=rollback_id, title="rolled back"))
            db.flush()
            db.add(MessageRecord(conversation_id=rollback_id, role="invalid", content="bad role", position=1))
            db.flush()
    assert store.get(rollback_id) is None
    engine.dispose()


def test_context_survives_store_recreation_and_is_isolated(store, database_url):
    from tests.test_pipeline import AMBIG, RESOLVED, SQL, FakeExecutor, FakeLLM

    first = store.create()
    second = store.create()
    pipeline = Pipeline(FakeLLM([AMBIG]), FakeExecutor(), PostgresSessionStore(store))
    assert pipeline.handle(str(first.id), "Show me the best customer from last month.").type == "clarification"

    restarted_store = ConversationStore(database_url=database_url)
    restored_session = restarted_store.load_session(str(first.id))
    assert restored_session.clarification_rounds == 1 and restored_session.awaiting_clarification
    followup_llm = FakeLLM([RESOLVED, SQL])
    restarted_pipeline = Pipeline(followup_llm, FakeExecutor(), PostgresSessionStore(restarted_store))
    assert restarted_pipeline.handle(str(first.id), "Based on revenue.").type == "answer"
    assert "best customer" in followup_llm.calls[0]
    assert "Clarification requested" in followup_llm.calls[0]

    isolated_llm = FakeLLM([RESOLVED, SQL])
    isolated_pipeline = Pipeline(isolated_llm, FakeExecutor(), PostgresSessionStore(restarted_store))
    isolated_pipeline.handle(str(second.id), "How many customers?")
    assert "best customer" not in isolated_llm.calls[0]
    assert [m.role for m in restarted_store.get(first.id).messages] == ["user", "assistant", "user", "assistant"]


def test_conversation_api_crud_and_invalid_ids(store, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "_conversation_store", store)
    client = TestClient(main.app)
    no_body = client.post("/conversations")
    assert no_body.status_code == 201 and no_body.json()["title"] == "New conversation"
    store.delete(UUID(no_body.json()["id"]))
    created = client.post("/conversations", json={"title": "Quarterly analysis"})
    assert created.status_code == 201
    conversation_id = created.json()["id"]
    assert client.get("/conversations").status_code == 200
    assert len(client.get("/conversations").json()) >= 1
    assert client.get(f"/conversations/{conversation_id}").json()["messages"] == []
    assert client.patch(f"/conversations/{conversation_id}", json={"title": "Renamed"}).json()["title"] == "Renamed"
    assert client.get("/conversations/not-a-uuid").status_code == 422
    assert client.get(f"/conversations/{uuid4()}").status_code == 404
    assert client.post("/chat", json={"session_id": "not-a-uuid", "message": "hello"}).status_code == 422
    assert client.post("/chat", json={"session_id": str(uuid4()), "message": "hello"}).status_code == 404
    assert client.post("/chat", json={"session_id": conversation_id, "message": "   "}).status_code == 422
    assert client.delete(f"/conversations/{conversation_id}").status_code == 204
    assert client.delete(f"/conversations/{conversation_id}").status_code == 404


def test_chat_api_persists_complete_interaction_and_failed_request_stays_empty(store, monkeypatch):
    import app.main as main
    from tests.test_pipeline import RESOLVED, SQL, FakeExecutor, FakeLLM

    monkeypatch.setattr(main, "_conversation_store", store)
    conversation = store.create()
    pipeline = Pipeline(FakeLLM([RESOLVED, SQL]), FakeExecutor(), PostgresSessionStore(store))
    monkeypatch.setattr(main, "_pipeline", pipeline)
    client = TestClient(main.app)
    response = client.post("/chat", json={"session_id": str(conversation.id), "message": "Top customer by revenue"})
    assert response.status_code == 200 and response.json()["type"] == "answer"
    transcript = client.get(f"/conversations/{conversation.id}").json()["messages"]
    assert [message["role"] for message in transcript] == ["user", "assistant"]
    assert transcript[1]["response"]["sql"]

    incomplete = store.create()
    request_id = uuid4()

    class BrokenLLM:
        calls = 0

        def complete_json(self, system, user):
            self.calls += 1
            raise RuntimeError("simulated upstream outage")

        def complete_text(self, system, user):
            raise RuntimeError("simulated upstream outage")

    broken_llm = BrokenLLM()
    monkeypatch.setattr(main, "_pipeline", Pipeline(broken_llm, FakeExecutor(), PostgresSessionStore(store)))
    failing = TestClient(main.app, raise_server_exceptions=False)
    body = {"session_id": str(incomplete.id), "message": "Do not save me yet", "request_id": str(request_id)}
    failed_response = failing.post("/chat", json=body)
    assert failed_response.status_code == 502
    assert failing.post("/chat", json=body).status_code == 502
    assert broken_llm.calls == 1
    assert store.get(incomplete.id).messages == []


def test_conversation_list_api_uses_keyset_cursor_and_keeps_array_response(store, monkeypatch):
    import app.main as main
    from app.conversation_store import ConversationRecord

    monkeypatch.setattr(main, "_conversation_store", store)
    client = TestClient(main.app)

    def collect_all_pages():
        records = []
        cursor = None
        while True:
            params = {"limit": 2}
            if cursor:
                params["cursor"] = cursor
            response = client.get("/conversations", params=params)
            assert response.status_code == 200 and isinstance(response.json(), list)
            records.extend(item["id"] for item in response.json())
            has_more = response.headers["X-Has-More"] == "true"
            next_cursor = response.headers.get("X-Next-Cursor")
            assert (next_cursor is not None) == has_more
            if has_more:
                assert len(response.json()) == 2
            else:
                assert len(response.json()) <= 2
            if not has_more:
                break
            cursor = next_cursor
        return records

    baseline_ids = collect_all_pages()
    created = [store.create(f"Pagination regression {index}") for index in range(5)]
    created_ids = {str(record.id) for record in created}

    # Force a shared database timestamp so the UUID tie-breaker is exercised on PostgreSQL.
    shared_timestamp = datetime(2000, 1, 1, tzinfo=timezone.utc)
    with DBSession(store.engine) as db, db.begin():
        db.execute(update(ConversationRecord).where(
            ConversationRecord.id.in_([record.id for record in created])
        ).values(last_activity_at=shared_timestamp))

    all_ids = collect_all_pages()
    assert len(all_ids) == len(set(all_ids))
    assert set(all_ids) == set(baseline_ids) | created_ids
    created_in_page_order = [conversation_id for conversation_id in all_ids if conversation_id in created_ids]
    assert created_in_page_order == sorted(created_ids, reverse=True)


def test_concurrent_chat_duplicate_is_rejected_then_replays_once(store, monkeypatch):
    """Run with the dedicated PostgreSQL integration DB to verify row-lock behavior."""
    import threading
    import time
    import app.main as main
    from tests.test_pipeline import RESOLVED, SQL, FakeExecutor

    conversation = store.create()
    request_id = uuid4()
    entered = threading.Event()
    release = threading.Event()

    class SlowLLM:
        calls = 0
        json_calls = 0

        def complete_json(self, system, user):
            self.json_calls += 1
            if self.json_calls == 1:
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test request timed out")
                return RESOLVED
            return SQL

        def complete_text(self, system, user):
            self.calls += 1
            return "done"

    class CountedExecutor(FakeExecutor):
        calls = 0

        def run(self, sql):
            self.calls += 1
            return super().run(sql)

    llm = SlowLLM()
    executor = CountedExecutor()
    monkeypatch.setattr(main, "_conversation_store", store)
    monkeypatch.setattr(main, "_pipeline", Pipeline(llm, executor, PostgresSessionStore(store)))
    client = TestClient(main.app)
    body = {"session_id": str(conversation.id), "message": "Count items", "request_id": str(request_id)}

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        first_future = pool.submit(client.post, "/chat", json=body)
        assert entered.wait(5)
        second = client.post("/chat", json=body)
        assert second.status_code == 409
        release.set()
        first = first_future.result(timeout=10)

    assert first.status_code == 200
    assert client.post("/chat", json=body).json() == first.json()
    assert llm.json_calls == 2  # one clarification check and one SQL-generation call
    assert executor.calls == 1


def test_chat_request_replay_survives_repository_recreation(store, database_url):
    conversation = store.create()
    request_id = uuid4()
    store.begin_chat_request(conversation.id, request_id, "persist me")
    store.save_chat(_session(conversation.id), "persist me", ChatResponse(type="answer", message="done", sql="SELECT 1", columns=["v"], rows=[[1]], truncated=False), request_id=request_id)
    restarted_store = ConversationStore(database_url=database_url)
    replay = restarted_store.begin_chat_request(conversation.id, request_id, "persist me")
    assert replay.state == "replay" and replay.response_data["message"] == "done"


def _session(conversation_id):
    from app.session import Session
    return Session(str(conversation_id))
