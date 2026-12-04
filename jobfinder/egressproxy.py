"""Proxy de sortie pour Chromium : ferme la fenêtre de « DNS rebinding » du navigateur.

Chromium résoudrait lui-même les noms de domaine : entre notre contrôle et sa connexion, un site hostile pourrait changer sa réponse DNS
vers une adresse du réseau local. Ici, Chromium est configuré pour passer par ce proxy (127.0.0.1, dans le même processus) :
  - HTTPS : requête CONNECT hôte:port → on résout l'hôte UNE fois, on vérifie que TOUTES les adresses sont publiques (netguard),
            puis on se connecte à l'adresse validée et on relaie les octets (le TLS reste de bout en bout, rien n'est déchiffré) ;
  - HTTP  : requête en forme absolue → même résolution épinglée, puis la requête est réécrite et relayée.
Ports limités à ceux de netguard. Les erreurs de sécurité répondent 403, les autres 502. Aucune donnée n'est conservée.
"""
import asyncio
import logging
from urllib.parse import urlsplit

import httpcore

from . import netguard

log = logging.getLogger("jobfinder.egress")
MAX_HEAD = 64 * 1024
CONNECT_TIMEOUT = 15
IDLE_TIMEOUT = 120
HOP_BY_HOP = (b"proxy-connection", b"proxy-authorization", b"connection", b"keep-alive", b"te", b"trailer", b"upgrade")


class EgressProxy:
    def __init__(self, connector=None):
        self._connector = connector or asyncio.open_connection     # remplaçable dans les tests
        self._server = None
        self.port = None
        self.allowed = 0
        self.blocked = 0

    async def start(self):
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0, limit=MAX_HEAD)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def stop(self):
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    @staticmethod
    async def _reply(writer, code, text):
        try:
            writer.write(f"HTTP/1.1 {code} {text}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
            await writer.drain()
        except Exception:
            pass

    async def _handle(self, reader, writer):
        upstream_writer = None
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), CONNECT_TIMEOUT)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
                return await self._reply(writer, 400, "Bad Request")
            lines = head.split(b"\r\n")
            try:
                method, target, _version = lines[0].decode("latin-1").split(" ", 2)
                if method.upper() == "CONNECT":
                    host, _, port_text = target.rpartition(":")
                    port, rewritten = int(port_text), None
                else:
                    parts = urlsplit(target)
                    if parts.scheme != "http" or not parts.hostname:
                        return await self._reply(writer, 400, "Bad Request")
                    host, port = parts.hostname, parts.port or 80
                    path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
                    kept = [l for l in lines[1:] if l and l.split(b":", 1)[0].strip().lower() not in HOP_BY_HOP]
                    rewritten = b"\r\n".join([f"{method} {path} HTTP/1.1".encode("latin-1")] + kept + [b"Connection: close", b"", b""])
                host = host.strip("[]")
            except (ValueError, IndexError):
                return await self._reply(writer, 400, "Bad Request")
            try:
                if not netguard._private_ok() and port not in netguard.ALLOWED_PORTS:
                    raise netguard.BlockedURL("Port nicht erlaubt")
                ip = await netguard.resolve_public(host, port)          # UNE résolution ; toutes les réponses doivent être publiques
            except netguard.BlockedURL:
                self.blocked += 1
                log.warning("Proxy de sortie : %s:%s refusé (adresse non publique ou port interdit)", host, port)
                return await self._reply(writer, 403, "Forbidden")
            except (httpcore.ConnectError, OSError):
                return await self._reply(writer, 502, "Bad Gateway")
            try:
                ur, upstream_writer = await asyncio.wait_for(self._connector(ip, port), CONNECT_TIMEOUT)
            except Exception:
                return await self._reply(writer, 502, "Bad Gateway")
            self.allowed += 1
            if rewritten is None:
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
            else:
                upstream_writer.write(rewritten)
                await upstream_writer.drain()
            await asyncio.gather(self._pipe(reader, upstream_writer), self._pipe(ur, writer))
        except Exception as exc:
            log.debug("Proxy de sortie : %s", type(exc).__name__)
        finally:
            for w in (writer, upstream_writer):
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass

    @staticmethod
    async def _pipe(src, dst):
        try:
            while True:
                data = await asyncio.wait_for(src.read(65536), IDLE_TIMEOUT)
                if not data:
                    break
                dst.write(data)
                await dst.drain()
        except Exception:
            pass
        finally:
            try:
                dst.close()          # fermer un côté termine l'autre
            except Exception:
                pass
