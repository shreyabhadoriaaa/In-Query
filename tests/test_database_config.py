from sqlalchemy.engine import make_url
from importlib import import_module

import pytest

from app.config import Settings
from app.conversation_store import ConversationStore
from app.database_config import DatabaseConfigurationError, validate_migration_target
from app.saved_items import SavedItemStore


def test_persistence_url_preserves_admin_fallback_and_allows_dedicated_url():
    admin = "postgresql+psycopg://admin:secret@db/admin_db"
    persistence = "postgresql+psycopg://app:secret@db/app_db"

    legacy = Settings(admin_database_url=admin)
    dedicated = Settings(admin_database_url=admin, persistence_database_url=persistence)

    assert make_url(legacy.runtime_persistence_database_url).database == "admin_db"
    assert make_url(dedicated.runtime_persistence_database_url).database == "app_db"


@pytest.mark.parametrize("store_type", [ConversationStore, SavedItemStore])
def test_persistence_stores_use_configured_persistence_url(monkeypatch, store_type):
    module = import_module(store_type.__module__)
    monkeypatch.setattr(module, "settings", Settings(persistence_database_url="sqlite://"))
    store = store_type()
    try:
        assert store.engine.url.get_backend_name() == "sqlite"
    finally:
        store.engine.dispose()


def test_migration_target_guard_is_optional_when_unset():
    validate_migration_target("not inspected while guard disabled", None)


def test_migration_target_guard_accepts_exact_database_name():
    validate_migration_target("postgresql+psycopg://user:secret@host:5432/prod_db", "prod_db")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+psycopg://user:secret@host:5432/other_db", "prod_db"),
        ("not-a-url", "prod_db"),
        ("postgresql+psycopg://user:secret@host:5432/prod_db", ""),
    ],
)
def test_migration_target_guard_fails_closed_without_leaking_credentials(url, expected):
    with pytest.raises(DatabaseConfigurationError) as error:
        validate_migration_target(url, expected)

    assert "secret" not in str(error.value)
    assert "user" not in str(error.value)
