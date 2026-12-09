"""Agnes AI (agnes-3.0-pro) : fournisseur compatible OpenAI, clé par utilisateur, marge « reasoning », délai, test de clé."""
import asyncio
import re
from pathlib import Path

import psycopg
import pytest

import llm
from jobfinder import catalog
from jobfinder.context import reset_current_user, set_current_user
from jobfinder.runctx import Run, current_run
from .conftest import ADMIN_URL, TEST_DB
from .fakeprovider import FakeProvider
from .test_isolation import Person, alice, bob, legacy_app, owner_sql  # noqa: F401
from .test_keys import run_as  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
KEY = "agnes-ALICE-SECRET-KEY-VALUE-1234567890"


def owner_exec(query, params=()):
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:
        c.execute(query, params)


@pytest.fixture(autouse=True)
def seeded_catalog():
    catalog.seed_if_missing()
    yield


@pytest.fixture
def agnes_fake():
    """Le modèle Agnes du catalogue pointe vers un faux serveur local (http autorisé en dev pour la boucle locale)."""
    f = FakeProvider()
    original = catalog.get_model("agnes-3-0-pro", include_inactive=True)
    catalog.upsert_model({**original, "base_url": f.url + "/v1"})
    yield f
    catalog.upsert_model(original)
    owner_exec("DELETE FROM models WHERE id IN ('agnes-trunc','agnes-test-flash')")
    catalog.invalidate()
    f.close()


@pytest.fixture
def admin(legacy_app):
    p = Person(legacy_app, "root@example.com")
    owner_exec("UPDATE users SET role='admin' WHERE id=%s", (p.id,))
    yield p
    p.c.__exit__(None, None, None)


# ============================================================ catalogue
def test_agnes_is_a_known_provider_that_needs_a_per_user_key():
    p = catalog.PROVIDERS["agnes"]
    assert p["label"] == "Agnes AI" and p["kind"] == "openai_compat" and p["needs_key"] is True
    assert "agnes" in catalog.KEY_PROVIDERS and "models_url" not in p        # pas d'adresse « liste des modèles » documentée : test de clé par mini-requête de chat
    assert p["headroom"] == 4 and p["timeout"] == 150


def test_agnes_3_0_pro_is_in_the_shipped_catalog_with_the_documented_values():
    m = catalog.get_model("agnes-3-0-pro")
    assert (m["label"], m["provider"], m["model"]) == ("Agnes 3.0 Pro", "agnes", "agnes-3.0-pro")
    assert m["base_url"] == "https://apihub.agnes-ai.com/v1" and m["active"] is True
    assert (m["input_usd_per_million"], m["output_usd_per_million"]) == (0.1, 0.3)          # wiki.agnes-ai.com/en/docs/pricing (04.12.2026)
    import json
    note = json.loads((ROOT / "models.json").read_text(encoding="utf-8"))["pricing_note"]
    assert "Agnes AI" in note and "Off-Peak" in note and "04.12.2026" in note


def test_seeding_adds_the_model_to_an_existing_install_without_touching_admin_edits():
    original = catalog.get_model("agnes-3-0-pro", include_inactive=True)
    try:
        owner_exec("DELETE FROM models WHERE id='agnes-3-0-pro'")                          # « installation d'avant »
        catalog.invalidate()
        assert "agnes-3-0-pro" not in {x["id"] for x in catalog.all_models(include_inactive=True)}
        catalog.seed_if_missing()                                                            # redémarrage après mise à jour
        assert catalog.get_model("agnes-3-0-pro")["model"] == "agnes-3.0-pro"
        catalog.upsert_model({**catalog.get_model("agnes-3-0-pro"), "input_usd_per_million": 0.5, "active": False})   # réglage de l'admin
        catalog.seed_if_missing()
        kept = catalog.get_model("agnes-3-0-pro", include_inactive=True)
        assert kept["input_usd_per_million"] == 0.5 and kept["active"] is False             # jamais écrasé
    finally:
        catalog.upsert_model(original)


# ============================================================ clé et disponibilité par utilisateur
def test_model_needs_the_users_own_agnes_key(alice, bob):
    def available(person):
        return {m["id"]: m for m in person.get("/api/models").json()["models"]}["agnes-3-0-pro"]
    assert available(alice)["available"] is False and "Agnes AI" in available(alice)["hint"]
    assert alice.put("/api/account/keys/agnes", {"key": KEY}).status_code == 200
    assert available(alice)["available"] is True
    assert available(bob)["available"] is False                                              # la clé d'Alice ne sert pas à Bob
    labels = {k["provider"]: k["label"] for k in alice.get("/api/account/keys").json()["keys"]}
    assert labels["agnes"] == "Agnes AI"
    r = bob.post("/api/search", {"profile": "x", "model": "agnes-3-0-pro"})
    assert r.status_code == 400 and "Schlüssel" in r.json()["detail"]


def test_call_uses_only_the_callers_key_model_name_and_base_url(alice, bob, agnes_fake):
    alice.put("/api/account/keys/agnes", {"key": KEY})
    result = run_as(alice.id, llm.complete("agnes-3-0-pro", "prompt", 1000))
    assert result[0] == {"jobs": []}
    assert agnes_fake.keys() == [KEY]
    assert agnes_fake.seen[0][0] == "/v1/chat/completions"
    assert agnes_fake.bodies[-1]["model"] == "agnes-3.0-pro"
    with pytest.raises(llm.ModelUnavailable):
        run_as(bob.id, llm.complete("agnes-3-0-pro", "prompt", 1000))                         # pas de clé : aucun appel
    assert len(agnes_fake.seen) == 1


def test_reasoning_headroom_raises_only_the_ceiling_and_is_capped(alice, agnes_fake):
    alice.put("/api/account/keys/agnes", {"key": KEY})
    run_as(alice.id, llm.complete("agnes-3-0-pro", "p", 1000))
    run_as(alice.id, llm.complete("agnes-3-0-pro", "p", 5000))
    run_as(alice.id, llm.complete("agnes-3-0-pro", "p", 100000))
    assert [b["max_tokens"] for b in agnes_fake.bodies] == [4000, 16000, 16000]
    alice.put("/api/account/keys/deepseek", {"key": "sk-deepseek-ALICE-KEY-abcdefgh1234"})
    original = catalog.get_model("deepseek-chat", include_inactive=True)
    try:
        catalog.upsert_model({**original, "base_url": agnes_fake.url + "/v1"})
        run_as(alice.id, llm.complete("deepseek-chat", "p", 1000))
        assert agnes_fake.bodies[-1]["max_tokens"] == 1000                                    # les autres fournisseurs : inchangé
    finally:
        catalog.upsert_model(original)


def test_cost_follows_actual_usage_not_the_ceiling(alice, agnes_fake):
    alice.put("/api/account/keys/agnes", {"key": KEY})

    async def go():
        run = Run(1, alice.id)
        tok = current_run.set(run)
        try:
            await llm.complete("agnes-3-0-pro", "p", 1000)
            return run.spent_usd
        finally:
            current_run.reset(tok)
    tok = set_current_user(alice.id)
    try:
        spent = asyncio.run(go())
    finally:
        reset_current_user(tok)
    assert spent == pytest.approx((2000 * 0.1 + 100 * 0.3) / 1_000_000)                       # le faux serveur renvoie 2000 entrées / 100 sorties


def test_empty_truncated_answer_gives_a_clear_error_and_leaks_no_key(alice, agnes_fake):
    alice.put("/api/account/keys/agnes", {"key": KEY})
    catalog.upsert_model({"id": "agnes-trunc", "label": "t", "provider": "agnes", "model": "truncated-model", "base_url": agnes_fake.url + "/v1",
                          "input_usd_per_million": 0.1, "output_usd_per_million": 0.3})
    with pytest.raises(llm.LLMError) as exc:
        run_as(alice.id, llm.complete("agnes-trunc", "p", 500))
    assert "abgeschnitten" in str(exc.value) and KEY not in str(exc.value)


def test_provider_error_message_never_contains_the_key(alice, agnes_fake):
    bad = "agnes-BAD-should-never-appear-in-errors-0000"
    alice.put("/api/account/keys/agnes", {"key": bad})
    with pytest.raises(llm.LLMError) as exc:
        run_as(alice.id, llm.complete("agnes-3-0-pro", "p", 500))
    assert "401" in str(exc.value) and bad not in str(exc.value)


def test_http_base_url_is_refused_before_a_key_is_sent(alice):
    original = catalog.get_model("agnes-3-0-pro", include_inactive=True)
    try:
        catalog.upsert_model({**original, "base_url": "http://api.example.com/v1"})
        alice.put("/api/account/keys/agnes", {"key": KEY})
        with pytest.raises(llm.LLMError, match="HTTPS"):
            run_as(alice.id, llm.complete("agnes-3-0-pro", "p", 500))
    finally:
        catalog.upsert_model(original)


# ============================================================ test de clé
def test_key_test_uses_a_minimal_chat_request(alice, agnes_fake):
    alice.put("/api/account/keys/agnes", {"key": KEY})
    r = alice.post("/api/account/keys/agnes/test")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert agnes_fake.seen[-1][0] == "/v1/chat/completions" and agnes_fake.bodies[-1]["max_tokens"] == 5
    alice.put("/api/account/keys/agnes", {"key": "agnes-BAD-should-never-appear-0000"})
    r = alice.post("/api/account/keys/agnes/test")
    assert r.json() == {"ok": False, "code": "invalid_key"} or r.json()["code"] == "invalid_key"
    assert "BAD-should-never" not in r.text


# ============================================================ administration et interface
def test_admin_can_pick_agnes_and_add_another_agnes_model(admin, agnes_fake):
    d = admin.get("/api/admin/models").json()
    assert d["providers"]["agnes"] == "Agnes AI"
    body = {"id": "agnes-test-flash", "label": "Agnes 3.0 Flash", "provider": "agnes", "model": "agnes-3.0-flash",
            "base_url": "https://apihub.agnes-ai.com/v1", "input_usd_per_million": 0.05, "output_usd_per_million": 0.15, "active": True}
    assert admin.put("/api/admin/models", body).status_code == 200
    assert any(m["id"] == "agnes-test-flash" and m["provider"] == "agnes" for m in admin.get("/api/admin/models").json()["models"])
    assert admin.put("/api/admin/models", {**body, "base_url": "ftp://x.example"}).status_code == 400


def test_account_page_names_the_provider_in_both_languages_and_docs_list_it():
    js = (ROOT / "static" / "account.js").read_text(encoding="utf-8")
    assert js.count("agnes:'Agnes AI'") == 2
    for readme in ("README.md", "README.de.md"):
        assert "Agnes" in (ROOT / readme).read_text(encoding="utf-8"), readme
