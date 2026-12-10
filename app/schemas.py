"""Pydantic models that force the LLM into deterministic JSON shapes."""
from datetime import datetime
from typing import Literal, Optional

from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator
from app.config import settings


class AmbiguityCheck(BaseModel):
    is_ambiguous: bool
    # Unsupported requests are reported through the existing chat error response.
    # Defaulting to True keeps older/provider responses backward compatible.
    is_supported: bool = True
    ambiguity_type: Optional[str] = None          # e.g. "metric", "threshold", "time_range"
    reason: Optional[str] = None
    clarification_question: Optional[str] = None
    options: list[str] = Field(default_factory=list)
    # Standalone, fully specified restatement of the user's request (set when NOT ambiguous)
    resolved_question: Optional[str] = None


class ClarificationPrompt(BaseModel):
    question: str
    options: list[str] = Field(default_factory=list)


class SQLResponse(BaseModel):
    sql: str
    explanation: str = ""


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=5000)
    request_id: UUID | None = None

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class ChatResponse(BaseModel):
    type: Literal["clarification", "answer", "error"]
    message: str
    options: list[str] = Field(default_factory=list)
    sql: Optional[str] = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list] = Field(default_factory=list)
    truncated: bool = False
    resolved_question: str | None = None


class ConversationCreate(BaseModel):
    title: str = Field(default="New conversation", min_length=1, max_length=120)

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title must not be blank")
        return value.strip()


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title must not be blank")
        return value.strip()


class StoredMessage(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    response: Optional[ChatResponse] = None
    created_at: datetime


class ConversationSummary(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime


class ConversationDetail(ConversationSummary):
    messages: list[StoredMessage] = Field(default_factory=list)


class SavedItemCreate(BaseModel):
    kind: Literal["query", "insight"]
    title: str = Field(min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)
    question: str = Field(min_length=1, max_length=5000)
    resolved_question: str | None = Field(default=None, max_length=5000)
    conversation_id: UUID | None = None
    sql: Optional[str] = Field(default=None, max_length=100000)
    snapshot: ChatResponse | None = None
    snapshot_generated_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title must not be blank")
        return value.strip()

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()

    @field_validator("resolved_question")
    @classmethod
    def normalize_resolved_question(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @field_validator("snapshot")
    @classmethod
    def snapshot_must_be_an_answer(cls, value: ChatResponse | None) -> ChatResponse | None:
        if value is not None and value.type != "answer":
            raise ValueError("Only executed query answers can be saved as insights")
        return value

    @model_validator(mode="after")
    def validate_kind_snapshot(self):
        if self.kind == "insight" and self.snapshot is None:
            raise ValueError("An insight requires an executed result snapshot")
        if self.kind == "query" and self.snapshot is not None:
            raise ValueError("A reusable query cannot contain a saved result snapshot")
        if self.kind == "query" and self.snapshot_generated_at is not None:
            raise ValueError("Reusable queries do not have a result generation timestamp")
        if self.snapshot is not None:
            if len(self.snapshot.rows) > settings.max_rows:
                raise ValueError("The saved result exceeds the configured result row limit")
            if any(len(row) != len(self.snapshot.columns) for row in self.snapshot.rows):
                raise ValueError("Saved result rows must match the declared columns")
        return self


class SavedItemUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title must not be blank")
        return value.strip()

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class SavedItemResponse(BaseModel):
    id: UUID
    kind: Literal["query", "insight"]
    title: str
    description: str | None
    question: str
    resolved_question: str | None
    conversation_id: UUID | None
    sql: str | None
    snapshot: ChatResponse | None
    snapshot_generated_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SavedItemSummary(BaseModel):
    id: UUID
    kind: Literal["query", "insight"]
    title: str
    description: str | None
    question: str
    conversation_id: UUID | None
    created_at: datetime
    updated_at: datetime
