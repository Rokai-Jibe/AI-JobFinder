from datetime import timedelta

from sqlalchemy import select, text

from jobfinder import mailer
from jobfinder.auth import now
from jobfinder.database import SessionLocal
from jobfinder.models import EmailToken, User, UserSession
from .conftest import H, login, make_invite, register_and_confirm


def test_register_requires_invite(client):
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery"}, headers=H)
    assert r.status_code == 400 and r.json()["code"] == "invite_required"
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery", "invite_code": "nope"}, headers=H)
    assert r.json()["code"] == "invite_invalid"


def test_invite_is_single_use(client):
    code = make_invite()
    ok = client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery", "invite_code": code}, headers=H)
    assert ok.status_code == 200
    again = client.post("/api/auth/register", json={"email": "b@example.com", "password": "correct horse battery", "invite_code": code}, headers=H)
    assert again.json()["code"] == "invite_invalid"


def test_expired_invite_refused(client):
    code = make_invite(days=-1)
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery", "invite_code": code}, headers=H)
    assert r.json()["code"] == "invite_invalid"


def test_closed_and_open_modes(client, monkeypatch):
    from jobfinder.config import reload_settings
    monkeypatch.setenv("SIGNUP_MODE", "closed")
    reload_settings()
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery"}, headers=H)
    assert r.status_code == 403
    monkeypatch.setenv("SIGNUP_MODE", "open")
    reload_settings()
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery"}, headers=H)
    assert r.status_code == 200


def test_password_is_hashed_with_argon2(client):
    register_and_confirm(client)
    with SessionLocal() as db:
        u = db.scalar(select(User))
        assert u.password_hash.startswith("$argon2id$") and "correct horse" not in u.password_hash


def test_weak_passwords_refused(client):
    for pw, code in (("short", "password_too_short"), ("1234567890123", "password_too_weak"), ("aaaaaaaaaaaa", "password_too_weak")):
        r = client.post("/api/auth/register", json={"email": "a@example.com", "password": pw, "invite_code": make_invite()}, headers=H)
        assert r.json()["code"] == code


def test_cannot_login_before_confirmation(client):
    client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery", "invite_code": make_invite()}, headers=H)
    r = login(client)
    assert r.status_code == 403 and r.json()["code"] == "email_not_confirmed"


def test_confirmation_token_single_use_and_expiry(client):
    client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery", "invite_code": make_invite()}, headers=H)
    token = mailer.OUTBOX[-1]["link"].split("#token=")[1]
    assert client.post("/api/auth/confirm", json={"token": token}, headers=H).status_code == 200
    assert client.post("/api/auth/confirm", json={"token": token}, headers=H).json()["code"] == "invalid_token"
    # jeton expiré
    client.post("/api/auth/register", json={"email": "b@example.com", "password": "correct horse battery", "invite_code": make_invite()}, headers=H)
    token2 = mailer.OUTBOX[-1]["link"].split("#token=")[1]
    with SessionLocal() as db:
        db.execute(text("UPDATE email_tokens SET expires_at = now() - interval '1 minute'"))
        db.commit()
    assert client.post("/api/auth/confirm", json={"token": token2}, headers=H).json()["code"] == "invalid_token"


def test_tokens_stored_hashed_and_link_uses_fragment(client):
    client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery", "invite_code": make_invite()}, headers=H)
    link = mailer.OUTBOX[-1]["link"]
    assert "/confirm#token=" in link and "?" not in link
    token = link.split("#token=")[1]
    with SessionLocal() as db:
        assert db.scalar(select(EmailToken.token_hash)) != token


def test_register_does_not_reveal_existing_email(client):
    register_and_confirm(client)
    mailer.OUTBOX.clear()
    r = client.post("/api/auth/register", json={"email": "a@example.com", "password": "another good password", "invite_code": make_invite()}, headers=H)
    assert r.status_code == 200 and r.json()["ok"]
    assert mailer.OUTBOX[-1]["kind"] == "exists"


def test_login_session_cookie_attributes_and_rotation(client):
    register_and_confirm(client)
    r = login(client)
    assert r.status_code == 200
    sc = r.headers["set-cookie"].lower()
    assert sc.startswith("__host-jf_session=") and "httponly" in sc and "secure" in sc and "samesite=lax" in sc and "path=/" in sc and "domain" not in sc
    first = client.cookies.get("__Host-jf_session")
    login(client)
    second = client.cookies.get("__Host-jf_session")
    assert first != second
    with SessionLocal() as db:
        assert len(db.scalars(select(UserSession)).all()) == 1   # l'ancienne session a été supprimée
    # l'ancien cookie ne marche plus
    client.cookies.clear()
    client.cookies.set("__Host-jf_session", first, domain="testserver.local")
    assert client.get("/api/dummy").status_code == 401


def test_login_errors_are_generic(client):
    register_and_confirm(client)
    wrong = login(client, password="wrong password here")
    unknown = login(client, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_lockout_after_failed_logins(client):
    register_and_confirm(client)
    for _ in range(5):
        assert login(client, password="wrong password here").status_code == 401
    assert login(client).status_code == 401   # même le bon mot de passe est refusé pendant le verrouillage
    with SessionLocal() as db:
        db.execute(text("UPDATE users SET locked_until = now() - interval '1 second'"))
        db.commit()
    assert login(client).status_code == 200


def test_login_ip_rate_limit(client):
    statuses = [login(client, email=f"x{i}@example.com", password="whatever password").status_code for i in range(22)]
    assert statuses[:20] == [401] * 20 and statuses[20] == 429


def test_me_and_protected_routes(client):
    assert client.get("/api/dummy").status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 302
    register_and_confirm(client)
    login(client)
    assert client.get("/api/dummy").status_code == 200
    me = client.get("/api/auth/me").json()
    assert me["email"] == "a@example.com" and me["role"] == "user" and me["csrf_token"]


def test_csrf_required_on_authenticated_writes(client):
    register_and_confirm(client)
    csrf = login(client).json()["csrf_token"]
    assert client.post("/api/dummy", headers=H).status_code == 403
    assert client.post("/api/dummy", headers={**H, "X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post("/api/dummy", headers={**H, "X-CSRF-Token": csrf}).status_code == 200


def test_cross_site_origin_refused(client):
    r = client.post("/api/auth/login", json={"email": "a@example.com", "password": "x" * 12}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "bad_origin"


def test_logout_kills_session(client):
    register_and_confirm(client)
    csrf = login(client).json()["csrf_token"]
    assert client.post("/api/auth/logout", headers={**H, "X-CSRF-Token": csrf}).status_code == 200
    assert client.get("/api/dummy").status_code == 401


def test_session_expiry(client):
    register_and_confirm(client)
    login(client)
    with SessionLocal() as db:
        db.execute(text("UPDATE sessions SET expires_at = now() - interval '1 second'"))
        db.commit()
    assert client.get("/api/dummy").status_code == 401
    login(client)
    with SessionLocal() as db:
        db.execute(text("UPDATE sessions SET absolute_expires_at = now() - interval '1 second'"))
        db.commit()
    assert client.get("/api/dummy").status_code == 401


def test_password_reset_flow(client):
    pw = register_and_confirm(client)
    login(client)
    mailer.OUTBOX.clear()
    assert client.post("/api/auth/forgot", json={"email": "a@example.com"}, headers=H).status_code == 200
    link = mailer.OUTBOX[-1]["link"]
    assert mailer.OUTBOX[-1]["kind"] == "reset"
    token = link.split("#token=")[1]
    r = client.post("/api/auth/reset", json={"token": token, "new_password": "short"}, headers=H)
    assert r.json()["code"] == "password_too_short"
    r = client.post("/api/auth/reset", json={"token": token, "new_password": "brand new passphrase"}, headers=H)   # jeton non consommé par l'échec
    assert r.status_code == 200
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "yet another passphrase"}, headers=H).json()["code"] == "invalid_token"
    assert client.get("/api/dummy").status_code == 401   # anciennes sessions fermées
    assert login(client, password=pw).status_code == 401
    assert login(client, password="brand new passphrase").status_code == 200


def test_forgot_does_not_reveal_unknown_email(client):
    mailer.OUTBOX.clear()
    r = client.post("/api/auth/forgot", json={"email": "ghost@example.com"}, headers=H)
    assert r.status_code == 200 and mailer.OUTBOX == []


def test_forgot_rate_limited(client):
    codes = [client.post("/api/auth/forgot", json={"email": "a@example.com"}, headers=H).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_change_password(client):
    pw = register_and_confirm(client)
    csrf = login(client).json()["csrf_token"]
    h = {**H, "X-CSRF-Token": csrf}
    assert client.post("/api/auth/change-password", json={"current_password": "nope nope nope", "new_password": "a new passphrase!"}, headers=h).json()["code"] == "wrong_password"
    r = client.post("/api/auth/change-password", json={"current_password": pw, "new_password": "a new passphrase!"}, headers=h)
    assert r.status_code == 200
    assert client.get("/api/dummy").status_code == 200   # nouvelle session émise
    client.cookies.clear()
    assert login(client, password=pw).status_code == 401
    assert login(client, password="a new passphrase!").status_code == 200


def test_delete_account_removes_user_and_sessions(client):
    pw = register_and_confirm(client)
    from jobfinder.models import User as U
    with SessionLocal() as db:
        db.get(U, 1).role = "admin"
        db.commit()
    register_and_confirm(client, email="b@example.com")
    csrf = login(client, email="b@example.com").json()["csrf_token"]
    h = {**H, "X-CSRF-Token": csrf}
    assert client.post("/api/auth/delete-account", json={"password": "wrong wrong wrong"}, headers=h).json()["code"] == "wrong_password"
    assert client.post("/api/auth/delete-account", json={"password": pw}, headers=h).status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == "b@example.com")) is None
        assert db.scalar(text("SELECT count(*) FROM sessions WHERE user_id = 2")) == 0


def test_last_admin_cannot_delete_itself(client):
    pw = register_and_confirm(client)
    with SessionLocal() as db:
        db.execute(text("UPDATE users SET role='admin'"))
        db.commit()
    csrf = login(client).json()["csrf_token"]
    r = client.post("/api/auth/delete-account", json={"password": pw}, headers={**H, "X-CSRF-Token": csrf})
    assert r.status_code == 409


def test_admin_only_path(client):
    register_and_confirm(client)
    csrf = login(client).json()["csrf_token"]
    assert client.get("/api/test-crawl").status_code == 403
    with SessionLocal() as db:
        db.execute(text("UPDATE users SET role='admin'"))
        db.commit()
    assert client.get("/api/test-crawl").status_code == 200


def test_inactive_user_session_rejected(client):
    register_and_confirm(client)
    login(client)
    with SessionLocal() as db:
        db.execute(text("UPDATE users SET is_active=false"))
        db.commit()
    assert client.get("/api/dummy").status_code == 401
    assert login(client).status_code == 401


def test_security_headers_and_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    for h in ("x-content-type-options", "x-frame-options", "referrer-policy", "content-security-policy", "strict-transport-security"):
        assert h in r.headers
    assert "unsafe-inline" not in client.get("/login").headers["content-security-policy"]


def test_validation_error_never_echoes_password(client):
    r = client.post("/api/auth/login", json={"email": "not-an-email", "password": "SuperSecret123!"}, headers=H)
    assert r.status_code == 422 and "SuperSecret123" not in r.text


def test_oversized_body_refused(client):
    r = client.post("/api/auth/login", content=b"x" * 3_000_000, headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_x_forwarded_for_ignored_unless_trusted(client, monkeypatch):
    # sans proxy de confiance : changer X-Forwarded-For ne contourne pas la limite par IP
    codes = [client.post("/api/auth/login", json={"email": f"x{i}@example.com", "password": "whatever password"},
                         headers={**H, "X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(21)]
    assert codes[-1] == 429
