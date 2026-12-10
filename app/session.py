"""Stateful multi-turn session memory (in-memory, TTL-evicted)."""
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID


@dataclass
class Session:
    session_id: str
    turns: list[dict] = field(default_factory=list)   # {"role": "user"|"assistant", "content": str}
    clarification_rounds: int = 0
    awaiting_clarification: bool = False
    last_touched: float = field(default_factory=time.time)

    def add(self, role: str, content: str):
        self.turns.append({"role": role, "content": content})
        self.turns = self.turns[-20:]
        self.last_touched = time.time()

    def history_text(self, last_n: int = 10) -> str:
        return "\n".join(f"{t['role'].upper()}: {t['content']}" for t in self.turns[-last_n:])


class SessionBackend(Protocol):
    def get(self, session_id: str) -> Session: ...
    def clear(self, session_id: str) -> None: ...
    def save_chat(
        self, session: Session, user_message: str, response: Any,
        context_question: str | None = None, request_id: UUID | None = None,
    ) -> None: ...


class SessionStore:
    def __init__(self, ttl_seconds: int = 3600):
        self._data: dict[str, Session] = {}
        self._lock = threading.Lock()
        self.ttl = ttl_seconds

    def get(self, session_id: str) -> Session:
        with self._lock:
            self._evict()
            return self._data.setdefault(session_id, Session(session_id))

    def clear(self, session_id: str):
        with self._lock:
            self._data.pop(session_id, None)

    def save_chat(self, session: Session, user_message: str, response, context_question: str | None = None, request_id: UUID | None = None):
        """In-memory session already contains its context; persistent stores override this hook."""
        return None

    def _evict(self):
        now = time.time()
        for k in [k for k, s in self._data.items() if now - s.last_touched > self.ttl]:
            del self._data[k]
