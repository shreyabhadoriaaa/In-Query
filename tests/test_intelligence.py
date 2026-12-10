"""Focused intelligence-stage tests; all model/executor calls are scripted."""
import json

from app.clarification import ClarificationEngine
from app.schemas import AmbiguityCheck
from app.sql_generator import SQLGenerator
from app.synthesis import synthesize


class ScriptedLLM:
    def __init__(self, json_responses=None, text=""):
        self.json_responses = list(json_responses or [])
        self.text = text
        self.json_prompts = []
        self.text_prompts = []

    def complete_json(self, system, user):
        self.json_prompts.append((system, user))
        return self.json_responses.pop(0)

    def complete_text(self, system, user):
        self.text_prompts.append((system, user))
        return self.text


class SQLStateError(Exception):
    pgcode = "42703"


class FakeExecutor:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def explain(self, sql):
        self.calls.append(sql)
        if self.error:
            error, self.error = self.error, None
            raise error


def test_ambiguity_response_schema_is_backward_compatible():
    check = AmbiguityCheck.model_validate({"is_ambiguous": False, "resolved_question": "Count orders."})
    assert check.is_supported is True


def test_malformed_clarification_does_not_fall_through_to_sql():
    llm = ScriptedLLM([{}, {}])
    try:
        ClarificationEngine(llm).evaluate("", "show the best customer")
    except RuntimeError as error:
        assert "Clarification evaluation failed" in str(error)
    else:
        raise AssertionError("malformed clarification output must stop query generation")


def test_sql_repair_uses_safe_error_class_not_raw_database_message():
    llm = ScriptedLLM([
        {"sql": "SELECT missing_column FROM customers", "explanation": "List customers."},
        {"sql": "SELECT full_name FROM customers", "explanation": "List customer names."},
    ])
    executor = FakeExecutor(SQLStateError('column "secret_value" does not exist at position 8'))
    sql, _ = SQLGenerator(llm, executor).generate("List customer names.")
    repair_prompt = llm.json_prompts[1][1]
    assert "42703: unknown column" in repair_prompt
    assert "secret_value" not in repair_prompt
    assert "SELECT full_name FROM customers" in sql


def test_synthesis_uses_labeled_json_and_marks_truncated_subset():
    llm = ScriptedLLM(text="The top returned category is Shirts.")
    answer = synthesize(llm, "Top categories", ["category", "revenue"], [["Shirts", 25.0]], True)
    payload = json.loads(llm.text_prompts[0][1].split("\n", 1)[1])
    assert payload["rows_for_summary"] == [{"category": "Shirts", "revenue": 25.0}]
    assert "partial result" in answer
    assert "causes" in llm.text_prompts[0][0]


def test_empty_result_does_not_call_synthesis_model():
    llm = ScriptedLLM()
    assert synthesize(llm, "Find no rows", ["id"], [], False) == "No matching records were found for that request."
    assert llm.text_prompts == []
