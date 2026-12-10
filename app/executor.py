"""Execution against PostgreSQL over the restricted read-only role."""
from typing import Protocol

from sqlalchemy import create_engine, text

from app.config import settings
from app.database_config import validate_postgresql_url


class Executor(Protocol):
    def explain(self, sql: str) -> None: ...
    def run(self, sql: str) -> tuple[list[str], list[list]]: ...


class PostgresExecutor:
    def __init__(self, url: str | None = None):
        target = url or settings.readonly_database_url
        validate_postgresql_url(target)
        self.engine = create_engine(
            target,
            pool_pre_ping=True,
            connect_args={"options": f"-c statement_timeout={settings.statement_timeout_ms} "
                                     f"-c default_transaction_read_only=on"},
        )

    def explain(self, sql: str) -> None:
        """Dry run: verifies syntax and column existence without scanning data."""
        with self.engine.connect() as conn:
            conn.exec_driver_sql("EXPLAIN " + sql)

    def run(self, sql: str) -> tuple[list[str], list[list]]:
        with self.engine.connect() as conn:
            result = conn.execute(text(sql))
            cols = list(result.keys())
            rows = [[_jsonable(v) for v in r] for r in result.fetchall()]
        return cols, rows


def _jsonable(v):
    from datetime import date, datetime
    from decimal import Decimal
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v
