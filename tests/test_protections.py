"""Phase 5 : SSRF, crawler poli (robots.txt, délais, cache, plafonds), coûts, validation, Excel, routes."""
import ast
import asyncio
import time
from io import BytesIO
from pathlib import Path

import httpcore
import httpx
import psycopg
import pytest
from openpyxl import load_workbook

import llm
from crawler import Crawler
from jobfinder import budget, netguard, polite
from jobfinder.config import reload_settings
from jobfinder.context import reset_current_user, set_current_user
from jobfinder.repo import Repo
from jobfinder.runctx import Run, current_run
from .conftest import ADMIN_URL, TEST_DB
from .fakesite import FakeSite
from .test_isolation import Person, alice, bob, legacy_app, owner_sql  # noqa: F401
from .test_keys import KEY_A, fake, run_as  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


def owner_exec(query, params=()):
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:
        c.execute(query, params)


@pytest.fixture(autouse=True)
def clean_global_tables():
    owner_exec("TRUNCATE crawl_cache, domain_slots")
    owner_exec("DELETE FROM app_settings WHERE key IN ('max_run_cost_usd','max_user_month_cost_usd')")
    budget.invalidate()
    yield
    owner_exec("DELETE FROM app_settings WHERE key IN ('max_run_cost_usd','max_user_month_cost_usd')")
    budget.invalidate()


@pytest.fixture
def site(monkeypatch):
    s = FakeSite()
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "true")   # dev/tests : le faux site est en 127.0.0.1
    monkeypatch.setenv("CRAWL_DELAY_SECONDS", "0")
    reload_settings()
    yield s
    s.close()


# ======================================================================= SSRF : adresses

BLOCKED_IPS = ["127.0.0.1", "127.1.2.3", "10.0.0.5", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254", "0.0.0.0",
               "100.64.0.1", "224.0.0.1", "255.255.255.255", "192.0.2.1", "198.18.0.1",
               "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1",
               "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254", "::ffff:7f00:1",
               "64:ff9b::7f00:1", "2002:7f00:1::1", "2001:0:4136:e378:8000:63bf:3fff:fdd2"]


@pytest.mark.parametrize("ip", BLOCKED_IPS)
def test_non_public_ips_are_blocked(ip):
    assert netguard.ip_blocked(ip) is True


@pytest.mark.parametrize("ip", ["8.8.8.8", "93.184.216.34", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_ips_are_allowed(ip):
    assert netguard.ip_blocked(ip) is False


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://LOCALHOST./", "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://169.254.169.254/latest/meta-data/",
    "http://2130706433/", "http://0x7f.0.0.1/", "http://127.1/", "http://0177.0.0.1/", "http://db/", "http://redis:6379/", "http://app.internal/",
    "http://x.localhost/", "http://printer.local/", "http://metadata.google.internal/",
    "ftp://example.com/", "file:///etc/passwd", "gopher://example.com/", "javascript:alert(1)", "data:text/html,x",
    "http://user:pass@example.com/", "http://example.com:22/", "http://example.com:5432/", "http://example.com:6379/",
    "", "http://", "http:///x", "http://exa mple.com/", "http://example.com/\r\nHost: evil"])
def test_dangerous_urls_are_refused(url):
    with pytest.raises(netguard.BlockedURL):
        netguard.check_url(url)
    assert netguard.safe_url(url) is None


@pytest.mark.parametrize("url", ["https://example.com/", "http://example.com:8080/x", "https://example.com:8443/jobs?a=1", "http://93.184.216.34/"])
def test_normal_urls_pass_syntax_checks(url):
    assert netguard.check_url(url) == url


def test_private_targets_flag_is_dev_only(monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "true")
    reload_settings()
    assert netguard.ip_blocked("127.0.0.1") is False       # développement : autorisé
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    monkeypatch.setenv("APP_BASE_URL", "https://exemple.org")
    monkeypatch.setenv("EMAIL_BACKEND", "smtp")
    monkeypatch.setenv("SMTP_HOST", "smtp.exemple.org")
    monkeypatch.setenv("CRAWLER_CONTACT", "contact@exemple.org")
    from jobfinder import crypto
    monkeypatch.setenv("APP_ENCRYPTION_KEY", crypto.generate_key())
    with pytest.raises(RuntimeError, match="ALLOW_PRIVATE_TARGETS"):
        reload_settings()                                  # production : démarrage refusé
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "false")
    monkeypatch.delenv("CRAWLER_CONTACT")
    with pytest.raises(RuntimeError, match="CRAWLER_CONTACT"):
        reload_settings()


# ======================================================================= SSRF : DNS, rebinding, redirections (connexion simulée)

class Recorder(httpcore.AsyncNetworkBackend):
    """Remplace la vraie connexion : note l'IP demandée et se connecte au faux site local, quel que soit le nom."""

    def __init__(self, port):
        self.port, self.ips, self._real = port, [], httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.ips.append(host)
        return await self._real.connect_tcp("127.0.0.1", self.port, timeout=timeout)

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise AssertionError("unix socket")

    async def sleep(self, seconds):
        await asyncio.sleep(seconds)


def guarded_client(port):
    client = netguard.make_client()
    rec = Recorder(port)
    client._transport._pool._network_backend._inner = rec     # on garde GuardedBackend (le contrôle), on remplace seulement la connexion
    return client, rec


def fake_dns(monkeypatch, table):
    calls = []

    async def resolver(host, port):
        calls.append(host)
        answer = table[host]
        return list(answer.pop(0) if isinstance(answer, list) and answer and isinstance(answer[0], list) else answer)
    monkeypatch.setattr(netguard, "_getaddrinfo", resolver)
    return calls


def test_connection_goes_to_the_validated_ip(monkeypatch):
    site = FakeSite()
    try:
        calls = fake_dns(monkeypatch, {"public.example": ["93.184.216.34"]})

        async def go():
            client, rec = guarded_client(site.port)
            async with client:
                r = await client.get("http://public.example:8080/ok")
            return r.status_code, rec.ips
        status, ips = asyncio.run(go())
        assert status == 200 and ips == ["93.184.216.34"]     # jamais le nom : pas de seconde résolution
        assert calls == ["public.example"]
    finally:
        site.close()


@pytest.mark.parametrize("answers", [["127.0.0.1"], ["10.1.1.1"], ["169.254.169.254"], ["::1"], ["::ffff:127.0.0.1"],
                                     ["93.184.216.34", "127.0.0.1"], ["2606:4700::1111", "192.168.0.9"]])
def test_hostname_resolving_to_private_address_is_refused(monkeypatch, answers):
    site = FakeSite()
    try:
        fake_dns(monkeypatch, {"sneaky.example": answers})

        async def go():
            client, rec = guarded_client(site.port)
            async with client:
                with pytest.raises(netguard.BlockedURL):
                    await client.get("http://sneaky.example:8080/ok")
            return rec.ips
        assert asyncio.run(go()) == []                        # aucune connexion n'a été ouverte
        assert site.hits == []
    finally:
        site.close()


def test_dns_rebinding_second_answer_is_never_used(monkeypatch):
    """Le 1er DNS répond une IP publique, le 2e (rebinding) 127.0.0.1 : la connexion utilise l'IP validée (1re réponse)."""
    site = FakeSite()
    try:
        calls = fake_dns(monkeypatch, {"rebind.example": [["93.184.216.34"], ["127.0.0.1"]]})

        async def go():
            client, rec = guarded_client(site.port)
            async with client:
                await client.get("http://rebind.example:8080/ok")
            return rec.ips
        assert asyncio.run(go()) == ["93.184.216.34"]
        assert calls == ["rebind.example"]                    # une seule résolution
    finally:
        site.close()


@pytest.mark.parametrize("path", ["/redir-private", "/redir-metadata", "/redir-internal", "/redir-ipv6"])
def test_redirect_to_private_target_is_blocked_hop_by_hop(monkeypatch, path):
    site = FakeSite()
    try:
        fake_dns(monkeypatch, {"public.example": ["93.184.216.34"]})

        async def go():
            client, rec = guarded_client(site.port)
            async with client:
                with pytest.raises(netguard.BlockedURL):
                    await client.get("http://public.example:8080" + path)
            return rec.ips
        assert asyncio.run(go()) == ["93.184.216.34"]         # seule la 1re étape a été connectée
        assert site.count("/secret") == 0
    finally:
        site.close()


def test_redirect_loop_stops_after_five_hops(monkeypatch):
    site = FakeSite()
    try:
        fake_dns(monkeypatch, {"public.example": ["93.184.216.34"]})

        async def go():
            client, rec = guarded_client(site.port)
            async with client:
                with pytest.raises(httpx.TooManyRedirects):
                    await client.get("http://public.example:8080/redir-loop")
            return rec.ips
        asyncio.run(go())
        assert site.count("/redir-loop") == netguard.MAX_REDIRECTS + 1
    finally:
        site.close()


def test_response_body_is_capped(site):
    async def go():
        async with netguard.make_client() as client:
            return await netguard.read_capped(client, "GET", site.url + "/big", 50_000)
    r = asyncio.run(go())
    assert r.truncated is True and len(r.text) <= 50_000 and r.status == 200


def test_client_ignores_proxy_and_environment(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://evil.example:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://evil.example:3128")
    client = netguard.make_client(proxy="http://evil.example:3128", verify=False)
    assert client._trust_env is False if hasattr(client, "_trust_env") else True
    assert isinstance(client._transport._pool._network_backend, netguard.GuardedBackend)


def test_no_direct_httpx_clients_outside_guarded_modules():
    """Un nouvel accès réseau doit passer par netguard : ce test échoue si un fichier crée son propre client httpx."""
    allowed = {"netguard.py", "keytest.py", "llm.py", "build_companies.py", "build_companies_google.py", "logsafe.py"}   # fournisseurs d'IA / services fixes choisis par l'admin
    offenders = []
    for path in list(ROOT.glob("*.py")) + list((ROOT / "jobfinder").glob("*.py")):
        if path.name in allowed:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                    and node.func.value.id == "httpx" and node.func.attr in ("AsyncClient", "Client", "get", "post", "request", "stream"):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, "httpx utilisé sans netguard : " + ", ".join(offenders)


# ======================================================================= API : URL d'utilisateur

def test_api_refuses_private_urls(alice):
    bad = ["http://127.0.0.1/", "http://169.254.169.254/", "http://localhost:8000/", "http://[::1]/", "http://db/", "http://10.0.0.1/x"]
    for url in bad:
        assert alice.post("/api/companies", {"name": "X", "url": url}).status_code == 400, url
        assert alice.post("/api/jobs/manual", {"company": "X", "title": "T", "url": url}).status_code == 400, url
        assert alice.post("/api/jobs/manual/analyze", {"url": url, "model": "claude-haiku-5-5"}).status_code in (400, 404), url
    assert alice.post("/api/companies", {"name": "OK", "url": "https://example.com"}).status_code == 200
    cid = alice.get("/api/companies").json()[0]["id"]
    body = {"name": "OK", "url": "https://example.com", "career_url": "http://192.168.1.1/jobs", "tags": [], "active": True, "favorite": False}
    assert alice.put(f"/api/companies/{cid}", body).status_code == 400


def test_link_analysis_cannot_reach_internal_services(alice, site, monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "false")
    reload_settings()
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    r = alice.post("/api/jobs/manual/analyze", {"url": site.url + "/ok", "model": "claude-haiku-5-5"})
    assert r.status_code == 400 and site.hits == []


# ======================================================================= robots.txt

def test_robots_parser_rules():
    robots = polite.parse_robots("""
User-agent: *
Disallow: /private
Allow: /private/public
Disallow: /*.pdf$
Crawl-delay: 4
User-agent: BadBot
Disallow: /
""")
    assert robots.allowed("/jobs") is True
    assert robots.allowed("/private/secret") is False
    assert robots.allowed("/private/public/page") is True        # la règle la plus spécifique gagne
    assert robots.allowed("/docs/a.pdf") is False and robots.allowed("/docs/a.pdf.html") is True
    assert robots.delay == 4
    mine = polite.parse_robots("User-agent: jobfinder\nDisallow: /\n\nUser-agent: *\nDisallow:\n")
    assert mine.allowed("/x") is False                             # le groupe qui nous nomme prime sur « * »
    assert polite.parse_robots("").allowed("/anything") is True
    assert polite.parse_robots("User-agent: *\nDisallow: /").allowed("/") is False


def test_gate_obeys_robots_and_sends_identifying_user_agent(site, monkeypatch):
    monkeypatch.setenv("CRAWLER_CONTACT", "mailto:contact@exemple.org")
    reload_settings()
    site.robots = "User-agent: *\nDisallow: /private\nCrawl-delay: 0\n"

    async def go():
        async with netguard.make_client() as client:
            gate = polite.PoliteGate(client)
            ok = await gate.get(site.url + "/jobs", 100_000)
            with pytest.raises(polite.RobotsDenied):
                await gate.get(site.url + "/private/page", 100_000)
            return ok.status
    assert asyncio.run(go()) == 200
    assert site.count("/private") == 0                             # la page interdite n'a jamais été demandée
    assert all(a.startswith("JobFinder/1.0 (+mailto:contact@exemple.org)") for a in site.agents)


def test_unreachable_robots_means_no_crawl_but_missing_robots_means_allowed(site, monkeypatch):
    original = netguard.read_capped

    def robots_answers(status):
        async def patched(client, method, url, max_bytes, **kw):
            if url.endswith("/robots.txt"):
                return netguard.Fetched(status, httpx.Headers(), "", url, False)
            return await original(client, method, url, max_bytes, **kw)
        return patched

    async def attempt(status):
        monkeypatch.setattr(netguard, "read_capped", robots_answers(status))
        async with netguard.make_client() as client:
            return await polite.PoliteGate(client).get(site.url + "/jobs", 100_000)

    with pytest.raises(polite.RobotsDenied):
        asyncio.run(attempt(503))                    # robots.txt en erreur serveur : on s'abstient (RFC 9309)
    assert site.count("/jobs") == 0
    assert asyncio.run(attempt(404)).status == 200   # robots.txt absent : tout est permis


# ======================================================================= délais partagés par domaine

def test_domain_delay_is_shared_between_independent_clients(site, monkeypatch):
    monkeypatch.setenv("CRAWL_DELAY_SECONDS", "0.4")
    monkeypatch.setenv("RESPECT_ROBOTS", "false")
    reload_settings()

    async def one_user():
        async with netguard.make_client() as client:     # un « utilisateur » = un client + une porte à lui
            gate = polite.PoliteGate(client)
            stamps = []
            for _ in range(2):
                await gate.get(site.url + "/jobs", 100_000)
                stamps.append(time.monotonic())
            return stamps

    async def go():
        return await asyncio.gather(one_user(), one_user())
    a, b = asyncio.run(go())
    times = sorted(a + b)
    gaps = [y - x for x, y in zip(times, times[1:])]
    assert len(times) == 4 and all(g >= 0.3 for g in gaps), gaps   # 4 requêtes vers le même domaine : jamais plus vite que le délai


# ======================================================================= crawler : plafonds, cache, robots

def listing_crawl(site, **kw):
    async def go():
        c = Crawler(use_browser=False)
        await c.start()
        try:
            return await c.crawl_jobs(site.url + "/list?p=1", **kw)
        finally:
            await c.stop()
    return asyncio.run(go())


def test_page_and_offer_limits_come_from_configuration(site, monkeypatch):
    monkeypatch.setenv("JOBFINDER_MAX_PAGES", "3")
    reload_settings()
    r = listing_crawl(site)
    assert r["pages"] == 3 and len(r["jobs"]) == 15
    monkeypatch.setenv("JOBFINDER_MAX_PAGES", "50")
    monkeypatch.setenv("JOBFINDER_MAX_OFFERS", "7")
    reload_settings()
    owner_exec("TRUNCATE crawl_cache")
    r = listing_crawl(site)
    assert len(r["jobs"]) == 7 and r["truncated"] is True


def test_default_limits_are_the_polite_ones(monkeypatch):
    for name in ("JOBFINDER_MAX_PAGES", "JOBFINDER_MAX_OFFERS", "JOBFINDER_PAGE_TIMEOUT", "CRAWL_DELAY_SECONDS", "CRAWL_CACHE_TTL_HOURS",
                 "MAX_RUN_COST_USD", "MAX_USER_MONTH_COST_USD", "RESPECT_ROBOTS"):
        monkeypatch.delenv(name, raising=False)       # l'environnement de la machine ne doit pas fausser le test
    cfg = reload_settings()
    assert (cfg.crawl_max_pages, cfg.crawl_max_offers, cfg.crawl_delay_seconds, cfg.crawl_cache_ttl_hours) == (20, 300, 2.0, 12.0)
    assert cfg.respect_robots is True and cfg.max_run_cost_usd == 5.0 and cfg.max_user_month_cost_usd == 30.0


def test_second_user_reuses_cached_public_pages(site, monkeypatch):
    monkeypatch.setenv("JOBFINDER_MAX_PAGES", "2")
    reload_settings()
    first = listing_crawl(site)
    hits_after_first = len([h for h in site.hits if h.startswith("/list")])
    second = listing_crawl(site)
    assert [j["url"] for j in first["jobs"]] == [j["url"] for j in second["jobs"]]
    assert len([h for h in site.hits if h.startswith("/list")]) == hits_after_first    # aucune requête de plus
    cached = owner_sql("SELECT count(*) FROM crawl_cache WHERE url LIKE %s", ("%/list%",))[0][0]
    assert cached == 2


def test_cache_expires_and_can_be_disabled(site, monkeypatch):
    monkeypatch.setenv("JOBFINDER_MAX_PAGES", "1")
    reload_settings()
    listing_crawl(site)
    owner_exec("UPDATE crawl_cache SET fetched_at = now() - interval '13 hours'")
    before = site.count("/list")
    listing_crawl(site)
    assert site.count("/list") == before + 1                                            # expiré : re-téléchargé
    monkeypatch.setenv("CRAWL_CACHE_TTL_HOURS", "0")
    reload_settings()
    owner_exec("TRUNCATE crawl_cache")
    listing_crawl(site)
    assert owner_sql("SELECT count(*) FROM crawl_cache WHERE url LIKE %s", ("%/list%",))[0][0] == 0


def test_cache_holds_only_public_page_content(alice, site, monkeypatch):
    alice.post("/api/settings/texts", {"profile": "PROFIL PRIVE D'ALICE", "criteria": "x"})
    alice.put("/api/settings/texts", {"profile": "PROFIL PRIVE D'ALICE", "criteria": "x"})
    monkeypatch.setenv("JOBFINDER_MAX_PAGES", "1")
    reload_settings()
    listing_crawl(site)
    cols = [r[0] for r in owner_sql("SELECT column_name FROM information_schema.columns WHERE table_name='crawl_cache'")]
    assert "user_id" not in cols
    dump = str(owner_sql("SELECT * FROM crawl_cache"))
    assert "PRIVE" not in dump and "criteria" not in dump


def test_crawler_respects_robots_and_does_not_bypass_it(site):
    site.robots = "User-agent: *\nDisallow: /list\n"
    r = listing_crawl(site)
    assert r["jobs"] == [] and any("robots.txt" in e for e in r["errors"])
    assert site.count("/list") == 0


def test_crawler_refuses_private_target_without_dev_flag(site, monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "false")
    reload_settings()
    r = listing_crawl(site)
    assert r["jobs"] == [] and site.hits == []


def test_browser_guard_aborts_private_requests(monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "false")
    reload_settings()
    seen = {"aborted": [], "continued": []}

    class Req:
        def __init__(self, url): self.url = url

    class Route:
        def __init__(self, url): self.request = Req(url)
        async def abort(self, reason="failed"): seen["aborted"].append((self.request.url, reason))
        async def continue_(self): seen["continued"].append(self.request.url)

    class Ctx:
        async def route(self, pattern, handler): self.handler = handler

    async def go():
        ctx = Ctx()
        await netguard.guard_context(ctx)
        for u in ["http://127.0.0.1/", "http://169.254.169.254/", "http://[::1]/", "file:///etc/passwd", "http://db/", "http://localhost:5433/", "data:text/plain,hi"]:
            await ctx.handler(Route(u))
    asyncio.run(go())
    assert {u for u, _ in seen["aborted"]} == {"http://127.0.0.1/", "http://169.254.169.254/", "http://[::1]/", "file:///etc/passwd", "http://db/", "http://localhost:5433/"}
    assert seen["continued"] == ["data:text/plain,hi"]


# ======================================================================= plafonds de coût

def in_run(user_id, coro_fn, spent=0.0):
    async def go():
        run = Run(1, user_id)
        run.spent_usd = spent
        tok = current_run.set(run)
        try:
            return run, await coro_fn()
        finally:
            current_run.reset(tok)
    tok = set_current_user(user_id)
    try:
        return asyncio.run(go())
    finally:
        reset_current_user(tok)


def test_run_cost_limit_blocks_the_next_call_and_stops_the_run(alice, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    budget.set_limit("max_run_cost_usd", 0.001)

    async def two_calls():
        await llm.complete("claude-haiku-5-5", "p", 100)      # coûte 0.00015 $ (1000 in, 500 out) : OK
        return True
    run, _ = in_run(alice.id, two_calls)
    assert run.spent_usd == pytest.approx(0.00035)

    async def many():
        n = 0
        with pytest.raises(budget.BudgetExceeded):
            for _ in range(100):
                await llm.complete("claude-haiku-5-5", "p", 100)
                n += 1
        return n
    run, n = in_run(alice.id, many)
    assert n == 3 and run.stop_event.is_set() and "Kostenlimit" in run.budget_stop     # 3 x 0,00035 $ = 0,00105 $ >= 0,001 $
    assert len(fake.keys()) == 1 + n                                                # l'appel refusé n'est jamais parti


def test_monthly_limit_is_per_user_and_blocks_before_calling_the_provider(alice, bob, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    bob.put("/api/account/keys/anthropic", {"key": "sk-ant-api03-BOB-SECRET-KEY-VALUE-5678"})
    budget.set_limit("max_user_month_cost_usd", 1.0)
    Repo(alice.id).save_run_totals(time.time(), "m", 10, 0, 1, 1, 1.5)        # Alice a déjà dépensé 1,50 $ ce mois-ci
    with pytest.raises(budget.BudgetExceeded):
        run_as(alice.id, llm.complete("claude-haiku-5-5", "p", 100))
    assert fake.seen == []                                                    # aucun appel payant
    assert run_as(bob.id, llm.complete("claude-haiku-5-5", "p", 100))[0] == {"jobs": []}   # Bob n'est pas concerné
    assert len(fake.seen) == 1


def test_last_months_spending_does_not_count(alice, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    budget.set_limit("max_user_month_cost_usd", 1.0)
    Repo(alice.id).save_run_totals(budget.month_start_epoch() - 86400, "m", 10, 0, 1, 1, 50.0)
    assert run_as(alice.id, llm.complete("claude-haiku-5-5", "p", 100))[0] == {"jobs": []}


def test_oversized_prompt_is_refused_before_the_provider(alice, fake, monkeypatch):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    monkeypatch.setenv("MAX_PROMPT_CHARS", "1000")
    reload_settings()
    with pytest.raises(llm.LLMError, match="zu groß"):
        run_as(alice.id, llm.complete("claude-haiku-5-5", "x" * 2000, 100))
    assert fake.seen == []


def test_search_warns_before_launch_and_needs_confirmation(alice, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    for i in range(3):
        assert alice.post("/api/companies", {"name": f"Firma {i}", "url": f"https://firma{i}.example.com"}).status_code == 200
    urls = [c["url"] for c in alice.get("/api/companies").json()]
    body = {"profile": "Ingenieur", "model": "claude-haiku-5-5", "company_urls": urls, "company_selection_active": True}
    est = alice.post("/api/search/estimate", body).json()
    assert est["companies"] == 3 and est["estimated_usd"] == pytest.approx(3 * (7000 * 0.1 + 1800 * 0.5) / 1e6, rel=0.01)
    assert est["over_run_limit"] is False
    budget.set_limit("max_run_cost_usd", 0.001)                                # estimation 0.0048 $ > plafond 0.001 $
    r = alice.post("/api/search", body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "cost_warning" and r.json()["detail"]["over_run_limit"] is True
    assert alice.get("/api/progress").json()["status"] == "idle"               # rien n'a été mis en file
    ok = alice.post("/api/search", {**body, "accept_cost": True})
    assert ok.status_code == 200 and ok.json()["started"] is True


def test_search_is_refused_when_monthly_budget_is_used_up(alice, fake):
    alice.put("/api/account/keys/anthropic", {"key": KEY_A})
    budget.set_limit("max_user_month_cost_usd", 1.0)
    Repo(alice.id).save_run_totals(time.time(), "m", 1, 0, 1, 1, 2.0)
    r = alice.post("/api/search", {"profile": "x", "model": "claude-haiku-5-5", "accept_cost": True})
    assert r.status_code == 402


def test_limits_are_admin_configurable_and_default_from_environment(alice, monkeypatch):
    monkeypatch.delenv("MAX_RUN_COST_USD", raising=False)
    monkeypatch.delenv("MAX_USER_MONTH_COST_USD", raising=False)
    reload_settings()
    assert budget.limits() == {"max_run_cost_usd": 5.0, "max_user_month_cost_usd": 30.0}
    budget.set_limit("max_run_cost_usd", 2.5)
    assert budget.limits()["max_run_cost_usd"] == 2.5
    with pytest.raises(ValueError):
        budget.set_limit("nimportequoi", 1)
    with pytest.raises(ValueError):
        budget.set_limit("max_run_cost_usd", -1)


# ======================================================================= validation stricte, Excel, routes

def test_unknown_fields_and_oversized_values_are_rejected(alice):
    assert alice.post("/api/companies", {"name": "A", "url": "https://a.example.com", "is_admin": True}).status_code == 422
    assert alice.post("/api/companies", {"name": "A" * 201, "url": "https://a.example.com"}).status_code == 422
    assert alice.post("/api/jobs/manual", {"company": "X", "title": "T", "user_id": 1}).status_code == 422
    assert alice.put("/api/settings/texts", {"profile": "x" * 8001, "criteria": ""}).status_code == 422
    assert alice.post("/api/search", {"profile": "x", "model": "m" * 500}).status_code == 422
    assert alice.post("/api/search", {"profile": "x", "company_urls": ["https://x.example"] * 2001}).status_code == 422
    assert alice.post("/api/classify", {"model": "claude-haiku-5-5", "evil": 1}).status_code == 422


def test_request_body_size_is_limited(alice):
    r = alice.c.post("/api/jobs/manual", content=b"{" + b" " * 3_000_000 + b"}", headers={**alice._h(), "Content-Type": "application/json"})
    assert r.status_code == 413


def test_excel_export_neutralises_formulas_and_columns_line_up(alice):
    evil = ["=HYPERLINK(\"http://evil\",\"x\")", "+SUM(1+1)", "-2+3", "@SUM(A1)", "\t=1+1"]
    for i, text in enumerate(evil):
        r = alice.post("/api/jobs/manual", {"company": text, "title": text, "location": text, "note": text, "score": 70, "score_profile": 60, "score_criteria": 50})
        assert r.status_code == 200, r.text
    for job in alice.get("/api/jobs").json():
        assert alice.post(f"/api/jobs/{job['id']}/status", {"status": "beworben"}).status_code == 200
    ws = load_workbook(BytesIO(alice.get("/api/export/beworben.xlsx").content)).active
    headers = [c.value for c in ws[1]]
    assert len(headers) == 13 and ws.max_row == 1 + len(evil)
    score_col, profile_col, crit_col = headers.index("Score %"), headers.index("Profil-Score %"), headers.index("Kriterien-Score %")
    for row in ws.iter_rows(min_row=2):
        assert len(row) == 13
        assert (row[score_col].value, row[profile_col].value, row[crit_col].value) == (70, 60, 50)
        for cell in row:
            assert cell.data_type != "f", f"formule exécutable : {cell.value!r}"
            if isinstance(cell.value, str) and cell.value[:1] in "=+-@\t":
                pytest.fail(f"cellule dangereuse non neutralisée : {cell.value!r}")


def test_no_duplicate_routes():
    import backend
    seen, dup = {}, []
    for route in backend.app.routes:
        path = getattr(route, "path", None)
        for method in getattr(route, "methods", None) or []:
            if (method, path) in seen:
                dup.append((method, path))
            seen[(method, path)] = route
    assert not dup, dup


def test_every_backend_function_name_is_unique():
    tree = ast.parse((ROOT / "backend.py").read_text(encoding="utf-8"))
    names = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    assert len(names) == len(set(names)), sorted({n for n in names if names.count(n) > 1})
