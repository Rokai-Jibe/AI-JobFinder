"""Crawler poli : robots.txt (RFC 9309), délai minimal par domaine PARTAGÉ entre utilisateurs et workers, cache de contenu public.

 - robots.txt : analysé ici (jokers * et $, règle la plus spécifique gagne, Allow l'emporte à égalité, Crawl-delay respecté).
   Introuvable (4xx) = tout est permis ; serveur en erreur (5xx) ou injoignable = on s'abstient (règle RFC).
 - Délai : une ligne par domaine dans `domain_slots` ; chaque requête réserve atomiquement « son » créneau en base,
   donc 2 utilisateurs (ou 2 workers) qui visent le même site ne le martèlent pas.
 - Cache : table globale `crawl_cache` : uniquement du contenu public de sites web (jamais profil, score, clé ni cookie).
"""
import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import delete, select, text

from . import netguard
from .config import get_settings
from .database import SessionLocal
from .logsafe import redact
from .models import CrawlCache

log = logging.getLogger("jobfinder.crawler")
PRODUCT = "JobFinder"
ROBOTS_TTL_SECONDS = 6 * 3600
ROBOTS_ERROR_TTL_SECONDS = 300
MAX_CRAWL_DELAY = 30.0
MAX_CACHED_CHARS = 1_500_000
MAX_ROBOTS_BYTES = 512 * 1024


class RobotsDenied(Exception):
    """robots.txt interdit cette page (ou est inaccessible : on s'abstient)."""


def user_agent() -> str:
    contact = get_settings().crawler_contact
    return f"{PRODUCT}/1.0 (+{contact})" if contact else f"{PRODUCT}/1.0 (development)"


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


# ------------------------------------------------------------------ robots.txt

@dataclass
class Robots:
    rules: list          # [(allow: bool, pattern: str)]
    delay: float = 0.0
    allow_all: bool = False
    deny_all: bool = False

    def allowed(self, path_with_query: str) -> bool:
        if self.deny_all:
            return False
        if self.allow_all:
            return True
        best_len, best_allow = -1, True
        for allow, pattern in self.rules:
            if not pattern:
                continue
            if _match(pattern, path_with_query):
                specificity = len(pattern.replace("*", ""))
                if specificity > best_len or (specificity == best_len and allow):
                    best_len, best_allow = specificity, allow
        return best_allow


def _match(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(part) for part in body.split("*"))
    return re.match(regex + ("$" if anchored else ""), path) is not None


def parse_robots(content: str) -> Robots:
    groups, current, last_was_agent = [], None, False
    for raw in content.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        field, _, value = line.partition(":")
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if current is None or not last_was_agent:
                current = {"agents": [], "rules": [], "delay": 0.0}
                groups.append(current)
            current["agents"].append(value.lower())
            last_was_agent = True
            continue
        last_was_agent = False
        if current is None:
            continue
        if field in ("allow", "disallow"):
            current["rules"].append((field == "allow", value))
        elif field == "crawl-delay":
            try:
                current["delay"] = max(0.0, float(value))
            except ValueError:
                pass
    mine = [g for g in groups if any(a and a in PRODUCT.lower() for a in g["agents"])]
    chosen = mine or [g for g in groups if "*" in g["agents"]]
    rules = [r for g in chosen for r in g["rules"]]
    delay = max([g["delay"] for g in chosen] or [0.0])
    return Robots(rules=rules, delay=min(delay, MAX_CRAWL_DELAY))


# ------------------------------------------------------------------ cache partagé (contenu public uniquement)

def _cache_key(url: str, browser: bool) -> str:
    return hashlib.sha256(f"{url}|{'b' if browser else 'h'}".encode()).hexdigest()


def cache_get(url: str, browser: bool, ttl_seconds: float | None = None):
    cfg = get_settings()
    ttl = cfg.crawl_cache_ttl_hours * 3600 if ttl_seconds is None else ttl_seconds
    if ttl <= 0:
        return None
    since = datetime.now(timezone.utc) - timedelta(seconds=ttl)
    try:
        with SessionLocal() as db:
            row = db.get(CrawlCache, _cache_key(url, browser))
            if row is None or row.fetched_at < since:
                return None
            return {"content": row.content, "final_url": row.final_url, "api_json": row.api_json}
    except Exception as exc:
        log.warning("Cache de crawl illisible (%s)", type(exc).__name__)
        return None


def cache_put(url: str, browser: bool, final_url: str, content: str, api_json: str | None = None):
    if get_settings().crawl_cache_ttl_hours <= 0 or not content or len(content) > MAX_CACHED_CHARS:
        return
    if api_json is not None and len(api_json) > MAX_CACHED_CHARS:
        api_json = None
    try:
        with SessionLocal() as db:
            row = db.get(CrawlCache, _cache_key(url, browser))
            if row is None:
                row = CrawlCache(key=_cache_key(url, browser), url=url[:2048], domain=host_of(url)[:255], final_url=final_url, content=content)
                db.add(row)
            row.final_url, row.content, row.api_json = final_url, content, api_json
            row.fetched_at = datetime.now(timezone.utc)
            db.commit()
    except Exception as exc:
        log.warning("Cache de crawl non écrit (%s)", type(exc).__name__)


def purge_cache() -> int:
    ttl = max(get_settings().crawl_cache_ttl_hours, 1.0) * 3600
    with SessionLocal() as db:
        n = db.execute(delete(CrawlCache).where(CrawlCache.fetched_at < datetime.now(timezone.utc) - timedelta(seconds=ttl))).rowcount
        db.commit()
    return n


# ------------------------------------------------------------------ créneaux par domaine (partagés via la base)

_local_next: dict[str, float] = {}   # secours si la base est indisponible (par processus)


def _reserve_slot_sync(domain: str, delay: float) -> float:
    """Réserve atomiquement le prochain créneau libre ; renvoie le nombre de secondes à attendre."""
    with SessionLocal() as db:
        wait = db.execute(text("""
            INSERT INTO domain_slots (domain, next_at) VALUES (:d, now() + make_interval(secs => :delay))
            ON CONFLICT (domain) DO UPDATE SET next_at = GREATEST(domain_slots.next_at, now()) + make_interval(secs => :delay)
            RETURNING extract(epoch FROM (next_at - make_interval(secs => :delay) - now()))"""),
            {"d": domain[:255], "delay": float(delay)}).scalar()
        db.commit()
    return max(0.0, float(wait or 0.0))


async def wait_for_slot(domain: str, delay: float):
    if delay <= 0:
        return
    try:
        wait = await asyncio.to_thread(_reserve_slot_sync, domain, delay)
    except Exception as exc:
        log.warning("Créneaux de domaine indisponibles (%s) : délai local", type(exc).__name__)
        now = time.monotonic()
        slot = max(_local_next.get(domain, 0.0), now)
        _local_next[domain] = slot + delay
        wait = slot - now
    if wait > 0:
        await asyncio.sleep(wait)


# ------------------------------------------------------------------ la « porte » utilisée par le crawler

class PoliteGate:
    def __init__(self, client, check_robots: bool | None = None):
        cfg = get_settings()
        self.client = client
        self.check_robots = cfg.respect_robots if check_robots is None else check_robots
        self.base_delay = cfg.crawl_delay_seconds
        self._robots: dict[str, tuple[Robots, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _load_robots(self, origin: str) -> Robots:
        cached = self._robots.get(origin)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        lock = self._locks.setdefault(origin, asyncio.Lock())
        async with lock:
            cached = self._robots.get(origin)
            if cached and cached[1] > time.monotonic():
                return cached[0]
            robots_url = origin + "/robots.txt"
            shared = await asyncio.to_thread(cache_get, robots_url, False, ROBOTS_TTL_SECONDS)
            if shared is not None:
                robots = parse_robots(shared["content"]) if shared["api_json"] != "ALLOW_ALL" else Robots([], allow_all=True)
                self._robots[origin] = (robots, time.monotonic() + ROBOTS_TTL_SECONDS)
                return robots
            ttl = ROBOTS_TTL_SECONDS
            try:
                await wait_for_slot(host_of(origin), self.base_delay)
                result = await netguard.read_capped(self.client, "GET", robots_url, MAX_ROBOTS_BYTES, headers={"User-Agent": user_agent()})
                if result.status == 200:
                    robots = parse_robots(result.text)
                    await asyncio.to_thread(cache_put, robots_url, False, robots_url, result.text or " ", None)
                elif 400 <= result.status < 500:
                    robots = Robots([], allow_all=True)
                    await asyncio.to_thread(cache_put, robots_url, False, robots_url, " ", "ALLOW_ALL")
                else:
                    robots, ttl = Robots([], deny_all=True), ROBOTS_ERROR_TTL_SECONDS
            except netguard.BlockedURL:
                raise
            except Exception:
                robots, ttl = Robots([], deny_all=True), ROBOTS_ERROR_TTL_SECONDS
            self._robots[origin] = (robots, time.monotonic() + ttl)
            return robots

    async def prepare(self, url: str):
        """À appeler juste avant CHAQUE requête vers `url` : contrôle SSRF, robots.txt, attente du créneau."""
        netguard.check_url(url)
        parsed = urlparse(url)
        delay = self.base_delay
        if self.check_robots:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            robots = await self._load_robots(origin)
            path = (parsed.path or "/") + (("?" + parsed.query) if parsed.query else "")
            if not robots.allowed(path):
                raise RobotsDenied(f"robots.txt untersagt den Abruf von {parsed.path or '/'} (oder ist nicht abrufbar)")
            delay = max(delay, robots.delay)
        await wait_for_slot(host_of(url), delay)

    async def get(self, url: str, max_bytes: int, **kwargs) -> "netguard.Fetched":
        await self.prepare(url)
        headers = {"User-Agent": user_agent(), **kwargs.pop("headers", {})}
        return await netguard.read_capped(self.client, "GET", url, max_bytes, headers=headers, **kwargs)

    async def post(self, url: str, max_bytes: int, **kwargs) -> "netguard.Fetched":
        await self.prepare(url)
        headers = {"User-Agent": user_agent(), **kwargs.pop("headers", {})}
        return await netguard.read_capped(self.client, "POST", url, max_bytes, headers=headers, **kwargs)
