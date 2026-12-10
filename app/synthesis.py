"""Stage 8: plain-English answer synthesis grounded in the executed result."""
import json

from app.analytical_reasoning import AnalyticalPlan, result_evidence
from app.llm import LLM

SYSTEM = ("You summarize an executed read-only analytics result for a non-technical business user in 1-3 concise sentences. "
          "Use only the supplied question, column labels, and returned row values. Never infer causes, trends, totals "
          "outside the returned rows, or business meaning not stated by a column label. Preserve units and labels as "
          "returned; when a label is unclear, say what the column is called instead of guessing. If results are "
          "truncated, describe only the returned subset and explicitly say it is partial. Do not repeat the whole table "
          "or mention SQL. Deterministic numeric facts are calculated from all returned rows; label sums/means as "
          "returned-row summaries, and do not extrapolate beyond them. A trend requires at least three time-ordered "
          "observations; do not claim statistical significance, causation, or a business cause.")


def synthesize(
    llm: LLM, question: str, columns: list[str], rows: list[list], truncated: bool,
    analytical_plan: AnalyticalPlan | None = None,
) -> str:
    if not rows:
        return ("No matching records were found for that request."
                + (" The result may be incomplete because it reached the row limit." if truncated else ""))
    preview = rows[:20]
    labeled_rows = [dict(zip(columns, row)) for row in preview]
    trend_requested = analytical_plan is not None and (
        analytical_plan.intent.primary == "trend" or "trend" in analytical_plan.intent.signals
    )
    evidence = result_evidence(
        columns, rows, truncated, trend_requested=trend_requested,
        preferred_measures=analytical_plan.requested_measures if analytical_plan else None,
    )
    if trend_requested and (evidence["distinct_time_observations"] or 0) < 3:
        limitation = evidence["trend_limitation"] or "Too few dated observations were returned to assess a trend."
        if limitation.startswith("No numeric measure"):
            return "The result does not include a numeric measure paired with its time periods, so a trend cannot be assessed."
        if limitation.startswith("A single time series"):
            return "The returned result has multiple possible numeric series. Specify which measure to assess as a trend."
        if limitation.startswith("Multiple returned rows"):
            return "The returned result has multiple values for some time periods, so it cannot be summarized as one trend."
        return f"The returned data is insufficient to assess a trend: {limitation}"
    try:
        payload = {
            "question": question,
            "columns": columns,
            "rows_returned": len(rows),
            "truncated_at_row_limit": truncated,
            "rows_for_summary": labeled_rows,
            "deterministic_evidence_from_all_returned_rows": evidence,
        }
        if analytical_plan is not None:
            payload["analytical_intent"] = analytical_plan.intent.model_dump()
            payload["analysis_caveats"] = analytical_plan.assumptions_to_avoid
            if analytical_plan.comparison_windows:
                payload["comparison_windows"] = analytical_plan.comparison_windows
            if trend_requested and (evidence["distinct_time_observations"] or 0) < 3:
                payload["analysis_caveats"] = [
                    *analytical_plan.assumptions_to_avoid,
                    "Too few distinct time observations to support a trend claim.",
                ]
        text = llm.complete_text(
            SYSTEM,
            "Executed result and deterministic evidence (JSON):\n" + json.dumps(
                payload, ensure_ascii=False, default=str),
        )
        if text:
            if truncated and "partial" not in text.lower() and "truncat" not in text.lower():
                text += " This is a partial result because the row limit was reached."
            return text
    except Exception:
        pass
    return f"Found {len(rows)} row(s)." + (" Results were truncated to the row limit." if truncated else "")
