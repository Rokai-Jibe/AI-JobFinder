"""SSRF protection: EVERY network access whose address depends on a user (or on a web page) goes through here.

Guarantees:
 - http/https only, ports 80/443/8080/8443, no credentials in the URL, no internal names (localhost, "db", *.local ...);
 - every non-public address is refused, IPv4 and IPv6 (private, loopback, link-local / cloud metadata, multicast, reserved,
   IPv4 "mapped" or encapsulated in IPv6: ::ffff:127.0.0.1, 6to4, Teredo, NAT64);
 - anti "DNS rebinding": the name is resolved ONCE, the address is validated, and the connection goes to THAT address
   (no second resolution between the check and the connection); the TLS certificate is still verified for the original name;
 - redirects are followed one by one (5 at most): every hop goes through the same checks;
 - response bodies are read with a maximum size;
 - the same filter applies to the requests of the Playwright browser (guard_context).
Chromium resolves names itself, so it is additionally launched through a validating proxy (see egressproxy.py and browser.py),
which applies the same resolve-once / validate / pin rule to every connection the browser makes.
"""
import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

import httpcore
import httpx

ALLOWED_PORTS = {80, 443, 8080, 8443}
MAX_REDIRECTS = 5
MAX_URL_LENGTH = 2048
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".localdomain", ".intranet", ".corp", ".private")
BLOCKED_NAMES = {"localhost", "metadata", "metadata.google.internal"}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")
_OBFUSCATED_IP = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}$", re.I)


class BlockedURL(httpx.ConnectError):
    """Adresse refusée (message lisible, sans donnée sensible)."""


def _blocked(reason: str) -> BlockedURL:
    return BlockedURL(f"Zugriff blockiert (nicht öffentliche oder unzulässige Adresse): {reason}")


def _private_ok() -> bool:
    """Seulement en développement/tests, et seulement si ALLOW_PRIVATE_TARGETS=true (la configuration l'interdit en production)."""
    from .config import get_settings
    cfg = get_settings()
    return bool(cfg.allow_private_targets and not cfg.is_prod)


def ip_blocked(value) -> bool:
    """True si l'adresse n'est pas une adresse publique routable."""
    if _private_ok():
        return False
    try:
        ip = ipaddress.ip_address(str(value).split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip_blocked(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            return True          # 2002::/16 : encapsule une IPv4 arbitraire
        if ip.teredo is not None:
            return True          # 2001::/32
        if ip in _NAT64:
            return ip_blocked(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip in _NAT64_LOCAL:
            return True
    return (not ip.is_global) or ip.is_multicast or ip.is_loopback or ip.is_link_local or ip.is_private \
        or ip.is_reserved or ip.is_unspecified


def check_url(url) -> str:
    """Contrôles purement syntaxiques (sans réseau). Renvoie l'URL ou lève BlockedURL."""
    text = str(url or "").strip()
    if not text or len(text) > MAX_URL_LENGTH or re.search(r"[\x00-\x20\x7f]", text):
        raise _blocked("URL ungültig")
    try:
        parsed = urlparse(text)
        port = parsed.port
    except ValueError:
        raise _blocked("URL ungültig") from None
    if parsed.scheme.lower() not in ("http", "https"):
        raise _blocked("nur http/https erlaubt")
    if not parsed.hostname:
        raise _blocked("Host fehlt")
    if parsed.username is not None or parsed.password is not None:
        raise _blocked("Zugangsdaten in der URL nicht erlaubt")
    if not _private_ok() and (port or (443 if parsed.scheme.lower() == "https" else 80)) not in ALLOWED_PORTS:
        raise _blocked("Port nicht erlaubt")
    check_host(parsed.hostname)
    return text


def check_host(host: str):
    host = (host or "").rstrip(".").lower()
    if not host:
        raise _blocked("Host fehlt")
    if _private_ok():
        return
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        if ip_blocked(literal):
            raise _blocked("IP-Adresse nicht öffentlich")
        return
    if _OBFUSCATED_IP.match(host):
        raise _blocked("verschleierte IP-Adresse")     # 2130706433, 0x7f.1, 127.1 …
    if host in BLOCKED_NAMES or host.endswith(BLOCKED_SUFFIXES) or "." not in host:
        raise _blocked("interner Hostname")            # « db », « redis », « localhost »…


# ------------------------------------------------------------------ résolution DNS (une seule fois, puis connexion à l'adresse validée)

def _getaddrinfo_sync(host, port):
    return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


async def _getaddrinfo(host, port):
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def resolve_public(host: str, port: int) -> str:
    """Résout `host`, exige que TOUTES les réponses soient publiques, renvoie l'adresse à utiliser pour la connexion."""
    check_host(host)
    literal = host.strip("[]")
    try:
        ipaddress.ip_address(literal)
        return literal
    except ValueError:
        pass
    try:
        addresses = await _getaddrinfo(host, port)
    except OSError as exc:
        raise httpcore.ConnectError(f"Name konnte nicht aufgelöst werden: {host}") from exc
    if not addresses:
        raise httpcore.ConnectError(f"Name konnte nicht aufgelöst werden: {host}")
    if any(ip_blocked(a) for a in addresses):
        raise _blocked("Name verweist auf eine nicht öffentliche Adresse")
    return sorted(addresses, key=lambda a: ":" in a)[0]    # IPv4 d'abord


class GuardedBackend(httpcore.AsyncNetworkBackend):
    def __init__(self):
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        ip = await resolve_public(host, port)
        return await self._inner.connect_tcp(ip, port, timeout=timeout, local_address=local_address, socket_options=socket_options)

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise _blocked("Unix-Sockets verboten")

    async def sleep(self, seconds):
        await self._inner.sleep(seconds)


async def _request_hook(request: httpx.Request):
    check_url(str(request.url))      # exécuté aussi pour CHAQUE redirection


def make_client(*, timeout=None, limits=None, headers=None, **kwargs) -> httpx.AsyncClient:
    """Client httpx protégé. À utiliser pour toute URL qui ne vient pas d'une configuration de l'administrateur."""
    for forbidden in ("transport", "mounts", "proxy", "proxies", "trust_env", "verify"):
        kwargs.pop(forbidden, None)
    transport = httpx.AsyncHTTPTransport(limits=limits or httpx.Limits(max_connections=20, max_keepalive_connections=10), retries=0)
    transport._pool._network_backend = GuardedBackend()
    hooks = {"request": [_request_hook]}
    return httpx.AsyncClient(transport=transport, timeout=timeout or httpx.Timeout(20, connect=8), headers=headers,
                             follow_redirects=kwargs.pop("follow_redirects", True), max_redirects=MAX_REDIRECTS,
                             trust_env=False, event_hooks=hooks, **kwargs)


# ------------------------------------------------------------------ lecture plafonnée

@dataclass
class Fetched:
    status: int
    headers: httpx.Headers
    text: str
    url: str
    truncated: bool

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").lower()


async def read_capped(client: httpx.AsyncClient, method: str, url: str, max_bytes: int, **kwargs) -> Fetched:
    """Télécharge au plus `max_bytes` octets (le reste est ignoré : `truncated=True`)."""
    check_url(url)
    async with client.stream(method, url, **kwargs) as response:
        declared = response.headers.get("content-length")
        chunks, total, truncated = [], 0, bool(declared and declared.isdigit() and int(declared) > max_bytes)
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > max_bytes:
                chunks.append(chunk[: max(0, len(chunk) - (total - max_bytes))])
                truncated = True
                break
            chunks.append(chunk)
        encoding = response.encoding or "utf-8"
        try:
            text = b"".join(chunks).decode(encoding, errors="replace")
        except LookupError:
            text = b"".join(chunks).decode("utf-8", errors="replace")
        return Fetched(response.status_code, response.headers, text, str(response.url), truncated)


# ------------------------------------------------------------------ utilisation hors réseau (enregistrement d'une URL)

def safe_url(value):
    """Ancienne interface : l'URL si elle est publique, sinon None. Un nom qui ne se résout pas (pour l'instant) reste accepté :
    la connexion est de toute façon contrôlée au moment de l'accès."""
    try:
        text = check_url(value)
    except BlockedURL:
        return None
    host = urlparse(text).hostname
    try:
        ipaddress.ip_address(host.strip("[]"))
        return text
    except ValueError:
        pass
    try:
        addresses = _getaddrinfo_sync(host, None)
    except (OSError, UnicodeError):
        return text
    return None if any(ip_blocked(a) for a in addresses) else text


async def asafe_url(value):
    return await asyncio.to_thread(safe_url, value)


# ------------------------------------------------------------------ navigateur (Playwright)

_DNS_OK: dict[str, float] = {}


async def guard_context(context):
    """Refuse, côté navigateur, toute requête vers une adresse non publique (page, iframe, XHR, redirection…)."""
    loop = asyncio.get_running_loop()

    async def handler(route):
        url = route.request.url
        if url.startswith(("data:", "blob:", "about:")):
            return await route.continue_()
        try:
            check_url(url)
            host = urlparse(url).hostname
            now = loop.time()
            if _DNS_OK.get(host, 0) < now:
                await resolve_public(host, urlparse(url).port or 443)
                _DNS_OK[host] = now + 60
                if len(_DNS_OK) > 2000:
                    _DNS_OK.clear()
        except (BlockedURL, httpcore.ConnectError, httpx.HTTPError):
            return await route.abort("blockedbyclient")
        except Exception:
            return await route.abort("failed")
        await route.continue_()

    await context.route("**/*", handler)
