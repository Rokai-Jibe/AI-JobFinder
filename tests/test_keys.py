"""Clés API : chiffrement, jamais renvoyées, jamais dans les logs, jamais mélangées entre utilisateurs."""
import asyncio
import logging
import os
import re
from pathlib import Path

import psycopg
import pytest

import llm
from jobfinder import catalog, crypto, keys, logsafe
from jobfinder.config import reload_settings
from jobfinder.context import reset_current_user, set_current_user
from jobfinder.repo import Repo
from .conftest import ADMIN_URL, TEST_DB
from .fakeprovider import FakeProvider
from .test_isolation import Person, alice, bob, legacy_app, owner_sql  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent
KEY_A = "sk-ant-api03-ALICE-SECRET-KEY-VALUE-1234"
KEY_B = "sk-ant-api03-BOB-SECRET-KEY-VALUE-5678"


@pytest.fixture
def fake(monkeypatch):
    f = FakeProvider()
    originals = {m: catalog.get_model(m, include_inactive=True) for m in ("claude-haiku-5-5", "deepseek-chat")}
    catalog.upsert_model({**originals["claude-haiku-5-5"], "base_url": f.url})
    catalog.upsert_model({**originals["deepseek-chat"], "base_url": f.url + "/v1"})
    monkeypatch.setitem(catalog.PROVIDERS["anthropic"], "models_url", f.url + "/v1/models")
    yield f
    for m in originals.values():
        catalog.upsert_model(m)
    f.close()


def run_as(user_id, coro):
    tok = set_current_user(user_id)
    try:
        return asyncio.run(coro)
    finally:
        reset_current_user(tok)


# ---------------------------------------------------------------- chiffrement

def test_encrypt_decrypt_roundtrip_and_binding():
    c = crypto.encrypt(KEY_A, 1, "anthropic")
    assert KEY_A not in c and "sk-ant" not in c
    assert crypto.decrypt(c, 1, "anthropic") == KEY_A
    with pytest.raises(crypto.CryptoError):
        crypto.decrypt(c, 2, "anthropic")        # copié vers un autre compte
    with pytest.raises(crypto.CryptoError):
        crypto.decrypt(c, 1, "openai")           # copié vers un autre fournisseur
    assert crypto.encrypt(KEY_A, 1, "anthropic") != c   # aléatoire à chaque chiffrement


def test_key_is_encrypted_in_every_table(alice):
    assert alice.put("/api/account/keys/anthropic", {"key": KEY_A}).status_code == 200
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:
        tables = [r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()]
        for t in tables:
            for (row,) in c.execute(f'SELECT row_to_json(x)::text FROM "{t}" x').fetchall():
                assert KEY_A not in row and "ALICE-SECRET" not in row, f"clé en clair dans {t}"
        row = c.execute("SELECT ciphertext, prefix, last4 FROM provider_keys").fetchone()
    assert row[1] == "sk-ant-" and row[2] == "1234" and row[0].startswith("gAAAA")


def test_wrong_master_key_cannot_decrypt(monkeypatch):
    c = crypto.encrypt(KEY_A, 1, "anthropic")
    monkeypatch.setenv("APP_ENCRYPTION_KEY", crypto.generate_key())
    reload_settings()
    with pytest.raises(crypto.CryptoError):
        crypto.decrypt(c, 1, "anthropic")


def test_rotation_of_master_key(alice, bob, monkeypatch):
    old = os.environ.get("APP_ENCRYPTION_KEY") or reload_settings().encryption_key
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    bob.put("/api/account/keys/anthropic", {"key": KEY_B})
    new = crypto.generate_key()
    monkeypatch.setenv("APP_ENCRYPTION_KEY", new)
    monkeypatch.setenv("APP_ENCRYPTION_KEY_OLD", old)
    reload_settings()
    assert keys.get_plain_key(alice.id, "anthropic") == KEY_A          # l'ancienne clé fonctionne encore pendant la transition
    assert keys.status_all() == {"OLD key": 2}
    assert keys.rotate_all() == {"rotated": 2, "remaining_on_old_key": 0}
    assert keys.status_all() == {"current key": 2}
    monkeypatch.delenv("APP_ENCRYPTION_KEY_OLD")
    reload_settings()                                                    # l'ancienne clé est retirée : tout marche encore
    assert keys.get_plain_key(alice.id, "anthropic") == KEY_A and keys.get_plain_key(bob.id, "anthropic") == KEY_B
    monkeypatch.setenv("APP_ENCRYPTION_KEY", old)
    reload_settings()
    with pytest.raises(crypto.CryptoError):                              # et l'ancienne clé seule ne déchiffre plus
        keys.get_plain_key(alice.id, "anthropic")


def test_config_demands_a_valid_encryption_key(monkeypatch):
    monkeypatch.setenv("APP_ENCRYPTION_KEY", "pas-une-cle")
    with pytest.raises(RuntimeError):
        reload_settings()
    monkeypatch.setenv("APP_ENCRYPTION_KEY", crypto.generate_key())
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    monkeypatch.setenv("APP_BASE_URL", "https://exemple.org")
    monkeypatch.setenv("EMAIL_BACKEND", "smtp")
    monkeypatch.setenv("SMTP_HOST", "smtp.exemple.org")
    monkeypatch.setenv("CRAWLER_CONTACT", "contact@exemple.org")
    reload_settings()   # configuration de production valide
    from jobfinder.config import DEV_ENCRYPTION_KEY
    monkeypatch.setenv("APP_ENCRYPTION_KEY", DEV_ENCRYPTION_KEY)
    with pytest.raises(RuntimeError):
        reload_settings()   # la clé de développement est interdite en production


# ---------------------------------------------------------------- API : jamais en clair

def test_api_never_returns_the_key(alice):
    r = alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    assert r.status_code == 200
    seen = [r.text]
    for url in ("/api/account/keys", "/api/models", "/api/progress", "/api/settings", "/api/jobs", "/api/companies",
                "/api/account/export", "/api/auth/me"):
        seen.append(alice.get(url).text)
    blob = "\n".join(seen)
    assert KEY_A not in blob and "ALICE-SECRET" not in blob
    k = {x["provider"]: x for x in alice.get("/api/account/keys").json()["keys"]}["anthropic"]
    assert k["configured"] and k["display"] == "sk-ant-…1234"
    assert "ciphertext" not in blob and "gAAAA" not in blob


def test_key_validation_and_access_control(alice, legacy_app):
    for bad in ("short", "has space in it 12345", "line\nbreak12345", "x" * 500, "é" * 20):
        r = alice.put("/api/account/keys/anthropic", {"key": bad})
        assert r.status_code in (400, 422) and bad not in r.text
    assert alice.put("/api/account/keys/nonexistent", {"key": KEY_A}).status_code == 404
    assert alice.put("/api/account/keys/ollama", {"key": KEY_A}).status_code == 404   # Ollama n'a pas de clé
    from fastapi.testclient import TestClient
    with TestClient(legacy_app, base_url="https://testserver") as anon:
        assert anon.get("/api/account/keys").status_code == 401
        assert anon.put("/api/account/keys/anthropic", json={"key": KEY_A}, headers={"Origin": "https://testserver"}).status_code == 401
    assert alice.c.put("/api/account/keys/anthropic", json={"key": KEY_A}, headers={"Origin": "https://testserver"}).status_code == 403   # sans CSRF


def test_replace_and_delete_key(alice):
    alice.put("/api/account/keys/openai", {"key": "sk-proj-FIRSTKEY-abcdef1111"})
    alice.put("/api/account/keys/openai", {"key": "sk-proj-SECONDKEY-abcdef2222"})
    k = {x["provider"]: x for x in alice.get("/api/account/keys").json()["keys"]}["openai"]
    assert k["display"] == "sk-proj-…2222"
    assert alice.c.delete("/api/account/keys/openai", headers={"Origin": "https://testserver", "X-CSRF-Token": alice.csrf}).status_code == 200
    assert not {x["provider"]: x for x in alice.get("/api/account/keys").json()["keys"]}["openai"]["configured"]
    assert Repo(alice.id).get_cipher("openai") is None


def test_keys_are_private_between_users(alice, bob):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    bk = {x["provider"]: x for x in bob.get("/api/account/keys").json()["keys"]}
    assert not bk["anthropic"]["configured"]
    assert Repo(bob.id).get_cipher("anthropic") is None and keys.get_plain_key(bob.id, "anthropic") is None


def test_no_decryption_outside_provider_calls(alice, monkeypatch):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})

    def boom(*a, **k):
        raise AssertionError("déchiffrement hors d'un appel fournisseur")
    monkeypatch.setattr(crypto, "decrypt", boom)
    for url in ("/api/account/keys", "/api/models", "/api/progress", "/api/auth/me", "/api/account/export", "/api/settings"):
        assert alice.get(url).status_code == 200, url
    assert alice.put("/api/account/keys/openai", {"key": "sk-proj-ANOTHERKEY-abcdef3333"}).status_code == 200


# ---------------------------------------------------------------- modèles et clés

def test_model_selectable_only_with_provider_key(alice, bob, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SERVER-KEY-MUST-NOT-BE-USED-1234")   # une clé du serveur ne sert à personne
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    av = {m["id"]: m for m in alice.get("/api/models").json()["models"]}
    bv = {m["id"]: m for m in bob.get("/api/models").json()["models"]}
    assert av["claude-haiku-5-5"]["available"] is True and av["deepseek-chat"]["available"] is False
    assert bv["claude-haiku-5-5"]["available"] is False and "fehlt" in bv["claude-haiku-5-5"]["hint"]
    assert "ollama-qwen2-5-3b" not in av            # inactif par défaut (choix de l'admin)
    assert not any(m["provider"] == "groq" or "localhost" in m["id"] for m in av.values())
    r = bob.post("/api/search", {"profile": "x", "model": "claude-haiku-5-5"})
    assert r.status_code == 400 and "Schlüssel" in r.json()["detail"]
    r = bob.post("/api/classify", {"model": "claude-haiku-5-5"})
    assert r.status_code == 400
    r = alice.post("/api/classify", {"model": "deepseek-chat"})
    assert r.status_code == 400                      # Alice n'a pas la clé DeepSeek


def test_ollama_needs_no_key_once_activated_by_admin(bob):
    original = catalog.get_model("ollama-qwen2-5-3b", include_inactive=True)
    try:
        catalog.upsert_model({**original, "active": True})
        bv = {m["id"]: m for m in bob.get("/api/models").json()["models"]}
        assert bv["ollama-qwen2-5-3b"]["available"] is True
        assert bv["ollama-qwen2-5-3b"]["input_usd_per_million"] == 0
    finally:
        catalog.upsert_model(original)


def test_admin_catalog_changes_prices_and_activation(alice):
    original = catalog.get_model("openai-gpt-6-luna")
    try:
        catalog.upsert_model({**original, "input_usd_per_million": 0.12, "output_usd_per_million": 0.62})
        m = {x["id"]: x for x in alice.get("/api/models").json()["models"]}["openai-gpt-6-luna"]
        assert (m["input_usd_per_million"], m["output_usd_per_million"]) == (0.12, 0.62)
        catalog.upsert_model({**original, "active": False})
        assert "openai-gpt-6-luna" not in {x["id"] for x in alice.get("/api/models").json()["models"]}
        with pytest.raises(ValueError):
            catalog.get_model("openai-gpt-6-luna")
    finally:
        catalog.upsert_model(original)
    with pytest.raises(ValueError):
        catalog.upsert_model({"id": "x", "label": "x", "provider": "inconnu", "model": "m"})


def test_openai_catalog_has_verified_prices():
    m = {x["id"]: x for x in catalog.all_models()}
    assert (m["openai-gpt-6-luna"]["input_usd_per_million"], m["openai-gpt-6-luna"]["output_usd_per_million"]) == (0.10, 0.50)
    assert (m["openai-gpt-6-2-sol"]["input_usd_per_million"], m["openai-gpt-6-2-sol"]["output_usd_per_million"]) == (2.00, 10.00)


# ---------------------------------------------------------------- vraie utilisation de la clé de CHAQUE utilisateur

def test_each_user_call_uses_only_their_own_key(alice, bob, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    bob.put("/api/account/keys/anthropic", {"key": KEY_B})
    ra = run_as(alice.id, llm.complete("claude-haiku-5-5", "p", 100))
    rb = run_as(bob.id, llm.complete("claude-haiku-5-5", "p", 100))
    assert ra[0] == {"jobs": []} and ra[1:3] == (1000, 500) and rb[0] == {"jobs": []}
    assert fake.keys() == [KEY_A, KEY_B]


def test_user_without_key_never_reaches_provider(alice, bob, fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SERVER-KEY-MUST-NOT-BE-USED-1234")
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    with pytest.raises(llm.ModelUnavailable):
        run_as(bob.id, llm.complete("claude-haiku-5-5", "p", 100))
    with pytest.raises(llm.ModelUnavailable):
        run_as(bob.id, llm.complete("deepseek-chat", "p", 100))
    assert fake.seen == []   # ni la clé d'Alice, ni celle du serveur : aucun appel
    with pytest.raises(PermissionError):
        asyncio.run(llm.complete("claude-haiku-5-5", "p", 100))   # sans utilisateur : refusé


def test_openai_compatible_provider_uses_user_key(alice, fake):
    alice.put("/api/account/keys/deepseek", {"key": "sk-deepseek-ALICE-KEY-abcdefgh1234"})
    run_as(alice.id, llm.complete("deepseek-chat", "p", 100))
    assert fake.keys() == ["sk-deepseek-ALICE-KEY-abcdefgh1234"]


# ---------------------------------------------------------------- jamais dans les erreurs ni les logs

def test_provider_error_never_contains_the_key(alice, fake, caplog):
    bad = "sk-ant-api03-BADKEY-should-never-appear-9999"
    alice.put("/api/account/keys/anthropic", {"key": bad})
    alice.put("/api/account/keys/deepseek", {"key": "sk-BADKEY-should-never-appear-in-deepseek-0000"})
    caplog.set_level(logging.DEBUG)
    for model in ("claude-haiku-5-5", "deepseek-chat"):
        with pytest.raises(llm.LLMError) as e:
            run_as(alice.id, llm.complete(model, "p", 100))
        text = str(e.value)
        assert "BADKEY" not in text and e.value.__cause__ is None and "401" in text
        import traceback
        assert "BADKEY" not in "".join(traceback.format_exception(e.value))
    assert "BADKEY" not in caplog.text


def test_key_test_endpoint(alice, fake, caplog):
    caplog.set_level(logging.DEBUG)
    assert alice.post("/api/account/keys/anthropic/test").json()["code"] == "no_key"
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    r = alice.post("/api/account/keys/anthropic/test")
    assert r.json() == {"ok": True, "code": "ok"}
    assert fake.keys()[-1] == KEY_A
    assert {x["provider"]: x for x in alice.get("/api/account/keys").json()["keys"]}["anthropic"]["last_test_ok"] is True
    alice.put("/api/account/keys/anthropic", {"key": "sk-ant-api03-BADKEY-for-test-endpoint-1111"})
    r = alice.post("/api/account/keys/anthropic/test")
    assert r.json()["code"] == "invalid_key" and "BADKEY" not in r.text and "BADKEY" not in caplog.text
    assert {x["provider"]: x for x in alice.get("/api/account/keys").json()["keys"]}["anthropic"]["last_test_ok"] is False


def test_key_test_is_rate_limited(alice):
    codes = [alice.post("/api/account/keys/anthropic/test").status_code for _ in range(22)]
    assert codes.count(429) >= 1


@pytest.mark.parametrize("text", [
    "sk-ant-api03-abcdefghijklmnop", "sk-or-v1-abcdef1234567890", "sk-proj-abcdef1234567890xyz", "sk-abcdefghijklmnopqrstuvwx",
    "AIzaSyA1234567890abcdefghijklmnopqrstu", "gsk_abcdefghijklmnop1234", "Authorization: Bearer abcdef1234567890xyz",
    "GET https://maps.googleapis.com/maps/api/geocode/json?address=x&key=AIzaSyA1234567890abcdefghijk", "x-api-key: abcdef1234567890xyz",
    "{'api_key': 'abcdef1234567890xyz'}",
])
def test_redaction_patterns(text):
    out = logsafe.redact(text)
    assert logsafe.PLACEHOLDER in out
    assert not re.search(r"(sk-ant-api03|sk-or-v1|sk-proj|AIzaSy|gsk_abc|abcdef1234567890)", out)


def test_redaction_of_exact_registered_secret():
    logsafe.register_secret("totally-custom-secret-value")
    assert "totally-custom" not in logsafe.redact("error calling provider with totally-custom-secret-value now")
    assert logsafe.redact("texte normal sans secret") == "texte normal sans secret"


def test_logging_filter_masks_message_and_traceback(capfd):
    logsafe.setup_logging()
    log = logging.getLogger("jobfinder.test")
    logsafe.register_secret("exact-secret-for-log-test-123")
    try:
        raise RuntimeError("boom exact-secret-for-log-test-123 sk-ant-api03-LEAKYLEAKYLEAKY")
    except RuntimeError:
        log.exception("échec avec exact-secret-for-log-test-123")
    err = capfd.readouterr().err
    assert "exact-secret-for-log-test-123" not in err and "LEAKYLEAKY" not in err


def test_safe_error_and_http_errors_are_redacted(alice):
    logsafe.register_secret("registered-secret-abcdef")
    assert "registered-secret" not in logsafe.safe_error(RuntimeError("fail registered-secret-abcdef"))
    from jobfinder.repo import Repo as R
    R(alice.id).add_company({"name": "X", "url": "https://x.example"})
    R(alice.id).set_company_crawl("https://x.example", "Fehler", "boom registered-secret-abcdef")
    assert "registered-secret" not in alice.get("/api/companies").text


# ---------------------------------------------------------------- plus aucune clé du serveur

def test_code_never_reads_provider_keys_from_environment():
    pattern = re.compile(r"(environ|getenv)[^\n]*(API_KEY|api_key_env)|api_key_env")
    files = [ROOT / n for n in ("backend.py", "llm.py", "classifier.py", "crawler.py", "build_companies.py", "build_companies_google.py", "db.py")]
    files += [p for p in (ROOT / "jobfinder").glob("*.py") if p.name != "main.py"]   # main.py : avertit seulement si ces variables existent
    for f in files:
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            assert not pattern.search(line), f"{f.name}:{n} lit une clé dans l'environnement : {line.strip()}"


def test_account_page_and_export(alice, legacy_app):
    from fastapi.testclient import TestClient
    assert alice.get("/account").status_code == 200 and "account.js" in alice.get("/account").text
    with TestClient(legacy_app, base_url="https://testserver") as anon:
        assert anon.get("/account", follow_redirects=False).status_code == 302
    assert "unsafe-inline" not in alice.get("/account").headers["content-security-policy"]
    export = alice.get("/api/account/export")
    assert export.status_code == 200 and "attachment" in export.headers["content-disposition"]
    assert export.json()["account"]["email"] == "alice@example.com"
