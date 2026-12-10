"""FastAPI service. Run locally with: uvicorn app.main:app --reload"""
import logging
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.conversation_store import ConversationNotFound, ConversationStore, PostgresSessionStore
from app.executor import PostgresExecutor
from app.llm import HTTPLLM
from app.pipeline import Pipeline
from app.saved_items import SavedItemStore
from app.schemas import (
    ChatRequest, ChatResponse, ConversationCreate, ConversationDetail,
    ConversationRename, ConversationSummary, SavedItemCreate, SavedItemResponse,
    SavedItemSummary, SavedItemUpdate, StoredMessage,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="Text-to-SQL with Intelligent Clarification Engine")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173", "http://127.0.0.1:5173",
        "http://localhost:8501", "http://127.0.0.1:8501",
    ],
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
    expose_headers=["X-Next-Cursor", "X-Has-More"],
)

_pipeline: Pipeline | None = None
_conversation_store: ConversationStore | None = None
_saved_item_store: SavedItemStore | None = None


def get_conversation_store() -> ConversationStore:
    global _conversation_store
    if _conversation_store is None:
        _conversation_store = ConversationStore(database_url=settings.runtime_persistence_database_url)
    return _conversation_store


def get_pipeline() -> Pipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = Pipeline(HTTPLLM(), PostgresExecutor(), PostgresSessionStore(get_conversation_store()))
    return _pipeline


def get_saved_item_store() -> SavedItemStore:
    global _saved_item_store
    if _saved_item_store is None:
        _saved_item_store = SavedItemStore(engine=get_conversation_store().engine)
    return _saved_item_store


def _summary(record) -> ConversationSummary:
    return ConversationSummary(
        id=record.id, title=record.title, created_at=record.created_at,
        updated_at=record.updated_at, last_activity_at=record.last_activity_at,
    )


def _database_unavailable(exc: SQLAlchemyError) -> HTTPException:
    # Log the exception class only: SQL/parameters and conversation content can be sensitive.
    logger.error("Conversation database operation failed (%s)", type(exc).__name__)
    return HTTPException(status_code=503, detail="Conversation storage is unavailable. Check the database and migrations.")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    try:
        UUID(req.session_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="session_id must be a conversation UUID")
    conversation_id = UUID(req.session_id)
    request_id = req.request_id or uuid4()
    try:
        store = get_conversation_store()
        claim = store.begin_chat_request(conversation_id, request_id, req.message)
        if claim.state == "conflict":
            raise HTTPException(status_code=409, detail="This request ID was already used with different message content.")
        if claim.state == "processing":
            raise HTTPException(status_code=409, detail="A chat request for this conversation is still processing. Retry with the same request ID to receive its result.", headers={"Retry-After": "2"})
        if claim.state == "replay":
            return JSONResponse(status_code=claim.http_status, content=claim.response_data or {})
        try:
            return get_pipeline().handle(req.session_id, req.message, request_id=request_id)
        except ConversationNotFound:
            raise HTTPException(status_code=404, detail="Conversation not found")
        except SQLAlchemyError as exc:
            _persist_chat_failure(store, conversation_id, request_id, "Conversation storage is unavailable. Check the database and migrations.", 503)
            raise _database_unavailable(exc) from exc
        except Exception as exc:
            logger.warning("Chat request failed (%s)", type(exc).__name__)
            detail = "The request failed before a response could be saved. Retry this request ID to retrieve the recorded failure, or use a new ID to explicitly try again."
            _persist_chat_failure(store, conversation_id, request_id, detail, 502)
            return JSONResponse(status_code=502, content={"detail": detail})
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from exc


def _persist_chat_failure(store: ConversationStore, conversation_id: UUID, request_id: UUID, detail: str, status_code: int) -> None:
    try:
        store.fail_chat_request(conversation_id, request_id, {"detail": detail}, status_code)
    except SQLAlchemyError as exc:
        # The original failure remains the client-facing error; never log SQL or request content.
        logger.error("Could not persist failed chat request (%s)", type(exc).__name__)


@app.post("/conversations", response_model=ConversationSummary, status_code=201)
def create_conversation(req: ConversationCreate | None = None):
    try:
        return _summary(get_conversation_store().create(req.title if req else "New conversation"))
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from exc


@app.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(
    response: Response,
    limit: int = Query(default=30, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=512),
):
    try:
        page = get_conversation_store().list(limit=limit, cursor=cursor)
        if page.next_cursor:
            response.headers["X-Next-Cursor"] = page.next_cursor
        response.headers["X-Has-More"] = str(page.has_more).lower()
        return [_summary(record) for record in page.items]
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid conversation cursor") from exc
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from exc


@app.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: UUID):
    try:
        record = get_conversation_store().get(conversation_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return ConversationDetail(
            **_summary(record).model_dump(),
            messages=[StoredMessage(
                id=message.id, role=message.role, content=message.content,
                response=message.response_data, created_at=message.created_at,
            ) for message in record.messages],
        )
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from exc


@app.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
def rename_conversation(conversation_id: UUID, req: ConversationRename):
    try:
        record = get_conversation_store().rename(conversation_id, req.title.strip())
        if record is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return _summary(record)
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from exc


@app.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: UUID):
    try:
        if not get_conversation_store().delete(conversation_id):
            raise HTTPException(status_code=404, detail="Conversation not found")
        return Response(status_code=204)
    except SQLAlchemyError as exc:
        raise _database_unavailable(exc) from exc


@app.get("/saved-items", response_model=list[SavedItemSummary])
def list_saved_items(kind: str | None = Query(default=None, pattern="^(query|insight)$")):
    try:
        return get_saved_item_store().list(kind=kind)
    except SQLAlchemyError as exc:
        logger.error("Saved item database operation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Saved items are unavailable. Check the database and migrations.") from exc


@app.post("/saved-items", response_model=SavedItemResponse, status_code=201)
def create_saved_item(req: SavedItemCreate):
    try:
        return get_saved_item_store().create(req)
    except IntegrityError as exc:
        raise HTTPException(status_code=422, detail="The originating conversation does not exist.") from exc
    except SQLAlchemyError as exc:
        logger.error("Saved item database operation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Saved items are unavailable. Check the database and migrations.") from exc


@app.get("/saved-items/{item_id}", response_model=SavedItemResponse)
def get_saved_item(item_id: UUID):
    try:
        item = get_saved_item_store().get(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Saved item not found")
        return item
    except SQLAlchemyError as exc:
        logger.error("Saved item database operation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Saved items are unavailable. Check the database and migrations.") from exc


@app.patch("/saved-items/{item_id}", response_model=SavedItemResponse)
def update_saved_item(item_id: UUID, req: SavedItemUpdate):
    try:
        item = get_saved_item_store().update(item_id, req)
        if item is None:
            raise HTTPException(status_code=404, detail="Saved item not found")
        return item
    except SQLAlchemyError as exc:
        logger.error("Saved item database operation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Saved items are unavailable. Check the database and migrations.") from exc


@app.delete("/saved-items/{item_id}", status_code=204)
def delete_saved_item(item_id: UUID):
    try:
        if not get_saved_item_store().delete(item_id):
            raise HTTPException(status_code=404, detail="Saved item not found")
        return Response(status_code=204)
    except SQLAlchemyError as exc:
        logger.error("Saved item database operation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Saved items are unavailable. Check the database and migrations.") from exc


@app.delete("/session/{session_id}")
def reset(session_id: str):
    # Legacy endpoint: persistent messages are authoritative and are not erased here.
    return {"status": "persistent", "detail": "Use DELETE /conversations/{id} to delete stored history."}
