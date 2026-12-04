"""Phase 6 : interface (pas de JS/CSS inline, CSP stricte, barre de statut en haut), pages légales, administration sûre."""
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from jobfinder import budget, catalog
from .conftest import ADMIN_URL, H, TEST_DB, login, make_invite, register_and_confirm
from .test_isolation import Person, alice, bob, legacy_app, owner_sql  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
INDEX = (ROOT / "index.html").read_text(encoding="utf-8")
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")


def owner_exec(query, params=()):
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:
        c.execute(query, params)


@pytest.fixture(autouse=True)
def reset_globals():
    owner_exec("DELETE FROM app_settings WHERE key IN ('max_run_cost_usd','max_user_month_cost_usd')")
    budget.invalidate()
    yield
    owner_exec("DELETE FROM app_settings WHERE key IN ('max_run_cost_usd','max_user_month_cost_usd')")
    budget.invalidate()
    catalog.invalidate()


@pytest.fixture
def admin(legacy_app):
    p = Person(legacy_app, "root@example.com")
    owner_exec("UPDATE users SET role='admin' WHERE id=%s", (p.id,))
    yield p
    p.c.__exit__(None, None, None)


# ======================================================================= pas de code inline (condition d'une CSP stricte)

def test_index_has_no_inline_script_style_or_handlers():
    assert not re.search(r"<script(?![^>]*\bsrc=)", INDEX), "script inline"
    assert "<style" not in INDEX.lower()
    assert not re.search(r"\son[a-z]+\s*=", INDEX, re.I), "gestionnaire onclick/onchange… inline"
    assert "javascript:" not in INDEX.lower()
    for src in re.findall(r'<script[^>]*src="([^"]+)"', INDEX) + re.findall(r'<link[^>]*href="(/static/[^"]+\.css)"', INDEX):
        assert (ROOT / src.lstrip("/")).exists(), src


def test_app_js_builds_no_inline_handlers_and_never_uses_alert():
    assert not re.search(r"\bon(click|change|input|submit|keydown|keyup)\s*=", APP_JS)
    assert "alert(" not in APP_JS and "eval(" not in APP_JS and "new Function" not in APP_JS
    assert "document.write" not in APP_JS


def _declared_functions(js):
    return set(re.findall(r"(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(", js))


def test_every_data_action_points_to_a_real_function_or_dialog():
    functions = _declared_functions(APP_JS)
    ids = set(re.findall(r'\bid="([^"]+)"', INDEX))
    used = set()
    for attr in ("click", "input", "keydown", "change", "submit"):
        used |= set(re.findall(rf'data-{attr}="([A-Za-z0-9_]+)"', INDEX + APP_JS))
    assert len(used) >= 25, used
    missing = sorted(used - functions)
    assert not missing, f"data-* sans fonction : {missing}"
    for target in re.findall(r'data-close="([^"]+)"', INDEX):
        assert target in ids, target
    for args in re.findall(r"data-args='([^']*)'", INDEX):
        json.loads(args)


@pytest.mark.skipif(shutil.which("node") is None, reason="node absent")
@pytest.mark.parametrize("name", ["app.js", "admin.js", "account.js", "auth.js", "legal.js", "theme.js"])
def test_javascript_files_are_syntactically_valid(name):
    r = subprocess.run(["node", "--check", str(STATIC / name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ======================================================================= agencement : statut en haut, préférences à gauche

def _between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


def test_run_status_is_in_the_sticky_top_bar_and_left_column_is_preferences_only():
    top = _between(INDEX, '<div class="topstack"', "<main>")
    for element in ("runstate", "progtext", "barfill", "calls", "skipped", "tokens", "cost", "monthcost", "go", "stop", "log", "logToggle", "runerror"):
        assert f'id="{element}"' in top, f"{element} doit être dans la barre du haut"
    aside = _between(INDEX, "<aside", "</aside>")
    for element in ("runstate", "progtext", "barfill", "calls", "tokens", "cost", 'id="go"', 'id="stop"', 'id="log"'):
        assert element not in aside, f"{element} ne doit plus être dans la colonne de gauche"
    assert INDEX.index('class="topstack"') < INDEX.index("<main>") < INDEX.index("<aside") < INDEX.index('class="results"')
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert re.search(r"\.topstack\{position:sticky;top:0", css)


def test_preference_panels_are_collapsible_with_a_summary_line():
    aside = _between(INDEX, "<aside", "</aside>")
    folds = re.findall(r'<details class="card fold" data-fold="(\w+)"', aside)
    assert folds == ["profile", "search", "companies", "model"]
    for key in folds:
        assert f'<summary><span class="fold-title"' in aside
    assert aside.count('class="fold-sum"') == 4
    assert 'data-fold="filters"' in INDEX                    # filtres de score repliables côté résultats
    assert "<details" in INDEX and "applyFolds" in APP_JS and "saveFold" in APP_JS


def test_queue_position_state_and_errors_are_shown_in_the_bar():
    for needle in ("queue_position", "Position", "runerror", "p.error", "interrupted", "aria-valuenow"):
        assert needle in APP_JS, needle
    assert 'role="alert"' in INDEX and 'aria-live="polite"' in INDEX


# ======================================================================= CSP et pages servies

def test_csp_is_strict_on_every_page(alice, admin, legacy_app):
    for who, path in ((alice, "/"), (alice, "/account"), (admin, "/admin")):
        csp = who.get(path).headers["content-security-policy"]
        assert "script-src 'self';" in csp and "'unsafe-eval'" not in csp, (path, csp)
        assert "script-src 'self' 'unsafe-inline'" not in csp
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "base-uri 'none'" in csp
        if path != "/":
            assert "unsafe-inline" not in csp, path
    app_csp = alice.get("/").headers["content-security-policy"]
    assert "style-src 'self';" in app_csp and "style-src-attr 'unsafe-inline'" in app_csp     # seules les couleurs dynamiques en style=""
    anon = TestClient(legacy_app, base_url="https://testserver")
    with anon:
        for path in ("/login", "/register", "/legal", "/privacy"):
            r = anon.get(path)
            assert r.status_code == 200 and "unsafe-inline" not in r.headers["content-security-policy"], path


def test_index_is_served_with_external_assets(alice):
    html = alice.get("/").text
    assert '/static/app.js' in html and '/static/app.css' in html and '/static/theme.js' in html
    for name in ("app.js", "app.css", "theme.js", "admin.js", "admin.css"):
        r = alice.get(f"/static/{name}")
        assert r.status_code == 200 and len(r.content) > 100, name


# ======================================================================= pages légales

def test_legal_and_privacy_pages_are_public_and_complete(legacy_app):
    anon = TestClient(legacy_app, base_url="https://testserver")
    with anon:
        for path, title in (("/legal", "Impressum"), ("/privacy", "Datenschutzerklärung")):
            r = anon.get(path)
            assert r.status_code == 200
            assert title in r.text and 'class="ph"' in r.text and "Vorlage" in r.text and "Template" in r.text
            assert 'data-doc-lang="de"' in r.text and 'data-doc-lang="en"' in r.text
        p = anon.get("/privacy").text
        for needle in ("KI-Anbieter", "AI providers", "außerhalb der EU", "outside the EU", "robots.txt", "localStorage", "/account"):
            assert needle in p, needle
        for page in ("/login", "/register"):
            html = anon.get(page).text
            assert 'href="/legal"' in html and 'href="/privacy"' in html
    assert 'href="/legal"' in INDEX and 'href="/privacy"' in INDEX


# ======================================================================= langue + coût mensuel (API du compte)

def test_language_is_saved_on_the_account(alice):
    assert alice.get("/api/auth/me").json()["language"] == "de"
    assert alice.put("/api/account/language", {"language": "en"}).json() == {"language": "en"}
    assert alice.get("/api/auth/me").json()["language"] == "en"
    assert alice.put("/api/account/language", {"language": "fr"}).status_code == 422
    assert alice.put("/api/account/language", {"language": "de", "role": "admin"}).status_code == 422


def test_usage_endpoint_feeds_the_status_bar(alice, bob):
    u = alice.get("/api/account/usage").json()
    assert set(u) >= {"month_usd", "month_limit_usd", "run_limit_usd", "month_remaining_usd"} and u["month_limit_usd"] == 30.0
    from jobfinder.repo import Repo
    import time
    Repo(alice.id).save_run_totals(time.time(), "m", 1, 0, 1, 1, 12.5)
    assert alice.get("/api/account/usage").json()["month_usd"] == pytest.approx(12.5)
    assert bob.get("/api/account/usage").json()["month_usd"] == 0


# ======================================================================= administration : accès

ADMIN_GETS = ["/api/admin/overview", "/api/admin/users", "/api/admin/invitations", "/api/admin/models", "/api/admin/limits"]


def test_admin_requires_admin_role(alice, admin, legacy_app):
    anon = TestClient(legacy_app, base_url="https://testserver")
    with anon:
        for path in ADMIN_GETS:
            assert anon.get(path).status_code == 401, path
        assert anon.get("/admin", follow_redirects=False).status_code == 302
    for path in ADMIN_GETS:
        assert alice.get(path).status_code == 403, path
        assert admin.get(path).status_code == 200, path
    assert alice.get("/admin", follow_redirects=False).status_code == 302
    assert alice.get("/admin", follow_redirects=False).headers["location"] == "/"
    assert admin.get("/admin").status_code == 200 and "Administration" in admin.get("/admin").text
    for method, path, body in (("post", "/api/admin/invitations", {}), ("put", "/api/admin/limits", {"max_run_cost_usd": 1, "max_user_month_cost_usd": 1}),
                               ("post", f"/api/admin/users/{admin.id}/unlock", None), ("put", "/api/admin/models", {})):
        assert getattr(alice, method)(path, body).status_code == 403, path


def test_admin_writes_need_csrf_and_same_origin(admin):
    r = admin.c.post("/api/admin/invitations", json={}, headers=H)                        # sans jeton CSRF
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"
    r = admin.c.post("/api/admin/invitations", json={}, headers={"Origin": "https://evil.example", "X-CSRF-Token": admin.csrf})
    assert r.status_code == 403


def test_promoting_a_user_takes_effect_without_relogin_and_demotion_too(alice):
    assert alice.get("/api/admin/overview").status_code == 403
    owner_exec("UPDATE users SET role='admin' WHERE id=%s", (alice.id,))
    assert alice.get("/api/admin/overview").status_code == 200
    owner_exec("UPDATE users SET role='user' WHERE id=%s", (alice.id,))
    assert alice.get("/api/admin/overview").status_code == 403


# ======================================================================= administration : jamais les données des utilisateurs

def test_admin_sees_totals_but_never_user_content_or_keys(alice, admin):
    alice.post("/api/companies", {"name": "Alice Geheimfirma", "url": "https://geheim.example.com"})
    alice.put("/api/settings/texts", {"profile": "ALICE PROFIL GEHEIM", "criteria": "ALICE KRITERIEN"})
    alice.post("/api/jobs/manual", {"company": "Alice Geheimfirma", "title": "Geheime Stelle", "score": 90})
    alice.put("/api/account/keys/anthropic", {"key": "sk-ant-api03-ALICE-ADMIN-LEAK-TEST-0001"})
    blob = ""
    for path in ADMIN_GETS:
        blob += admin.get(path).text
    for secret in ("Geheimfirma", "GEHEIM", "KRITERIEN", "Geheime Stelle", "sk-ant", "ALICE-ADMIN-LEAK", "ciphertext", "geheim.example"):
        assert secret not in blob, secret
    stats = admin.get("/api/admin/overview").json()["stats"]
    assert stats["companies_total"] == 1 and stats["jobs_total"] == 1 and stats["users_total"] == 2
    def only_numbers(v):
        return all(only_numbers(x) for x in v.values()) if isinstance(v, dict) else isinstance(v, (int, float))
    assert only_numbers(stats), stats
    assert admin.get("/api/companies").json() == [] and admin.get("/api/jobs").json() == []   # l'admin n'a pas non plus d'accès aux données des autres
    row = admin.get("/api/admin/users").json()["users"][0]
    assert set(row) == {"id", "email", "role", "is_active", "confirmed", "locked", "language", "login_count", "last_login_at", "created_at"}
    assert "password" not in json.dumps(admin.get("/api/admin/users").json()).lower()


# ======================================================================= administration : utilisateurs

def test_deactivating_a_user_signs_them_out_and_blocks_login(alice, admin):
    assert alice.get("/api/companies").status_code == 200
    r = admin.post(f"/api/admin/users/{alice.id}/active", {"active": False})
    assert r.status_code == 200 and r.json()["user"]["is_active"] is False
    assert alice.get("/api/companies").status_code == 401                                  # session coupée immédiatement
    again = TestClient(alice.c.app, base_url="https://testserver")
    with again:
        assert login(again, email="alice@example.com").status_code in (401, 403)
    assert admin.post(f"/api/admin/users/{alice.id}/active", {"active": True}).json()["user"]["is_active"] is True
    with TestClient(alice.c.app, base_url="https://testserver") as c2:
        assert login(c2, email="alice@example.com").status_code == 200


def test_admin_cannot_lock_themselves_out_or_remove_the_last_admin(admin, alice):
    r = admin.post(f"/api/admin/users/{admin.id}/active", {"active": False})
    assert r.status_code == 409 and r.json()["code"] == "cannot_disable_self"
    owner_exec("UPDATE users SET role='admin' WHERE id=%s", (alice.id,))
    assert admin.post(f"/api/admin/users/{alice.id}/active", {"active": False}).status_code == 200   # il reste un autre admin (lui-même)
    assert admin.post("/api/admin/users/99999/active", {"active": False}).status_code == 404
    assert admin.post("/api/admin/users/99999/unlock").status_code == 404
    assert admin.post(f"/api/admin/users/{alice.id}/active", {"active": False, "extra": 1}).status_code == 422


def test_unlock_clears_a_locked_account(admin, alice):
    owner_exec("UPDATE users SET failed_logins=5, locked_until=now() + interval '10 minutes' WHERE id=%s", (alice.id,))
    row = [u for u in admin.get("/api/admin/users").json()["users"] if u["id"] == alice.id][0]
    assert row["locked"] is True
    assert admin.post(f"/api/admin/users/{alice.id}/unlock").json()["user"]["locked"] is False


# ======================================================================= administration : invitations

def test_invitation_code_is_shown_once_and_only_its_hash_is_stored(admin, legacy_app, caplog):
    caplog.set_level(logging.INFO)
    r = admin.post("/api/admin/invitations", {"note": "pour Marie", "days": 7})
    assert r.status_code == 200
    code = r.json()["code"]
    assert len(code) >= 20 and "code" not in r.json()["invitation"]
    assert code not in str(owner_sql("SELECT * FROM invitations"))
    assert code not in admin.get("/api/admin/invitations").text
    assert code not in caplog.text and "invitation #" in caplog.text
    with TestClient(legacy_app, base_url="https://testserver") as c:
        r2 = c.post("/api/auth/register", json={"email": "marie@example.com", "password": "correct horse battery", "invite_code": code}, headers=H)
        assert r2.status_code == 200, r2.text
        r3 = c.post("/api/auth/register", json={"email": "autre@example.com", "password": "correct horse battery", "invite_code": code}, headers=H)
        assert r3.status_code in (400, 403)                                        # usage unique
    states = {i["note"]: i["state"] for i in admin.get("/api/admin/invitations").json()["invitations"]}
    assert states["pour Marie"] == "used"
    used_id = admin.get("/api/admin/invitations").json()["invitations"][0]["id"]
    assert admin.c.delete(f"/api/admin/invitations/{used_id}", headers={**H, "X-CSRF-Token": admin.csrf}).status_code == 404   # une invitation utilisée ne se supprime pas


def test_invitation_validation_and_revoke(admin):
    assert admin.post("/api/admin/invitations", {"days": 0}).status_code == 422
    assert admin.post("/api/admin/invitations", {"days": 500}).status_code == 422
    assert admin.post("/api/admin/invitations", {"note": "x" * 201}).status_code == 422
    inv = admin.post("/api/admin/invitations", {"note": "à révoquer"}).json()["invitation"]
    assert inv["state"] == "open"
    assert admin.c.delete(f"/api/admin/invitations/{inv['id']}", headers={**H, "X-CSRF-Token": admin.csrf}).status_code == 200
    assert all(i["id"] != inv["id"] for i in admin.get("/api/admin/invitations").json()["invitations"])
    assert admin.get("/api/admin/overview").json()["invitations_open"] == 0


# ======================================================================= administration : modèles et limites

def test_admin_edits_catalog_and_users_see_it(admin, alice):
    original = catalog.get_model("claude-haiku-5-5", include_inactive=True)
    try:
        body = {k: original[k] for k in ("id", "label", "provider", "model", "input_usd_per_million", "output_usd_per_million", "active", "sort_order")}
        body["base_url"] = original.get("base_url")
        assert admin.put("/api/admin/models", {**body, "input_usd_per_million": 0.33, "label": "Haiku test"}).status_code == 200
        shown = {m["id"]: m for m in alice.get("/api/models").json()["models"]}
        assert shown["claude-haiku-5-5"]["input_usd_per_million"] == 0.33 and shown["claude-haiku-5-5"]["label"] == "Haiku test"
        assert admin.put("/api/admin/models", {**body, "active": False}).status_code == 200
        assert "claude-haiku-5-5" not in {m["id"] for m in alice.get("/api/models").json()["models"]}
        assert any(m["id"] == "claude-haiku-5-5" and not m["active"] for m in admin.get("/api/admin/models").json()["models"])
    finally:
        catalog.upsert_model(original)


def test_admin_model_validation(admin):
    ok = {"id": "my-model", "label": "Mon modèle", "provider": "deepseek", "model": "x", "input_usd_per_million": 1, "output_usd_per_million": 2}
    assert admin.put("/api/admin/models", {**ok, "provider": "inconnu"}).status_code == 400
    assert admin.put("/api/admin/models", {**ok, "provider": "google_maps"}).status_code == 400          # pas un fournisseur de modèles
    assert admin.put("/api/admin/models", {**ok, "id": "bad id!"}).status_code == 422
    assert admin.put("/api/admin/models", {**ok, "input_usd_per_million": -1}).status_code == 422
    assert admin.put("/api/admin/models", {**ok, "input_usd_per_million": 10 ** 9}).status_code == 422
    assert admin.put("/api/admin/models", {**ok, "base_url": "ftp://x.example"}).status_code == 400
    assert admin.put("/api/admin/models", {**ok, "is_admin": True}).status_code == 422
    assert admin.put("/api/admin/models", {**ok, "base_url": "https://api.deepseek.com"}).status_code == 200
    owner_exec("DELETE FROM models WHERE id='my-model'")
    catalog.invalidate()


def test_admin_limits_apply_immediately_to_everyone(admin, alice):
    assert admin.get("/api/admin/limits").json() == {"max_run_cost_usd": 5.0, "max_user_month_cost_usd": 30.0}
    assert admin.put("/api/admin/limits", {"max_run_cost_usd": 2.5, "max_user_month_cost_usd": 12}).json() == {"max_run_cost_usd": 2.5, "max_user_month_cost_usd": 12.0}
    u = alice.get("/api/account/usage").json()
    assert u["run_limit_usd"] == 2.5 and u["month_limit_usd"] == 12.0
    for bad in ({"max_run_cost_usd": -1, "max_user_month_cost_usd": 1}, {"max_run_cost_usd": 1}, {"max_run_cost_usd": 1, "max_user_month_cost_usd": 1, "x": 1},
                {"max_run_cost_usd": "abc", "max_user_month_cost_usd": 1}):
        assert admin.put("/api/admin/limits", bad).status_code == 422, bad


def test_admin_page_is_free_of_inline_code_and_uses_no_innerhtml():
    html = (STATIC / "admin.html").read_text(encoding="utf-8")
    js = (STATIC / "admin.js").read_text(encoding="utf-8")
    assert not re.search(r"\son[a-z]+\s*=", html, re.I) and not re.search(r"<script(?![^>]*\bsrc=)", html) and "<style" not in html
    assert "innerHTML" not in js and "outerHTML" not in js and "insertAdjacentHTML" not in js and "eval(" not in js


def test_saved_language_is_applied_to_static_text_on_page_load():
    """Sinon une page rechargée en anglais reste à moitié en allemand tant qu'on n'a pas recliqué sur « EN »."""
    assert "if(uiLang==='en')applyI18n();" in APP_JS
    assert APP_JS.index("if(uiLang==='en')applyI18n();") > APP_JS.index("function applyI18n(")


def test_no_local_variable_shadows_the_translation_function_t():
    """`const t = …` à l'intérieur d'une fonction qui appelle t('…') plus bas : « t is not a function » interrompt le chargement."""
    assert not re.search(r"\b(?:const|let|var)\s+t\s*=", APP_JS)
    for m in re.finditer(r"\(\s*t\s*,\s*\w+\s*\)\s*=>[^;]{0,200}", APP_JS):
        assert "t(" not in m.group(0).split("=>", 1)[1], m.group(0)      # un paramètre nommé t ne doit pas appeler t()
