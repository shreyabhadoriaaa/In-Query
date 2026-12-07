"""Orchestrates the eight-stage workflow."""
from app.clarification import ClarificationEngine
from app.config import settings
from app.executor import Executor
from app.llm import LLM
from app.schemas import ChatResponse
from app.session import SessionStore
from app.sql_generator import SQLGenerator
from app.synthesis import synthesize


class Pipeline:
    def __init__(self, llm: LLM, executor: Executor, store: SessionStore | None = None):
        self.llm = llm
        self.executor = executor
        self.store = store or SessionStore()
        self.clarifier = ClarificationEngine(llm)
        self.sqlgen = SQLGenerator(llm, executor)

    def handle(self, session_id: str, message: str) -> ChatResponse:
        session = self.store.get(session_id)
        history = session.history_text()          # context BEFORE this message
        session.add("user", message)

        # Stages 2-5: schema linking, ambiguity evaluation, disambiguation, context merging
        force = session.clarification_rounds >= settings.max_clarification_rounds
        check = self.clarifier.evaluate(history, message, force_resolve=force)

        if check.is_ambiguous and not force:
            session.clarification_rounds += 1
            session.awaiting_clarification = True
            session.add("assistant", f"[Clarification requested] {check.clarification_question} "
                                     f"Options: {', '.join(check.options)}")
            return ChatResponse(type="clarification", message=check.clarification_question,
                                options=check.options)

        session.clarification_rounds = 0
        session.awaiting_clarification = False
        resolved = check.resolved_question or message

        # Stages 6-7: SQL generation, safety validation, EXPLAIN dry-run, execution
        try:
            sql, explanation = self.sqlgen.generate(resolved)
            columns, rows = self.executor.run(sql)
        except Exception as e:
            session.add("assistant", f"[Error] {e}")
            return ChatResponse(type="error", message=f"Sorry, I couldn't complete that request: {e}")

        # Stage 8: synthesis
        truncated = len(rows) >= settings.max_rows
        answer = synthesize(self.llm, resolved, columns, rows, truncated)
        session.add("assistant", f"[Answered: {resolved}] {answer}")
        return ChatResponse(type="answer", message=answer, sql=sql, columns=columns, rows=rows,
                            truncated=truncated)
