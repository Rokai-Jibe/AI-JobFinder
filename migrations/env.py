import os

from alembic import context
from sqlalchemy import create_engine, text

from jobfinder import models  # noqa: F401  (enregistre les tables)
from jobfinder.config import get_settings
from jobfinder.database import Base

target_metadata = Base.metadata


def grant_to_app_role(connection):
    """Donne au rôle de l'application (non propriétaire) l'accès aux tables, après chaque migration."""
    role = os.environ.get("APP_DB_ROLE", "jobfinder_app")
    if connection.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
        q = '"' + role.replace('"', '""') + '"'
        connection.execute(text(f"GRANT USAGE ON SCHEMA public TO {q}"))
        connection.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {q}"))
        connection.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {q}"))
        connection.execute(text(f"GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {q}"))
        connection.execute(text(f"REVOKE ALL ON alembic_version FROM {q}"))


def run_migrations_online():
    engine = create_engine(get_settings().migration_database_url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
            grant_to_app_role(connection)


run_migrations_online()
