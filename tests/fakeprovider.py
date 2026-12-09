"""Faux fournisseur d'IA local : enregistre les clés reçues, et peut répondre « 401 » en renvoyant la clé dans le message (pire cas)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class FakeProvider:
    def __init__(self):
        self.seen = []   # [(chemin, clé reçue)]
        self.bodies = []   # corps JSON des requêtes POST
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _key(self):
                auth = self.headers.get("Authorization", "")
                return self.headers.get("x-api-key") or (auth[7:] if auth.startswith("Bearer ") else "")

            def _send(self, code, payload):
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self):
                key = self._key()
                body = {}
                if self.command == "POST":
                    raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                    try:
                        body = json.loads(raw or b"{}")
                    except ValueError:
                        body = {}
                    outer.bodies.append(body)
                outer.seen.append((self.path, key))
                if "BAD" in key:   # pire cas : le fournisseur recopie la clé dans son message d'erreur
                    return self._send(401, {"type": "error", "error": {"type": "authentication_error",
                                            "message": f"invalid api key {key} (Authorization: Bearer {key})"}})
                if self.path.endswith("/models"):
                    return self._send(200, {"data": []})
                if self.path.endswith("/messages"):
                    return self._send(200, {"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "stop_reason": "end_turn",
                                            "content": [{"type": "text", "text": "{\"jobs\":[]}"}], "usage": {"input_tokens": 1000, "output_tokens": 500}})
                if self.path.endswith("/chat/completions") and body.get("model") == "truncated-model":
                    return self._send(200, {"choices": [{"message": {"content": ""}, "finish_reason": "length"}], "usage": {"prompt_tokens": 50, "completion_tokens": 900}})
                if self.path.endswith("/chat/completions"):
                    return self._send(200, {"choices": [{"message": {"content": "{\"jobs\":[]}"}}], "usage": {"prompt_tokens": 2000, "completion_tokens": 100}})
                self._send(404, {})

            do_GET = do_POST = _handle

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def keys(self):
        return [k for _, k in self.seen]

    def close(self):
        self.server.shutdown()
