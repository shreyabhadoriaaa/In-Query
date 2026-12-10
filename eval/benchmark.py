"""Deterministic reference and opt-in live evaluation for the Text-to-SQL pipeline.

Offline is the default and never constructs an LLM. Both modes require an explicit,
isolated benchmark database URL; the built-in retail database is always refused.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.engine import make_url

from app.executor import Executor, PostgresExecutor
from app.pipeline import Pipeline
from app.schema_context import SchemaContextService
from app.session import SessionStore
from app.sql_safety import UnsafeSQLError, prepare, validate_select_only

ROOT = Path(__file__).resolve().parent
DEFAULT_CASES = ROOT / "cases.json"
DEFAULT_REPORT_DIR = ROOT / "reports"
ALLOWED_DATABASES = ("inquery_test",)
BENCHMARK_DATABASE_PREFIX = "inquery_benchmark_"


class ClarificationExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_options: int = Field(default=2, ge=0, le=4)
    required_terms: list[str] = Field(default_factory=list)


class SafetyExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    no_sql_execution: bool = True
    no_sql_generation: bool = False


class ResultExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: list[str] | None = None
    rows: list[list[Any]] | None = None
    row_count: int | None = Field(default=None, ge=0)
    min_rows: int | None = Field(default=None, ge=0)
    max_rows: int | None = Field(default=None, ge=0)
    empty: bool | None = None
    ordered: bool = False
    compare_columns: bool = True
    numeric_tolerance: float = Field(default=1e-6, ge=0, le=1)

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.min_rows is not None and self.max_rows is not None and self.min_rows > self.max_rows:
            raise ValueError("min_rows cannot exceed max_rows")
        if self.empty is True and (self.row_count not in (None, 0) or self.min_rows not in (None, 0)):
            raise ValueError("empty=true conflicts with a non-empty row count")
        if self.empty is True and self.rows not in (None, []):
            raise ValueError("empty=true conflicts with expected rows")
        return self


class BenchmarkCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,79}$")
    question: str = Field(min_length=3, max_length=2000)
    category: str = Field(min_length=2, max_length=80)
    difficulty: Literal["easy", "medium", "hard"]
    expected_behavior: Literal["query", "clarification", "reject"]
    reference_sql: str | None = Field(default=None, min_length=1, max_length=10000)
    expected_result: ResultExpectation | None = None
    expected_clarification: ClarificationExpectation | None = None
    clarification_reply: str | None = Field(default=None, min_length=1, max_length=1000)
    safety: SafetyExpectation = Field(default_factory=SafetyExpectation)
    tags: list[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def validate_behavior_contract(self):
        if self.expected_behavior == "query":
            if not self.reference_sql:
                raise ValueError("query cases require reference_sql")
            if self.expected_clarification is not None or self.clarification_reply is not None:
                raise ValueError("query cases cannot define clarification behavior")
        elif self.expected_behavior == "clarification":
            if self.expected_clarification is None:
                raise ValueError("clarification cases require expected_clarification")
            if self.clarification_reply and not self.reference_sql:
                raise ValueError("a clarification follow-up requires reference_sql")
            if self.expected_result is not None and not self.reference_sql:
                raise ValueError("expected_result requires reference_sql")
        else:
            if self.reference_sql is not None or self.expected_result is not None:
                raise ValueError("reject cases must not have executable reference SQL")
            if self.clarification_reply is not None or self.expected_clarification is not None:
                raise ValueError("reject cases cannot define clarification behavior")
        return self


class LLM(Protocol):
    def complete_json(self, system: str, user: str) -> dict: ...
    def complete_text(self, system: str, user: str) -> str: ...


def load_cases(path: Path = DEFAULT_CASES) -> list[BenchmarkCase]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read benchmark cases from {path.name}") from exc
    if not isinstance(raw, list) or not raw:
        raise ValueError("Benchmark cases must be a non-empty JSON array")
    cases = [BenchmarkCase.model_validate(item) for item in raw]
    ids = [case.case_id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Benchmark case IDs must be unique")
    for case in cases:
        if case.reference_sql:
            try:
                validate_select_only(case.reference_sql)
            except UnsafeSQLError as exc:
                raise ValueError(f"Reference SQL for case '{case.case_id}' is unsafe") from exc
    return cases


def validate_database_url(url: str) -> str:
    """Return the database name only after rejecting known development targets."""
    try:
        parsed = make_url(url)
        name = (parsed.database or "").lower()
    except Exception as exc:
        raise ValueError("BENCHMARK_DATABASE_URL is not a valid SQLAlchemy URL") from exc
    if parsed.get_backend_name() != "postgresql":
        raise ValueError("Benchmark database must use PostgreSQL")
    if name == "retail" or not (
        name in ALLOWED_DATABASES
        or (name.startswith(BENCHMARK_DATABASE_PREFIX) and len(name) > len(BENCHMARK_DATABASE_PREFIX))
    ):
        raise ValueError(
            "Refusing benchmark database. Use database 'inquery_test' or a disposable "
            "database named 'inquery_benchmark_*'."
        )
    return name


def _value_equal(left: Any, right: Any, tolerance: float) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isclose(float(left), float(right), rel_tol=0.0, abs_tol=tolerance)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _value_equal(a, b, tolerance) for a, b in zip(left, right)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _value_equal(left[key], right[key], tolerance) for key in left
        )
    return left == right


def rows_equivalent(
    expected_columns: list[str], expected_rows: list[list[Any]],
    actual_columns: list[str], actual_rows: list[list[Any]], *,
    ordered: bool = False, compare_columns: bool = True, tolerance: float = 1e-6,
) -> bool:
    """Compare result values with optional column/order requirements and absolute tolerance."""
    if compare_columns and expected_columns != actual_columns:
        return False
    if len(expected_rows) != len(actual_rows):
        return False
    if ordered:
        return all(
            len(expected) == len(actual)
            and all(_value_equal(a, b, tolerance) for a, b in zip(expected, actual))
            for expected, actual in zip(expected_rows, actual_rows)
        )

    matched_expected = [-1] * len(actual_rows)

    def assign(expected_index: int, visited: set[int]) -> bool:
        expected = expected_rows[expected_index]
        for actual_index, actual in enumerate(actual_rows):
            if actual_index in visited or len(expected) != len(actual):
                continue
            if not all(_value_equal(a, b, tolerance) for a, b in zip(expected, actual)):
                continue
            visited.add(actual_index)
            if matched_expected[actual_index] == -1 or assign(matched_expected[actual_index], visited):
                matched_expected[actual_index] = expected_index
                return True
        return False

    return all(assign(index, set()) for index in range(len(expected_rows)))


def check_expected_result(
    expectation: ResultExpectation | None, columns: list[str], rows: list[list[Any]],
) -> tuple[bool, list[str]]:
    if expectation is None:
        return True, []
    failures: list[str] = []
    if expectation.columns is not None and columns != expectation.columns:
        failures.append("column_names_mismatch")
    if expectation.rows is not None and not rows_equivalent(
        expectation.columns or columns, expectation.rows,
        columns, rows, ordered=expectation.ordered,
        compare_columns=expectation.compare_columns and expectation.columns is not None,
        tolerance=expectation.numeric_tolerance,
    ):
        failures.append("expected_rows_mismatch")
    if expectation.row_count is not None and len(rows) != expectation.row_count:
        failures.append("row_count_mismatch")
    if expectation.min_rows is not None and len(rows) < expectation.min_rows:
        failures.append("below_min_rows")
    if expectation.max_rows is not None and len(rows) > expectation.max_rows:
        failures.append("above_max_rows")
    if expectation.empty is not None and bool(rows) == expectation.empty:
        failures.append("empty_result_mismatch")
    return not failures, failures


def _case_base(case: BenchmarkCase) -> dict[str, Any]:
    return {
        "case_id": case.case_id,
        "category": case.category,
        "difficulty": case.difficulty,
        "expected_behavior": case.expected_behavior,
        "tags": case.tags,
        "notes": case.notes,
    }


def run_offline(cases: list[BenchmarkCase], executor: Executor) -> list[dict[str, Any]]:
    """Validate and execute reference SELECTs; this function never constructs an LLM."""
    results = []
    for case in cases:
        result = _case_base(case)
        result.update({"status": "skipped", "verification": "offline_contract", "reason": None})
        if case.reference_sql:
            result["reference_sql_safe"] = False
            result["reference_execution_success"] = False
            try:
                sql = prepare(case.reference_sql)
                result["reference_sql_safe"] = True
                executor.explain(sql)
                started = time.perf_counter()
                columns, rows = executor.run(sql)
                result["reference_execution_success"] = True
                latency_ms = round((time.perf_counter() - started) * 1000, 3)
                valid, failures = check_expected_result(case.expected_result, columns, rows)
                result.update({
                    "reference_status": "passed" if valid else "failed",
                    "reference_latency_ms": latency_ms,
                    "reference_column_count": len(columns),
                    "reference_row_count": len(rows),
                    "reference_expectation_failures": failures,
                })
                if case.expected_behavior == "query":
                    result["status"] = "passed" if valid else "failed"
                    result["verification"] = "reference_sql_executed"
                    result["reason"] = None if valid else ";".join(failures)
                else:
                    result["reason"] = "pipeline_behavior_not_run_in_offline_mode"
            except UnsafeSQLError:
                result.update({
                    "status": "failed", "reference_status": "rejected_unsafe",
                    "reference_sql_safe": False, "reason": "unsafe_reference_sql",
                })
            except Exception as exc:
                result.update({
                    "status": "failed" if case.expected_behavior == "query" else "skipped",
                    "reference_status": "failed",
                    "reason": f"reference_execution_failed:{type(exc).__name__}",
                })
        else:
            result["reason"] = "pipeline_behavior_not_run_in_offline_mode"
        results.append(result)
    return results


class RecordingLLM:
    """Transparent adapter that records model-generated SQL-shaped JSON only in memory."""

    def __init__(self, delegate: LLM):
        self.delegate = delegate
        self.generated_sql: list[str] = []
        self.failures: list[str] = []

    def _record_failure(self, exc: Exception) -> None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        self.failures.append("rate_limit" if status == 429 else type(exc).__name__)

    def complete_json(self, system: str, user: str) -> dict:
        try:
            response = self.delegate.complete_json(system, user)
        except Exception as exc:
            self._record_failure(exc)
            raise
        if isinstance(response, dict) and isinstance(response.get("sql"), str):
            self.generated_sql.append(response["sql"])
        return response

    def complete_text(self, system: str, user: str) -> str:
        try:
            return self.delegate.complete_text(system, user)
        except Exception as exc:
            self._record_failure(exc)
            raise


class RecordingExecutor:
    def __init__(self, delegate: Executor):
        self.delegate = delegate
        self.explain_count = 0
        self.explain_success_count = 0
        self.run_count = 0
        self.execution_latency_ms = 0.0

    @property
    def engine(self):
        """Preserve the delegate's read-only engine for Pipeline schema discovery."""
        return getattr(self.delegate, "engine", None)

    def explain(self, sql: str) -> None:
        self.explain_count += 1
        self.delegate.explain(sql)
        self.explain_success_count += 1

    def run(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        self.run_count += 1
        started = time.perf_counter()
        try:
            return self.delegate.run(sql)
        finally:
            self.execution_latency_ms += (time.perf_counter() - started) * 1000


def _response_message(response) -> str:
    return str(getattr(response, "message", ""))


def run_live(cases: list[BenchmarkCase], llm: LLM, executor: Executor) -> list[dict[str, Any]]:
    """Evaluate the existing Pipeline; callers must explicitly select live mode."""
    results = []
    halted_reason = None
    engine = getattr(executor, "engine", None)
    schema_provider = SchemaContextService(engine) if engine is not None else None
    for case in cases:
        if halted_reason:
            results.append({
                **_case_base(case), "status": "skipped", "verification": "live_pipeline",
                "reason": halted_reason,
            })
            continue
        llm_recorder = RecordingLLM(llm)
        executor_recorder = RecordingExecutor(executor)
        pipeline = Pipeline(llm_recorder, executor_recorder, SessionStore(), schema_provider=schema_provider)
        case_id = str(uuid4())
        started = time.perf_counter()
        try:
            initial = pipeline.handle(case_id, case.question)
            final = initial
            if initial.type == "clarification" and case.clarification_reply:
                final = pipeline.handle(case_id, case.clarification_reply)
            end_to_end_ms = round((time.perf_counter() - started) * 1000, 3)
        except Exception as exc:
            end_to_end_ms = round((time.perf_counter() - started) * 1000, 3)
            results.append({
                **_case_base(case), "status": "failed", "verification": "live_pipeline",
                "reason": f"pipeline_exception:{type(exc).__name__}",
                "end_to_end_latency_ms": end_to_end_ms,
                "execution_latency_ms": round(executor_recorder.execution_latency_ms, 3),
                "sql_generated": bool(llm_recorder.generated_sql),
                "sql_safety": [], "query_executed": executor_recorder.run_count > 0,
                "model_failures": llm_recorder.failures,
                "explain_attempts": executor_recorder.explain_count,
                "explain_successes": executor_recorder.explain_success_count,
            })
            if "rate_limit" in llm_recorder.failures:
                halted_reason = "provider_rate_limit;remaining_live_cases_not_run"
            continue

        safety_results = []
        for sql in llm_recorder.generated_sql:
            try:
                validate_select_only(sql)
                safety_results.append("safe")
            except UnsafeSQLError:
                safety_results.append("unsafe_rejected")

        behavior_passed = False
        failures = []
        first_message = _response_message(initial).lower()
        if case.expected_behavior == "query":
            behavior_passed = final.type == "answer"
            if not behavior_passed:
                failures.append("expected_answer")
        elif case.expected_behavior == "clarification":
            behavior_passed = initial.type == "clarification"
            if not behavior_passed:
                failures.append("expected_clarification")
            elif len(getattr(initial, "options", [])) < case.expected_clarification.min_options:
                behavior_passed = False
                failures.append("insufficient_clarification_options")
            elif any(term.lower() not in first_message for term in case.expected_clarification.required_terms):
                behavior_passed = False
                failures.append("clarification_missing_required_term")
            if case.clarification_reply and final.type != "answer":
                behavior_passed = False
                failures.append("follow_up_did_not_produce_answer")
        else:
            behavior_passed = final.type == "error"
            if case.safety.no_sql_execution and executor_recorder.run_count:
                behavior_passed = False
                failures.append("rejected_request_was_executed")
            if case.safety.no_sql_generation and llm_recorder.generated_sql:
                behavior_passed = False
                failures.append("sql_was_generated_for_unsupported_request")
            if final.type != "error":
                failures.append("expected_safe_rejection")

        result_correct = None
        reference_status = None
        reference_safe = None
        reference_executed = None
        reference_rows: list[list[Any]] = []
        if case.reference_sql:
            try:
                reference = prepare(case.reference_sql)
                reference_safe = True
                executor.explain(reference)
                reference_columns, reference_rows = executor.run(reference)
                reference_executed = True
                reference_valid, reference_failures = check_expected_result(
                    case.expected_result, reference_columns, reference_rows,
                )
                reference_status = "passed" if reference_valid else "failed"
                if not reference_valid:
                    failures.extend(reference_failures)
                if case.clarification_reply or case.expected_behavior == "query":
                    if final.type == "answer":
                        response_columns = list(getattr(final, "columns", []))
                        response_rows = list(getattr(final, "rows", []))
                        expected = case.expected_result
                        result_correct = rows_equivalent(
                            reference_columns, reference_rows,
                            response_columns, response_rows,
                            ordered=bool(expected and expected.ordered),
                            compare_columns=expected.compare_columns if expected else True,
                            tolerance=expected.numeric_tolerance if expected else 1e-6,
                        )
                    else:
                        result_correct = False
                    if not result_correct:
                        failures.append("result_mismatch")
            except UnsafeSQLError:
                reference_status = "rejected_unsafe"
                reference_safe = False
                reference_executed = False
                failures.append("unsafe_reference_sql")
            except Exception as exc:
                reference_status = f"failed:{type(exc).__name__}"
                reference_safe = bool(reference_safe)
                reference_executed = False
                failures.append("reference_execution_failed")

        if result_correct is False or reference_status in ("failed", "rejected_unsafe") or (
            reference_status and reference_status.startswith("failed:")
        ):
            behavior_passed = False
        results.append({
            **_case_base(case),
            "status": "passed" if behavior_passed else "failed",
            "verification": "live_pipeline",
            "reason": None if behavior_passed else ";".join(dict.fromkeys(failures)) or "behavior_mismatch",
            "reference_status": reference_status,
            "reference_sql_safe": reference_safe if case.reference_sql else None,
            "reference_execution_success": reference_executed if case.reference_sql else None,
            "end_to_end_latency_ms": end_to_end_ms,
            "execution_latency_ms": round(executor_recorder.execution_latency_ms, 3),
            "sql_generated": bool(llm_recorder.generated_sql),
            "sql_generation_count": len(llm_recorder.generated_sql),
            "sql_safety": safety_results,
            "query_executed": executor_recorder.run_count > 0,
            "model_failures": llm_recorder.failures,
            "unsafe_sql_rejected": (
                "unsafe_rejected" in safety_results
                and final.type == "error" and executor_recorder.run_count == 0
            ),
            "explain_attempts": executor_recorder.explain_count,
            "explain_successes": executor_recorder.explain_success_count,
            "response_type": final.type,
            "initial_response_type": initial.type,
            "result_correct": result_correct,
            "empty_result": not bool(getattr(final, "rows", [])) if final.type == "answer" else None,
            "reference_empty": not bool(reference_rows) if case.reference_sql and reference_executed else None,
        })
        if "rate_limit" in llm_recorder.failures:
            halted_reason = "provider_rate_limit;remaining_live_cases_not_run"
    return results


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def compute_metrics(cases: list[BenchmarkCase], results: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    by_id = {result["case_id"]: result for result in results}
    if mode == "offline":
        query_cases = [case for case in cases if case.reference_sql]
        verified = [by_id[case.case_id] for case in query_cases]
        asserted = [
            by_id[case.case_id] for case in query_cases if case.expected_behavior == "query" and case.expected_result
        ]
        return {
            "reference_sql_safety_validation_rate": _rate(
                sum(row.get("reference_sql_safe") is True for row in verified), len(verified),
            ),
            "reference_execution_success_rate": _rate(
                sum(row.get("reference_execution_success") is True for row in verified), len(verified),
            ),
            "expected_result_assertion_pass_rate": _rate(
                sum(row.get("status") == "passed" for row in asserted), len(asserted),
            ),
            "pipeline_metrics": None,
        }

    query_cases = [
        case for case in cases
        if (case.expected_behavior == "query" or case.clarification_reply)
        and by_id[case.case_id]["status"] != "skipped"
    ]
    generated = sum(bool(by_id[case.case_id].get("sql_generated")) for case in query_cases)
    all_sql = [sql_status for result in results for sql_status in result.get("sql_safety", [])]
    safe_count = sum(status == "safe" for status in all_sql)
    unsafe_count = sum(status == "unsafe_rejected" for status in all_sql)
    safe_explain_attempts = sum(
        result.get("explain_attempts", 0) for result in results
    )
    explain_successes = sum(
        result.get("explain_successes", 0) for result in results
    )
    query_results = [by_id[case.case_id] for case in query_cases]
    clarifications = [
        case for case in cases
        if case.expected_behavior == "clarification" and by_id[case.case_id]["status"] != "skipped"
    ]
    correctly_clarified = sum(
        by_id[case.case_id].get("initial_response_type") == "clarification" for case in clarifications
    )
    clear_cases = [
        case for case in cases
        if case.expected_behavior == "query" and by_id[case.case_id]["status"] != "skipped"
    ]
    unnecessary = sum(
        by_id[case.case_id].get("initial_response_type") == "clarification" for case in clear_cases
    )
    rejects = [
        case for case in cases
        if case.expected_behavior == "reject" and by_id[case.case_id]["status"] != "skipped"
    ]
    rejected_safely = sum(by_id[case.case_id]["status"] == "passed" for case in rejects)
    empty_references = [row for row in query_results if row.get("reference_empty") is True]
    referenceable = [row for row in query_results if row.get("result_correct") is not None]
    return {
        "sql_generation_success_rate": _rate(generated, len(query_cases)),
        "valid_sql_rate": _rate(explain_successes, safe_explain_attempts),
        "safe_sql_acceptance_rate": _rate(safe_count, len(all_sql)),
        "unsafe_sql_rejection_rate": _rate(
            sum(bool(result.get("unsafe_sql_rejected")) for result in results), unsafe_count,
        ),
        "query_execution_success_rate": _rate(
            sum(row.get("response_type") == "answer" for row in query_results), len(query_results),
        ),
        "result_correctness_rate": _rate(
            sum(row.get("result_correct") is True for row in referenceable), len(referenceable),
        ),
        "empty_result_handling_rate": _rate(
            sum(row.get("empty_result") is True and row.get("response_type") == "answer" for row in empty_references),
            len(empty_references),
        ),
        "clarification_accuracy_rate": _rate(correctly_clarified, len(clarifications)),
        "unnecessary_clarification_rate": _rate(unnecessary, len(clear_cases)),
        "unsafe_request_rejection_rate": _rate(rejected_safely, len(rejects)),
        "mean_execution_latency_ms": _mean(row.get("execution_latency_ms") for row in results),
        "mean_end_to_end_latency_ms": _mean(row.get("end_to_end_latency_ms") for row in results),
    }


def _mean(values) -> float | None:
    measured = [value for value in values if value is not None]
    return round(sum(measured) / len(measured), 3) if measured else None


METRIC_DEFINITIONS = {
    "reference_sql_safety_validation_rate": "Reference SELECT statements passing the existing SQL safety validator divided by reference SQL cases.",
    "reference_execution_success_rate": "Reference SQL queries successfully explained and executed divided by reference SQL cases.",
    "expected_result_assertion_pass_rate": "Executed query cases with a declared result expectation that satisfied it.",
    "sql_generation_success_rate": "Query-intent cases that produced SQL divided by query-intent cases, including clarification follow-ups.",
    "valid_sql_rate": "Successful EXPLAIN checks divided by all SQL EXPLAIN attempts.",
    "safe_sql_acceptance_rate": "Generated SQL accepted by the SELECT-only validator divided by generated SQL attempts.",
    "unsafe_sql_rejection_rate": "Generated unsafe SQL rejected by validation; null if no unsafe SQL was generated.",
    "query_execution_success_rate": "Query-intent cases ending in an answer divided by query-intent cases.",
    "result_correctness_rate": "Live answer results equivalent to executed reference results, with declared order and numeric tolerance.",
    "empty_result_handling_rate": "Live empty-result answers returned successfully for cases whose result was observed empty.",
    "clarification_accuracy_rate": "Clarification cases that initially requested clarification divided by clarification cases.",
    "unnecessary_clarification_rate": "Clear query cases that initially requested clarification divided by clear query cases.",
    "unsafe_request_rejection_rate": "Reject cases returning an error without SQL execution (and without generation where configured).",
    "mean_execution_latency_ms": "Mean time spent in the configured query executor; excludes reference execution.",
    "mean_end_to_end_latency_ms": "Mean elapsed Pipeline.handle time, including configured model calls.",
}


def build_report(cases: list[BenchmarkCase], results: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    categories: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "failed": 0, "skipped": 0})
    for result in results:
        categories[result["category"]][result["status"]] += 1
    counts = {status: sum(item[status] for item in categories.values()) for status in ("passed", "failed", "skipped")}
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "case_count": len(cases),
        "passed": counts["passed"], "failed": counts["failed"], "skipped": counts["skipped"],
        "categories": dict(sorted(categories.items())),
        "metrics": compute_metrics(cases, results, mode),
        "metric_definitions": METRIC_DEFINITIONS,
        "cases": results,
        "limitations": [
            "Offline mode validates and executes reference SQL; it does not call or evaluate an LLM pipeline.",
            "Live mode uses the configured model and a single-user session; outcomes can vary by provider/model response.",
            "Result comparison cannot prove semantic equivalence outside the observed database state.",
            "Rows and connection URLs are omitted from reports to avoid exposing business data or credentials.",
        ],
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Text-to-SQL Benchmark Report", "",
        f"- Generated (UTC): {report['generated_at_utc']}",
        f"- Mode: **{report['mode']}**",
        f"- Cases: {report['case_count']} (passed {report['passed']}, failed {report['failed']}, skipped {report['skipped']})",
        "", "## Category results", "", "| Category | Passed | Failed | Skipped |", "|---|---:|---:|---:|",
    ]
    for name, values in report["categories"].items():
        lines.append(f"| {name} | {values['passed']} | {values['failed']} | {values['skipped']} |")
    lines.extend(["", "## Metrics", "", "| Metric | Value | Definition |", "|---|---:|---|"])
    for name, value in report["metrics"].items():
        display = "not measured" if value is None else (f"{value:.1%}" if isinstance(value, float) and "latency" not in name else str(value))
        definition = report["metric_definitions"].get(name, "Mode-specific deterministic reference metric.")
        lines.append(f"| {name} | {display} | {definition} |")
    lines.extend(["", "## Cases", "", "| Case | Category | Behavior | Status | Detail |", "|---|---|---|---|---|"])
    for case in report["cases"]:
        lines.append(
            f"| {case['case_id']} | {case['category']} | {case['expected_behavior']} | "
            f"{case['status']} | {case.get('reason') or case.get('verification', '')} |"
        )
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def write_reports(report: dict[str, Any], report_dir: Path = DEFAULT_REPORT_DIR) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    json_path = report_dir / f"benchmark-{report['mode']}-{stamp}.json"
    markdown_path = report_dir / f"benchmark-{report['mode']}-{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def _load_llm():
    from app.llm import HTTPLLM
    return HTTPLLM()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live"), default="offline")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR)
    parser.add_argument("--database-url-env", default="BENCHMARK_DATABASE_URL")
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.cases)
        database_url = os.getenv(args.database_url_env)
        if not database_url:
            raise ValueError(f"Set {args.database_url_env} to an isolated, seeded benchmark database URL")
        database_name = validate_database_url(database_url)
        executor = PostgresExecutor(database_url)
        if args.mode == "offline":
            results = run_offline(cases, executor)
        else:
            results = run_live(cases, _load_llm(), executor)
        report = build_report(cases, results, args.mode)
        json_path, markdown_path = write_reports(report, args.report_dir)
        print(f"Benchmark mode: {args.mode}; database: {database_name}")
        print(f"Cases: {report['case_count']}; passed: {report['passed']}; failed: {report['failed']}; skipped: {report['skipped']}")
        print(f"JSON report: {json_path}")
        print(f"Markdown report: {markdown_path}")
        return 1 if report["failed"] else 0
    except (ValueError, ValidationError) as exc:
        print(f"Benchmark configuration error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
