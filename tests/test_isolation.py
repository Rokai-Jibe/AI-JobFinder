"""Preuve que l'utilisateur A ne peut ni lire, ni modifier, ni supprimer les données de B (et inversement)."""
import ast
import hashlib
import json
import re
import sqlite3
from io import BytesIO
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import text

from jobfinder.context import reset_current_user, set_current_user
from jobfinder.database import SessionLocal, user_session
from jobfinder.repo import Repo
from .conftest import ADMIN_URL, H, TEST_DB, login, make_invite, register_and_confirm

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def legacy_app():
    from jobfinder.main import create_app
    return create_app(legacy=True)


class Person:
    """Un navigateur connecté (cookies + jeton CSRF)."""

    def __init__(self, app, email):
        self.c = TestClient(app, base_url="https://testserver")
        self.c.__enter__()
        register_and_confirm(self.c, email=email)
        self.csrf = login(self.c, email=email).json()["csrf_token"]
        self.email = email
        self.id = self.c.get("/api/auth/me").json()["id"]

    def _h(self):
        return {**H, "X-CSRF-Token": self.csrf}

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, json=None, **kw):
        return self.c.post(url, json=json, headers=self._h(), **kw)

    def put(self, url, json=None, **kw):
        return self.c.put(url, json=json, headers=self._h(), **kw)

    def patch(self, url, json=None, **kw):
        return self.c.patch(url, json=json, headers=self._h(), **kw)


@pytest.fixture
def alice(legacy_app):
    p = Person(legacy_app, "alice@example.com")
    yield p
    p.c.__exit__(None, None, None)


@pytest.fixture
def bob(legacy_app):
    p = Person(legacy_app, "bob@example.com")
    yield p
    p.c.__exit__(None, None, None)


def seed_alice(alice):
    assert alice.post("/api/companies", {"name": "Alice Corp", "url": "https://alice-corp.example", "ort": "Musterstadt"}).status_code == 200
    company = alice.get("/api/companies").json()[0]
    assert alice.put("/api/settings/texts", {"profile": "PROFIL SECRET D'ALICE", "criteria": "CRITERES D'ALICE"}).status_code == 200
    assert alice.post("/api/jobs/manual", {"company": "Alice Corp", "title": "Chef de projet secret", "score": 88}).status_code == 200
    job = alice.get("/api/jobs").json()[0]
    return company, job


def owner_sql(query, params=()):
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:
        return c.execute(query, params).fetchall()


# ----------------------------------------------------------------- API : lecture

def test_new_account_is_empty_and_has_no_personal_text(alice):
    assert alice.get("/api/companies").json() == []
    assert alice.get("/api/jobs").json() == []
    s = alice.get("/api/settings").json()
    assert s["profile"] == "" and s["criteria"] == ""
    assert "Projektleiter" not in json.dumps(s)


def test_b_cannot_read_a_data(alice, bob):
    company, job = seed_alice(alice)
    assert bob.get("/api/companies").json() == []
    assert bob.get("/api/jobs").json() == []
    assert bob.get("/api/categories").json() == []
    s = bob.get("/api/settings").json()
    assert s["profile"] == "" and s["criteria"] == ""
    p = bob.get("/api/progress").json()
    assert p["jobs"] == [] and p["cumulative"]["calls"] == 0
    assert "SECRET" not in json.dumps(p) and "Alice" not in bob.get("/api/jobs?q=alice").text
    wb = load_workbook(BytesIO(bob.get("/api/export/beworben.xlsx").content))
    assert wb.active.max_row == 1   # seulement l'en-tête


def test_a_still_sees_own_data(alice, bob):
    seed_alice(alice)
    assert alice.get("/api/settings").json()["profile"] == "PROFIL SECRET D'ALICE"
    assert len(alice.get("/api/jobs").json()) == 1


# ----------------------------------------------------------------- API : modification / IDs devinés

def test_b_cannot_modify_a_company_by_guessed_id(alice, bob):
    company, job = seed_alice(alice)
    body = {"name": "HACKED", "url": "https://evil.example", "career_url": "", "tags": [], "active": False, "favorite": True}
    r = bob.put(f"/api/companies/{company['id']}", body)
    assert r.status_code == 404
    for guess in range(1, 6):   # essais d'identifiants voisins
        assert bob.put(f"/api/companies/{guess}", body).status_code == 404
    after = alice.get("/api/companies").json()[0]
    assert after["name"] == "Alice Corp" and after["url"] == "https://alice-corp.example" and after["active"] == 1


def test_b_cannot_modify_a_job_by_guessed_id(alice, bob):
    company, job = seed_alice(alice)
    assert bob.patch(f"/api/jobs/{job['id']}", {"score": 1, "note": "HACKED"}).status_code == 404
    assert bob.put(f"/api/jobs/{job['id']}", {"score": 1}).status_code == 404
    assert bob.post(f"/api/jobs/{job['id']}/status", {"status": "absage"}).status_code == 404
    after = alice.get("/api/jobs").json()[0]
    assert after["score"] == 88 and after["status"] == "offen" and after["note"] in ("", None)


def test_b_bulk_and_url_based_actions_do_not_touch_a(alice, bob):
    company, job = seed_alice(alice)
    url = company["url"]
    assert bob.put("/api/companies/active/bulk", {"urls": [url], "active": False}).json()["updated"] == 0
    assert bob.put("/api/companies/branche", {"url": url, "branche": "HACK"}).status_code == 404
    assert bob.post("/api/companies/no-careers/reset", {"url": url}).json()["reset"] == 0
    assert bob.post("/api/companies/no-careers/reset", {"url": None}).json()["reset"] == 0
    after = alice.get("/api/companies").json()[0]
    assert after["active"] == 1 and after["branche"] is None


def test_b_reassess_on_a_job_is_404_or_refused(alice, bob):
    company, job = seed_alice(alice)
    r = bob.post(f"/api/jobs/reassess/{job['id']}", {"model": "claude-haiku-5-5"})
    assert r.status_code in (400, 404)   # 400 = pas de clé pour ce modèle (avant même de chercher l'offre)
    assert alice.get("/api/jobs").json()[0]["score"] == 88


def test_same_company_and_job_for_two_users_do_not_collide(alice, bob):
    seed_alice(alice)
    assert bob.post("/api/companies", {"name": "Alice Corp", "url": "https://alice-corp.example"}).status_code == 200
    assert bob.post("/api/jobs/manual", {"company": "Alice Corp", "title": "Chef de projet secret", "score": 12}).status_code == 200
    bj = bob.get("/api/jobs").json()
    assert len(bj) == 1 and bj[0]["score"] == 12
    bob.post(f"/api/jobs/{bj[0]['id']}/status", {"status": "beworben"})
    aj = alice.get("/api/jobs").json()[0]
    assert aj["score"] == 88 and aj["status"] == "offen"


def test_settings_are_per_user(alice, bob):
    seed_alice(alice)
    bob.put("/api/settings/texts", {"profile": "profil de bob", "criteria": ""})
    bob.put("/api/settings", {"home_location": "Berlin", "max_minutes": 50})
    assert alice.get("/api/settings").json()["profile"] == "PROFIL SECRET D'ALICE"
    assert alice.get("/api/settings").json()["home_location"] != "Berlin"


# ----------------------------------------------------------------- toutes les routes exigent un compte

def test_every_route_rejects_anonymous_requests(legacy_app):
    import backend
    from jobfinder.middleware import PUBLIC_PATHS
    anon = TestClient(legacy_app, base_url="https://testserver")
    with anon:
        checked = 0
        for route in backend.app.routes:
            path = getattr(route, "path", None)
            if not path or path in PUBLIC_PATHS:
                continue
            url = re.sub(r"\{[^}]+\}", "x", path)
            for method in getattr(route, "methods", {"GET"}) - {"HEAD", "OPTIONS"}:
                r = anon.request(method, url, headers=H, follow_redirects=False)
                assert r.status_code in (401, 302), f"{method} {path} accessible sans compte : {r.status_code}"
                checked += 1
        assert checked > 30


# ----------------------------------------------------------------- couche d'accès + base de données

def test_data_layer_fails_closed_without_user():
    import db
    with pytest.raises(PermissionError):
        db.list_jobs()
    with pytest.raises(PermissionError):
        db.get_setting("profile")


def test_repo_scoping_by_id(alice, bob):
    company, job = seed_alice(alice)
    r = Repo(bob.id)
    assert r.get_job(job["id"]) is None and not r.job_exists(job["id"])
    assert r.update_job(job["id"], {"score": 1}) is False
    assert r.set_status(job["id"], "absage") is False
    assert r.list_jobs() == [] and r.list_companies() == []
    assert r.update_company(company["id"], {"name": "x", "url": "https://x.example"}) is False
    assert Repo(alice.id).get_job(job["id"]) is not None


def test_database_row_level_security(alice, bob):
    seed_alice(alice)
    s = user_session(bob.id)
    assert s.execute(text("SELECT count(*) FROM jobs")).scalar() == 0                # SQL brut, sans WHERE
    assert s.execute(text("SELECT count(*) FROM companies")).scalar() == 0
    assert s.execute(text("UPDATE jobs SET note='HACK'")).rowcount == 0
    assert s.execute(text("DELETE FROM jobs")).rowcount == 0
    with pytest.raises(Exception):   # écrire une ligne au nom d'un autre utilisateur est refusé par PostgreSQL
        s.execute(text("INSERT INTO companies(user_id,name,url,created) VALUES(:u,'x','https://x.y',1)"), {"u": alice.id})
        s.commit()
    s.rollback()
    s.close()
    anonymous = SessionLocal()   # aucune identité => aucune ligne visible
    for table in ("jobs", "companies", "user_settings", "company_state", "run_totals"):
        assert anonymous.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
    anonymous.close()
    assert owner_sql("SELECT count(*) FROM jobs WHERE user_id=%s", (alice.id,))[0][0] == 1   # intact


def test_application_role_cannot_bypass_rls():
    from jobfinder.database import check_database_role
    assert check_database_role() is None


def test_all_business_tables_have_cascade_fk_and_forced_rls():
    from jobfinder.models import BUSINESS_TABLES
    for t in BUSINESS_TABLES:
        rls = owner_sql("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname=%s", (t,))[0]
        assert rls == (True, True), t
        fk = owner_sql("""SELECT confdeltype FROM pg_constraint WHERE conrelid=%s::regclass AND contype='f'
                          AND conkey = (SELECT array_agg(attnum) FROM pg_attribute WHERE attrelid=%s::regclass AND attname='user_id')""", (t, t))
        assert fk and fk[0][0] == "c", f"{t}: pas de ON DELETE CASCADE sur user_id"


def test_business_models_only_used_inside_repo():
    """Aucune route ne peut « oublier un filtre » : seuls repo.py, models.py, les migrations et les tests voient les tables métier."""
    names = {"Company", "Job", "CompanyState", "RunTotal", "UserSetting", "ProviderKey", "Task"}
    allowed = {ROOT / "jobfinder" / "repo.py", ROOT / "jobfinder" / "models.py"}
    for path in list(ROOT.glob("*.py")) + list((ROOT / "jobfinder").glob("*.py")):
        if path in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("models"):
                assert not (names & {a.name for a in node.names}), f"{path.name} importe un modèle métier"


def test_deleting_account_cascades_everything(alice, bob):
    seed_alice(alice)
    bob.post("/api/jobs/manual", {"company": "Bob Ltd", "title": "Job de bob"})
    Repo(alice.id).save_run_totals(1.0, "m", 1, 0, 10, 10, 0.5)
    Repo(alice.id).set_company_state("k", "h", "s", "m")
    Repo(alice.id).enqueue_task("search", {"name": "A"})
    assert alice.put("/api/account/keys/anthropic", {"key": "sk-ant-api03-ALICEKEY1234"}).status_code == 200
    assert alice.post("/api/auth/delete-account", {"password": "correct horse battery"}).status_code == 200
    for t in ("jobs", "companies", "user_settings", "company_state", "run_totals", "provider_keys", "tasks"):
        assert owner_sql(f"SELECT count(*) FROM {t} WHERE user_id=%s", (alice.id,))[0][0] == 0, t
    assert owner_sql("SELECT count(*) FROM jobs WHERE user_id=%s", (bob.id,))[0][0] == 1


def test_costs_are_per_user(alice, bob):
    Repo(alice.id).save_run_totals(1.0, "m", 3, 1, 100, 50, 1.25)
    assert Repo(bob.id).cumulative_totals()["calls"] == 0
    assert Repo(alice.id).cumulative_totals()["estimated_usd"] == 1.25


def test_analysis_hash_is_per_user(alice, bob):
    Repo(alice.id).set_company_state("https://x.example", "hashA", "settingsA", "m")
    assert Repo(bob.id).company_state("https://x.example") is None


# ----------------------------------------------------------------- import SQLite

def make_sqlite(path):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE jobs(id TEXT PRIMARY KEY, company TEXT, company_url TEXT, title TEXT, url TEXT, location TEXT, summary TEXT, score INTEGER,
        reason TEXT, tags_matched TEXT, minutes INTEGER, first_seen REAL, last_seen REAL, status TEXT DEFAULT 'offen', note TEXT DEFAULT '',
        is_manual INTEGER NOT NULL DEFAULT 0, manual_score_override INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE companies(id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL, ort TEXT, created REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1, tags TEXT DEFAULT '[]');
    CREATE TABLE company_state(company_key TEXT PRIMARY KEY, text_hash TEXT NOT NULL, settings_hash TEXT NOT NULL, analyzed_at REAL NOT NULL, model TEXT NOT NULL);
    CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE run_totals(id INTEGER PRIMARY KEY, started REAL NOT NULL, model TEXT NOT NULL, calls INTEGER, skipped INTEGER, input_tokens INTEGER, output_tokens INTEGER, estimated_usd REAL);
    INSERT INTO jobs(id,company,company_url,title,url,score,reason,tags_matched,first_seen,last_seen) VALUES('abc123','ACME','https://acme.example','PM','https://acme.example/j1',77,'ok','["x"]',1,2);
    INSERT INTO jobs(id,company,company_url,title,url,score,reason,tags_matched,first_seen,last_seen) VALUES('def456','ACME','https://acme.example','QA','https://acme.example/j2',NULL,'','[]',1,2);
    INSERT INTO companies VALUES(1,'ACME','https://acme.example','Ulm',5,1,'[]');
    INSERT INTO companies VALUES(2,'Beta','https://beta.example','Bonn',6,0,'[]');
    INSERT INTO company_state VALUES('https://acme.example','h','s',3,'m');
    INSERT INTO settings VALUES('profile','"MON PROFIL IMPORTÉ"');
    INSERT INTO settings VALUES('criteria','"mes critères"');
    INSERT INTO settings VALUES('home_location','"Musterstadt"');
    INSERT INTO settings VALUES('max_minutes','40');
    INSERT INTO run_totals VALUES(1,5,'m',2,0,100,50,0.7);
    """)
    c.commit()
    c.close()


def test_import_sqlite_into_one_account_only(alice, bob, tmp_path, capsys):
    import importlib
    src = tmp_path / "old.db"
    make_sqlite(src)
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    manage = importlib.import_module("manage")
    args = type("A", (), {"file": str(src), "user": "alice@example.com"})
    manage.import_sqlite(args)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before   # la source n'est pas modifiée
    counts = Repo(alice.id).count_rows()
    assert counts["jobs"] == 2 and counts["companies"] == 2 and counts["company_state"] == 1 and counts["run_totals"] == 1
    assert Repo(bob.id).count_rows()["jobs"] == 0 and Repo(bob.id).count_rows()["companies"] == 0
    assert alice.get("/api/settings").json()["profile"] == "MON PROFIL IMPORTÉ"
    assert alice.get("/api/settings").json()["max_minutes"] == 40
    jobs = {j["id"]: j for j in alice.get("/api/jobs").json()}
    assert jobs["abc123"]["score"] == 77 and jobs["abc123"]["tags_matched"] == ["x"]
    manage.import_sqlite(args)   # relancer l'import ne crée pas de doublons
    assert Repo(alice.id).count_rows()["jobs"] == 2 and Repo(alice.id).count_rows()["companies"] == 2
    assert bob.get("/api/jobs").json() == []
