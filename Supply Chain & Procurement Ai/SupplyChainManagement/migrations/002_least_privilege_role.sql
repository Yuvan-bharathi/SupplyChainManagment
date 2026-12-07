-- Migration 002: Least-privilege application role for Order Intake Service
-- Grants strict SELECT, INSERT, UPDATE privileges. Disallows DDL and DELETE operations on core orders tables.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'order_intake_service') THEN
        CREATE ROLE order_intake_service WITH LOGIN PASSWORD 'change_me_in_production_env';
    END IF;
END
$$;

-- Grant usage on database schema
GRANT USAGE ON SCHEMA public TO order_intake_service;

-- Grant selective DML privileges: SELECT, INSERT, UPDATE only
GRANT SELECT, INSERT, UPDATE ON TABLE processed_emails TO order_intake_service;
GRANT SELECT, INSERT, UPDATE ON TABLE orders TO order_intake_service;
GRANT SELECT, INSERT, UPDATE ON TABLE order_items TO order_intake_service;

-- Grant sequence usage for auto-incrementing identity columns
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO order_intake_service;

-- Explicitly revoke high-risk DDL and DELETE capabilities
REVOKE DELETE, TRUNCATE ON TABLE processed_emails FROM order_intake_service;
REVOKE DELETE, TRUNCATE ON TABLE orders FROM order_intake_service;
REVOKE TRUNCATE ON TABLE order_items FROM order_intake_service;
REVOKE CREATE ON SCHEMA public FROM order_intake_service;
