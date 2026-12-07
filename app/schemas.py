"""Pydantic models that force the LLM into deterministic JSON shapes."""
from typing import Literal, Optional

from pydantic import BaseModel, Field


class AmbiguityCheck(BaseModel):
    is_ambiguous: bool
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
    session_id: str
    message: str


class ChatResponse(BaseModel):
    type: Literal["clarification", "answer", "error"]
    message: str
    options: list[str] = Field(default_factory=list)
    sql: Optional[str] = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list] = Field(default_factory=list)
    truncated: bool = False
