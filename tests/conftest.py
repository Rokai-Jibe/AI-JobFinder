import os

import psycopg
import pytest

TEST_DB = "jobfinder_test"
ADMIN_URL = os.environ.get("TEST_PG_ADMIN", "postgresql://jobfinder:jobfinder@127.0.0.1:5433/postgres")
os.environ.update({
    "APP_ENV": "dev",
    # L'application tourne avec un rôle SANS droits spéciaux (comme en production) : la sécurité par ligne est donc réellement testée.
    "DATABASE_URL": f"postgresql+psycopg://jobfinder_app:jobfinder_app@127.0.0.1:5433/{TEST_DB}",
    "MIGRATION_DATABASE_URL": f"postgresql+psycopg://jobfinder:jobfinder@127.0.0.1:5433/{TEST_DB}",
    "SECRET_KEY": "test-secret-key-for-pytest-only-0123456789abcdef",
    "APP_BASE_URL": "https://testserver",
    "COOKIE_SECURE": "true",
    "EMAIL_BACKEND": "memory",
    "SIGNUP_MODE": "invite",
    "TRUSTED_PROXIES": "",
})
# L'ancien code charge .env (clés réelles) à l'import : on pré-remplit ces variables pour qu'elles restent vides pendant les tests.
for _k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "GROQ_API_KEY", "DASHSCOPE_API_KEY", "GOOGLE_MAPS_API_KEY"):
    os.environ[_k] = ""


@pytest.fixture(scope="session", autouse=True)
def database():
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {TEST_DB}")
        c.execute("""DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='jobfinder_app') THEN
                     CREATE ROLE jobfinder_app LOGIN PASSWORD 'jobfinder_app' NOSUPERUSER NOBYPASSRLS; END IF; END $$""")
        c.execute(f"GRANT CONNECT ON DATABASE {TEST_DB} TO jobfinder_app")
    from alembic import command
    from alembic.config import Config
    command.upgrade(Config("alembic.ini"), "head")   # teste aussi les migrations
    yield


@pytest.fixture(autouse=True)
def clean(database):
    from jobfinder import mailer
    from jobfinder.config import reload_settings
    reload_settings()
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:   # propriétaire : peut vider les tables
        c.execute("TRUNCATE users, rate_events RESTART IDENTITY CASCADE")
    mailer.OUTBOX.clear()
    from jobfinder import catalog
    catalog.invalidate()
    yield


@pytest.fixture
def app():
    from fastapi import Request
    from jobfinder.main import create_app
    a = create_app(legacy=False)

    @a.get("/api/dummy")
    def dummy(request: Request):
        return {"user": request.state.auth.user_id}

    @a.post("/api/dummy")
    def dummy_post(request: Request):
        return {"ok": True}

    @a.get("/api/test-crawl")
    def fake_crawl():
        return {"ok": True}
    return a


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient
    with TestClient(app, base_url="https://testserver") as c:
        yield c


H = {"Origin": "https://testserver"}


def make_invite(days=14):
    from datetime import timedelta
    from jobfinder import security
    from jobfinder.auth import now
    from jobfinder.database import SessionLocal
    from jobfinder.models import Invitation
    code = security.new_token()[:24]
    with SessionLocal() as db:
        db.add(Invitation(code_hash=security.hash_token(code), expires_at=now() + timedelta(days=days)))
        db.commit()
    return code


def register_and_confirm(client, email="a@example.com", password="correct horse battery"):
    from jobfinder import mailer
    r = client.post("/api/auth/register", json={"email": email, "password": password, "invite_code": make_invite()}, headers=H)
    assert r.status_code == 200, r.text
    link = mailer.OUTBOX[-1]["link"]
    token = link.split("#token=")[1]
    assert client.post("/api/auth/confirm", json={"token": token}, headers=H).status_code == 200
    return password


def login(client, email="a@example.com", password="correct horse battery"):
    r = client.post("/api/auth/login", json={"email": email, "password": password}, headers=H)
    return r
