"""Safe validation helpers for the application's single PostgreSQL connection target."""
from sqlalchemy.engine import URL, make_url


class DatabaseConfigurationError(ValueError):
    """A configured database target is invalid without retaining secret-bearing URL details."""


def validate_postgresql_url(value: str) -> URL:
    try:
        url = make_url(value)
    except Exception as exc:
        raise DatabaseConfigurationError("Database URL must be a valid PostgreSQL connection URL.") from exc
    if url.get_backend_name() != "postgresql":
        raise DatabaseConfigurationError("In-Query currently supports PostgreSQL database URLs only.")
    return url


def validate_migration_target(database_url: str, expected_database: str | None) -> None:
    """Fail closed when a migration target database was explicitly configured."""
    if expected_database is None:
        return
    if not expected_database.strip():
        raise DatabaseConfigurationError("Migration target safeguard is enabled but its expected database is empty.")
    url = validate_postgresql_url(database_url)
    if url.database != expected_database.strip():
        raise DatabaseConfigurationError("Migration target database does not match the configured expected database.")
