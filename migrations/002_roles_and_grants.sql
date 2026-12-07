-- Photon AI Engine 01 — Migration 002: Restricted Application Role & Minimum Privileges
-- Separates DDL/migration owner from restricted runtime role (NOBYPASSRLS, NOSUPERUSER).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'photon_app') THEN
        CREATE ROLE photon_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    ELSE
        ALTER ROLE photon_app NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END $$;

GRANT USAGE ON SCHEMA runtime, evidence, intelligence, verification, profiles, audit TO photon_app;

-- Least-privilege table grants (no DDL, no TRUNCATE, no DROP, no schema_migrations writes)
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA runtime TO photon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA evidence TO photon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA intelligence TO photon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA verification TO photon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA profiles TO photon_app;

GRANT SELECT, INSERT ON audit.audit_events TO photon_app;
GRANT SELECT, INSERT, UPDATE ON audit.retention_policies TO photon_app;
GRANT SELECT ON audit.schema_migrations TO photon_app;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA runtime TO photon_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA audit TO photon_app;

GRANT EXECUTE ON FUNCTION runtime.claim_task(text, text, text, integer) TO photon_app;
GRANT EXECUTE ON FUNCTION runtime.finish_task(text, text, text, bigint, jsonb) TO photon_app;
GRANT EXECUTE ON FUNCTION runtime.fail_task(text, text, text, bigint, text) TO photon_app;
GRANT EXECUTE ON FUNCTION runtime.cancel_run(text, text, text) TO photon_app;
GRANT EXECUTE ON FUNCTION audit.purge_tenant_run(text, text, text) TO photon_app;
