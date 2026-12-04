import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import account, admin, auth, catalog
from .logsafe import redact, setup_logging
from .config import get_settings
from .database import SessionLocal
from .errors import ApiError
from .middleware import GateMiddleware

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
PAGES = {"login": "/login", "register": "/register", "forgot": "/forgot", "reset": "/reset", "confirm": "/confirm", "account": "/account",
         "admin": "/admin", "legal": "/legal", "privacy": "/privacy"}
log = logging.getLogger("jobfinder")


_PROVIDER_ENV = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "GROQ_API_KEY", "DASHSCOPE_API_KEY",
                 "GOOGLE_MAPS_API_KEY", "OPENAI_API_KEY")


def _warn_server_keys():
    """Les clés du serveur ne servent plus à personne : chaque utilisateur utilise les siennes."""
    import os
    present = [k for k in _PROVIDER_ENV if os.environ.get(k)]
    if present:
        log.warning("Variables ignorées (les clés sont maintenant par utilisateur) : %s. Supprime-les de .env / de l'environnement.", ", ".join(present))


def create_app(legacy: bool = True) -> FastAPI:
    get_settings()   # échoue tout de suite si la configuration est invalide

    @asynccontextmanager
    async def lifespan(app):
        setup_logging()
        try:
            catalog.seed_if_missing()
        except Exception as exc:
            log.error("Catalogue de modèles : initialisation impossible (%s)", type(exc).__name__)
        _warn_server_keys()
        try:
            auth.purge_expired()
        except Exception as exc:
            log.error("Nettoyage au démarrage impossible (%s)", type(exc).__name__)
        if legacy:
            import backend
            async with backend.lifespan(backend.app):
                yield
        else:
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(GateMiddleware)
    app.include_router(auth.router)
    app.include_router(account.router)
    app.include_router(admin.router)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse({"code": exc.code, "detail": exc.detail}, status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # On ne renvoie jamais la valeur reçue (elle pourrait être un mot de passe).
        fields = sorted({str(e["loc"][-1]) for e in exc.errors() if e.get("loc")})
        return JSONResponse({"code": "invalid_input", "detail": "Invalid input: " + ", ".join(fields)}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        detail = redact(exc.detail) if isinstance(exc.detail, str) else exc.detail
        return JSONResponse({"detail": detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        log.error("Erreur interne : %s", type(exc).__name__)   # jamais le texte brut (pourrait contenir un secret)
        return JSONResponse({"code": "internal_error", "detail": "Internal error"}, status_code=500)

    @app.get("/health")
    def health():
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"status": "error"}, status_code=503)
        return {"status": "ok"}

    def page(name):
        def view():
            return FileResponse(STATIC / f"{name}.html")
        return view

    for name, path in PAGES.items():
        app.add_api_route(path, page(name), methods=["GET"], include_in_schema=False)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(STATIC / "favicon.ico")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    if legacy:
        import backend   # ancienne application (sera migrée en phases 2 à 4)
        app.mount("/", backend.app)
    return app


def get_app():
    return create_app()
