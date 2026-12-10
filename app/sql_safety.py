"""Stage 3 safety rails: SELECT-only validation + row-limit enforcement.
The database-level read-only role is the real guarantee; this is defence in depth."""
import re

from app.config import settings

FORBIDDEN = {
    "insert", "update", "delete", "drop", "alter", "truncate", "create", "grant", "revoke", "copy",
    "merge", "call", "execute", "do", "vacuum", "reindex", "cluster", "comment", "lock", "listen",
    "notify", "set", "reset", "refresh", "into",
}
FORBIDDEN_FUNCS = ("pg_sleep", "pg_read_file", "pg_ls_dir", "lo_import", "lo_export", "dblink",
                   "pg_terminate_backend", "pg_cancel_backend", "set_config", "pg_read_binary_file",
                   # SELECT can still mutate sequences or acquire session-level locks.
                   "nextval", "setval", "pg_advisory_lock", "pg_try_advisory_lock",
                   "pg_advisory_xact_lock", "pg_try_advisory_xact_lock", "pg_advisory_unlock",
                   "pg_advisory_unlock_all")


class UnsafeSQLError(ValueError):
    pass


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def _mask_literals(sql: str) -> str:
    """Blank out quoted strings/identifiers so keywords inside literals don't trigger false positives."""
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return re.sub(r'"(?:[^"]|"")*"', '""', sql)


def validate_select_only(sql: str) -> str:
    cleaned = _strip_comments(sql).strip().rstrip(";").strip()
    if not cleaned:
        raise UnsafeSQLError("Empty SQL statement.")
    masked = _mask_literals(cleaned)
    if ";" in masked:
        raise UnsafeSQLError("Multiple statements are not allowed.")
    first = re.match(r"\s*([a-zA-Z]+)", masked)
    if not first or first.group(1).lower() not in ("select", "with"):
        raise UnsafeSQLError("Only SELECT queries are allowed.")
    words = set(re.findall(r"[a-zA-Z_]+", masked.lower()))
    bad = words & FORBIDDEN
    if bad:
        raise UnsafeSQLError(f"Forbidden keyword(s): {', '.join(sorted(bad))}")
    if re.search(r"\bfor\s+(?:no\s+key\s+)?(?:update|share|key\s+share)\b", masked, re.I):
        raise UnsafeSQLError("Row-locking SELECT queries are not allowed.")
    lowered = masked.lower()
    # Preserve quoted identifiers for this narrow check: PostgreSQL permits calling
    # built-ins as `"nextval"(...)`, while `_mask_literals` intentionally removes
    # quoted identifiers from keyword scanning to avoid false positives.
    function_sql = re.sub(r"'(?:[^']|'')*'", "''", _strip_comments(cleaned)).lower()
    for fn in FORBIDDEN_FUNCS:
        quoted_or_unquoted_call = re.search(rf'(?<![a-z0-9_$])"?{re.escape(fn)}"?\s*\(', function_sql)
        if fn in lowered or quoted_or_unquoted_call:
            raise UnsafeSQLError(f"Forbidden function: {fn}")
    return cleaned


def enforce_limit(sql: str, max_rows: int | None = None) -> str:
    max_rows = max_rows or settings.max_rows
    m = re.search(r"\blimit\s+(\d+)\s*(?:offset\s+\d+\s*)?$", sql, re.I)
    if m:
        if int(m.group(1)) <= max_rows:
            return sql
    return f"SELECT * FROM (\n{sql}\n) AS _limited LIMIT {max_rows}"


def prepare(sql: str, max_rows: int | None = None) -> str:
    return enforce_limit(validate_select_only(sql), max_rows)
