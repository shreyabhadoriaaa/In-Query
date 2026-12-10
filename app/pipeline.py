"""Orchestrates the eight-stage workflow."""
import logging
from uuid import UUID

from app.clarification import ClarificationEngine
from app.analytical_reasoning import build_analytical_plan
from app.config import settings
from app.executor import Executor
from app.llm import LLM
from app.schemas import ChatResponse
from app.schema_context import SchemaContextService
from app.session import Session, SessionBackend, SessionStore
from app.sql_generator import SQLGenerator
from app.synthesis import synthesize

logger = logging.getLogger(__name__)

class Pipeline:
    def __init__(
        self, llm: LLM, executor: Executor, store: SessionBackend | None = None,
        schema_provider: SchemaContextService | None = None,
    ):
        self.llm = llm
        self.executor = executor
        self.store = store or SessionStore()
        engine = getattr(executor, "engine", None)
        self.schema_provider = schema_provider or (
            SchemaContextService(engine) if engine is not None else None
        )
        self.clarifier = ClarificationEngine(llm)
        self.sqlgen = SQLGenerator(llm, executor)

    def handle(self, session_id: str, message: str, request_id: UUID | None = None) -> ChatResponse:
        session = self.store.get(session_id)
        history = session.history_text()          # context BEFORE this message
        session.add("user", message)
        schema_context = self.schema_provider.context_for(
            f"{history}\nLATEST USER MESSAGE: {message}" if history else message
        ) if self.schema_provider else None

        # Stages 2-5: schema linking, ambiguity evaluation, disambiguation, context merging
        force = session.clarification_rounds >= settings.max_clarification_rounds
        check = self.clarifier.evaluate(history, message, force_resolve=force, schema_context=schema_context)

        if not check.is_supported:
            explanation = check.reason or "I can't answer that accurately from the available read-only analytics data."
            session.clarification_rounds = 0
            session.awaiting_clarification = False
            session.add("assistant", f"[Unsupported request] {explanation}")
            response = ChatResponse(type="error", message=explanation)
            self._persist(session, message, response, request_id=request_id)
            return response

        if check.is_ambiguous and not force:
            session.clarification_rounds += 1
            session.awaiting_clarification = True
            session.add("assistant", f"[Clarification requested] {check.clarification_question} "
                                     f"Options: {', '.join(check.options)}")
            response = ChatResponse(type="clarification", message=check.clarification_question,
                                    options=check.options)
            self._persist(session, message, response, request_id=request_id)
            return response

        session.clarification_rounds = 0
        session.awaiting_clarification = False
        resolved = check.resolved_question or message

        # Stages 6-7: SQL generation, safety validation, EXPLAIN dry-run, execution
        try:
            if self.schema_provider:
                schema_context = self.schema_provider.context_for(
                    f"{history}\nRESOLVED REQUEST: {resolved}" if history else resolved
                )
            analytical_plan = build_analytical_plan(resolved, schema_context or "")
            sql, explanation = self.sqlgen.generate(
                resolved, schema_context=schema_context, analytical_plan=analytical_plan,
            )
            columns, rows = self.executor.run(sql)
        except Exception as e:
            logger.warning("Query pipeline failed (%s)", type(e).__name__)
            session.add("assistant", "[Error] Query could not be completed")
            response = ChatResponse(type="error", message="Sorry, I couldn't complete that request. Please review the question and try again.")
            self._persist(session, message, response, request_id=request_id)
            return response

        # Stage 8: synthesis
        truncated = len(rows) >= settings.max_rows
        answer = synthesize(self.llm, resolved, columns, rows, truncated, analytical_plan=analytical_plan)
        session.add("assistant", self._answer_context(resolved, answer, columns, len(rows), truncated))
        response = ChatResponse(type="answer", message=answer, sql=sql, columns=columns, rows=rows,
                                truncated=truncated, resolved_question=resolved)
        self._persist(session, message, response, resolved, request_id)
        return response

    @staticmethod
    def _answer_context(question: str, answer: str, columns: list[str], row_count: int, truncated: bool) -> str:
        """Keep compact analytical context for follow-ups without reusing or replaying prior SQL/results."""
        state = "at least " if truncated else ""
        return (f"[Answered: {question}] {answer}\n"
                f"[Prior result metadata: columns={', '.join(columns)}; rows_returned={state}{row_count}; "
                f"truncated={str(truncated).lower()}]")

    def _persist(
        self, session: Session, user_message: str, response: ChatResponse,
        context_question: str | None = None, request_id: UUID | None = None,
    ) -> None:
        if request_id is None:
            self.store.save_chat(session, user_message, response, context_question)
        else:
            self.store.save_chat(session, user_message, response, context_question, request_id)
