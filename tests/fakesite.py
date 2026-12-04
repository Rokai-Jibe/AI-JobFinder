"""Faux site web local : pages de liste paginées, redirections, gros corps, robots.txt ; compte les requêtes reçues."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeSite:
    def __init__(self, robots="User-agent: *\nDisallow:\n", pages=30):
        self.hits, self.agents, self.robots, self.pages = [], [], robots, pages
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", ctype="text/html; charset=utf-8", headers=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path
                outer.hits.append(path)
                outer.agents.append(self.headers.get("User-Agent", ""))
                if path == "/robots.txt":
                    return self._send(200, outer.robots.encode(), "text/plain")
                if path.startswith("/redir-loop"):
                    return self._send(302, headers={"Location": "/redir-loop"})
                if path.startswith("/redir-private"):
                    return self._send(302, headers={"Location": "http://127.0.0.1:8080/secret"})
                if path.startswith("/redir-metadata"):
                    return self._send(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
                if path.startswith("/redir-internal"):
                    return self._send(302, headers={"Location": "http://db/"})
                if path.startswith("/redir-ipv6"):
                    return self._send(302, headers={"Location": "http://[::ffff:7f00:1]/"})
                if path.startswith("/big"):
                    return self._send(200, b"<html>" + b"x" * 400_000 + b"</html>")
                if path.startswith("/list"):
                    k = int(path.split("p=")[1]) if "p=" in path else 1
                    if k > outer.pages:
                        return self._send(200, b"<html><body>fin</body></html>")
                    jobs = "".join(f'<li><a href="/job/{k}-{i}-stelle">Ingenieur Projekt {k}-{i}</a></li>' for i in range(5))
                    nxt = f'<a href="/list?p={k + 1}">Weiter</a>'
                    return self._send(200, f"<html><body><ul>{jobs}</ul>{nxt}</body></html>".encode())
                return self._send(200, b"<html><body>" + b"Hallo Welt " * 100 + b"</body></html>")

            do_POST = do_GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def count(self, prefix):
        return sum(1 for h in self.hits if h.startswith(prefix))

    def close(self):
        self.server.shutdown()
