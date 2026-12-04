"""Prepares the database before start-up (the "migrate" service): application role, migrations, verification.

 - creates (or updates the password of) the APP_DB_USER role: WITHOUT special rights, so it is subject to row-level security;
 - applies the Alembic migrations as the database owner (MIGRATION_DATABASE_URL);
 - refuses to continue if the application role bypasses row-level security.
Can be re-run at will (idempotent).
"""
import os
import sys

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql

from jobfinder.config import get_settings


def main():
    cfg = get_settings()
    user = os.environ.get("APP_DB_USER", "jobfinder_app")
    password = os.environ.get("APP_DB_PASSWORD", "")
    if len(password) < 16:
        sys.exit("APP_DB_PASSWORD missing or too short (16 characters minimum) - run ./jf init")
    url = cfg.migration_database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url, autocommit=True) as c:
        exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        c.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE")
                  .format(sql.Identifier(user), sql.Literal(password)))
        db = c.execute("SELECT current_database()").fetchone()[0]
        c.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(db), sql.Identifier(user)))
    os.environ["APP_DB_ROLE"] = user
    command.upgrade(Config("alembic.ini"), "head")        # also grants the role its rights on the tables
    with psycopg.connect(url, autocommit=True) as c:
        bad = c.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = %s", (user,)).fetchone()
    if bad is None or bad[0]:
        sys.exit("The application role bypasses row-level security: stopping.")
    print("Database ready: role", user, "(no special rights), migrations up to date.")


if __name__ == "__main__":
    main()
