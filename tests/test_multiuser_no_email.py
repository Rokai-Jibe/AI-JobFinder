"""Serveur maison sans e-mail : l'administrateur ajoute les comptes (page admin ou console), l'inscription libre reste fermée."""
import importlib
import logging

import psycopg
import pytest
from fastapi.testclient import TestClient

from jobfinder import crypto, mailer
from jobfinder.config import reload_settings
from .conftest import ADMIN_URL, H, TEST_DB, login
from .test_isolation import Person, alice, bob, legacy_app, owner_sql  # noqa: F401

PW = "correct horse battery"


def owner_exec(query, params=()):
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:
        c.execute(query, params)


@pytest.fixture
def admin(legacy_app):
    p = Person(legacy_app, "root@example.com")
    owner_exec("UPDATE users SET role='admin' WHERE id=%s", (p.id,))
    yield p
    p.c.__exit__(None, None, None)


def new_client(app):
    c = TestClient(app, base_url="https://testserver")
    c.__enter__()
    return c


# ============================================================ l'admin crée des comptes
def test_admin_creates_a_working_confirmed_account_without_email(admin, legacy_app):
    mailer.OUTBOX.clear()                                                         # (la fixture a envoyé la confirmation de l'admin lui-même)
    r = admin.post("/api/admin/users", {"email": "Marie@Example.com", "password": "ein langes passwort 42"})
    assert r.status_code == 200, r.text
    u = r.json()["user"]
    assert u["email"] == "marie@example.com" and u["role"] == "user" and u["confirmed"] is True and u["is_active"] is True
    assert mailer.OUTBOX == []                                                    # aucun e-mail n'a été nécessaire
    c = new_client(legacy_app)
    r = login(c, email="marie@example.com", password="ein langes passwort 42")
    assert r.status_code == 200
    assert c.get("/api/auth/me").json()["role"] == "user"
    assert c.get("/api/admin/overview").status_code == 403                        # compte ordinaire : pas d'accès admin
    assert c.get("/api/companies").json() == [] and c.get("/api/jobs").json() == []
    c.__exit__(None, None, None)


def test_admin_can_create_another_admin_and_users_are_isolated(admin, alice, legacy_app):
    alice.post("/api/companies", {"name": "Alice Corp", "url": "https://alice-corp.example"})
    assert admin.post("/api/admin/users", {"email": "boss2@example.com", "password": PW + " 2", "role": "admin"}).json()["user"]["role"] == "admin"
    c = new_client(legacy_app)
    assert login(c, email="boss2@example.com", password=PW + " 2").status_code == 200
    assert c.get("/api/admin/overview").status_code == 200
    assert c.get("/api/companies").json() == []                                    # un 2e admin ne voit pas les données d'Alice non plus
    c.__exit__(None, None, None)


def test_create_user_validation_and_access(admin, alice):
    ok = {"email": "x@example.com", "password": "ein langes passwort 42"}
    assert admin.post("/api/admin/users", ok).status_code == 200
    assert admin.post("/api/admin/users", ok).status_code == 409                   # déjà existant
    assert admin.post("/api/admin/users", {**ok, "email": "X@EXAMPLE.com"}).status_code == 409   # insensible à la casse
    assert admin.post("/api/admin/users", {"email": "y@example.com", "password": "court"}).json()["code"] == "password_too_short"
    assert admin.post("/api/admin/users", {"email": "z@example.com", "password": "z@example.com"}).status_code == 400
    assert admin.post("/api/admin/users", {"email": "pasunemail", "password": PW}).json()["code"] == "invalid_email"
    for bad in ("jb@local", "jb@home.local", "jb@localhost", "jb@jobfinder.test", "jb@", "@x.com", "jb @x.com"):
        r = admin.post("/api/admin/users", {"email": bad, "password": "ein langes passwort 42"})
        assert r.status_code in (400, 422), bad                                     # refusé : impossible de s'y connecter ensuite
        assert owner_sql("SELECT count(*) FROM users WHERE email=%s", (bad,))[0][0] == 0, bad
    assert admin.post("/api/admin/users", {**ok, "email": "w@example.com", "role": "superadmin"}).status_code == 422
    assert admin.post("/api/admin/users", {**ok, "email": "w@example.com", "is_active": False}).status_code == 422
    assert alice.post("/api/admin/users", {**ok, "email": "v@example.com"}).status_code == 403   # un utilisateur ne crée pas de comptes
    assert owner_sql("SELECT count(*) FROM users WHERE email='v@example.com'")[0][0] == 0
    r = admin.c.post("/api/admin/users", json={**ok, "email": "u@example.com"}, headers=H)       # sans CSRF
    assert r.status_code == 403


def test_passwords_are_stored_hashed(admin):
    admin.post("/api/admin/users", {"email": "h@example.com", "password": "ein langes passwort 42"})
    stored = owner_sql("SELECT password_hash FROM users WHERE email='h@example.com'")[0][0]
    assert stored.startswith("$argon2") and "langes passwort" not in stored


# ============================================================ mot de passe défini par l'admin
def test_admin_sets_a_password_closes_sessions_and_unlocks(admin, alice, legacy_app):
    owner_exec("UPDATE users SET failed_logins=5, locked_until=now() + interval '10 minutes' WHERE id=%s", (alice.id,))
    assert alice.get("/api/companies").status_code == 200
    r = admin.post(f"/api/admin/users/{alice.id}/password", {"password": "nouveau mot de passe 77"})
    assert r.status_code == 200 and r.json()["user"]["locked"] is False
    assert alice.get("/api/companies").status_code == 401                           # ses sessions sont fermées
    c = new_client(legacy_app)
    assert login(c, email="alice@example.com", password=PW).status_code in (400, 401, 403)          # l'ancien ne marche plus
    assert login(c, email="alice@example.com", password="nouveau mot de passe 77").status_code == 200
    c.__exit__(None, None, None)


def test_set_password_guards(admin, alice):
    assert admin.post(f"/api/admin/users/{admin.id}/password", {"password": "nouveau mot de passe 77"}).json()["code"] == "use_account_page"
    assert admin.post("/api/admin/users/99999/password", {"password": "nouveau mot de passe 77"}).status_code == 404
    assert admin.post(f"/api/admin/users/{alice.id}/password", {"password": "court"}).status_code == 400
    assert admin.post(f"/api/admin/users/{alice.id}/password", {"password": "nouveau mot de passe 77", "role": "admin"}).status_code == 422
    assert alice.post(f"/api/admin/users/{admin.id}/password", {"password": "hacked hacked hacked"}).status_code == 403
    assert alice.get("/api/companies").status_code == 200                           # rien n'a changé pour Alice


# ============================================================ configuration « sans e-mail »
def _prod(monkeypatch, **extra):
    env = {"APP_ENV": "production", "SECRET_KEY": "x" * 40, "APP_BASE_URL": "https://jobs.example.ts.net", "CRAWLER_CONTACT": "Rokai-Jibe",
           "APP_ENCRYPTION_KEY": crypto.generate_key(), "EMAIL_BACKEND": "disabled", "SIGNUP_MODE": "closed", **extra}
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_disabled_email_is_allowed_in_production_only_with_closed_signup(monkeypatch):
    _prod(monkeypatch)
    cfg = reload_settings()
    assert cfg.email_backend == "disabled" and cfg.signup_mode == "closed"
    for mode in ("invite", "open"):
        monkeypatch.setenv("SIGNUP_MODE", mode)
        with pytest.raises(RuntimeError, match="SIGNUP_MODE=closed"):
            reload_settings()
    monkeypatch.setenv("SIGNUP_MODE", "closed")
    monkeypatch.setenv("EMAIL_BACKEND", "console")
    with pytest.raises(RuntimeError, match="console"):
        reload_settings()                                                            # la console reste interdite en production
    monkeypatch.setenv("EMAIL_BACKEND", "nimportequoi")
    with pytest.raises(RuntimeError):
        reload_settings()


def test_mailer_does_nothing_when_disabled_and_never_logs_the_secret_link(monkeypatch, caplog, capsys):
    monkeypatch.setenv("EMAIL_BACKEND", "disabled")
    reload_settings()
    caplog.set_level(logging.DEBUG)
    mailer.send_mail("a@example.com", "reset", "de", "https://x.example/reset#token=SECRET-TOKEN-123")
    assert "SECRET-TOKEN-123" not in caplog.text and "SECRET-TOKEN-123" not in capsys.readouterr().out
    assert mailer.OUTBOX == []


def test_public_config_tells_the_pages_whether_email_works(legacy_app, monkeypatch):
    with TestClient(legacy_app, base_url="https://testserver") as c:
        assert c.get("/api/auth/config").json()["email_enabled"] is True
        monkeypatch.setenv("EMAIL_BACKEND", "disabled")
        reload_settings()
        cfg = c.get("/api/auth/config").json()
        assert cfg["signup_mode"] == "invite" and cfg["email_enabled"] is False and cfg["version"] == "2026.12.1-beta"
        assert c.post("/api/auth/register", json={"email": "n@example.com", "password": PW, "invite_code": "x"}, headers=H).status_code in (200, 400, 403)
    js = open("static/auth.js", encoding="utf-8").read()
    assert "email_enabled" in js and "no_email" in js


def test_public_registration_stays_closed_on_the_home_server(legacy_app, monkeypatch):
    monkeypatch.setenv("EMAIL_BACKEND", "disabled")
    monkeypatch.setenv("SIGNUP_MODE", "closed")
    reload_settings()
    with TestClient(legacy_app, base_url="https://testserver") as c:
        r = c.post("/api/auth/register", json={"email": "intruder@example.com", "password": PW}, headers=H)
        assert r.status_code == 403 and r.json()["code"] == "signup_closed"
    assert owner_sql("SELECT count(*) FROM users WHERE email='intruder@example.com'")[0][0] == 0


# ============================================================ console
def test_console_create_user_and_set_password(admin, legacy_app, capsys):
    manage = importlib.import_module("manage")
    manage.create_user(type("A", (), {"email": "Console@Example.com", "password": "ein langes passwort 42"}))
    assert "Account created" in capsys.readouterr().out
    c = new_client(legacy_app)
    assert login(c, email="console@example.com", password="ein langes passwort 42").status_code == 200
    with pytest.raises(SystemExit):
        manage.create_user(type("A", (), {"email": "console@example.com", "password": "ein langes passwort 42"}))   # existe déjà
    with pytest.raises(SystemExit):
        manage.create_user(type("A", (), {"email": "weak@example.com", "password": "court"}))
    manage.set_password(type("A", (), {"email": "console@example.com", "password": "encore un autre mot 99"}))
    assert c.get("/api/companies").status_code == 401                                # sessions fermées
    assert login(c, email="console@example.com", password="encore un autre mot 99").status_code == 200
    with pytest.raises(SystemExit):
        manage.set_password(type("A", (), {"email": "inconnu@example.com", "password": "encore un autre mot 99"}))
    c.__exit__(None, None, None)


# ============================================================ Chromium en conteneur
def test_chromium_launch_options(monkeypatch):
    from jobfinder.browser import launch_kwargs
    k = launch_kwargs()
    assert "--no-sandbox" not in k["args"] and k["chromium_sandbox"] is True        # en dehors de Docker : bac à sable actif
    monkeypatch.setenv("CHROMIUM_NO_SANDBOX", "true")
    reload_settings()
    k = launch_kwargs()
    assert "--no-sandbox" in k["args"] and k["chromium_sandbox"] is False and "--disable-dev-shm-usage" in k["args"]


def test_admin_page_has_the_user_creation_form():
    html = open("static/admin.html", encoding="utf-8").read()
    js = open("static/admin.js", encoding="utf-8").read()
    for needle in ('id="userForm"', 'id="uEmail"', 'id="uPw"', 'id="uRole"'):
        assert needle in html, needle
    assert "/api/admin/users/${u.id}/password" in js and "innerHTML" not in js


def test_console_refuses_emails_the_login_page_would_refuse(admin, legacy_app, monkeypatch):
    """Sinon on pourrait créer un compte … avec lequel il est impossible de se connecter."""
    manage = importlib.import_module("manage")
    asked = []
    monkeypatch.setattr(manage.getpass, "getpass", lambda prompt="": asked.append(prompt) or "ein langes passwort 42")
    for bad in ("jb@local", "jb@home.local", "jb@localhost", "jb", "jb@jobfinder.test"):
        for fn in (manage.create_admin, manage.create_user):
            with pytest.raises(SystemExit) as exc:
                fn(type("A", (), {"email": bad, "password": None}))
            assert "Address rejected" in str(exc.value), (fn.__name__, bad)
        assert owner_sql("SELECT count(*) FROM users WHERE email=%s", (bad,))[0][0] == 0
    assert asked == [], "l'adresse doit être vérifiée AVANT de demander le mot de passe"
    for good in ("jb@maison.fr", "Anna-Marie+job@icloud.com", "moi@moi.moi", "jb@example.com"):   # ce que la page de connexion accepte, la console l'accepte
        manage.create_user(type("A", (), {"email": good, "password": "ein langes passwort 42"}))
        c = new_client(legacy_app)
        assert login(c, email=good.lower(), password="ein langes passwort 42").status_code == 200, good
        c.__exit__(None, None, None)
