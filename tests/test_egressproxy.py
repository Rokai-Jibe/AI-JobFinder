"""Proxy de sortie de Chromium : résolution unique, adresses publiques seulement, connexion à l'IP validée."""
import asyncio

import pytest

from jobfinder import netguard
from jobfinder.browser import launch_kwargs
from jobfinder.config import reload_settings
from jobfinder.egressproxy import EgressProxy
from .fakesite import FakeSite


def fake_dns(monkeypatch, table):
    calls = []

    async def resolver(host, port):
        calls.append(host)
        answer = table[host]
        return list(answer.pop(0) if answer and isinstance(answer[0], list) else answer)
    monkeypatch.setattr(netguard, "_getaddrinfo", resolver)
    return calls


def run(coro):
    return asyncio.run(coro)


class Rig:
    """Un proxy dont la « connexion sortante » est redirigée vers un faux site local ; note l'IP réellement demandée."""

    def __init__(self, site):
        self.site, self.ips = site, []

    async def connector(self, ip, port):
        self.ips.append(ip)
        return await asyncio.open_connection("127.0.0.1", self.site.port)


async def raw(proxy, payload: bytes, read=4096, timeout=5):
    r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
    w.write(payload)
    await w.drain()
    chunks = []
    try:
        while True:                                   # jusqu'à la fermeture : en-têtes et corps peuvent arriver en plusieurs morceaux
            chunk = await asyncio.wait_for(r.read(read), timeout)
            if not chunk:
                break
            chunks.append(chunk)
    except asyncio.TimeoutError:
        pass
    finally:
        w.close()
    return b"".join(chunks)


def test_http_request_to_a_public_name_is_forwarded_to_the_validated_ip(monkeypatch):
    site = FakeSite()
    try:
        calls = fake_dns(monkeypatch, {"public.example": [["93.184.216.34"]]})
        rig = Rig(site)

        async def go():
            proxy = await EgressProxy(rig.connector).start()
            try:
                return await raw(proxy, b"GET http://public.example:8080/ok HTTP/1.1\r\nHost: public.example:8080\r\nProxy-Connection: keep-alive\r\n\r\n")
            finally:
                await proxy.stop()
        reply = run(go())
        assert reply.startswith(b"HTTP/1.0 200") or reply.startswith(b"HTTP/1.1 200")
        assert b"Hallo Welt" in reply
        assert rig.ips == ["93.184.216.34"] and calls == ["public.example"]       # une résolution, connexion à l'IP validée
        assert site.hits == ["/ok"]                                                # la requête a été réécrite en forme origine
    finally:
        site.close()


def test_connect_tunnel_to_a_public_name(monkeypatch):
    site = FakeSite()
    try:
        fake_dns(monkeypatch, {"secure.example": [["93.184.216.34"]]})
        rig = Rig(site)

        async def go():
            proxy = await EgressProxy(rig.connector).start()
            try:
                r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
                w.write(b"CONNECT secure.example:443 HTTP/1.1\r\nHost: secure.example:443\r\n\r\n")
                await w.drain()
                first = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
                w.write(b"GET /tunnel HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")          # (octets quelconques relayés tels quels)
                await w.drain()
                data = await asyncio.wait_for(r.read(4096), 5)
                w.close()
                return first, data, proxy.allowed
            finally:
                await proxy.stop()
        first, data, allowed = run(go())
        assert first.startswith(b"HTTP/1.1 200 Connection Established") and b"Hallo Welt" in data and allowed == 1
        assert rig.ips == ["93.184.216.34"]
    finally:
        site.close()


@pytest.mark.parametrize("request_line", [
    b"CONNECT 127.0.0.1:443", b"CONNECT localhost:443", b"CONNECT [::1]:443", b"CONNECT 169.254.169.254:80", b"CONNECT db:5432", b"CONNECT 192.168.1.10:443",
    b"CONNECT 10.0.0.1:8080", b"CONNECT 2130706433:80", b"CONNECT example.com:22", b"CONNECT example.com:5432", b"CONNECT app.internal:443",
    b"GET http://127.0.0.1:8080/admin", b"GET http://169.254.169.254/latest/meta-data/", b"GET http://[::ffff:7f00:1]/", b"GET http://db/"])
def test_private_targets_and_dangerous_ports_get_403_and_nothing_is_dialled(request_line):
    dialled = []

    async def connector(ip, port):
        dialled.append(ip)
        raise AssertionError("aucune connexion ne doit être ouverte")

    async def go():
        proxy = await EgressProxy(connector).start()
        try:
            suffix = b" HTTP/1.1\r\nHost: x\r\n\r\n"
            return await raw(proxy, request_line + suffix), proxy.blocked
        finally:
            await proxy.stop()
    reply, blocked = run(go())
    assert reply.startswith(b"HTTP/1.1 403") and blocked == 1 and dialled == []


@pytest.mark.parametrize("answers", [["127.0.0.1"], ["10.1.1.1"], ["::1"], ["::ffff:192.168.0.5"], ["93.184.216.34", "127.0.0.1"], ["2606:4700::1111", "169.254.169.254"]])
def test_name_resolving_to_a_private_address_is_refused(monkeypatch, answers):
    fake_dns(monkeypatch, {"sneaky.example": [answers]})
    dialled = []

    async def connector(ip, port):
        dialled.append(ip)
        raise AssertionError("pas de connexion")

    async def go():
        proxy = await EgressProxy(connector).start()
        try:
            return await raw(proxy, b"CONNECT sneaky.example:443 HTTP/1.1\r\nHost: sneaky.example\r\n\r\n")
        finally:
            await proxy.stop()
    assert run(go()).startswith(b"HTTP/1.1 403") and dialled == []


def test_dns_rebinding_is_closed_second_answer_is_never_used(monkeypatch):
    """Le DNS répond d'abord une IP publique, puis (rebinding) 127.0.0.1 : on ne résout qu'UNE fois et on se connecte à la 1re."""
    site = FakeSite()
    try:
        calls = fake_dns(monkeypatch, {"rebind.example": [["93.184.216.34"], ["127.0.0.1"]]})
        rig = Rig(site)

        async def go():
            proxy = await EgressProxy(rig.connector).start()
            try:
                return await raw(proxy, b"GET http://rebind.example:8080/ok HTTP/1.1\r\nHost: rebind.example\r\n\r\n")
            finally:
                await proxy.stop()
        assert b"Hallo Welt" in run(go())
        assert rig.ips == ["93.184.216.34"] and calls == ["rebind.example"]
    finally:
        site.close()


@pytest.mark.parametrize("payload", [b"", b"garbage\r\n\r\n", b"GET / HTTP/1.1\r\n\r\n", b"GET ftp://x.example/ HTTP/1.1\r\n\r\n", b"CONNECT nonsense HTTP/1.1\r\n\r\n",
                                     b"CONNECT example.com:abc HTTP/1.1\r\n\r\n", b"A" * 70000 + b"\r\n\r\n"])
def test_malformed_requests_are_rejected_without_crashing(payload):
    async def connector(ip, port):
        raise AssertionError("pas de connexion")

    async def go():
        proxy = await EgressProxy(connector).start()
        try:
            reply = await raw(proxy, payload, timeout=3) if payload else b""
            again = await raw(proxy, b"CONNECT 127.0.0.1:80 HTTP/1.1\r\n\r\n")           # le proxy fonctionne toujours
            return reply, again
        finally:
            await proxy.stop()
    reply, again = run(go())
    assert reply == b"" or reply.startswith((b"HTTP/1.1 400", b"HTTP/1.1 403", b"HTTP/1.1 502"))
    assert again.startswith(b"HTTP/1.1 403")


def test_proxy_listens_on_loopback_only_and_stops():
    async def go():
        proxy = await EgressProxy().start()
        host = proxy._server.sockets[0].getsockname()[0]
        port = proxy.port
        await proxy.stop()
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", port)
        return host
    assert run(go()) == "127.0.0.1"


def test_browser_is_launched_through_the_proxy(monkeypatch):
    k = launch_kwargs("http://127.0.0.1:4567")
    assert k["proxy"] == {"server": "http://127.0.0.1:4567"} and "--proxy-bypass-list=<-loopback>" in k["args"]
    assert "proxy" not in launch_kwargs()
    monkeypatch.setenv("CHROMIUM_NO_SANDBOX", "true")
    reload_settings()
    assert "--no-sandbox" in launch_kwargs("http://127.0.0.1:1")["args"]
    src = open("crawler.py", encoding="utf-8").read() + open("backend.py", encoding="utf-8").read()
    assert "chromium.launch(" not in src.replace("jobfinder/browser", "")           # plus aucun lancement direct, sans proxy
