"""Stage 3: dialect-specific SQL generation with EXPLAIN-based self-repair."""
from datetime import date

from app.config import settings
from app.executor import Executor
from app.llm import LLM
from app.schemas import SQLResponse
from app.semantic_layer import BUSINESS_RULES, SCHEMA_DESCRIPTION
from app.sql_safety import UnsafeSQLError, prepare

SYSTEM = f"""You are an expert PostgreSQL analyst. Convert the fully specified business request into ONE
read-only PostgreSQL SELECT query.

{SCHEMA_DESCRIPTION}
{BUSINESS_RULES}

Rules:
- Output a single SELECT (CTEs allowed). Never modify data. No semicolons-separated statements.
- Use only the tables and columns listed above. Use explicit JOINs and table aliases.
- Give result columns readable aliases (e.g. total_revenue, customer_name).
- Add ORDER BY and LIMIT for ranking questions.
Respond with ONLY JSON: {{"sql": "<query>", "explanation": "<one sentence on what the query does>"}}
"""


class SQLGenerator:
    def __init__(self, llm: LLM, executor: Executor):
        self.llm = llm
        self.executor = executor

    def generate(self, resolved_question: str) -> tuple[str, str]:
        """Return (validated_sql, explanation). Raises RuntimeError if no valid query could be produced."""
        user = f"Today's date: {date.today().isoformat()}\nRequest: {resolved_question}"
        resp = SQLResponse.model_validate(self.llm.complete_json(SYSTEM, user))
        last_error = ""
        for attempt in range(settings.max_sql_repair_attempts + 1):
            try:
                sql = prepare(resp.sql)
                self.executor.explain(sql)
                return sql, resp.explanation
            except UnsafeSQLError as e:
                raise RuntimeError(f"Generated query rejected by safety validator: {e}") from e
            except Exception as e:  # EXPLAIN failed: syntax / unknown column etc.
                last_error = str(getattr(e, "orig", e))
                if attempt >= settings.max_sql_repair_attempts:
                    break
                repair = (f"{user}\n\nYour previous query failed PostgreSQL validation.\n"
                          f"Query:\n{resp.sql}\nError:\n{last_error}\nReturn a corrected query.")
                resp = SQLResponse.model_validate(self.llm.complete_json(SYSTEM, repair))
        raise RuntimeError(f"Could not produce a valid query: {last_error}")
