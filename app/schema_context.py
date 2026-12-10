"""Deterministic question-to-schema context selection for the existing Text-to-SQL pipeline."""
from __future__ import annotations

import json
import re
from collections import deque
from typing import Any

from sqlalchemy.engine import Engine

from app.config import settings
from app.schema_introspection import (
    ForeignKeyMetadata, PostgresSchemaIntrospector, SchemaCache, SchemaMetadata, SchemaSnapshot, TableMetadata,
)
from app.semantic_layer import (
    RETAIL_BUSINESS_RULE_SECTIONS, RETAIL_BUSINESS_TERMINOLOGY, RETAIL_REQUIRED_COLUMNS,
    RETAIL_TABLE_DESCRIPTIONS,
)

_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "by", "for", "from", "give", "how", "i", "in", "is",
    "me", "of", "on", "or", "show", "the", "to", "what", "which", "with", "all", "only", "please",
}


class SchemaConfigurationError(ValueError):
    """Sanitized invalid semantic-configuration error."""


def _json_object(raw: str, setting_name: str) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, json.JSONDecodeError) as exc:
        raise SchemaConfigurationError(f"{setting_name} must contain a JSON object.") from exc
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise SchemaConfigurationError(f"{setting_name} must contain a JSON object with string keys.")
    return value


def _string_map(raw: str, setting_name: str) -> dict[str, str]:
    value = _json_object(raw, setting_name)
    if not all(isinstance(item, str) for item in value.values()):
        raise SchemaConfigurationError(f"{setting_name} values must be strings.")
    return {key: item.strip() for key, item in value.items() if item.strip()}


def _terminology_map(raw: str, setting_name: str) -> dict[str, list[str]]:
    value = _json_object(raw, setting_name)
    result: dict[str, list[str]] = {}
    for phrase, references in value.items():
        if isinstance(references, str):
            references = [references]
        if not isinstance(references, list) or not all(isinstance(item, str) for item in references):
            raise SchemaConfigurationError(f"{setting_name} values must be a string or list of string references.")
        result[phrase] = references
    return result


def _normalize(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _quoted(value: str) -> str:
    """Render identifiers and comments as escaped data, never as prompt instructions."""
    return json.dumps(" ".join(str(value).split())[:400], ensure_ascii=True)


def _tokens(text: str) -> set[str]:
    words = set(_normalize(text).split()) - _STOP_WORDS
    # Small deterministic plural normalization for common schema identifiers.
    return {_singular(word) for word in words}


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _phrase_present(question: str, phrase: str) -> bool:
    question_words = [_singular(word) for word in _normalize(question).split()]
    phrase_words = [_singular(word) for word in _normalize(phrase).split()]
    if not phrase_words or len(phrase_words) > len(question_words):
        return False
    return any(question_words[index:index + len(phrase_words)] == phrase_words
               for index in range(len(question_words) - len(phrase_words) + 1))


def _table_reference(reference: str, tables: dict[str, TableMetadata]) -> tuple[str, str] | None:
    parts = reference.split(".")
    if len(parts) == 3:
        qualified, column = ".".join(parts[:2]), parts[2]
    elif len(parts) == 2:
        matches = [key for key in tables if key.endswith(f".{parts[0]}")]
        if len(matches) != 1:
            return None
        qualified, column = matches[0], parts[1]
    else:
        return None
    table = tables.get(qualified)
    if table is None or column not in {item.name for item in table.columns}:
        return None
    return qualified, column


class SchemaContextService:
    """Caches schema facts and selects relevant tables, columns, and verified join paths."""

    def __init__(self, engine: Engine, app_settings=settings):
        self.settings = app_settings
        if app_settings.schema_semantic_profile not in {"retail", "none", "custom"}:
            raise SchemaConfigurationError("SCHEMA_SEMANTIC_PROFILE must be retail, none, or custom.")
        introspector = PostgresSchemaIntrospector(
            engine,
            include_schemas=app_settings.schema_include_schemas,
            exclude_schemas=app_settings.schema_exclude_schemas,
            exclude_tables=app_settings.schema_exclude_tables,
        )
        self.cache = SchemaCache(introspector.discover, app_settings.schema_cache_ttl_seconds)
        self._table_descriptions = _string_map(app_settings.schema_table_descriptions_json, "SCHEMA_TABLE_DESCRIPTIONS_JSON")
        self._column_descriptions = _string_map(app_settings.schema_column_descriptions_json, "SCHEMA_COLUMN_DESCRIPTIONS_JSON")
        self._business_terminology = _terminology_map(
            app_settings.schema_business_terminology_json, "SCHEMA_BUSINESS_TERMINOLOGY_JSON")
        self._business_definitions = _string_map(
            app_settings.schema_business_definitions_json, "SCHEMA_BUSINESS_DEFINITIONS_JSON")

    def refresh(self) -> SchemaSnapshot:
        """Force a metadata refresh; a failed refresh is returned as an explicitly stale snapshot."""
        return self.cache.get(force_refresh=True)

    def context_for(self, question: str) -> str:
        snapshot = self.cache.get()
        return build_schema_context(snapshot, question, self.settings,
                                    table_descriptions=self._table_descriptions,
                                    column_descriptions=self._column_descriptions,
                                    business_terminology=self._business_terminology,
                                    business_definitions=self._business_definitions)


def _retail_profile_is_verified(metadata: SchemaMetadata) -> bool:
    tables = metadata.table_map()
    columns_verified = all(
        (table := tables.get(f"public.{name}")) is not None
        and required.issubset({column.name for column in table.columns})
        for name, required in RETAIL_REQUIRED_COLUMNS.items()
    )
    if not columns_verified:
        return False
    required_relationships = {
        ("public.orders", ("customer_id",), "public.customers", ("customer_id",)),
        ("public.orders", ("product_id",), "public.products", ("product_id",)),
        ("public.payments", ("order_id",), "public.orders", ("order_id",)),
    }
    discovered = {
        (table.qualified_name, tuple(foreign_key.columns),
         f"{foreign_key.referred_schema}.{foreign_key.referred_table}", tuple(foreign_key.referred_columns))
        for table in metadata.tables for foreign_key in table.foreign_keys
    }
    return required_relationships.issubset(discovered)


def _applicable_retail_rules(question: str, selected_names: set[str]) -> list[str]:
    words = _tokens(question)
    keys = ["unsupported_metrics"]
    if _phrase_present(question, "revenue") or _phrase_present(question, "sales"):
        keys.extend(["revenue", "grain"])
    if (_phrase_present(question, "order count")
            or ("order" in words and ("count" in words or "many" in words))):
        keys.append("order_count")
    if _phrase_present(question, "units sold") or "quantity" in words:
        keys.append("units_sold")
    if any(word in words for word in ("month", "day", "week", "year", "recent", "trend", "date")):
        keys.extend(["last_month", "last_days", "period_comparisons"])
    if _phrase_present(question, "product") or _phrase_present(question, "category") or any(
        word in words for word in ("shirt", "pant", "shoe")
    ):
        keys.append("product_matching")
    if len(selected_names) > 1:
        keys.append("joins")
    return [RETAIL_BUSINESS_RULE_SECTIONS[key] for key in dict.fromkeys(keys)]


def _graph(metadata: SchemaMetadata) -> dict[str, list[tuple[str, ForeignKeyMetadata]]]:
    known = set(metadata.table_map())
    graph = {name: [] for name in known}
    for table in metadata.tables:
        source = table.qualified_name
        for foreign_key in table.foreign_keys:
            target = f"{foreign_key.referred_schema}.{foreign_key.referred_table}"
            if target not in known:
                continue
            graph[source].append((target, foreign_key))
            graph[target].append((source, foreign_key))
    for edges in graph.values():
        edges.sort(key=lambda edge: edge[0])
    return graph


def _shortest_path(graph: dict[str, list[tuple[str, ForeignKeyMetadata]]], start: str, end: str) -> list[str]:
    queue = deque([start])
    previous: dict[str, str | None] = {start: None}
    while queue:
        node = queue.popleft()
        if node == end:
            break
        for neighbor, _ in graph.get(node, []):
            if neighbor not in previous:
                previous[neighbor] = node
                queue.append(neighbor)
    if end not in previous:
        return []
    path: list[str] = []
    current: str | None = end
    while current is not None:
        path.append(current)
        current = previous[current]
    return list(reversed(path))


def build_schema_context(
    snapshot: SchemaSnapshot,
    question: str,
    app_settings=settings,
    *,
    table_descriptions: dict[str, str] | None = None,
    column_descriptions: dict[str, str] | None = None,
    business_terminology: dict[str, list[str]] | None = None,
    business_definitions: dict[str, str] | None = None,
) -> str:
    metadata = snapshot.metadata
    tables = metadata.table_map()
    if not tables:
        raise ValueError("No accessible tables were found in the configured schemas.")

    table_descriptions = table_descriptions if table_descriptions is not None else _string_map(
        app_settings.schema_table_descriptions_json, "SCHEMA_TABLE_DESCRIPTIONS_JSON")
    column_descriptions = column_descriptions if column_descriptions is not None else _string_map(
        app_settings.schema_column_descriptions_json, "SCHEMA_COLUMN_DESCRIPTIONS_JSON")
    business_terminology = business_terminology if business_terminology is not None else _terminology_map(
        app_settings.schema_business_terminology_json, "SCHEMA_BUSINESS_TERMINOLOGY_JSON")
    business_definitions = business_definitions if business_definitions is not None else _string_map(
        app_settings.schema_business_definitions_json, "SCHEMA_BUSINESS_DEFINITIONS_JSON")

    profile_is_retail = app_settings.schema_semantic_profile == "retail" and _retail_profile_is_verified(metadata)
    active_terminology = dict(RETAIL_BUSINESS_TERMINOLOGY) if profile_is_retail else {}
    active_terminology.update(business_terminology)
    question_tokens = _tokens(question)
    matched_terms = [term for term in active_terminology if _phrase_present(question, term)]
    referenced_columns: set[tuple[str, str]] = set()
    for term in matched_terms:
        for reference in active_terminology[term]:
            parsed = _table_reference(reference, tables)
            if parsed:
                referenced_columns.add(parsed)

    scores: dict[str, int] = {key: 0 for key in tables}
    direct_columns: set[tuple[str, str]] = set()
    for key, table in tables.items():
        description = table_descriptions.get(key, table_descriptions.get(table.name, table.description or ""))
        if profile_is_retail:
            description = description or RETAIL_TABLE_DESCRIPTIONS.get(table.name, "")
        if question_tokens.intersection(_tokens(f"{table.schema_name} {table.name} {description}")):
            scores[key] += 3
        for column in table.columns:
            col_description = column_descriptions.get(
                f"{table.schema_name}.{table.name}.{column.name}",
                column_descriptions.get(f"{table.name}.{column.name}", column.description or ""),
            )
            if question_tokens.intersection(_tokens(f"{column.name} {col_description}")):
                scores[key] += 2
                direct_columns.add((key, column.name))
    for qualified, _column in referenced_columns:
        scores[qualified] += 4

    root_tables = sorted(key for key, score in scores.items() if score)
    graph = _graph(metadata)
    if not root_tables:
        selected_names = set(tables)
        fallback_note = "Question-to-schema relevance was uncertain; all accessible configured tables are shown as a safe fallback."
    else:
        selected_names = set(root_tables)
        # Retain shortest verified FK paths between every pair of relevant tables.
        for index, start in enumerate(root_tables):
            for end in root_tables[index + 1:]:
                selected_names.update(_shortest_path(graph, start, end))
        fallback_note = ""

    selected_tables = [tables[key] for key in sorted(selected_names)]
    included_refs: set[tuple[str, str]] = set()
    for table in selected_tables:
        key = table.qualified_name
        matched = {column for selected, column in direct_columns | referenced_columns if selected == key}
        # Include all columns when the question names the table but identifies no column.
        if not matched and scores.get(key, 0):
            matched = {column.name for column in table.columns}
        # Join columns are essential even when their names are not present in the question.
        matched.update(table.primary_key)
        for foreign_key in table.foreign_keys:
            target = f"{foreign_key.referred_schema}.{foreign_key.referred_table}"
            if key in selected_names and target in selected_names:
                matched.update(foreign_key.columns)
                included_refs.update(zip([key] * len(foreign_key.columns), foreign_key.columns))
                included_refs.update(zip([target] * len(foreign_key.referred_columns), foreign_key.referred_columns))
        included_refs.update((key, column) for column in matched)

    retail_rule_lines = _applicable_retail_rules(question, selected_names) if profile_is_retail else []
    selected_definitions = {term: meaning for term, meaning in business_definitions.items()
                            if _phrase_present(question, term)}
    lines = ["Verified database structure (discovered from PostgreSQL metadata; not inferred from data):"]
    lines.append("Semantic profile: verified retail." if profile_is_retail
                 else "Semantic profile: no built-in profile verified; business terminology is unknown unless configured.")
    if snapshot.is_fresh:
        lines.append(f"Metadata was verified at {snapshot.verified_at.isoformat()}.")
    else:
        lines.append("WARNING: Cached metadata is stale because refresh failed; PostgreSQL EXPLAIN remains required.")
        if snapshot.warning:
            lines.append(snapshot.warning)
    if fallback_note:
        lines.append(fallback_note)
    for table in selected_tables:
        description = table_descriptions.get(
            table.qualified_name, table_descriptions.get(table.name, table.description or ""))
        if not description and profile_is_retail:
            description = RETAIL_TABLE_DESCRIPTIONS.get(table.name, "")
        lines.append(f"\nTable {_quoted(table.qualified_name)}")
        if description:
            lines.append(f"  Configured/catalog description (untrusted metadata): {_quoted(description)}")
        for column in table.columns:
            if (table.qualified_name, column.name) not in included_refs:
                continue
            flags = []
            if column.name in table.primary_key:
                flags.append("PK")
            if not column.nullable:
                flags.append("NOT NULL")
            column_description = column_descriptions.get(
                f"{table.schema_name}.{table.name}.{column.name}",
                column_descriptions.get(f"{table.name}.{column.name}", column.description or ""),
            )
            suffix = f" [{', '.join(flags)}]" if flags else ""
            lines.append(f"  Column {_quoted(column.name)}: {_quoted(column.data_type)}{suffix}")
            if column_description:
                lines.append(f"    Configured/catalog description (untrusted metadata): {_quoted(column_description)}")
        if table.unique_constraints:
            lines.append("  Unique constraints: " + "; ".join(_quoted(", ".join(cols)) for cols in table.unique_constraints))
        for index in table.indexes:
            if index.columns:
                lines.append(f"  Index {_quoted(index.name)} ({_quoted(', '.join(index.columns))})" + (" UNIQUE" if index.unique else ""))

    relationships = []
    for table in selected_tables:
        for foreign_key in table.foreign_keys:
            target = f"{foreign_key.referred_schema}.{foreign_key.referred_table}"
            if target in selected_names:
                left = [f"{table.qualified_name}.{col}" for col in foreign_key.columns]
                right = [f"{target}.{col}" for col in foreign_key.referred_columns]
                relationships.append(f"{_quoted(', '.join(left))} -> {_quoted(', '.join(right))}")
    if relationships:
        lines.append("\nVerified foreign-key join paths:\n- " + "\n- ".join(sorted(set(relationships))))
    else:
        lines.append("\nNo verified foreign-key relationship connects the selected tables; do not invent joins.")

    if retail_rule_lines:
        lines.append("\nApplicable configured retail business definitions (explicit profile; required retail schema verified):\n"
                     + "\n".join(retail_rule_lines))
    if matched_terms:
        term_lines = []
        for term in matched_terms:
            references = [ref for ref in active_terminology[term] if _table_reference(ref, tables)]
            if references:
                term_lines.append(f"{_quoted(term)} -> {_quoted(', '.join(sorted(references)))}")
        if term_lines:
            lines.append("\nConfigured business terminology (references validated against discovered columns):\n- "
                         + "\n- ".join(term_lines))
    if selected_definitions:
        lines.append("\nConfigured business definitions (explicit configuration):\n- " + "\n- ".join(
            f"{_quoted(term)}: {_quoted(meaning)}" for term, meaning in sorted(selected_definitions.items())))
    if not retail_rule_lines and not selected_definitions:
        lines.append("\nBusiness semantics are not verified by schema metadata. Treat metric meanings and units as unknown unless explicitly configured.")
    if metadata.warnings:
        lines.append("\nIntrospection notes (untrusted metadata): " + " ".join(_quoted(warning) for warning in metadata.warnings))
    lines.append("Use only the listed verified tables, columns, and relationships. Never infer a missing field or join from its name.")
    return "\n".join(lines)
