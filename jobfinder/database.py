from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy import event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_factory = None


def get_engine():
    global _engine, _factory
    if _engine is None:
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=10, max_overflow=10)
        _factory = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def SessionLocal():
    get_engine()
    return _factory()


def reset_engine():
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = _factory = None


@contextmanager
def session_scope():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except BaseException:
        s.rollback()
        raise
    finally:
        s.close()


def get_db():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except BaseException:
        s.rollback()
        raise
    finally:
        s.close()


@event.listens_for(Session, "after_begin")
def _apply_row_level_security(session, transaction, connection):
    """À chaque transaction : indique à PostgreSQL pour quel utilisateur on travaille (valeur vide = aucune ligne visible)."""
    uid = session.info.get("user_id")
    connection.exec_driver_sql("SELECT set_config('app.user_id', %s, true)", (str(int(uid)) if uid is not None else "",))


def user_session(user_id: int):
    """Session dont toutes les requêtes sont limitées (par PostgreSQL lui-même) aux données de cet utilisateur."""
    s = SessionLocal()
    s.info["user_id"] = int(user_id)
    return s


def check_database_role():
    """Renvoie un message d'alerte si le rôle de l'application contourne la sécurité par ligne."""
    from sqlalchemy import text
    with SessionLocal() as db:
        row = db.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).first()
    return "Le rôle PostgreSQL de l'application est superutilisateur ou BYPASSRLS : l'isolation par ligne est INACTIVE." if row and row[0] else None
