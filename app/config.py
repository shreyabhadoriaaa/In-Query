import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    llm_provider: str = os.getenv("LLM_PROVIDER", "gemini").lower()
    llm_model: str = os.getenv("LLM_MODEL", "")
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    admin_database_url: str = os.getenv(
        "ADMIN_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/retail")
    # Runtime persistence can use a least-privilege role; unset preserves legacy behavior.
    persistence_database_url: str = os.getenv("PERSISTENCE_DATABASE_URL", "")
    readonly_database_url: str = os.getenv(
        "READONLY_DATABASE_URL", "postgresql+psycopg://readonly_user:readonly_pass@localhost:5432/retail")
    max_rows: int = int(os.getenv("MAX_ROWS", "500"))
    statement_timeout_ms: int = int(os.getenv("STATEMENT_TIMEOUT_MS", "10000"))
    max_clarification_rounds: int = int(os.getenv("MAX_CLARIFICATION_ROUNDS", "2"))
    max_sql_repair_attempts: int = int(os.getenv("MAX_SQL_REPAIR_ATTEMPTS", "2"))
    schema_include_schemas: str = os.getenv("SCHEMA_INCLUDE_SCHEMAS", "public")
    schema_exclude_schemas: str = os.getenv("SCHEMA_EXCLUDE_SCHEMAS", "pg_catalog,information_schema")
    schema_exclude_tables: str = os.getenv(
        "SCHEMA_EXCLUDE_TABLES", "alembic_version,conversations,conversation_messages,chat_requests,saved_items")
    schema_cache_ttl_seconds: int = int(os.getenv("SCHEMA_CACHE_TTL_SECONDS", "300"))
    schema_semantic_profile: str = os.getenv("SCHEMA_SEMANTIC_PROFILE", "retail").strip().lower()
    schema_table_descriptions_json: str = os.getenv("SCHEMA_TABLE_DESCRIPTIONS_JSON", "{}")
    schema_column_descriptions_json: str = os.getenv("SCHEMA_COLUMN_DESCRIPTIONS_JSON", "{}")
    schema_business_terminology_json: str = os.getenv("SCHEMA_BUSINESS_TERMINOLOGY_JSON", "{}")
    schema_business_definitions_json: str = os.getenv("SCHEMA_BUSINESS_DEFINITIONS_JSON", "{}")

    @property
    def runtime_persistence_database_url(self) -> str:
        return self.persistence_database_url or self.admin_database_url


settings = Settings()
