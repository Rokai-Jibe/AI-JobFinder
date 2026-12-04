"""Garde d'accès (session + CSRF + Origin), limite de taille, en-têtes de sécurité."""
from urllib.parse import urlparse

from fastapi.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, RedirectResponse

from . import auth, security
from .context import reset_current_user, set_current_user
from .config import get_settings

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PUBLIC_PREFIXES = ("/static/",)
PUBLIC_PATHS = {"/health", "/login", "/register", "/forgot", "/reset", "/confirm", "/favicon.ico",
                "/legal", "/privacy",
                "/api/auth/config", "/api/auth/register", "/api/auth/login", "/api/auth/forgot",
                "/api/auth/reset", "/api/auth/confirm", "/api/auth/resend-confirmation"}
ADMIN_ONLY_PATHS = {"/api/test-crawl"}
ADMIN_PAGES = {"/admin"}
IMPORT_PATH = "/api/account/import"   # seule route qui accepte un gros corps (fichier .db)   # outil de debug (risque SSRF) : réservé admin

STRICT_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
              "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
# L'application (/) construit des couleurs par style="…" ; les attributs de style ne peuvent pas exécuter de code, donc on les
# autorise SEULEMENT pour cette page. Les scripts (script-src 'self') restent interdits en ligne partout.
APP_CSP = STRICT_CSP + "; style-src-attr 'unsafe-inline'"


def is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def _json(status, code, detail, headers=None):
    return JSONResponse({"code": code, "detail": detail}, status_code=status, headers=headers)


def _origin_ok(request) -> bool:
    cfg = get_settings()
    origin = request.headers.get("origin")
    if origin is None:
        return True   # les navigateurs envoient toujours Origin sur un POST inter-sites
    netloc = urlparse(origin).netloc
    return netloc == request.headers.get("host") or netloc == cfg.base_netloc


class GateMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        cfg = get_settings()
        path, method = request.url.path, request.method
        request.state.auth = None
        response = await self._gate(request, call_next, cfg, path, method)
        self._headers(response, cfg, path)
        return response

    async def _gate(self, request, call_next, cfg, path, method):
        length = request.headers.get("content-length")
        limit = cfg.max_import_bytes if path == IMPORT_PATH else cfg.max_body_bytes
        if length and length.isdigit() and int(length) > limit:
            return _json(413, "payload_too_large", "Request body too large")
        if method not in SAFE_METHODS and not _origin_ok(request):
            return _json(403, "bad_origin", "Cross-site request refused")
        ctx = await run_in_threadpool(auth.load_auth, request.cookies.get(auth.cookie_name()))
        request.state.auth = ctx
        if is_public(path):
            return await call_next(request)
        if ctx is None:
            if path.startswith("/api/"):
                return _json(401, "not_authenticated", "Not authenticated")
            return RedirectResponse("/login", status_code=302)
        if method not in SAFE_METHODS and not security.safe_equal(request.headers.get("x-csrf-token", ""), ctx.csrf_token):
            return _json(403, "csrf_failed", "Missing or invalid CSRF token")
        if path in ADMIN_PAGES and ctx.role != "admin":
            return RedirectResponse("/", status_code=302)
        if path in ADMIN_ONLY_PATHS or path.startswith("/api/admin/"):
            if ctx.role != "admin":
                return _json(403, "forbidden", "Administrator only")
        token = set_current_user(ctx.user_id)
        try:
            return await call_next(request)
        finally:
            reset_current_user(token)

    @staticmethod
    def _headers(response, cfg, path):
        h = response.headers
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"
        h["Permissions-Policy"] = "geolocation=(), microphone=(), camera=(), payment=()"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Content-Security-Policy"] = APP_CSP if path == "/" else STRICT_CSP
        if cfg.cookie_secure:
            h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if path.startswith("/api/") or path in ("/", "/health"):
            h["Cache-Control"] = "no-store"
