\set ON_ERROR_STOP on
\getenv runtime_password ARGUS_RUNTIME_DB_PASSWORD

BEGIN;

SELECT format('CREATE ROLE argus_runtime LOGIN PASSWORD %L', :'runtime_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='argus_runtime')
\gexec

SELECT format('ALTER ROLE argus_runtime PASSWORD %L', :'runtime_password')
\gexec

ALTER ROLE argus_runtime
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
  BYPASSRLS CONNECTION LIMIT 30;

SELECT format('GRANT CONNECT ON DATABASE %I TO argus_runtime', current_database())
\gexec

GRANT USAGE ON SCHEMA public TO argus_runtime;
GRANT SELECT ON TABLE platforms,sources TO argus_runtime;
GRANT SELECT,INSERT,UPDATE ON TABLE
  argus_jobs,
  collector_health,
  argus_shadow_source_state,
  argus_shadow_reports,
  posts
TO argus_runtime;
GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO argus_runtime;

COMMIT;
