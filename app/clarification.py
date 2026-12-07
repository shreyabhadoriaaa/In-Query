"""Stage 2: the Intelligent Clarification Engine (pre-execution ambiguity detection + context merging)."""
from datetime import date

from pydantic import ValidationError

from app.llm import LLM
from app.schemas import AmbiguityCheck
from app.semantic_layer import AMBIGUITY_RULES, BUSINESS_RULES, SCHEMA_DESCRIPTION

SYSTEM = f"""You are the Clarification Engine of a Text-to-SQL system for a retail database.
You do NOT write SQL. You decide whether the user's latest request can be answered unambiguously.

{SCHEMA_DESCRIPTION}
{BUSINESS_RULES}
{AMBIGUITY_RULES}

You are given the conversation so far. If the latest USER message answers an earlier clarification question,
merge it with the original request.

Respond with ONLY a JSON object:
{{
  "is_ambiguous": bool,
  "ambiguity_type": string|null,
  "reason": string|null,
  "clarification_question": string|null,   // required when ambiguous, one concise question
  "options": [string],                     // 2-4 short answer options when ambiguous
  "resolved_question": string|null         // required when NOT ambiguous: a complete standalone request
                                           // with every clarified choice made explicit
}}
"""


class ClarificationEngine:
    def __init__(self, llm: LLM):
        self.llm = llm

    def evaluate(self, history_text: str, latest_message: str, force_resolve: bool = False) -> AmbiguityCheck:
        user = (
            f"Today's date: {date.today().isoformat()}\n\nConversation so far:\n{history_text}\n\n"
            f"Latest user message: {latest_message}\n"
        )
        if force_resolve:
            user += ("\nThe user has already been asked for clarification the maximum number of times. "
                     "Do NOT ask again: set is_ambiguous=false, pick the most reasonable interpretation, and "
                     "state your assumptions inside resolved_question.")
        check = self._ask(user)
        if check is None:  # malformed twice -> proceed with the raw message rather than blocking the user
            return AmbiguityCheck(is_ambiguous=False, resolved_question=latest_message)
        if check.is_ambiguous and not check.clarification_question:
            return AmbiguityCheck(is_ambiguous=False, resolved_question=latest_message)
        if not check.is_ambiguous and not check.resolved_question:
            check.resolved_question = latest_message
        return check

    def _ask(self, user: str) -> AmbiguityCheck | None:
        for _ in range(2):
            try:
                return AmbiguityCheck.model_validate(self.llm.complete_json(SYSTEM, user))
            except (ValidationError, ValueError, KeyError):
                continue
        return None
