"""Stage 8: plain-English answer synthesis."""
from app.llm import LLM

SYSTEM = ("You summarize SQL query results for a non-technical business user in 1-3 concise sentences. "
          "Use only the data provided; never invent numbers. Mention key figures. Do not mention SQL.")


def synthesize(llm: LLM, question: str, columns: list[str], rows: list[list], truncated: bool) -> str:
    if not rows:
        return "No matching records were found for that request."
    preview = rows[:20]
    try:
        text = llm.complete_text(
            SYSTEM,
            f"Question: {question}\nColumns: {columns}\nRows (up to 20 of {len(rows)}): {preview}",
        )
        if text:
            return text + (" (Results truncated to the row limit.)" if truncated else "")
    except Exception:
        pass
    return f"Found {len(rows)} row(s)." + (" Results were truncated to the row limit." if truncated else "")
