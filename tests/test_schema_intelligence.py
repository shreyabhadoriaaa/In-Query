"""Schema discovery and retrieval tests use fake SQLAlchemy inspection data only."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.database_config import DatabaseConfigurationError, validate_postgresql_url
from app.schema_context import SchemaConfigurationError, SchemaContextService, build_schema_context
from app.schema_introspection import (
    PostgresSchemaIntrospector, SchemaCache, SchemaIntrospectionError, SchemaSnapshot,
)


class FakeEngine:
    dialect = SimpleNamespace(name="postgresql")


class FakeInspector:
    def __init__(self):
        self.column_calls = []
        self.schema_calls = 0

    def get_schema_names(self):
        self.schema_calls += 1
        return ["analytics", "information_schema", "private", "public", "pg_catalog", "pg_toast"]

    def get_table_names(self, schema):
        if schema == "private":
            raise PermissionError("password=must-not-escape")
        if schema == "analytics":
            return ["events"]
        return ["alembic_version", "conversations", "customers", "orders", "payments", "products"]

    def get_columns(self, table, schema):
        self.column_calls.append((schema, table))
        definitions = {
            "customers": [("customer_id", "INTEGER", False), ("full_name", "TEXT", False), ("city", "TEXT", True), ("created_at", "TIMESTAMP", False)],
            "products": [("product_id", "INTEGER", False), ("product_name", "TEXT", False), ("category", "TEXT", False), ("unit_price", "NUMERIC", False), ("stock_qty", "INTEGER", False)],
            "orders": [("order_id", "INTEGER", False), ("customer_id", "INTEGER", False), ("product_id", "INTEGER", False), ("quantity", "INTEGER", False), ("order_date", "TIMESTAMP", False), ("status", "TEXT", False)],
            "payments": [("payment_id", "INTEGER", False), ("order_id", "INTEGER", False), ("amount", "NUMERIC", False), ("payment_method", "TEXT", False), ("payment_status", "TEXT", False), ("paid_at", "TIMESTAMP", True)],
            "events": [("event_id", "UUID", False)],
        }
        return [{"name": name, "type": kind, "nullable": nullable,
                 "comment": "Buyer location city" if name == "city" else None}
                for name, kind, nullable in definitions.get(table, [])]

    def get_table_comment(self, table, schema):
        return {"text": "Event records from the analytics stream."} if table == "events" else {"text": None}

    def get_pk_constraint(self, table, schema):
        pk = {"customers": ["customer_id"], "products": ["product_id"], "orders": ["order_id"], "payments": ["payment_id"]}
        return {"constrained_columns": pk.get(table, [])}

    def get_foreign_keys(self, table, schema):
        fks = {
            "orders": [
                {"name": "fk_orders_customer", "constrained_columns": ["customer_id"], "referred_schema": "public", "referred_table": "customers", "referred_columns": ["customer_id"]},
                {"name": "fk_orders_product", "constrained_columns": ["product_id"], "referred_schema": "public", "referred_table": "products", "referred_columns": ["product_id"]},
            ],
            "payments": [{"name": "fk_payments_order", "constrained_columns": ["order_id"], "referred_schema": "public", "referred_table": "orders", "referred_columns": ["order_id"]}],
        }
        return fks.get(table, [])

    def get_unique_constraints(self, table, schema):
        return [{"name": "uq_customers_name", "column_names": ["full_name"]}] if table == "customers" else []

    def get_indexes(self, table, schema):
        return [{"name": f"ix_{table}_date", "column_names": ["order_date"], "unique": False}] if table == "orders" else []


@pytest.fixture
def discovered(monkeypatch):
    import app.schema_introspection as module
    inspector = FakeInspector()
    monkeypatch.setattr(module, "inspect", lambda engine: inspector)
    introspector = PostgresSchemaIntrospector(FakeEngine(), include_schemas="public,analytics")
    return introspector.discover(), inspector


def _settings(**overrides):
    values = {
        "schema_semantic_profile": "none",
        "schema_include_schemas": "public",
        "schema_exclude_schemas": "pg_catalog,information_schema",
        "schema_exclude_tables": "alembic_version,conversations,conversation_messages,chat_requests",
        "schema_cache_ttl_seconds": 300,
        "schema_table_descriptions_json": "{}",
        "schema_column_descriptions_json": "{}",
        "schema_business_terminology_json": "{}",
        "schema_business_definitions_json": "{}",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_introspection_collects_types_keys_uniques_indexes_and_respects_filters(discovered):
    metadata, inspector = discovered
    assert metadata.schemas == ["analytics", "public"]
    assert not {"information_schema", "pg_catalog", "pg_toast"}.intersection(metadata.schemas)
    assert "private" not in metadata.schemas
    assert "public.conversations" not in metadata.table_map()
    assert "public.alembic_version" not in metadata.table_map()
    orders = metadata.table_map()["public.orders"]
    assert next(column for column in orders.columns if column.name == "order_date").data_type == "TIMESTAMP"
    assert orders.primary_key == ["order_id"]
    assert {fk.referred_table for fk in orders.foreign_keys} == {"customers", "products"}
    assert orders.indexes[0].columns == ["order_date"]
    customers = metadata.table_map()["public.customers"]
    assert customers.unique_constraints == [["full_name"]]
    assert next(column for column in customers.columns if column.name == "city").description == "Buyer location city"
    assert metadata.table_map()["analytics.events"].description == "Event records from the analytics stream."
    assert not any(table == "conversations" for _, table in inspector.column_calls)
    assert not metadata.warnings


def test_inaccessible_included_schema_is_reported_without_driver_details(monkeypatch):
    import app.schema_introspection as module
    inspector = FakeInspector()
    monkeypatch.setattr(module, "inspect", lambda engine: inspector)
    metadata = PostgresSchemaIntrospector(FakeEngine(), include_schemas="*").discover()
    assert any("private" in warning for warning in metadata.warnings)
    assert "must-not-escape" not in str(metadata.warnings)


def test_schema_filters_can_be_explicitly_changed(monkeypatch):
    import app.schema_introspection as module
    inspector = FakeInspector()
    monkeypatch.setattr(module, "inspect", lambda engine: inspector)
    metadata = PostgresSchemaIntrospector(
        FakeEngine(), include_schemas="analytics", exclude_tables="events"
    ).discover()
    assert metadata.schemas == ["analytics"]
    assert metadata.tables == []


def test_non_postgresql_introspection_is_rejected_without_connecting():
    engine = FakeEngine()
    engine.dialect = SimpleNamespace(name="sqlite")
    with pytest.raises(SchemaIntrospectionError, match="PostgreSQL"):
        PostgresSchemaIntrospector(engine)


def test_cache_reuses_expires_refreshes_and_marks_failed_refresh_stale(monkeypatch, discovered):
    metadata, _ = discovered
    import app.schema_introspection as module
    now = [100.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    calls = [0]

    def loader():
        calls[0] += 1
        if calls[0] == 2:
            raise PermissionError("password=hidden")
        return metadata

    cache = SchemaCache(loader, ttl_seconds=10)
    first = cache.get()
    assert cache.get() is first and calls[0] == 1
    now[0] += 11
    stale = cache.get()
    assert calls[0] == 2 and not stale.is_fresh
    assert "stale" in stale.warning.lower()
    assert "hidden" not in stale.warning
    refreshed = cache.get(force_refresh=True)
    assert calls[0] == 3 and refreshed.is_fresh


def test_context_service_reuses_cache_and_exposes_explicit_refresh(monkeypatch):
    import app.schema_introspection as module
    inspector = FakeInspector()
    monkeypatch.setattr(module, "inspect", lambda engine: inspector)
    service = SchemaContextService(FakeEngine(), _settings())
    service.context_for("show event id")
    assert inspector.schema_calls == 1
    assert service.refresh().is_fresh
    assert inspector.schema_calls == 2
    service.context_for("show event id")
    assert inspector.schema_calls == 2


def test_initial_cache_failure_is_sanitized():
    cache = SchemaCache(lambda: (_ for _ in ()).throw(ConnectionError("postgresql://user:secret@host/db")))
    with pytest.raises(SchemaIntrospectionError) as error:
        cache.get()
    assert "secret" not in str(error.value)
    assert "postgresql://" not in str(error.value)


def test_context_selection_keeps_verified_join_path_and_column_types(discovered):
    metadata, _ = discovered
    # Explicit term references are configuration, not inferred business definitions.
    context = build_schema_context(
        SchemaSnapshot(metadata=metadata, verified_at=datetime.now(timezone.utc)),
        "Show revenue by product category",
        _settings(
            schema_business_terminology_json='{"revenue":["public.payments.amount"]}',
            schema_business_definitions_json='{"revenue":"Revenue means completed payment amount."}',
        ),
    )
    assert 'Table "public.payments"' in context
    assert 'Table "public.products"' in context
    assert 'Table "public.orders"' in context  # verified bridge between the selected tables
    assert 'Table "public.customers"' not in context
    assert 'Table "analytics.events"' not in context
    assert '"public.payments.order_id" -> "public.orders.order_id"' in context
    assert '"public.orders.product_id" -> "public.products.product_id"' in context
    assert 'Column "amount": "NUMERIC"' in context
    assert 'Column "category": "TEXT"' in context
    assert "Revenue means completed payment amount." in context
    assert "business semantics are not verified" not in context.lower()


def test_retail_metric_context_selects_its_date_and_status_columns(discovered):
    metadata, _ = discovered
    context = build_schema_context(
        SchemaSnapshot(metadata=metadata, verified_at=datetime.now(timezone.utc)),
        "Show completed order count by customer city last month",
        _settings(schema_semantic_profile="retail"),
    )
    assert 'Column "status": "TEXT"' in context
    assert 'Column "order_date": "TIMESTAMP"' in context
    assert 'Column "city": "TEXT"' in context
    assert "ORDER COUNT" in context
    assert "Last month" in context


def test_uncertain_relevance_uses_deterministic_safe_fallback(discovered):
    metadata, _ = discovered
    context = build_schema_context(
        SchemaSnapshot(metadata=metadata, verified_at=datetime.now(timezone.utc)),
        "Please help",
        _settings(),
    )
    assert "relevance was uncertain" in context
    assert 'Table "public.customers"' in context
    assert 'Column "customer_id"' in context
    assert 'Column "full_name"' not in context


def test_retail_semantics_require_verified_structure_and_plural_terms_select_columns(discovered):
    metadata, _ = discovered
    verified = build_schema_context(
        SchemaSnapshot(metadata=metadata, verified_at=datetime.now(timezone.utc)),
        "Show customers by revenue",
        _settings(schema_semantic_profile="retail"),
    )
    assert "REVENUE / SALES AMOUNT" in verified
    assert "ORDER COUNT" not in verified
    assert 'Column "full_name": "TEXT"' in verified
    tables = [table.model_copy(update={"foreign_keys": []}) if table.name == "payments" else table
              for table in metadata.tables]
    unverified = metadata.model_copy(update={"tables": tables})
    fallback = build_schema_context(
        SchemaSnapshot(metadata=unverified, verified_at=datetime.now(timezone.utc)),
        "Show customers by revenue",
        _settings(schema_semantic_profile="retail"),
    )
    assert "REVENUE / SALES AMOUNT" not in fallback
    assert "Business semantics are not verified" in fallback


def test_unknown_semantics_are_marked_and_configured_descriptions_are_applied(discovered):
    metadata, _ = discovered
    context = build_schema_context(
        SchemaSnapshot(metadata=metadata, verified_at=datetime.now(timezone.utc)),
        "Show event id",
        _settings(schema_table_descriptions_json='{"analytics.events":"User-configured event stream."}'),
    )
    assert 'Table "analytics.events"' in context
    assert '"User-configured event stream."' in context
    assert "Business semantics are not verified" in context


@pytest.mark.parametrize("setting,raw", [
    ("SCHEMA_TABLE_DESCRIPTIONS_JSON", "[]"),
    ("SCHEMA_BUSINESS_TERMINOLOGY_JSON", '{"sales": 42}'),
])
def test_invalid_semantic_configuration_is_rejected(setting, raw, discovered):
    metadata, _ = discovered
    settings = _settings()
    if setting == "SCHEMA_TABLE_DESCRIPTIONS_JSON":
        settings.schema_table_descriptions_json = raw
    else:
        settings.schema_business_terminology_json = raw
    with pytest.raises(SchemaConfigurationError):
        build_schema_context(SchemaSnapshot(metadata=metadata, verified_at=datetime.now(timezone.utc)), "sales", settings)


def test_database_url_validation_is_postgresql_only_and_sanitized():
    assert validate_postgresql_url("postgresql+psycopg://reader:secret@localhost/analytics").get_backend_name() == "postgresql"
    with pytest.raises(DatabaseConfigurationError, match="PostgreSQL"):
        validate_postgresql_url("sqlite:///secret.db")
    with pytest.raises(DatabaseConfigurationError) as error:
        validate_postgresql_url("invalid://user:secret@host/db")
    assert "secret" not in str(error.value)


def test_executor_rejects_non_postgresql_before_engine_creation(monkeypatch):
    import app.executor as executor_module
    monkeypatch.setattr(executor_module, "create_engine", lambda *args, **kwargs: pytest.fail("engine must not be created"))
    with pytest.raises(DatabaseConfigurationError, match="PostgreSQL"):
        executor_module.PostgresExecutor("sqlite:///private.db")


def test_pipeline_passes_dynamic_context_to_clarifier_and_sql_generator():
    from app.pipeline import Pipeline
    from app.session import SessionStore

    class LLM:
        def __init__(self):
            self.systems = []
            self.responses = [
                {"is_ambiguous": False, "resolved_question": "Count customer rows."},
                {"sql": "SELECT COUNT(*) AS customer_count FROM public.customers", "explanation": "Counts customers."},
            ]

        def complete_json(self, system, user):
            self.systems.append(system)
            return self.responses.pop(0)

        def complete_text(self, system, user):
            self.systems.append(system)
            return "There are 4 customers."

    class Executor:
        def explain(self, sql):
            pass

        def run(self, sql):
            return ["customer_count"], [[4]]

    class Provider:
        def __init__(self):
            self.questions = []

        def context_for(self, question):
            self.questions.append(question)
            return "Verified database structure:\nTable analytics.customers\n  customer_id: INTEGER [PK]"

    llm = LLM()
    provider = Provider()
    result = Pipeline(llm, Executor(), SessionStore(), schema_provider=provider).handle("session", "Count customers")
    assert result.type == "answer"
    assert len(provider.questions) == 2
    assert all("Table analytics.customers" in prompt for prompt in llm.systems[:2])
    assert all("Table public.payments" not in prompt for prompt in llm.systems[:2])
    assert "names alone do not establish metric meaning" in llm.systems[0]
    assert "revenue vs order count vs quantity" not in llm.systems[0]
