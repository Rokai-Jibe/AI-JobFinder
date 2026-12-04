"""Configuration lue dans les variables d'environnement (jamais dans le code)."""
import os
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlparse

DEV_SECRET = "dev-only-secret-do-not-use-in-production-0123456789"
# Clé Fernet de développement (publique, ne protège rien) : seulement quand APP_ENV=dev.
DEV_ENCRYPTION_KEY = "ZGV2LW9ubHkta2V5LW5vdC1zZWNyZXQtMDEyMzQ1Njc="


def _bool(name, default):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _float(name, default):
    raw = os.environ.get(name)
    return float(raw) if raw not in (None, "") else default


def _int(name, default):
    raw = os.environ.get(name)
    return int(raw) if raw not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    env: str
    database_url: str
    migration_database_url: str
    secret_key: str
    encryption_key: str
    encryption_keys_old: tuple
    app_base_url: str
    signup_mode: str          # open | invite | closed
    cookie_secure: bool
    email_backend: str        # console | smtp | memory
    mail_from: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_security: str        # starttls | ssl | none
    trusted_proxies: tuple
    session_idle_days: int
    session_absolute_days: int
    confirm_ttl_hours: int
    reset_ttl_minutes: int
    invite_ttl_days: int
    max_body_bytes: int
    max_failed_logins: int
    lockout_minutes: int
    max_concurrent_runs: int
    company_timeout_seconds: int
    task_max_seconds: int
    max_parallelism: int
    stop_grace_seconds: int
    task_retention_days: int
    crawler_contact: str
    crawl_delay_seconds: float
    crawl_cache_ttl_hours: float
    crawl_max_pages: int
    crawl_max_offers: int
    crawl_page_timeout: int
    max_response_bytes: int
    respect_robots: bool
    max_run_cost_usd: float
    max_user_month_cost_usd: float
    max_prompt_chars: int
    allow_private_targets: bool
    max_import_bytes: int
    chromium_no_sandbox: bool

    @property
    def is_prod(self):
        return self.env == "production"

    @property
    def base_netloc(self):
        return urlparse(self.app_base_url).netloc


def _load():
    env = os.environ.get("APP_ENV", "production").strip().lower()
    if env not in ("dev", "production"):
        raise RuntimeError("APP_ENV doit valoir 'dev' ou 'production'")
    dev = env == "dev"
    s = Settings(
        env=env,
        # L'application se connecte avec un rôle SANS droits spéciaux (sinon la sécurité par ligne serait ignorée).
        database_url=os.environ.get("DATABASE_URL", "postgresql+psycopg://jobfinder_app:jobfinder_app@127.0.0.1:5433/jobfinder" if dev else ""),
        # Les migrations (création de tables) se font avec le propriétaire de la base.
        migration_database_url=os.environ.get("MIGRATION_DATABASE_URL", "postgresql+psycopg://jobfinder:jobfinder@127.0.0.1:5433/jobfinder" if dev else os.environ.get("DATABASE_URL", "")),
        secret_key=os.environ.get("SECRET_KEY", DEV_SECRET if dev else ""),
        encryption_key=os.environ.get("APP_ENCRYPTION_KEY", DEV_ENCRYPTION_KEY if dev else "").strip(),
        encryption_keys_old=tuple(k.strip() for k in os.environ.get("APP_ENCRYPTION_KEY_OLD", "").split(",") if k.strip()),
        app_base_url=os.environ.get("APP_BASE_URL", "http://127.0.0.1:8000" if dev else "").rstrip("/"),
        signup_mode=os.environ.get("SIGNUP_MODE", "invite").strip().lower(),
        cookie_secure=_bool("COOKIE_SECURE", not dev),
        email_backend=os.environ.get("EMAIL_BACKEND", "console" if dev else "smtp").strip().lower(),
        mail_from=os.environ.get("MAIL_FROM", "JobFinder <no-reply@localhost>"),
        smtp_host=os.environ.get("SMTP_HOST", ""),
        smtp_port=_int("SMTP_PORT", 587),
        smtp_user=os.environ.get("SMTP_USER", ""),
        smtp_password=os.environ.get("SMTP_PASSWORD", ""),
        smtp_security=os.environ.get("SMTP_SECURITY", "starttls").strip().lower(),
        trusted_proxies=tuple(p.strip() for p in os.environ.get("TRUSTED_PROXIES", "").split(",") if p.strip()),
        session_idle_days=_int("SESSION_IDLE_DAYS", 7),
        session_absolute_days=_int("SESSION_ABSOLUTE_DAYS", 30),
        confirm_ttl_hours=_int("CONFIRM_TTL_HOURS", 24),
        reset_ttl_minutes=_int("RESET_TTL_MINUTES", 30),
        invite_ttl_days=_int("INVITE_TTL_DAYS", 14),
        max_body_bytes=_int("MAX_BODY_BYTES", 2_000_000),
        max_failed_logins=_int("MAX_FAILED_LOGINS", 5),
        lockout_minutes=_int("LOCKOUT_MINUTES", 15),
        max_concurrent_runs=_int("MAX_CONCURRENT_RUNS", 2),            # recherches simultanées sur tout le serveur
        company_timeout_seconds=_int("COMPANY_TIMEOUT_SECONDS", 900),  # chien de garde : une entreprise bloquée est abandonnée
        task_max_seconds=_int("TASK_MAX_SECONDS", 8 * 3600),           # durée maximale d'une tâche entière
        max_parallelism=_int("MAX_PARALLELISM", 4),                    # entreprises traitées en parallèle dans UNE recherche
        stop_grace_seconds=_int("STOP_GRACE_SECONDS", 60),             # après « Stop », délai avant l'annulation forcée
        task_retention_days=_int("TASK_RETENTION_DAYS", 30),
        # --- crawler poli et plafonds (phase 5) ---
        crawler_contact=os.environ.get("CRAWLER_CONTACT", "").strip(),            # adresse/URL de contact publiée dans le User-Agent
        crawl_delay_seconds=_float("CRAWL_DELAY_SECONDS", 2.0),                   # délai minimal entre deux requêtes vers le même domaine (tous utilisateurs confondus)
        crawl_cache_ttl_hours=_float("CRAWL_CACHE_TTL_HOURS", 12.0),              # 0 = pas de cache partagé
        crawl_max_pages=max(1, min(_int("JOBFINDER_MAX_PAGES", 20), 100)),        # pages de liste par entreprise
        crawl_max_offers=max(1, min(_int("JOBFINDER_MAX_OFFERS", 300), 5000)),    # offres par entreprise
        crawl_page_timeout=max(5, min(_int("JOBFINDER_PAGE_TIMEOUT", 45), 60)),
        max_response_bytes=_int("MAX_RESPONSE_BYTES", 3_000_000),                 # taille maximale d'une page téléchargée
        respect_robots=_bool("RESPECT_ROBOTS", True),
        max_run_cost_usd=_float("MAX_RUN_COST_USD", 5.0),                         # plafond par lancement (modifiable par l'admin : manage.py set-limit)
        max_user_month_cost_usd=_float("MAX_USER_MONTH_COST_USD", 30.0),          # plafond par utilisateur et par mois
        max_prompt_chars=_int("MAX_PROMPT_CHARS", 100_000),                       # taille maximale d'une requête envoyée à une IA
        chromium_no_sandbox=_bool("CHROMIUM_NO_SANDBOX", False),                  # conteneur Docker : Chromium ne peut pas créer son bac à sable (le conteneur, lui, est restreint)
        max_import_bytes=_int("MAX_IMPORT_BYTES", 100_000_000),                   # taille maximale d'une base .db importée depuis l'interface
        allow_private_targets=_bool("ALLOW_PRIVATE_TARGETS", False),              # DEV/TESTS uniquement (interdit en production)
    )
    errors = []
    if s.allow_private_targets and s.is_prod:
        errors.append("ALLOW_PRIVATE_TARGETS est interdit en production (désactive la protection SSRF)")
    if s.is_prod and not s.crawler_contact:
        errors.append("CRAWLER_CONTACT est obligatoire en production (adresse e-mail ou URL de contact publiée dans le User-Agent du crawler)")
    if s.signup_mode not in ("open", "invite", "closed"):
        errors.append("SIGNUP_MODE doit valoir open, invite ou closed")
    if s.email_backend not in ("console", "smtp", "memory", "disabled"):
        errors.append("EMAIL_BACKEND doit valoir console, smtp, memory ou disabled")
    if not s.database_url:
        errors.append("DATABASE_URL est obligatoire")
    if not s.app_base_url:
        errors.append("APP_BASE_URL est obligatoire")
    if s.is_prod:
        if len(s.secret_key) < 32 or s.secret_key == DEV_SECRET:
            errors.append("SECRET_KEY (>= 32 caractères aléatoires) est obligatoire en production")
        if not s.app_base_url.startswith("https://"):
            errors.append("APP_BASE_URL doit commencer par https:// en production")
        if not s.cookie_secure:
            errors.append("COOKIE_SECURE doit rester actif en production")
        if s.email_backend == "disabled":
            if s.signup_mode != "closed":
                errors.append("EMAIL_BACKEND=disabled exige SIGNUP_MODE=closed (sans e-mail, personne ne peut confirmer son inscription)")
        elif s.email_backend != "smtp":
            errors.append("EMAIL_BACKEND doit valoir smtp (ou disabled avec SIGNUP_MODE=closed) en production : la console afficherait les liens secrets")
        if s.email_backend == "smtp" and not s.smtp_host:
            errors.append("SMTP_HOST est obligatoire")
    try:
        from cryptography.fernet import Fernet
        for k in (s.encryption_key, *s.encryption_keys_old):
            if k:
                Fernet(k.encode())
        if not s.encryption_key:
            errors.append("APP_ENCRYPTION_KEY est obligatoire (générer : python manage.py generate-key)")
        if s.is_prod and s.encryption_key == DEV_ENCRYPTION_KEY:
            errors.append("APP_ENCRYPTION_KEY de développement interdite en production")
        if s.encryption_key and s.encryption_key == s.secret_key:
            errors.append("APP_ENCRYPTION_KEY et SECRET_KEY doivent être différentes")
    except Exception:
        errors.append("APP_ENCRYPTION_KEY / APP_ENCRYPTION_KEY_OLD invalide (32 octets en base64 url-safe)")
    if errors:
        raise RuntimeError("Configuration invalide : " + " ; ".join(errors))
    return s


@lru_cache
def get_settings():
    return _load()


def reload_settings():
    get_settings.cache_clear()
    return get_settings()
