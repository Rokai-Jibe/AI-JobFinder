-- Creates (if needed) the role used by the application: WITHOUT special rights, so row-level security applies to it.
-- Development: run by start-dev.sh. Docker setup: scripts/prepare_db.py does this.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'jobfinder_app') THEN
    CREATE ROLE jobfinder_app LOGIN PASSWORD 'jobfinder_app' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
END $$;
GRANT CONNECT ON DATABASE jobfinder TO jobfinder_app;
