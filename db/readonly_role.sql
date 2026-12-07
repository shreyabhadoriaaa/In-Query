-- Security guardrail: dedicated role with SELECT-only privileges.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'readonly_user') THEN
    CREATE ROLE readonly_user LOGIN PASSWORD 'readonly_pass';
  END IF;
END$$;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM readonly_user;
GRANT CONNECT ON DATABASE retail TO readonly_user;
GRANT USAGE ON SCHEMA public TO readonly_user;
GRANT SELECT ON customers, products, orders, payments TO readonly_user;
ALTER ROLE readonly_user SET default_transaction_read_only = on;
