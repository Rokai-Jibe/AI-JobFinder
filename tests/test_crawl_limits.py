"""Pages / offres par entreprise choisies dans l'interface (ex. Liebherr : ~42 pages, ~415 offres)."""
import asyncio
import re
from pathlib import Path

import pytest

import backend
from crawler import Crawler
from jobfinder.config import reload_settings
from jobfinder.context import reset_current_user, set_current_user
from jobfinder.repo import Repo
from .test_isolation import alice, bob, legacy_app, owner_sql  # noqa: F401
from .test_keys import KEY_A, fake  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for name in ("JOBFINDER_MAX_PAGES", "JOBFINDER_MAX_OFFERS"):
        monkeypatch.delenv(name, raising=False)
    reload_settings()
    monkeypatch.setattr(backend, "MAX_LISTING_PAGES", 20)
    monkeypatch.setattr(backend, "MAX_LISTING_OFFERS", 300)


def req(**kw):
    return backend.SearchRequest(profile="x", **kw)


def test_limits_default_to_the_server_values_and_user_choice_wins():
    assert backend._crawl_limits(req()) == (20, 300)
    assert backend._crawl_limits(req(max_pages=60, max_offers=500)) == (60, 500)       # Liebherr
    assert backend._crawl_limits(req(max_pages=60)) == (60, 300)                       # un seul champ rempli
    assert backend._crawl_limits(req(max_offers=500)) == (20, 500)


def test_limits_are_bounded_by_the_hard_ceilings(alice):
    assert backend._crawl_limits(req(max_pages=100, max_offers=5000)) == (100, 5000)
    for bad in ({"max_pages": 0}, {"max_pages": 101}, {"max_pages": -3}, {"max_offers": 0}, {"max_offers": 5001}, {"max_pages": "abc"}, {"max_offers": 1.5}):
        assert alice.post("/api/search", {"profile": "x", **bad}).status_code == 422, bad


def test_settings_endpoint_exposes_defaults_for_the_form(alice):
    d = alice.get("/api/settings").json()["crawl_defaults"]
    assert d["max_pages"] == 20 and d["max_offers"] == 300 and d["page_limit"] == 100 and d["offer_limit"] == 5000


def test_chosen_limits_travel_with_the_queued_search(alice, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    alice.post("/api/companies", {"name": "Liebherr", "url": "https://www.liebherr.com"})
    url = alice.get("/api/companies").json()[0]["url"]
    r = alice.post("/api/search", {"profile": "Ingenieur", "model": "claude-haiku-5-5", "company_urls": [url], "company_selection_active": True,
                                   "max_pages": 60, "max_offers": 500, "accept_cost": True})
    assert r.status_code == 200, r.text
    params = Repo(alice.id).latest_task()["params"]
    assert params["max_pages"] == 60 and params["max_offers"] == 500 and "accept_cost" not in params


def test_search_without_limits_stores_none_so_the_server_default_applies(alice, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    assert alice.post("/api/search", {"profile": "x", "model": "claude-haiku-5-5", "accept_cost": True}).status_code == 200
    params = Repo(alice.id).latest_task()["params"]
    assert params["max_pages"] is None and params["max_offers"] is None


def test_run_search_passes_the_limits_to_the_crawler(alice, monkeypatch):
    seen = []

    async def fake_crawl(self, listing_url, max_pages=None, max_offers=None, page_timeout=None):
        seen.append((listing_url, max_pages, max_offers))
        return {"jobs": [], "pages": 0, "errors": [], "truncated": False}
    monkeypatch.setattr(Crawler, "crawl_jobs", fake_crawl)
    repo = Repo(alice.id)
    repo.add_company({"name": "Liebherr", "url": "https://www.liebherr.com", "career_url": "https://www.liebherr.com/jobs"})

    def run(**kw):
        tok = set_current_user(alice.id)
        try:
            asyncio.run(backend.run_search(req(use_browser=False, company_selection_active=True, company_urls=["https://www.liebherr.com"], **kw)))
        finally:
            reset_current_user(tok)
    run(max_pages=60, max_offers=500)
    run()
    assert seen == [("https://www.liebherr.com/jobs", 60, 500), ("https://www.liebherr.com/jobs", 20, 300)]


def test_crawler_really_stops_at_the_chosen_limits():
    """Avec un faux site de 30 pages × 5 offres : les limites choisies sont respectées à la page et à l'offre près."""
    from .fakesite import FakeSite
    import os
    site = FakeSite(pages=30)
    os.environ.update(ALLOW_PRIVATE_TARGETS="true", CRAWL_DELAY_SECONDS="0", RESPECT_ROBOTS="false", CRAWL_CACHE_TTL_HOURS="0")
    try:
        reload_settings()

        async def go(**kw):
            c = Crawler(use_browser=False)
            await c.start()
            try:
                return await c.crawl_jobs(site.url + "/list?p=1", **kw)
            finally:
                await c.stop()
        r = asyncio.run(go(max_pages=25, max_offers=1000))
        assert r["pages"] == 25 and len(r["jobs"]) == 125 and not r["truncated"]
        r = asyncio.run(go(max_pages=30, max_offers=42))
        assert len(r["jobs"]) == 42 and r["truncated"] is True
    finally:
        for k in ("ALLOW_PRIVATE_TARGETS", "CRAWL_DELAY_SECONDS", "RESPECT_ROBOTS", "CRAWL_CACHE_TTL_HOURS"):
            os.environ.pop(k, None)
        reload_settings()
        site.close()


def test_interface_has_the_two_fields_in_the_search_settings_and_sends_them():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    search_panel = html[html.index('data-fold="search"'):html.index('data-fold="companies"')]
    assert 'id="maxpages"' in search_panel and 'id="maxoffers"' in search_panel and 'id="crawlHint"' in search_panel
    assert 'min="1" max="100"' in search_panel and 'min="1" max="5000"' in search_panel
    assert "max_pages:crawlLimit('maxpages')" in js and "max_offers:crawlLimit('maxoffers')" in js
    assert "applyCrawlDefaults(settings.crawl_defaults)" in js and "crawlPages" in js
    assert not re.search(r"\son[a-z]+\s*=", html, re.I)
