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
    readonly_database_url: str = os.getenv(
        "READONLY_DATABASE_URL", "postgresql+psycopg://readonly_user:readonly_pass@localhost:5432/retail")
    max_rows: int = int(os.getenv("MAX_ROWS", "500"))
    statement_timeout_ms: int = int(os.getenv("STATEMENT_TIMEOUT_MS", "10000"))
    max_clarification_rounds: int = int(os.getenv("MAX_CLARIFICATION_ROUNDS", "2"))
    max_sql_repair_attempts: int = int(os.getenv("MAX_SQL_REPAIR_ATTEMPTS", "2"))


settings = Settings()
