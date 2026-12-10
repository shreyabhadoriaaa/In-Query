"""Focused saved-item persistence/API tests use a temporary SQLite database only."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool

from app.conversation_store import Base, ConversationRecord
from app.saved_items import SavedItemStore
from app.config import settings
from app.schemas import ChatResponse, SavedItemCreate, SavedItemUpdate


@pytest.fixture
def store():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    yield SavedItemStore(engine=engine)
    engine.dispose()


def test_saved_query_and_insight_are_distinct_and_persistent_in_repository(store):
    conversation = ConversationRecord(title="Analysis")
    from sqlalchemy.orm import Session as DBSession
    with DBSession(store.engine) as db, db.begin():
        db.add(conversation)
        db.flush()
        conversation_id = conversation.id

    query = store.create(SavedItemCreate(kind="query", title="Monthly revenue", question="Show me the best customer", resolved_question="Show the best customer by revenue", conversation_id=conversation_id, sql="SELECT 1"))
    response = ChatResponse(type="answer", message="Three rows returned.", sql="SELECT month, revenue", columns=["month", "revenue"], rows=[["2026-01", 12.5]], truncated=False)
    insight = store.create(SavedItemCreate(kind="insight", title="Revenue snapshot", question="Show monthly revenue", conversation_id=conversation_id, sql=response.sql, snapshot=response))

    assert query["snapshot"] is None
    assert query["sql"] == "SELECT 1"
    assert query["resolved_question"] == "Show the best customer by revenue"
    assert insight["snapshot"]["rows"] == [["2026-01", 12.5]]
    assert {item["kind"] for item in store.list()} == {"query", "insight"}
    assert [item["id"] for item in store.list("query")] == [query["id"]]

    updated = store.update(query["id"], SavedItemUpdate(title="Quarterly revenue", description="Review before QBR"))
    assert updated["title"] == "Quarterly revenue"
    assert updated["description"] == "Review before QBR"
    assert store.delete(insight["id"]) is True
    assert store.get(insight["id"]) is None


def test_saved_item_rejects_invalid_kind_snapshot_combinations():
    with pytest.raises(ValueError):
        SavedItemCreate(kind="insight", title="Missing", question="Show totals")
    with pytest.raises(ValueError):
        SavedItemCreate(kind="query", title="Query", question="Show totals", snapshot=ChatResponse(type="answer", message="ok"))
    with pytest.raises(ValueError):
        SavedItemCreate(kind="insight", title="Clarification", question="Show totals", snapshot=ChatResponse(type="clarification", message="Which total?"))
    with pytest.raises(ValueError):
        SavedItemCreate(kind="insight", title="Too many rows", question="Show totals", snapshot=ChatResponse(type="answer", message="Many", columns=["value"], rows=[[1]] * (settings.max_rows + 1)))


def test_saved_item_conversation_reference_is_set_null_on_conversation_delete(store):
    conversation = ConversationRecord(title="Source")
    from sqlalchemy.orm import Session as DBSession
    with DBSession(store.engine) as db, db.begin():
        db.add(conversation)
        db.flush()
        conversation_id = conversation.id
    saved = store.create(SavedItemCreate(kind="query", title="Query", question="Count customers", conversation_id=conversation_id))
    with DBSession(store.engine) as db, db.begin():
        db.delete(db.get(ConversationRecord, conversation_id))
    assert store.get(saved["id"])["conversation_id"] is None


def test_saved_item_api_crud_and_input_validation(store, monkeypatch):
    import app.main as main
    monkeypatch.setattr(main, "_saved_item_store", store)
    client = TestClient(main.app)
    response = ChatResponse(type="answer", message="One row.", sql="SELECT 1", columns=["value"], rows=[[1]], truncated=False)
    created = client.post("/saved-items", json={"kind": "insight", "title": "One", "question": "Show one", "snapshot": response.model_dump(mode="json")})
    assert created.status_code == 201
    item_id = created.json()["id"]
    listed = client.get("/saved-items?kind=insight")
    assert listed.json()[0]["id"] == item_id
    assert "snapshot" not in listed.json()[0]
    assert client.patch(f"/saved-items/{item_id}", json={"title": "Updated", "description": "Note"}).json()["title"] == "Updated"
    assert client.get(f"/saved-items/{uuid4()}").status_code == 404
    assert client.delete(f"/saved-items/{item_id}").status_code == 204
    assert client.delete(f"/saved-items/{item_id}").status_code == 404
    assert client.get("/saved-items/not-a-uuid").status_code == 422
    assert client.post("/saved-items", json={"kind": "insight", "title": "Invalid", "question": "Show", "snapshot": {"type": "error", "message": "no"}}).status_code == 422
    assert client.post("/saved-items", json={"kind": "query", "title": "Orphan", "question": "Count customers", "conversation_id": str(uuid4())}).status_code == 422
