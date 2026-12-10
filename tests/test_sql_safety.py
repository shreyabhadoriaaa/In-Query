import pytest

from app.sql_safety import UnsafeSQLError, enforce_limit, prepare, validate_select_only


@pytest.mark.parametrize("sql", [
    "DROP TABLE customers", "DELETE FROM orders", "UPDATE products SET unit_price=0",
    "INSERT INTO customers(full_name) VALUES ('x')", "SELECT 1; DROP TABLE orders",
    "SELECT pg_sleep(10)", "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
    "SELECT * FROM orders FOR UPDATE", "SELECT * FROM orders FOR SHARE",
    "SELECT nextval('orders_id_seq')", "SELECT setval('orders_id_seq', 1)",
    'SELECT "nextval"(\'orders_id_seq\')',
    "SELECT pg_advisory_lock(1)", "SELECT pg_try_advisory_xact_lock(1)",
    "SELECT * INTO newtable FROM customers", "", "EXPLAIN SELECT 1",
])
def test_rejects_unsafe(sql):
    with pytest.raises(UnsafeSQLError):
        validate_select_only(sql)


def test_allows_select_and_cte_and_literals():
    assert validate_select_only("SELECT * FROM products WHERE product_name = 'drop zone';")
    assert validate_select_only("WITH t AS (SELECT 1 AS a) SELECT a FROM t")


def test_comments_stripped():
    with pytest.raises(UnsafeSQLError):
        validate_select_only("SELECT 1 /* hi */; -- x\nDROP TABLE a")


def test_limit_enforced():
    assert "LIMIT 500" in enforce_limit("SELECT * FROM orders", 500)
    assert enforce_limit("SELECT * FROM orders LIMIT 5", 500) == "SELECT * FROM orders LIMIT 5"
    assert "LIMIT 500" in enforce_limit("SELECT * FROM orders LIMIT 100000", 500)


def test_prepare_pipeline():
    assert prepare("SELECT 1;").endswith("LIMIT 500")
