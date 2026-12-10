"""Read-only PostgreSQL structural introspection and an explicit in-process cache."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Callable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import inspect
from sqlalchemy.engine import Engine


logger = logging.getLogger(__name__)

SYSTEM_SCHEMAS = {"pg_catalog", "information_schema"}


def _is_system_schema(name: str) -> bool:
    return name in SYSTEM_SCHEMAS or name.startswith("pg_")


class ColumnMetadata(BaseModel):
    name: str
    data_type: str
    nullable: bool
    description: str | None = None


class ForeignKeyMetadata(BaseModel):
    columns: list[str]
    referred_schema: str
    referred_table: str
    referred_columns: list[str]
    name: str | None = None


class IndexMetadata(BaseModel):
    name: str
    columns: list[str] = Field(default_factory=list)
    unique: bool = False


class TableMetadata(BaseModel):
    schema_name: str = Field(validation_alias="schema", serialization_alias="schema")
    name: str
    columns: list[ColumnMetadata]
    description: str | None = None
    primary_key: list[str] = Field(default_factory=list)
    foreign_keys: list[ForeignKeyMetadata] = Field(default_factory=list)
    unique_constraints: list[list[str]] = Field(default_factory=list)
    indexes: list[IndexMetadata] = Field(default_factory=list)

    model_config = ConfigDict(populate_by_name=True)

    @property
    def qualified_name(self) -> str:
        return f"{self.schema_name}.{self.name}"


class SchemaMetadata(BaseModel):
    discovered_at: datetime
    schemas: list[str]
    tables: list[TableMetadata]
    warnings: list[str] = Field(default_factory=list)

    model_config = ConfigDict(frozen=True)

    def table_map(self) -> dict[str, TableMetadata]:
        return {table.qualified_name: table for table in self.tables}


class SchemaSnapshot(BaseModel):
    metadata: SchemaMetadata
    verified_at: datetime
    is_fresh: bool = True
    warning: str | None = None


class SchemaIntrospectionError(RuntimeError):
    """Sanitized failure; database URLs and driver error text are intentionally omitted."""


def _csv_items(value: str | tuple[str, ...] | list[str]) -> set[str]:
    if isinstance(value, str):
        values = value.split(",")
    else:
        values = value
    return {item.strip() for item in values if item and item.strip()}


class PostgresSchemaIntrospector:
    """Uses SQLAlchemy's PostgreSQL inspector only; it never selects table data."""

    def __init__(
        self,
        engine: Engine,
        *,
        include_schemas: str | tuple[str, ...] | list[str] = "public",
        exclude_schemas: str | tuple[str, ...] | list[str] = "pg_catalog,information_schema",
        exclude_tables: str | tuple[str, ...] | list[str] = "alembic_version,conversations,conversation_messages,chat_requests,saved_items",
    ):
        if engine.dialect.name != "postgresql":
            raise SchemaIntrospectionError("Schema discovery requires a PostgreSQL connection.")
        self.engine = engine
        self.include_schemas = _csv_items(include_schemas)
        self.exclude_schemas = SYSTEM_SCHEMAS | _csv_items(exclude_schemas)
        self.exclude_tables = _csv_items(exclude_tables)

    def discover(self) -> SchemaMetadata:
        warnings: list[str] = []
        inspector = inspect(self.engine)
        try:
            available_schemas = sorted(set(inspector.get_schema_names()))
        except Exception as exc:
            logger.warning("Schema names unavailable (error_type=%s)", type(exc).__name__)
            raise SchemaIntrospectionError("Unable to inspect database schemas. Check database connectivity and permissions.") from exc

        if "*" in self.include_schemas:
            schemas = [name for name in available_schemas
                       if name not in self.exclude_schemas and not _is_system_schema(name)]
        else:
            schemas = [name for name in available_schemas
                       if name in self.include_schemas and name not in self.exclude_schemas
                       and not _is_system_schema(name)]

        tables: list[TableMetadata] = []
        discovered_schemas: list[str] = []
        for schema in schemas:
            try:
                names = sorted(inspector.get_table_names(schema=schema))
            except Exception as exc:
                logger.warning("Schema tables unavailable (schema=%s, error_type=%s)", schema, type(exc).__name__)
                warnings.append(f"Could not inspect schema {schema}; verify read access.")
                continue
            discovered_schemas.append(schema)
            for name in names:
                if name in self.exclude_tables or f"{schema}.{name}" in self.exclude_tables:
                    continue
                try:
                    table = self._inspect_table(inspector, schema, name, warnings)
                except Exception as exc:
                    logger.warning("Table columns unavailable (table=%s.%s, error_type=%s)",
                                   schema, name, type(exc).__name__)
                    warnings.append(f"Could not inspect columns for {schema}.{name}; the table was omitted.")
                    continue
                tables.append(table)

        if schemas and not discovered_schemas and warnings:
            raise SchemaIntrospectionError("No configured schema could be inspected. Check read permissions.")
        tables.sort(key=lambda item: item.qualified_name)
        return SchemaMetadata(
            discovered_at=datetime.now(timezone.utc),
            schemas=discovered_schemas,
            tables=tables,
            warnings=warnings,
        )

    @staticmethod
    def _inspect_table(inspector, schema: str, name: str, warnings: list[str]) -> TableMetadata:
        raw_columns = inspector.get_columns(name, schema=schema)
        columns = [ColumnMetadata(name=col["name"], data_type=str(col["type"]), nullable=bool(col.get("nullable", True)),
                                  description=col.get("comment"))
                   for col in raw_columns]
        try:
            table_description = (inspector.get_table_comment(name, schema=schema) or {}).get("text")
        except Exception as exc:
            table_description = None
            warnings.append(f"Table description could not be inspected for {schema}.{name} ({type(exc).__name__}).")
        try:
            primary = inspector.get_pk_constraint(name, schema=schema) or {}
        except Exception as exc:
            primary = {}
            warnings.append(f"Primary key could not be inspected for {schema}.{name} ({type(exc).__name__}).")
        foreign_keys: list[ForeignKeyMetadata] = []
        try:
            raw_foreign_keys = inspector.get_foreign_keys(name, schema=schema) or []
        except Exception as exc:
            raw_foreign_keys = []
            warnings.append(f"Foreign keys could not be inspected for {schema}.{name} ({type(exc).__name__}).")
        for item in raw_foreign_keys:
            referred_schema = item.get("referred_schema") or schema
            constrained = item.get("constrained_columns") or []
            referred = item.get("referred_columns") or []
            if not constrained or not referred:
                warnings.append(f"An incomplete foreign-key definition on {schema}.{name} was omitted.")
                continue
            foreign_keys.append(ForeignKeyMetadata(
                columns=list(constrained), referred_schema=referred_schema,
                referred_table=item["referred_table"], referred_columns=list(referred), name=item.get("name"),
            ))

        unique_constraints: list[list[str]] = []
        indexes: list[IndexMetadata] = []
        try:
            unique_constraints = sorted(
                [list(item.get("column_names") or []) for item in inspector.get_unique_constraints(name, schema=schema)
                 if item.get("column_names")],
            )
        except Exception as exc:
            warnings.append(f"Unique constraints could not be inspected for {schema}.{name} ({type(exc).__name__}).")
        try:
            indexes = [IndexMetadata(name=item["name"], columns=list(item.get("column_names") or []),
                                     unique=bool(item.get("unique", False)))
                       for item in inspector.get_indexes(name, schema=schema) if item.get("name")]
            indexes.sort(key=lambda item: item.name)
        except Exception as exc:
            warnings.append(f"Indexes could not be inspected for {schema}.{name} ({type(exc).__name__}).")

        return TableMetadata(
            schema_name=schema, name=name, columns=columns, description=table_description,
            primary_key=list(primary.get("constrained_columns") or []),
            foreign_keys=sorted(foreign_keys, key=lambda item: (item.referred_schema, item.referred_table, item.columns)),
            unique_constraints=unique_constraints, indexes=indexes,
        )


class SchemaCache:
    """Thread-safe per-process cache; failed refreshes return explicitly marked stale data."""

    def __init__(self, loader: Callable[[], SchemaMetadata], ttl_seconds: int = 300):
        self.loader = loader
        self.ttl_seconds = max(0, ttl_seconds)
        self._snapshot: SchemaSnapshot | None = None
        self._loaded_at_monotonic: float | None = None
        self._lock = threading.Lock()

    def get(self, force_refresh: bool = False) -> SchemaSnapshot:
        with self._lock:
            now = time.monotonic()
            if (not force_refresh and self._snapshot is not None and self._loaded_at_monotonic is not None
                    and now - self._loaded_at_monotonic < self.ttl_seconds):
                return self._snapshot
            try:
                metadata = self.loader()
            except Exception as exc:
                logger.warning("Schema refresh failed (error_type=%s)", type(exc).__name__)
                if self._snapshot is not None:
                    self._snapshot = self._snapshot.model_copy(update={
                        "is_fresh": False,
                        "warning": "Schema refresh failed; cached metadata is stale and has not been re-verified.",
                    })
                    return self._snapshot
                raise SchemaIntrospectionError(
                    "Unable to discover database schema metadata. Check database connectivity and read permissions."
                ) from exc
            self._snapshot = SchemaSnapshot(metadata=metadata, verified_at=datetime.now(timezone.utc))
            self._loaded_at_monotonic = time.monotonic()
            return self._snapshot
