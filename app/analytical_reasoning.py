"""Deterministic analytical intent, planning, and result-calculation helpers.

This module supplies structure to the existing LLM pipeline. It never generates or
executes SQL and never replaces the user's wording with inferred business intent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import cmp_to_key
from typing import Any, Literal

from pydantic import BaseModel, Field


IntentKind = Literal[
    "lookup", "aggregation", "comparison", "trend", "ranking", "segmentation",
    "distribution", "outlier_detection", "multi_step",
]


class AnalyticalIntent(BaseModel):
    primary: IntentKind
    signals: list[IntentKind] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)


@dataclass(frozen=True)
class PeriodWindow:
    start: date
    end_exclusive: date

    def as_dict(self) -> dict[str, str]:
        return {"start_inclusive": self.start.isoformat(), "end_exclusive": self.end_exclusive.isoformat()}


class AnalyticalPlan(BaseModel):
    objective: str
    intent: AnalyticalIntent
    requested_measures: list[str] = Field(default_factory=list)
    requested_dimensions: list[str] = Field(default_factory=list)
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    verified_tables: list[str] = Field(default_factory=list)
    available_date_columns: list[str] = Field(default_factory=list)
    comparison_windows: dict[str, dict[str, str]] = Field(default_factory=dict)
    assumptions_to_avoid: list[str] = Field(default_factory=list)
    grain_guidance: str | None = None


class ChangeMetrics(BaseModel):
    absolute_difference: Decimal | None
    percentage_change: Decimal | None
    note: str | None = None


_SIGNALS: tuple[tuple[IntentKind, tuple[str, ...]], ...] = (
    ("comparison", ("compare", "versus", " vs ", "difference", "compared with", "compared to",
                     "month over month", "quarter over quarter", "year over year", "mom", "qoq", "yoy",
                     "percentage change", "change from")),
    ("trend", ("trend", "over time", "moving average", "seasonal", "daily", "weekly", "monthly",
                "quarterly", "yearly", "by day", "by week", "by month", "by quarter", "by year",
                "growth over", "decline over")),
    ("ranking", ("top ", "bottom ", "rank", "ranking", "best", "worst", "highest", "lowest",
                  "most ", "least ", "leading", "lagging")),
    ("segmentation", ("segment", "segmentation", "cohort", "high value", "low value", "customer groups",
                       "by customer", "by city", "by category", "by product")),
    ("distribution", ("distribution", "share of", "contribution", "percent of total", "percentage of total",
                       "proportion", "mix of")),
    ("outlier_detection", ("outlier", "anomal", "unusual", "abnormal")),
    ("aggregation", ("count", "sum", "total", "average", "mean", "median", "revenue", "sales",
                      "how many", "units sold", "per ", "by ")),
)


def classify_analytical_intent(question: str) -> AnalyticalIntent:
    """Classify lexical analytical signals without a model call or question rewrite."""
    normalized = _normalized_phrase(question)
    signals = [kind for kind, phrases in _SIGNALS if any(_contains_phrase(normalized, phrase) for phrase in phrases)]
    if len(signals) > 1:
        primary: IntentKind = "multi_step"
        confidence = min(0.95, 0.62 + 0.08 * len(signals))
    elif signals:
        primary = signals[0]
        confidence = 0.78
    else:
        primary = "lookup"
        confidence = 0.35
    return AnalyticalIntent(primary=primary, signals=signals, confidence=confidence)


def comparison_period_windows(
    grain: str, today: date, *, baseline: Literal[
        "previous_period", "year_over_year", "previous_completed_period",
    ] = "previous_period",
) -> dict[str, PeriodWindow]:
    """Return aligned half-open period windows for an explicit comparison baseline.

    If the prior calendar period is too short for an equal-length comparison, fail
    explicitly instead of comparing unequal ranges silently.
    """
    if baseline == "previous_completed_period":
        return _completed_period_windows(grain, today)
    if grain == "month":
        current_start = today.replace(day=1)
        if baseline == "year_over_year":
            previous_start = date(today.year - 1, today.month, 1)
            previous_end = date(today.year - 1, today.month, 1) + timedelta(
                days=(date(today.year - 1, today.month + 1, 1) - date(today.year - 1, today.month, 1)).days
            ) if today.month < 12 else date(today.year, 1, 1)
        else:
            previous_end = current_start
            previous_start = (current_start - timedelta(days=1)).replace(day=1)
    elif grain == "quarter":
        current_start = date(today.year, ((today.month - 1) // 3) * 3 + 1, 1)
        if baseline == "year_over_year":
            previous_start = date(today.year - 1, current_start.month, 1)
            previous_end = date(today.year - 1, current_start.month + 3, 1) if current_start.month < 10 else date(today.year, 1, 1)
        else:
            previous_end = current_start
            previous_month_end = current_start - timedelta(days=1)
            previous_start = date(previous_month_end.year, ((previous_month_end.month - 1) // 3) * 3 + 1, 1)
    elif grain == "year":
        current_start = date(today.year, 1, 1)
        previous_start = date(today.year - 1, 1, 1)
        previous_end = current_start
    else:
        raise ValueError("Comparison grain must be month, quarter, or year.")

    elapsed = (today - current_start).days + 1
    previous_period_days = (previous_end - previous_start).days
    if elapsed > previous_period_days:
        raise ValueError("An equal-length prior-period comparison is unavailable for this date.")
    return {
        "current_to_date": PeriodWindow(current_start, today + timedelta(days=1)),
        "previous_aligned": PeriodWindow(previous_start, previous_start + timedelta(days=elapsed)),
    }


def calculate_change(current: Any, previous: Any) -> ChangeMetrics:
    """Calculate an absolute and percentage change; undefined percentages stay null."""
    try:
        new_value = Decimal(str(current))
        old_value = Decimal(str(previous))
        if not new_value.is_finite() or not old_value.is_finite():
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        return ChangeMetrics(absolute_difference=None, percentage_change=None,
                             note="Change is unavailable because a value is missing or non-numeric.")
    difference = new_value - old_value
    if old_value == 0:
        return ChangeMetrics(absolute_difference=difference, percentage_change=None,
                             note="Percentage change is undefined because the prior value is zero.")
    if old_value < 0:
        return ChangeMetrics(absolute_difference=difference, percentage_change=None,
                             note="Percentage change is undefined for a negative prior value.")
    return ChangeMetrics(absolute_difference=difference, percentage_change=(difference / old_value) * 100)


def percentage_point_change(
    current_rate: Any, previous_rate: Any, *, values_are_percent: bool,
) -> Decimal | None:
    """Return a percentage-point difference with the input rate unit stated explicitly."""
    try:
        current = Decimal(str(current_rate))
        previous = Decimal(str(previous_rate))
        if not current.is_finite() or not previous.is_finite():
            return None
        return (current - previous) if values_are_percent else (current - previous) * 100
    except (InvalidOperation, TypeError, ValueError):
        return None


def rank_rows(
    rows: list[list[Any]], metric_index: int, *, tie_breaker_indexes: tuple[int, ...] = (),
    descending: bool = True,
) -> list[list[Any]]:
    """Sort returned rows deterministically, with NULL metrics always last.

    Tie-breaker columns are ascending regardless of metric direction. This helper is
    for result analysis/display only; it does not imply the returned set is complete.
    """
    indexes = (metric_index, *tie_breaker_indexes)
    if any(index < 0 or any(index >= len(row) for row in rows) for index in indexes):
        raise IndexError("Ranking column index is outside the result rows.")

    def compare_value(left: Any, right: Any) -> int:
        left_key = _sort_value(left)
        right_key = _sort_value(right)
        return (left_key > right_key) - (left_key < right_key)

    def compare(left: list[Any], right: list[Any]) -> int:
        a, b = left[metric_index], right[metric_index]
        if a is None or b is None:
            if a is None and b is not None:
                return 1
            if b is None and a is not None:
                return -1
        else:
            result = compare_value(a, b)
            if result:
                return -result if descending else result
        for index in tie_breaker_indexes:
            result = compare_value(left[index], right[index])
            if result:
                return result
        return 0

    return sorted(rows, key=cmp_to_key(compare))


def _sort_value(value: Any) -> tuple[int, Any]:
    if isinstance(value, bool):
        return (2, str(value).casefold())
    try:
        number = Decimal(str(value))
        if number.is_finite():
            return (0, number)
    except (InvalidOperation, TypeError, ValueError):
        pass
    return (1, str(value).casefold())


def build_analytical_plan(question: str, schema_context: str, as_of: date | None = None) -> AnalyticalPlan:
    """Build a prompt-only plan from question signals and already verified schema text."""
    table_pattern = re.compile(r'^Table "([^"\n]+)"$', re.MULTILINE)
    tables = table_pattern.findall(schema_context)
    date_columns: list[str] = []
    current_table = None
    for line in schema_context.splitlines():
        table_match = table_pattern.match(line)
        if table_match:
            current_table = table_match.group(1)
            continue
        column_match = re.match(r'^\s+Column "([^"\n]+)": "([^"\n]+)"', line)
        if current_table and column_match and re.search(r"date|time", column_match.group(2), re.IGNORECASE):
            date_columns.append(f"{current_table}.{column_match.group(1)}")

    intent = classify_analytical_intent(question)
    normalized = question.casefold()
    grain = _time_grain(normalized)
    windows: dict[str, dict[str, str]] = {}
    comparison_grain, comparison_baseline = _comparison_request(normalized, grain)
    caveats = ["Do not add missing periods or assume a fiscal calendar.",
               "Use only verified schema objects and configured metric definitions.",
               "Do not invent customer segments, cutoffs, or statistical significance."]
    if comparison_grain:
        if not date_columns:
            caveats.append("No discovered date/time column is available for a period comparison.")
        else:
            try:
                period_windows = comparison_period_windows(
                    comparison_grain, as_of or date.today(), baseline=comparison_baseline,
                )
                windows = {name: window.as_dict() for name, window in period_windows.items()}
            except ValueError as exc:
                caveats.append(str(exc))
    grain_guidance = None
    retail_verified = "Semantic profile: verified retail." in schema_context
    if retail_verified and any(table.rsplit(".", 1)[-1] == "orders" for table in tables) and any(
        table.rsplit(".", 1)[-1] == "payments" for table in tables
    ):
        grain_guidance = (
            "Orders and payments are different grains. Keep their measures in separate aggregates before combining; "
            "never join raw payment rows to order rows and then count or sum order-level measures."
        )
    metrics = [term for term in ("revenue", "sales", "orders", "units sold", "average", "median", "count")
               if re.search(rf"\b{re.escape(term)}\b", normalized)]
    dimensions = re.findall(r"\b(?:by|per|for each)\s+([a-z][a-z -]{1,35}?)(?=\s+(?:for|during|in|over|with|and|versus|vs)\b|[,?.]|$)", normalized)
    return AnalyticalPlan(
        objective=question,
        intent=intent,
        requested_measures=list(dict.fromkeys(metrics)),
        requested_dimensions=list(dict.fromkeys(item.strip() for item in dimensions)),
        time_grain=grain,
        verified_tables=tables,
        available_date_columns=sorted(set(date_columns)),
        comparison_windows=windows,
        assumptions_to_avoid=caveats,
        grain_guidance=grain_guidance,
    )


def _time_grain(question: str) -> str | None:
    normalized = _normalized_phrase(question)
    for grain, phrases in (("day", ("daily", "by day", "per day")),
                           ("week", ("weekly", "by week", "per week")),
                           ("month", ("monthly", "by month", "per month")),
                           ("quarter", ("quarterly", "by quarter", "per quarter")),
                           ("year", ("yearly", "annually", "by year", "per year"))):
        if any(_contains_phrase(normalized, phrase) for phrase in phrases):
            return grain
    return None


def _comparison_request(
    question: str, time_grain: str | None,
) -> tuple[str | None, Literal["previous_period", "year_over_year", "previous_completed_period"]]:
    normalized = _normalized_phrase(question)
    comparison_words = ("compare", "versus", " vs ", "change", "growth", "compared", "difference")
    if not any(_contains_phrase(normalized, word.strip()) for word in comparison_words):
        return None, "previous_period"
    if any(_contains_phrase(normalized, phrase) for phrase in (
        "previous full month", "last full month", "month before it", "month before that",
    )):
        return "month", "previous_completed_period"
    if any(_contains_phrase(normalized, phrase) for phrase in (
        "previous full quarter", "last full quarter", "quarter before it", "quarter before that",
    )):
        return "quarter", "previous_completed_period"
    if any(_contains_phrase(normalized, phrase) for phrase in (
        "previous full year", "last full year", "year before it", "year before that",
    )):
        return "year", "previous_completed_period"
    if any(_contains_phrase(normalized, phrase) for phrase in ("year over year", "yoy", "last year", "previous year")):
        return time_grain or "year", "year_over_year"
    for grain, phrases in (("month", ("month over month", "mom", "this month", "current month")),
                           ("quarter", ("quarter over quarter", "qoq", "this quarter", "current quarter")),
                           ("year", ("this year", "current year"))):
        if any(_contains_phrase(normalized, phrase) for phrase in phrases):
            return grain, "previous_period"
    return None, "previous_period"


def _completed_period_windows(grain: str, today: date) -> dict[str, PeriodWindow]:
    if grain == "month":
        latest_end = today.replace(day=1)
        latest_start = (latest_end - timedelta(days=1)).replace(day=1)
        previous_end = latest_start
        previous_start = (previous_end - timedelta(days=1)).replace(day=1)
    elif grain == "quarter":
        current_start = date(today.year, ((today.month - 1) // 3) * 3 + 1, 1)
        prior_month_end = current_start - timedelta(days=1)
        latest_start = date(prior_month_end.year, ((prior_month_end.month - 1) // 3) * 3 + 1, 1)
        latest_end = current_start
        earlier_month_end = latest_start - timedelta(days=1)
        previous_start = date(earlier_month_end.year, ((earlier_month_end.month - 1) // 3) * 3 + 1, 1)
        previous_end = latest_start
    elif grain == "year":
        latest_end = date(today.year, 1, 1)
        latest_start = date(today.year - 1, 1, 1)
        previous_end = latest_start
        previous_start = date(today.year - 2, 1, 1)
    else:
        raise ValueError("Completed comparison grain must be month, quarter, or year.")
    return {
        "latest_completed": PeriodWindow(latest_start, latest_end),
        "previous_completed": PeriodWindow(previous_start, previous_end),
    }


def _normalized_phrase(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _contains_phrase(normalized: str, phrase: str) -> bool:
    return f"{_normalized_phrase(phrase)}" in f" {normalized} "


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _column_period_and_measure(name: str) -> tuple[str, str] | None:
    normalized = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    match = re.match(r"^(current|this_period|current_period|previous|prior|last_period)_(.+)$", normalized)
    if not match:
        return None
    period = "current" if match.group(1) in {"current", "this_period", "current_period"} else "previous"
    return period, match.group(2)


def result_evidence(
    columns: list[str], rows: list[list[Any]], truncated: bool, *, trend_requested: bool = False,
    preferred_measures: list[str] | None = None,
) -> dict[str, Any]:
    """Summarize all returned values deterministically for grounded synthesis."""
    numeric: dict[str, dict[str, Any]] = {}
    for index, name in enumerate(columns):
        if name.casefold().endswith("_id") or name.casefold() == "id":
            continue
        values: list[Decimal] = []
        for row in rows:
            if index >= len(row) or row[index] is None or isinstance(row[index], bool):
                continue
            try:
                value = Decimal(str(row[index]))
                if value.is_finite():
                    values.append(value)
            except (InvalidOperation, TypeError, ValueError):
                continue
        if values:
            numeric[name] = {
                "non_null_values": len(values), "minimum": min(values), "maximum": max(values),
                "sum_of_returned_rows": sum(values, Decimal(0)),
                "mean_of_returned_rows": sum(values, Decimal(0)) / len(values),
            }
    temporal_observations = 0
    time_series_fact: dict[str, Any] | None = None
    trend_limitation: str | None = None
    if trend_requested and rows:
        date_indexes = range(len(columns))
        metric_indexes = [index for index, name in enumerate(columns)
                          if not name.casefold().endswith("_id") and name.casefold() != "id"
                          and any(index < len(row) and _is_finite_number(row[index]) for row in rows)]
        if preferred_measures:
            scores = {index: max(_measure_match_score(columns[index], hint) for hint in preferred_measures)
                      for index in metric_indexes}
            best_score = max(scores.values(), default=0)
            winners = [index for index, score in scores.items() if score == best_score and score > 0]
            metric_indexes = winners if len(winners) == 1 else []
        elif len(metric_indexes) != 1:
            metric_indexes = []
        trend_limitation = (
            "No numeric measure can be paired with the returned time periods."
            if not metric_indexes else "A single time series could not be isolated from the returned columns."
        )
        for date_index in date_indexes:
            parsed_dates = [_parse_date(row[date_index]) for row in rows if date_index < len(row)]
            if len(parsed_dates) != len(rows) or not any(parsed_dates):
                continue
            if not metric_indexes:
                break
            for metric_index in metric_indexes:
                pairs = [(_parse_date(row[date_index]), row[metric_index]) for row in rows
                         if date_index < len(row) and metric_index < len(row)
                         and _parse_date(row[date_index]) is not None
                         and _is_finite_number(row[metric_index])]
                dates = [day for day, _ in pairs]
                # Repeated dates usually indicate multiple series or a different grain. Do
                # not collapse them without an explicit aggregation rule.
                if len(pairs) != len(rows):
                    trend_limitation = "Some time periods have no numeric observation, so a continuous trend cannot be assessed."
                    continue
                if len(set(dates)) != len(dates):
                    trend_limitation = "Multiple returned rows share a time period, so one trend series cannot be isolated."
                    continue
                pairs.sort(key=lambda item: item[0])
                temporal_observations = len(pairs)
                trend_limitation = (
                    f"Only {temporal_observations} distinct time observations were returned; at least three are needed to assess a trend."
                    if temporal_observations < 3 else None
                )
                if pairs:
                    change = calculate_change(pairs[-1][1], pairs[0][1])
                    time_series_fact = {
                        "date_column": columns[date_index], "measure_column": columns[metric_index],
                        "observation_count": temporal_observations,
                        "first_observation": {"date": pairs[0][0], "value": pairs[0][1]},
                        "last_observation": {"date": pairs[-1][0], "value": pairs[-1][1]},
                        "first_to_last_absolute_change": change.absolute_difference,
                        "first_to_last_percentage_change": change.percentage_change,
                        "note": "Descriptive first-to-last change only; not a significance test or causal claim.",
                    }
                break
            if time_series_fact:
                break
    trend_caveat = None
    if trend_requested:
        trend_caveat = trend_limitation or "A direction across returned observations is descriptive, not statistical significance."
    periods: dict[str, dict[str, int]] = {"current": {}, "previous": {}}
    for index, name in enumerate(columns):
        period_measure = _column_period_and_measure(name)
        if period_measure:
            period, measure = period_measure
            periods[period][measure] = index
    comparison_facts: list[dict[str, Any]] = []
    for measure in sorted(periods["current"].keys() & periods["previous"].keys()):
        current_index = periods["current"][measure]
        previous_index = periods["previous"][measure]
        rate_measure = any(token in measure for token in ("rate", "percent", "percentage", "share", "contribution"))
        for row in rows:
            if current_index >= len(row) or previous_index >= len(row):
                continue
            if rate_measure:
                try:
                    rate_difference = Decimal(str(row[current_index])) - Decimal(str(row[previous_index]))
                    if not rate_difference.is_finite():
                        rate_difference = None
                except (InvalidOperation, TypeError, ValueError):
                    rate_difference = None
                comparison_facts.append({
                    "measure": measure, "type": "rate_difference_in_returned_units",
                    "value": rate_difference,
                })
            else:
                change = calculate_change(row[current_index], row[previous_index])
                comparison_facts.append({
                    "measure": measure, "absolute_difference": change.absolute_difference,
                    "percentage_change": change.percentage_change, "note": change.note,
                })
    return {
        "rows_returned": len(rows), "result_truncated": truncated,
        "numeric_column_facts": numeric,
        "derived_comparison_facts": comparison_facts,
        "distinct_time_observations": temporal_observations if trend_requested else None,
        "time_series_fact": time_series_fact,
        "trend_limitation": trend_limitation,
        "trend_observation_caveat": trend_caveat,
    }


def _is_finite_number(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        return Decimal(str(value)).is_finite()
    except (InvalidOperation, TypeError, ValueError):
        return False


def _measure_match_score(column: str, measure: str) -> int:
    column_tokens = set(_normalized_phrase(column).split())
    measure_tokens = {_singular(token) for token in _normalized_phrase(measure).split()}
    normalized_columns = {_singular(token) for token in column_tokens}
    if not measure_tokens:
        return 0
    return len(measure_tokens & normalized_columns) * 2 + int(measure_tokens <= normalized_columns)


def _singular(token: str) -> str:
    return token[:-1] if len(token) > 3 and token.endswith("s") else token
