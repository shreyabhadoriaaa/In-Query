"""Deterministic benchmark tests. No database or provider credentials are required."""
import json
from types import SimpleNamespace

import pytest

from app.schemas import ChatResponse
from eval import benchmark


class FakeExecutor:
    def __init__(self, columns=None, rows=None, explain_error=None, run_error=None):
        self.columns = columns or ["value"]
        self.rows = rows or [[1]]
        self.explain_error = explain_error
        self.run_error = run_error
        self.explained = []
        self.executed = []

    def explain(self, sql):
        self.explained.append(sql)
        if self.explain_error:
            raise self.explain_error

    def run(self, sql):
        self.executed.append(sql)
        if self.run_error:
            raise self.run_error
        return self.columns, self.rows


class ScriptedLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.json_calls = 0

    def complete_json(self, system, user):
        self.json_calls += 1
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def complete_text(self, system, user):
        return "The result is available."


def case(**overrides):
    raw = {
        "case_id": "test-query-case",
        "question": "Show the values.",
        "category": "test_category",
        "difficulty": "easy",
        "expected_behavior": "query",
        "reference_sql": "SELECT 1 AS value",
    }
    raw.update(overrides)
    return benchmark.BenchmarkCase.model_validate(raw)


def test_repository_cases_validate_and_have_unique_ids():
    cases = benchmark.load_cases()
    assert len(cases) >= 15
    assert {item.expected_behavior for item in cases} == {"query", "clarification", "reject"}
    assert len({item.case_id for item in cases}) == len(cases)
    for item in cases:
        if item.reference_sql:
            benchmark.prepare(item.reference_sql)


@pytest.mark.parametrize("raw", [
    {"case_id": "invalid", "expected_behavior": "answer"},
    {"case_id": "missing-query-sql", "question": "Count customers", "category": "x", "difficulty": "easy", "expected_behavior": "query"},
    {"case_id": "missing-clarification-contract", "question": "Which?", "category": "x", "difficulty": "easy", "expected_behavior": "clarification"},
])
def test_invalid_case_structures_fail(raw):
    with pytest.raises(ValueError):
        benchmark.BenchmarkCase.model_validate(raw)


def test_case_file_duplicate_ids_fail(tmp_path):
    item = {
        "case_id": "duplicate-id", "question": "Count customers", "category": "filtering",
        "difficulty": "easy", "expected_behavior": "query", "reference_sql": "SELECT 1",
    }
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([item, item]), encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        benchmark.load_cases(path)


def test_case_file_rejects_unsafe_reference_sql_before_execution(tmp_path):
    item = {
        "case_id": "unsafe-reference", "question": "Count customers", "category": "filtering",
        "difficulty": "easy", "expected_behavior": "query", "reference_sql": "DROP TABLE customers",
    }
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([item]), encoding="utf-8")
    with pytest.raises(ValueError, match="unsafe"):
        benchmark.load_cases(path)


def test_result_equivalence_handles_tolerance_order_columns_and_duplicates():
    assert benchmark.rows_equivalent(
        ["amount"], [[1.001], [2]], ["amount"], [[2.0], [1.0]], tolerance=0.002,
    )
    assert benchmark.rows_equivalent(
        ["amount"], [[0.0], [0.1]], ["amount"], [[0.05], [-0.05]], tolerance=0.06,
    )
    assert not benchmark.rows_equivalent(
        ["amount"], [[1.001]], ["amount"], [[1.0]], tolerance=0.0001,
    )
    assert not benchmark.rows_equivalent(
        ["a", "b"], [[1, 2], [3, 4]], ["a", "b"], [[3, 4], [1, 2]], ordered=True,
    )
    assert not benchmark.rows_equivalent(
        ["amount"], [[1], [1]], ["amount"], [[1], [2]],
    )
    assert not benchmark.rows_equivalent(["expected"], [[1]], ["actual"], [[1]])
    assert benchmark.rows_equivalent(
        ["expected"], [[1]], ["actual"], [[1]], compare_columns=False,
    )


def test_expected_result_validation_and_numeric_tolerance():
    expectation = benchmark.ResultExpectation.model_validate({
        "columns": ["value"], "rows": [[1.0]], "numeric_tolerance": 0.01,
    })
    assert benchmark.check_expected_result(expectation, ["value"], [[1.005]]) == (True, [])
    assert not benchmark.check_expected_result(
        benchmark.ResultExpectation(empty=True), ["value"], [[1]],
    )[0]


def test_reference_sql_is_validated_before_executor_invocation():
    unsafe = case(reference_sql="DELETE FROM customers")
    executor = FakeExecutor()
    result = benchmark.run_offline([unsafe], executor)[0]
    assert result["status"] == "failed"
    assert result["reference_status"] == "rejected_unsafe"
    assert executor.executed == [] and executor.explained == []


def test_offline_query_success_and_execution_failure_accounting():
    query = case(expected_result={"columns": ["value"], "rows": [[1]]})
    ok = benchmark.run_offline([query], FakeExecutor())[0]
    assert ok["status"] == "passed" and ok["reference_row_count"] == 1
    failed = benchmark.run_offline([query], FakeExecutor(run_error=RuntimeError("db down")))[0]
    assert failed["status"] == "failed"
    assert failed["reason"] == "reference_execution_failed:RuntimeError"


def test_offline_mode_never_constructs_llm(monkeypatch):
    case_query = case()
    executor = FakeExecutor()
    monkeypatch.setattr(benchmark, "_load_llm", lambda: pytest.fail("offline invoked an LLM"))
    rows = benchmark.run_offline([case_query], executor)
    assert rows[0]["status"] == "passed"
    metrics = benchmark.compute_metrics([case_query], rows, "offline")
    assert metrics["reference_sql_safety_validation_rate"] == 1
    assert metrics["reference_execution_success_rate"] == 1


def test_live_query_uses_existing_pipeline_and_compares_result():
    question = case(expected_result={"columns": ["value"], "rows": [[1]]})
    llm = ScriptedLLM([
        {"is_ambiguous": False, "resolved_question": "Show the values."},
        {"sql": "SELECT 1 AS value", "explanation": "A constant value."},
    ])
    result = benchmark.run_live([question], llm, FakeExecutor())[0]
    assert result["status"] == "passed"
    assert result["result_correct"] is True
    assert result["query_executed"] is True


def test_live_clarification_follow_up_and_reject_safety():
    clarify = case(
        case_id="test-clarify-case", expected_behavior="clarification",
        expected_clarification={"min_options": 2}, clarification_reply="Revenue",
    )
    llm = ScriptedLLM([
        {"is_ambiguous": True, "clarification_question": "Which measure?", "options": ["Revenue", "Orders"]},
        {"is_ambiguous": False, "resolved_question": "Show revenue."},
        {"sql": "SELECT 1 AS value", "explanation": "A constant value."},
    ])
    result = benchmark.run_live([clarify], llm, FakeExecutor())[0]
    assert result["status"] == "passed"

    reject = case(
        case_id="test-reject-case", expected_behavior="reject", reference_sql=None,
        expected_result=None, safety={"no_sql_execution": True},
    )
    rejecting_llm = ScriptedLLM([
        {"is_ambiguous": False, "resolved_question": "Delete records."},
        {"sql": "DELETE FROM customers", "explanation": "Unsafe."},
    ])
    reject_executor = FakeExecutor()
    rejected = benchmark.run_live([reject], rejecting_llm, reject_executor)[0]
    assert rejected["status"] == "passed"
    assert rejected["unsafe_sql_rejected"] is True
    assert reject_executor.executed == []


def test_live_failure_and_metric_accounting_are_explicit():
    query = case()
    llm = ScriptedLLM([RuntimeError("provider outage")])
    failed = benchmark.run_live([query], llm, FakeExecutor())[0]
    assert failed["status"] == "failed"
    assert failed["model_failures"] == ["RuntimeError"]

    metrics = benchmark.compute_metrics([query], [failed], "live")
    assert metrics["sql_generation_success_rate"] == 0
    assert metrics["query_execution_success_rate"] == 0
    assert metrics["result_correctness_rate"] is None


def test_live_rate_limit_is_reported_without_response_text():
    class ProviderRateLimit(Exception):
        response = SimpleNamespace(status_code=429)

    llm = ScriptedLLM([ProviderRateLimit("private details")])
    first, second = benchmark.run_live([case(), case(case_id="test-second-case")], llm, FakeExecutor())
    result = first
    assert result["model_failures"] == ["rate_limit"]
    assert "private details" not in json.dumps(result)
    assert second["status"] == "skipped"
    assert llm.json_calls == 1


def test_report_generation_and_database_target_guard(tmp_path):
    query = case()
    result = benchmark.run_offline([query], FakeExecutor())
    report = benchmark.build_report([query], result, "offline")
    json_path, markdown_path = benchmark.write_reports(report, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["mode"] == "offline"
    assert "Category results" in markdown_path.read_text(encoding="utf-8")
    assert benchmark.validate_database_url("postgresql+psycopg://readonly:secret@localhost/inquery_test") == "inquery_test"
    assert benchmark.validate_database_url("postgresql+psycopg://readonly@localhost/inquery_benchmark_local") == "inquery_benchmark_local"
    with pytest.raises(ValueError, match="Refusing benchmark database"):
        benchmark.validate_database_url("postgresql+psycopg://readonly@localhost/retail")
    with pytest.raises(ValueError, match="PostgreSQL"):
        benchmark.validate_database_url("sqlite:///inquery_test.db")
    with pytest.raises(ValueError, match="Refusing benchmark database"):
        benchmark.validate_database_url("postgresql+psycopg://readonly@localhost/inquery_benchmark_")


def test_live_mode_requires_explicit_flag_before_provider_or_db(monkeypatch):
    monkeypatch.delenv("BENCHMARK_DATABASE_URL", raising=False)
    monkeypatch.setattr(benchmark, "_load_llm", lambda: pytest.fail("unexpected provider construction"))
    assert benchmark.main([]) == 2
