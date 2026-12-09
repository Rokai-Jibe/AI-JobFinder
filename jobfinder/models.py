from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)   # toujours en minuscules
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="user", server_default="user")
    language: Mapped[str] = mapped_column(String(5), nullable=False, default="de", server_default="de")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    email_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_logins: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class UserSession(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)            # inactivité
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)   # durée max
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(200))


class EmailToken(Base):
    __tablename__ = "email_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)   # confirm | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RateEvent(Base):
    __tablename__ = "rate_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (Index("ix_rate_events_key_created", "key", "created_at"),)


# ---------------------------------------------------------------------------
# Tables métier : TOUTES portent user_id (FK, ON DELETE CASCADE) et sont protégées par
# la sécurité par ligne PostgreSQL (RLS, voir migrations/versions/0002_*.py).
# Elles ne doivent être lues/écrites que via jobfinder/repo.py.
# ---------------------------------------------------------------------------
from sqlalchemy import Float, Text, UniqueConstraint  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB  # noqa: E402

BUSINESS_TABLES = ("user_settings", "companies", "jobs", "company_state", "run_totals", "provider_keys", "tasks")


class UserSetting(Base):
    __tablename__ = "user_settings"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value = mapped_column(JSONB, nullable=False)


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    ort: Mapped[str] = mapped_column(Text, default="", server_default="")
    minutes: Mapped[int | None] = mapped_column(Integer)
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    created: Mapped[float] = mapped_column(Float, nullable=False)
    branche: Mapped[str | None] = mapped_column(Text)
    branche_manual: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    classification_tags: Mapped[str | None] = mapped_column(Text, default="{}", server_default="{}")
    no_careers: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    no_careers_at: Mapped[float | None] = mapped_column(Float)
    employees_estimate: Mapped[int | None] = mapped_column(Integer)
    employees_source: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    employees_note: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    employees_class: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    career_url: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    tags: Mapped[str | None] = mapped_column(Text, default="[]", server_default="[]")
    active: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    favorite: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    notes: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    contact_name: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    contact_email: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    source: Mapped[str | None] = mapped_column(Text, default="manuell", server_default="manuell")
    last_crawled: Mapped[float | None] = mapped_column(Float)
    last_status: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    last_error: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    complex_career: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    __table_args__ = (UniqueConstraint("user_id", "url", name="uq_companies_user_url"),)


class Job(Base):
    __tablename__ = "jobs"
    pk: Mapped[int] = mapped_column(primary_key=True)                 # identifiant interne, jamais exposé
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    job_key: Mapped[str] = mapped_column(String(64), nullable=False)  # ancien identifiant (hash domaine+titre), exposé comme "id"
    company: Mapped[str | None] = mapped_column(Text)
    company_url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    score: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)
    tags_matched: Mapped[str | None] = mapped_column(Text)
    minutes: Mapped[int | None] = mapped_column(Integer)
    first_seen: Mapped[float | None] = mapped_column(Float)
    last_seen: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str | None] = mapped_column(Text, default="offen", server_default="offen")
    score_profile: Mapped[int | None] = mapped_column(Integer)
    score_criteria: Mapped[int | None] = mapped_column(Integer)
    model_used: Mapped[str | None] = mapped_column(Text)
    applied_at: Mapped[float | None] = mapped_column(Float)
    rejected_at: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    manual_score_override: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    manual_score_profile_override: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    manual_score_criteria_override: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_manual: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    contact_name: Mapped[str | None] = mapped_column(Text, default="", server_default="")
    title_manual: Mapped[str | None] = mapped_column(Text)
    manual_summary_override: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    manual_reason_override: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    __table_args__ = (UniqueConstraint("user_id", "job_key", name="uq_jobs_user_key"),)


class CompanyState(Base):
    """Hash d'analyse par utilisateur (dépend de SON profil et de SES critères)."""
    __tablename__ = "company_state"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    company_key: Mapped[str] = mapped_column(Text, primary_key=True)
    text_hash: Mapped[str] = mapped_column(Text, nullable=False)
    settings_hash: Mapped[str] = mapped_column(Text, nullable=False)
    analyzed_at: Mapped[float] = mapped_column(Float, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)


class RunTotal(Base):
    __tablename__ = "run_totals"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    started: Mapped[float] = mapped_column(Float, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0)


class ProviderKey(Base):
    """Clé API d'un utilisateur pour un fournisseur : TOUJOURS chiffrée (jobfinder/crypto.py)."""
    __tablename__ = "provider_keys"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    prefix: Mapped[str] = mapped_column(String(12), nullable=False, default="", server_default="")   # ex. « sk-ant- » (format public)
    last4: Mapped[str] = mapped_column(String(4), nullable=False)
    key_fingerprint: Mapped[str] = mapped_column(String(12), nullable=False)                           # quelle clé maître a chiffré cette ligne
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)


class CatalogModel(Base):
    """Catalogue des modèles d'IA, géré par l'administrateur (global, sans données d'utilisateur)."""
    __tablename__ = "models"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)    # anthropic, openai, gemini, deepseek, dashscope, openrouter, agnes, ollama
    model: Mapped[str] = mapped_column(String(120), nullable=False)      # nom chez le fournisseur
    base_url: Mapped[str | None] = mapped_column(String(300))            # fixé par l'admin, jamais par un utilisateur
    input_usd_per_million: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    output_usd_per_million: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class Task(Base):
    """File d'attente + progression + journal d'une tâche de fond (par utilisateur)."""
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)       # search | classify | size | discover | reassess
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", server_default="queued")
    params = mapped_column(JSONB, nullable=False)
    state = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")      # progression, coûts du lancement
    reassess = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    log = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    stop_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    error: Mapped[str | None] = mapped_column(Text)
    worker_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------------------
# Tables GLOBALES de la phase 5 : aucune donnée d'utilisateur (pas de user_id, pas de RLS) :
# seulement du contenu public de sites web et des compteurs de politesse par domaine.
# ---------------------------------------------------------------------------
class CrawlCache(Base):
    __tablename__ = "crawl_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)     # sha256 de l'URL
    url: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    final_url: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    api_json: Mapped[str | None] = mapped_column(Text)                 # réponses JSON capturées par le navigateur
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)


class DomainSlot(Base):
    """Prochain instant autorisé pour une requête vers ce domaine (partagé par tous les utilisateurs et tous les workers)."""
    __tablename__ = "domain_slots"
    domain: Mapped[str] = mapped_column(String(255), primary_key=True)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
