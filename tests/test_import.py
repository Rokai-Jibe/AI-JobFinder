"""Import d'une ancienne base jobfinder.db depuis l'interface : ajouter sans rien écraser, remplacer, atomicité, sécurité."""
import hashlib
import io
import json
import sqlite3
import time
from pathlib import Path

import pytest

from jobfinder import tasks
from jobfinder.config import reload_settings
from jobfinder.repo import Repo
from .conftest import H
from .test_isolation import Person, alice, bob, legacy_app, make_sqlite, owner_sql  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
REAL_DB = ROOT / "jobfinder.db"
URL = "/api/account/import"


@pytest.fixture
def old_db(tmp_path):
    p = tmp_path / "old.db"
    make_sqlite(p)
    return p


def upload(person, path, dry_run=True, mode="merge", settings=True, confirm=False, data=None, extra=None):
    q = f"?mode={mode}&dry_run={str(dry_run).lower()}&with_settings={str(settings).lower()}&confirm_replace={str(confirm).lower()}"
    body = Path(path).read_bytes() if data is None else data
    return person.c.post(URL + q, content=body, headers={**H, "X-CSRF-Token": person.csrf, "Content-Type": "application/octet-stream", **(extra or {})})


def counts(person):
    return Repo(person.id).count_rows()


def seed_existing(person):
    """Un compte qui a DÉJÀ des données et des statuts à ne pas écraser."""
    assert person.post("/api/companies", {"name": "ACME", "url": "https://acme.example", "ort": "Neu-Ulm"}).status_code == 200
    person.post("/api/jobs/manual", {"company": "Mon entreprise", "title": "Ma stelle", "score": 90})
    person.put("/api/settings/texts", {"profile": "MON PROFIL ACTUEL", "criteria": ""})


# ======================================================================= aperçu : rien n'est écrit

def test_preview_writes_nothing_and_reports_exact_counts(alice, old_db):
    r = upload(alice, old_db)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["dry_run"] is True and d["mode"] == "merge"
    t = d["tables"]
    assert (t["companies"]["in_file"], t["companies"]["added"]) == (2, 2)
    assert (t["jobs"]["in_file"], t["jobs"]["added"]) == (2, 2)
    assert (t["company_state"]["added"], t["run_totals"]["added"]) == (1, 1)
    assert set(d["settings_applied"]) == {"profile", "criteria", "home_location", "max_minutes"}
    assert counts(alice) == {"companies": 0, "jobs": 0, "company_state": 0, "run_totals": 0, "user_settings": 0, "provider_keys": 0}   # RIEN écrit
    assert alice.get("/api/settings").json()["profile"] == ""


def test_default_is_a_dry_run(alice, old_db):
    r = alice.c.post(URL, content=old_db.read_bytes(), headers={**H, "X-CSRF-Token": alice.csrf})    # sans paramètres
    assert r.status_code == 200 and r.json()["dry_run"] is True and counts(alice)["jobs"] == 0


# ======================================================================= ajouter (compléter)

def test_merge_adds_into_empty_account(alice, old_db):
    d = upload(alice, old_db, dry_run=False).json()
    assert d["dry_run"] is False
    assert counts(alice)["companies"] == 2 and counts(alice)["jobs"] == 2 and counts(alice)["company_state"] == 1 and counts(alice)["run_totals"] == 1
    assert alice.get("/api/settings").json()["profile"] == "MON PROFIL IMPORTÉ"
    jobs = {j["id"]: j for j in alice.get("/api/jobs").json()}
    assert jobs["abc123"]["score"] == 77 and jobs["abc123"]["tags_matched"] == ["x"]


def test_merge_never_overwrites_existing_data(alice, old_db):
    seed_existing(alice)
    alice.post("/api/companies", {"name": "Autre", "url": "https://autre.example"})
    key = Repo(alice.id)
    # un statut/une note que l'utilisateur a déjà posés sur une offre qui existe aussi dans l'ancien fichier
    key.insert_manual_job("abc123", {"company": "ACME", "title": "PM (version actuelle)", "score": 50, "note": "MA NOTE", "summary": "", "reason": "",
                                     "tags_matched": [], "model_used": "x", "contact_name": ""}, "https://acme.example/j1", "https://acme.example", time.time())
    assert alice.post("/api/jobs/abc123/status", {"status": "beworben"}).status_code == 200
    before = {j["id"]: j for j in alice.get("/api/jobs").json()}
    d = upload(alice, old_db, dry_run=False).json()
    t = d["tables"]
    assert t["jobs"]["added"] == 1 and t["jobs"]["existing"] == 1                  # « abc123 » existait : conservé tel quel
    assert t["companies"]["added"] == 1 and t["companies"]["existing"] == 1        # « ACME » existait déjà (même URL/nom)
    after = {j["id"]: j for j in alice.get("/api/jobs").json()}
    assert after["abc123"]["status"] == "beworben" and after["abc123"]["note"] == "MA NOTE" and after["abc123"]["score"] == 50
    assert after["abc123"]["title"] == before["abc123"]["title"]
    assert "def456" in after and len(after) == len(before) + 1
    acme = [c for c in alice.get("/api/companies").json() if c["name"] == "ACME"]
    assert len(acme) == 1 and acme[0]["ort"] == "Neu-Ulm"                          # pas écrasé par « Ulm »
    assert alice.get("/api/settings").json()["profile"] == "MON PROFIL ACTUEL"     # profil non vide : conservé
    assert alice.get("/api/settings").json()["home_location"] == "Musterstadt"          # lieu par défaut : complété
    assert "profile" not in d["settings_applied"] and "home_location" in d["settings_applied"]


def test_merge_is_idempotent_including_cost_history(alice, old_db):
    upload(alice, old_db, dry_run=False)
    first = counts(alice)
    d = upload(alice, old_db, dry_run=False).json()
    assert counts(alice) == first
    assert all(v["added"] == 0 for v in d["tables"].values())
    assert d["tables"]["run_totals"]["existing"] == 1                              # pas de coûts en double (budget mensuel)
    assert alice.get("/api/account/usage").json()["month_usd"] == 0                # (coût de 1970 : pas dans le mois courant)


def test_company_matching_by_name_or_domain(alice, old_db):
    alice.post("/api/companies", {"name": "Acme GmbH!", "url": "https://www.acme.example/karriere"})   # même domaine que « ACME »
    alice.post("/api/companies", {"name": "BETA", "url": "https://other-site.example"})                  # même nom que « Beta »
    d = upload(alice, old_db, dry_run=False).json()
    assert d["tables"]["companies"]["added"] == 0 and d["tables"]["companies"]["existing"] == 2
    assert counts(alice)["companies"] == 2


def test_settings_can_be_skipped(alice, old_db):
    d = upload(alice, old_db, dry_run=False, settings=False).json()
    assert d["settings_applied"] == [] and alice.get("/api/settings").json()["profile"] == ""


# ======================================================================= remplacer

def test_replace_needs_explicit_confirmation(alice, old_db):
    seed_existing(alice)
    r = upload(alice, old_db, dry_run=False, mode="replace", confirm=False)
    assert r.status_code == 400 and r.json()["code"] == "import_confirm_required"
    assert counts(alice)["jobs"] == 1 and counts(alice)["companies"] == 1            # rien supprimé
    assert upload(alice, old_db, dry_run=True, mode="replace").status_code == 200   # l'aperçu, lui, ne demande rien


def test_replace_preview_shows_what_would_be_deleted_without_deleting(alice, old_db):
    seed_existing(alice)
    d = upload(alice, old_db, dry_run=True, mode="replace").json()
    assert d["deleted"]["companies"] == 1 and d["deleted"]["jobs"] == 1
    assert counts(alice)["companies"] == 1 and counts(alice)["jobs"] == 1


def test_replace_swaps_the_data_for_this_account_only(alice, bob, old_db):
    seed_existing(alice)
    bob.post("/api/jobs/manual", {"company": "Bob SA", "title": "Job de Bob", "score": 60})
    bob.post("/api/companies", {"name": "Bob SA", "url": "https://bob.example"})
    d = upload(alice, old_db, dry_run=False, mode="replace", confirm=True).json()
    assert d["deleted"]["jobs"] == 1 and d["deleted"]["companies"] == 1
    titles = {j["title"] for j in alice.get("/api/jobs").json()}
    assert titles == {"PM", "QA"}                                                    # l'ancienne offre manuelle a disparu
    assert alice.get("/api/settings").json()["profile"] == "MON PROFIL IMPORTÉ"      # remplacement : le profil du fichier l'emporte
    assert [j["title"] for j in bob.get("/api/jobs").json()] == ["Job de Bob"]       # Bob : intact
    assert [c["name"] for c in bob.get("/api/companies").json()] == ["Bob SA"]


def test_replace_is_atomic_nothing_lost_if_it_fails(alice, old_db, monkeypatch):
    seed_existing(alice)
    from jobfinder import repo as repo_mod
    original = repo_mod._clean_row

    def boom(model, raw):
        if model.__name__ == "Job":
            raise RuntimeError("panne au milieu de l'import")
        return original(model, raw)
    monkeypatch.setattr(repo_mod, "_clean_row", boom)
    r = upload(alice, old_db, dry_run=False, mode="replace", confirm=True)
    assert r.status_code == 500 and r.json()["code"] == "import_failed"
    assert counts(alice)["companies"] == 1 and counts(alice)["jobs"] == 1            # les anciennes données sont TOUJOURS là
    assert alice.get("/api/settings").json()["profile"] == "MON PROFIL ACTUEL"
    assert "panne" not in r.text


# ======================================================================= isolation, accès, garde-fous

def test_import_is_authenticated_csrf_protected_and_scoped(alice, bob, old_db, legacy_app):
    from fastapi.testclient import TestClient
    with TestClient(legacy_app, base_url="https://testserver") as anon:
        assert anon.post(URL, content=old_db.read_bytes(), headers=H).status_code == 401
    r = alice.c.post(URL, content=old_db.read_bytes(), headers=H)                      # sans jeton CSRF
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"
    r = alice.c.post(URL, content=old_db.read_bytes(), headers={"Origin": "https://evil.example", "X-CSRF-Token": alice.csrf})
    assert r.status_code == 403
    upload(alice, old_db, dry_run=False)
    assert counts(bob)["jobs"] == 0 and counts(bob)["companies"] == 0 and bob.get("/api/jobs").json() == []


def test_import_refused_while_a_task_is_running(alice, old_db):
    Repo(alice.id).enqueue_task("search", {})
    r = upload(alice, old_db, dry_run=False)
    assert r.status_code == 409 and r.json()["code"] == "import_busy" and counts(alice)["jobs"] == 0


def test_source_file_is_not_modified_by_the_server(alice, old_db):
    before = hashlib.sha256(old_db.read_bytes()).hexdigest()
    upload(alice, old_db, dry_run=False)
    assert hashlib.sha256(old_db.read_bytes()).hexdigest() == before


def test_api_keys_are_never_imported(alice, tmp_path):
    p = tmp_path / "k.db"
    make_sqlite(p)
    c = sqlite3.connect(p)
    c.execute("INSERT INTO settings VALUES('anthropic_api_key', '\"sk-ant-api03-SECRET-FROM-FILE-0001\"')")
    c.execute("INSERT INTO settings VALUES('is_admin', 'true')")
    c.commit(); c.close()
    d = upload(alice, p, dry_run=False).json()
    assert set(d["settings_applied"]) == {"profile", "criteria", "home_location", "max_minutes"}
    assert alice.get("/api/account/keys").json()["keys"][0]["configured"] is False
    assert "SECRET-FROM-FILE" not in json.dumps(Repo(alice.id).export_all())
    assert alice.get("/api/auth/me").json()["role"] == "user"


# ======================================================================= fichiers invalides ou hostiles

@pytest.mark.parametrize("payload,code", [(b"", "import_empty"), (b"ceci n'est pas une base", "import_invalid_file"), (b"SQLite format 3\x00" + b"\xff" * 300, "import_invalid_file"),
                                          (b"<?php system($_GET['x']); ?>", "import_invalid_file"), (b"PK\x03\x04" + b"0" * 100, "import_invalid_file")])
def test_garbage_files_are_refused_cleanly(alice, payload, code):
    r = upload(alice, None, data=payload)
    assert r.status_code == 400 and r.json()["code"] == code
    assert counts(alice)["jobs"] == 0


def test_sqlite_without_jobfinder_tables_is_refused(alice, tmp_path):
    p = tmp_path / "other.db"
    c = sqlite3.connect(p); c.execute("CREATE TABLE contacts(name TEXT)"); c.execute("INSERT INTO contacts VALUES('x')"); c.commit(); c.close()
    r = upload(alice, p)
    assert r.status_code == 400 and r.json()["code"] == "import_empty"


def test_oversized_upload_is_refused(alice, old_db, monkeypatch):
    monkeypatch.setenv("MAX_IMPORT_BYTES", "2000")
    reload_settings()
    r = upload(alice, None, data=b"SQLite format 3\x00" + b"0" * 5000)
    assert r.status_code == 413
    assert upload(alice, None, data=b"SQLite format 3\x00" + b"0" * 5000, extra={"Content-Length": "5016"}).status_code == 413
    assert alice.c.post("/api/jobs/manual", content=b"{" + b" " * 3_000_000 + b"}", headers={**H, "X-CSRF-Token": alice.csrf}).status_code == 413   # les autres routes gardent la petite limite


def test_hostile_values_are_cleaned_not_trusted(alice, tmp_path):
    p = tmp_path / "evil.db"
    make_sqlite(p)
    c = sqlite3.connect(p)
    c.execute("INSERT INTO companies VALUES(3,'Evil','javascript:alert(1)','x',1,1,'[]')")                                 # URL dangereuse : refusée
    c.execute("INSERT INTO companies VALUES(4,'Local','http://127.0.0.1/admin','x',1,1,'[]')")                              # acceptée comme texte, JAMAIS appelée sans netguard
    c.execute("INSERT INTO companies VALUES(5,'','https://empty-name.example','x',1,1,'[]')")                               # nom vide : refusée
    c.execute("INSERT INTO jobs(id,company,title,url,score,first_seen,last_seen) VALUES('evil1','E','<img src=x onerror=alert(1)>','javascript:alert(1)','abc',1,2)")  # score non numérique
    c.execute("INSERT INTO jobs(id,company,title,url,score,summary,first_seen,last_seen) VALUES('big1','E','T','https://x.example',55,?,1,2)", ("A" * 500_000,))
    c.execute("INSERT INTO run_totals VALUES(9,7,'m',?,?,?,?,?)", ("n/a", 1, 1, 1, 1))
    c.execute("UPDATE settings SET value='999999' WHERE key='max_minutes'")
    c.execute("UPDATE settings SET value=? WHERE key='profile'", (json.dumps("P" * 50_000),))
    c.commit(); c.close()
    d = upload(alice, p, dry_run=False).json()
    assert d["tables"]["companies"]["invalid"] == 2
    names = {c["name"] for c in alice.get("/api/companies").json()}
    assert "Evil" not in names and "Local" in names and "" not in names
    jobs = {j["id"]: j for j in alice.get("/api/jobs").json()}
    assert jobs["evil1"]["url"] in (None, "") and jobs["evil1"]["score"] is None                                           # URL javascript: supprimée, score invalide ignoré
    assert len(jobs["big1"]["summary"]) <= 100_000
    s = alice.get("/api/settings").json()
    assert len(s["profile"]) == 8000 and s["max_minutes"] != 999999                                                       # bornes appliquées
    from jobfinder import netguard
    assert netguard.safe_url("http://127.0.0.1/admin") is None                                                           # l'URL importée reste bloquée à l'usage


# ======================================================================= ta vraie base (si elle est là)

@pytest.mark.skipif(not REAL_DB.exists(), reason="jobfinder.db absent")
def test_the_real_database_imports_completely(alice):
    before = hashlib.sha256(REAL_DB.read_bytes()).hexdigest()
    src = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
    expected = {t: src.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("companies", "jobs", "company_state", "run_totals")}
    src.close()
    preview = upload(alice, REAL_DB).json()
    assert {t: preview["tables"][t]["in_file"] for t in expected} == expected
    d = upload(alice, REAL_DB, dry_run=False).json()
    assert {t: d["tables"][t]["added"] + d["tables"][t]["existing"] + d["tables"][t]["invalid"] for t in expected} == expected
    got = counts(alice)
    assert got["companies"] + d["tables"]["companies"]["invalid"] >= expected["companies"] - 5
    assert got["jobs"] >= expected["jobs"] - d["tables"]["jobs"]["invalid"] and got["jobs"] > 3000
    assert all(d["tables"][t]["invalid"] == 0 for t in expected), {t: d["tables"][t] for t in expected}
    again = upload(alice, REAL_DB, dry_run=False).json()
    assert all(v["added"] == 0 for v in again["tables"].values())                                                         # relançable sans doublons
    assert alice.get("/api/settings").json()["profile"]
    assert hashlib.sha256(REAL_DB.read_bytes()).hexdigest() == before
    for other in alice.get("/api/jobs").json()[:50]:
        assert other["url"] is None or other["url"] == "" or other["url"].startswith(("http://", "https://"))


# ======================================================================= interface

def test_account_page_has_the_import_section_without_inline_code():
    html = (ROOT / "static" / "account.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "account.js").read_text(encoding="utf-8")
    for needle in ('id="impFile"', 'name="impMode"', 'id="impPreview"', 'id="impGo"', 'id="impConfirm"', 'id="impResult"'):
        assert needle in html, needle
    assert "innerHTML" not in js and "dry_run" in js and "confirm_replace" in js
    import re
    assert not re.search(r"\son[a-z]+\s*=", html, re.I)
    for k in ("import_invalid_file", "import_busy", "import_confirm_required", "import_failed"):
        assert js.count(k + ":") >= 2, k                       # traduit en DE et EN
    assert "imp_c_what:''" not in js
