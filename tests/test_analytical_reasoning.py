"""Deterministic analytical planning/calculation tests; no database or model calls."""
from datetime import date
from decimal import Decimal
import json

import pytest

from app.analytical_reasoning import (
    build_analytical_plan, calculate_change, classify_analytical_intent,
    comparison_period_windows, percentage_point_change, rank_rows, result_evidence,
)
from app.pipeline import Pipeline
from app.session import SessionStore
from app.synthesis import synthesize


def test_intent_classifier_covers_analytical_shapes_without_rewriting_question():
    assert classify_analytical_intent("Find customer 42").primary == "lookup"
    grouped = classify_analytical_intent("Count orders by city")
    assert grouped.primary == "multi_step"
    assert {"aggregation", "segmentation"}.issubset(grouped.signals)
    comparison = classify_analytical_intent("Compare monthly revenue with last year")
    assert comparison.primary == "multi_step"
    assert {"comparison", "trend", "aggregation"}.issubset(comparison.signals)
    assert classify_analytical_intent("Rank customers").primary == "ranking"
    assert classify_analytical_intent("Segment customers").primary == "segmentation"
    assert classify_analytical_intent("Revenue contribution by category").primary == "multi_step"
    assert "distribution" in classify_analytical_intent("Revenue contribution by category").signals
    assert classify_analytical_intent("Show revenue by month").primary == "multi_step"
    assert classify_analytical_intent("Rank top customers by revenue").primary == "multi_step"
    assert classify_analytical_intent("Find unusual order values").primary == "outlier_detection"


@pytest.mark.parametrize(("grain", "today", "current_start", "previous_start", "previous_end"), [
    ("month", date(2026, 12, 9), date(2026, 12, 1), date(2026, 11, 1), date(2026, 11, 10)),
    ("quarter", date(2026, 5, 15), date(2026, 4, 1), date(2026, 1, 1), date(2026, 2, 15)),
    ("year", date(2026, 6, 30), date(2026, 1, 1), date(2025, 1, 1), date(2025, 7, 1)),
])
def test_comparison_boundaries_are_aligned_half_open_and_deterministic(
    grain, today, current_start, previous_start, previous_end,
):
    windows = comparison_period_windows(grain, today)
    assert windows["current_to_date"].start == current_start
    assert windows["current_to_date"].end_exclusive == date.fromordinal(today.toordinal() + 1)
    assert windows["previous_aligned"].start == previous_start
    assert windows["previous_aligned"].end_exclusive == previous_end


def test_comparison_refuses_unequal_month_windows():
    with pytest.raises(ValueError, match="equal-length"):
        comparison_period_windows("month", date(2026, 3, 31))


def test_year_over_year_comparison_uses_same_calendar_window():
    windows = comparison_period_windows("month", date(2026, 12, 9), baseline="year_over_year")
    assert windows["current_to_date"].as_dict() == {
        "start_inclusive": "2026-12-01", "end_exclusive": "2026-12-10",
    }
    assert windows["previous_aligned"].as_dict() == {
        "start_inclusive": "2025-12-01", "end_exclusive": "2025-12-10",
    }


def test_full_completed_month_comparison_uses_two_closed_calendar_windows():
    plan = build_analytical_plan(
        "Compare revenue for the previous full calendar month with the full calendar month before it",
        'Table "public.payments"\n  Column "paid_at": "TIMESTAMP"',
        as_of=date(2026, 12, 9),
    )
    assert plan.comparison_windows == {
        "latest_completed": {"start_inclusive": "2026-11-01", "end_exclusive": "2026-12-01"},
        "previous_completed": {"start_inclusive": "2026-10-01", "end_exclusive": "2026-11-01"},
    }


def test_change_calculation_handles_zero_missing_and_percentage_points():
    change = calculate_change(Decimal("125"), Decimal("100"))
    assert change.absolute_difference == Decimal("25")
    assert change.percentage_change == Decimal("25")
    zero = calculate_change(10, 0)
    assert zero.absolute_difference == Decimal("10")
    assert zero.percentage_change is None and "zero" in zero.note
    missing = calculate_change(None, 4)
    assert missing.absolute_difference is None and missing.percentage_change is None
    assert calculate_change(-5, -10).percentage_change is None
    assert percentage_point_change("15.2", "12.0", values_are_percent=True) == Decimal("3.2")
    assert percentage_point_change("0.152", "0.12", values_are_percent=False) == Decimal("3.200")


def test_result_evidence_derives_safe_comparison_metrics_and_skips_id_sums():
    evidence = result_evidence(
        ["customer_id", "current_revenue", "prior_revenue", "current_conversion_rate", "prior_conversion_rate"],
        [[7, 125, 0, "15.2", "12.0"]],
        False,
    )
    assert "customer_id" not in evidence["numeric_column_facts"]
    derived = {fact["measure"]: fact for fact in evidence["derived_comparison_facts"]}
    assert derived["revenue"]["absolute_difference"] == Decimal("125")
    assert derived["revenue"]["percentage_change"] is None
    assert "zero" in derived["revenue"]["note"]
    assert derived["conversion_rate"]["type"] == "rate_difference_in_returned_units"
    assert derived["conversion_rate"]["value"] == Decimal("3.2")


def test_ranking_is_stable_with_ties_and_keeps_null_metrics_last():
    rows = [["B", 9], ["C", None], ["A", 9], ["D", 2]]
    ranked = rank_rows(rows, 1, tie_breaker_indexes=(0,))
    assert ranked == [["A", 9], ["B", 9], ["D", 2], ["C", None]]
    assert rank_rows(rows, 1, tie_breaker_indexes=(0,), descending=False) == [
        ["D", 2], ["A", 9], ["B", 9], ["C", None],
    ]


def test_plan_uses_only_discovered_schema_and_keeps_grain_warning():
    context = '''Verified database structure:
Semantic profile: verified retail.
Table "public.orders"
  Column "order_date": "DATE"
Table "public.payments"
  Column "paid_at": "TIMESTAMP"
Table "public.customers"
  Column "city": "TEXT"'''
    plan = build_analytical_plan(
        "Compare revenue month over month by customer city",
        context,
        as_of=date(2026, 12, 9),
    )
    assert plan.objective == "Compare revenue month over month by customer city"
    assert plan.verified_tables == ["public.orders", "public.payments", "public.customers"]
    assert plan.available_date_columns == ["public.orders.order_date", "public.payments.paid_at"]
    assert plan.comparison_windows["current_to_date"] == {
        "start_inclusive": "2026-12-01", "end_exclusive": "2026-12-10",
    }
    assert "different grains" in plan.grain_guidance
    assert "customer city" in plan.requested_dimensions
    assert "forecast" not in plan.model_dump_json().lower()


def test_plan_builds_year_over_year_monthly_windows_from_resolved_follow_up():
    context = 'Table "public.payments"\n  Column "paid_at": "TIMESTAMP"'
    plan = build_analytical_plan("Show monthly revenue by category compared with last year", context,
                                 as_of=date(2026, 12, 9))
    assert plan.time_grain == "month"
    assert plan.comparison_windows["previous_aligned"] == {
        "start_inclusive": "2025-12-01", "end_exclusive": "2025-12-10",
    }


def test_plan_does_not_invent_date_columns_or_period_boundaries():
    plan = build_analytical_plan("Compare results this month", 'Table "public.metrics"\n  Column "amount": "NUMERIC"')
    assert not plan.available_date_columns
    assert not plan.comparison_windows
    assert any("No discovered date/time" in note for note in plan.assumptions_to_avoid)


def test_plan_does_not_apply_retail_grain_rules_to_unverified_schema():
    plan = build_analytical_plan(
        "Show revenue and order count by category",
        'Table "public.orders"\n  Column "order_id": "INTEGER"\n'
        'Table "public.payments"\n  Column "amount": "NUMERIC"',
    )
    assert plan.grain_guidance is None


def test_result_evidence_uses_all_rows_and_counts_distinct_time_observations():
    evidence = result_evidence(
        ["month", "revenue"],
        [["2026-01-01", 10], ["2026-02-01", 20], ["2026-03-01", None]],
        truncated=True,
        trend_requested=True,
    )
    assert evidence["rows_returned"] == 3
    assert evidence["numeric_column_facts"]["revenue"]["sum_of_returned_rows"] == Decimal("30")
    assert evidence["numeric_column_facts"]["revenue"]["mean_of_returned_rows"] == Decimal("15")
    assert evidence["result_truncated"] is True
    assert evidence["distinct_time_observations"] == 0  # One period has no value, so no complete series exists.
    complete = result_evidence(
        ["month", "revenue"],
        [["2026-01-01", 10], ["2026-02-01", 20], ["2026-03-01", 15]],
        False,
        trend_requested=True,
    )
    assert complete["distinct_time_observations"] == 3
    assert complete["time_series_fact"]["first_to_last_absolute_change"] == Decimal("5")
    multi_metric = result_evidence(
        ["month", "completed_order_count", "revenue"],
        [["2026-01-01", 2, 10], ["2026-02-01", 3, 20], ["2026-03-01", 1, 15]],
        False,
        trend_requested=True,
        preferred_measures=["revenue"],
    )
    assert multi_metric["time_series_fact"]["measure_column"] == "revenue"
    thin = result_evidence(["month", "value"], [["2026-01-01", 1], ["2026-01-01", 2]], False,
                           trend_requested=True)
    assert thin["distinct_time_observations"] == 0  # Duplicate dates are ambiguous without a series dimension.
    assert "Multiple returned rows" in thin["trend_observation_caveat"]


def test_synthesis_receives_plan_and_facts_for_sufficient_time_observations():
    class FakeLLM:
        text_input = ""

        def complete_text(self, system, user):
            self.text_input = user
            return "Two values were returned."

    llm = FakeLLM()
    plan = build_analytical_plan("Show daily revenue trend", 'Table "public.payments"\n  Column "paid_at": "TIMESTAMP"')
    synthesize(llm, plan.objective, ["day", "revenue"], [
        ["2026-12-01", 4], ["2026-12-02", 8], ["2026-12-03", 9],
    ], False,
               analytical_plan=plan)
    payload = json.loads(llm.text_input.split("\n", 1)[1])
    assert payload["deterministic_evidence_from_all_returned_rows"]["numeric_column_facts"]["revenue"]["sum_of_returned_rows"] == "21"


def test_synthesis_refuses_to_claim_a_trend_with_insufficient_time_observations():
    class FakeLLM:
        called = False

        def complete_text(self, system, user):
            self.called = True
            return ""

    llm = FakeLLM()
    plan = build_analytical_plan("Show daily revenue trend", 'Table "public.payments"\n  Column "paid_at": "TIMESTAMP"')
    answer = synthesize(llm, plan.objective, ["day", "revenue"], [
        ["2026-12-01", 4], ["2026-12-01", 8],
    ], False, analytical_plan=plan)
    assert "cannot be summarized as one trend" in answer
    assert not llm.called


def test_follow_up_plan_is_built_from_resolved_analytical_context():
    class FakeLLM:
        prompts = []
        responses = [
            {"is_ambiguous": False, "resolved_question": "Show monthly revenue by category"},
            {"sql": "SELECT 1 AS value", "explanation": "A safe test query."},
            {"is_ambiguous": False, "resolved_question": "Show the top three categories by monthly revenue"},
            {"sql": "SELECT 1 AS value", "explanation": "A safe test query."},
        ]

        def complete_json(self, system, user):
            self.prompts.append((system, user))
            return self.responses.pop(0)

        def complete_text(self, system, user):
            return "One result was returned."

    class FakeExecutor:
        def explain(self, sql):
            pass

        def run(self, sql):
            return ["value"], [[1]]

    llm = FakeLLM()
    pipeline = Pipeline(llm, FakeExecutor(), SessionStore())
    assert pipeline.handle("follow-up", "Show monthly revenue by category.").type == "answer"
    response = pipeline.handle("follow-up", "Now show the top three.")
    assert response.type == "answer"
    follow_up_clarification = llm.prompts[2][1]
    sql_prompt = llm.prompts[3][1]
    assert "Show monthly revenue by category" in follow_up_clarification
    assert '"objective":"Show the top three categories by monthly revenue"' in sql_prompt
    assert '"primary":"multi_step"' in sql_prompt
