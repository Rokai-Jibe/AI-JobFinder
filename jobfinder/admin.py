"""Administration : utilisateurs, invitations, catalogue de modèles, plafonds de coût, statistiques AGRÉGÉES.

Ce que l'administrateur peut voir : comptes (e-mail, rôle, état), invitations, catalogue, plafonds, totaux.
Ce qu'il ne peut PAS voir, par construction : profils, critères, entreprises, offres, journaux de tâches, clés API
(ni en clair ni chiffrées). Les totaux viennent d'une fonction SQL qui ne renvoie que des nombres (migration 0006).
L'accès est réservé aux administrateurs par le middleware (préfixe /api/admin/) ; chaque action est journalisée (sans secret).
"""
import logging
from datetime import timedelta

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError

from . import __version__, budget, catalog, security
from .auth import now
from .config import get_settings
from .database import SessionLocal
from .errors import ApiError
from .models import Invitation, User, UserSession

router = APIRouter(prefix="/api/admin", tags=["admin"])
audit = logging.getLogger("jobfinder.admin")


class Strict(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}


def _who(request: Request) -> str:
    return f"admin#{request.state.auth.user_id}"


# ---------------------------------------------------------------- vue d'ensemble

@router.get("/overview")
def overview():
    with SessionLocal() as db:
        stats = db.execute(text("SELECT admin_stats(:m)"), {"m": budget.month_start_epoch()}).scalar()
        invites_open = db.scalar(select(func.count()).select_from(Invitation).where(Invitation.used_at.is_(None), Invitation.expires_at > now()))
    cfg = get_settings()
    return {"stats": stats, "invitations_open": invites_open, "limits": budget.limits(),
            "config": {"version": __version__, "signup_mode": cfg.signup_mode, "email_backend": cfg.email_backend, "max_concurrent_runs": cfg.max_concurrent_runs, "env": cfg.env,
                       "crawl_delay_seconds": cfg.crawl_delay_seconds, "crawl_cache_ttl_hours": cfg.crawl_cache_ttl_hours}}


# ---------------------------------------------------------------- utilisateurs

def _user_row(u: User):
    locked = bool(u.locked_until and u.locked_until > now())
    return {"id": u.id, "email": u.email, "role": u.role, "is_active": u.is_active, "confirmed": u.email_confirmed_at is not None,
            "locked": locked, "language": u.language, "login_count": u.login_count,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None, "created_at": u.created_at.isoformat()}


@router.get("/users")
def users():
    with SessionLocal() as db:
        return {"users": [_user_row(u) for u in db.scalars(select(User).order_by(User.id))]}


class ActiveIn(Strict):
    active: bool


def _active_admins(db) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))


@router.post("/users/{user_id}/active")
def set_active(user_id: int, body: ActiveIn, request: Request):
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None:
            raise ApiError(404, "not_found", "Not found")
        if not body.active:
            if user.id == request.state.auth.user_id:
                raise ApiError(409, "cannot_disable_self", "You cannot deactivate your own account")
            if user.role == "admin" and _active_admins(db) <= 1:
                raise ApiError(409, "last_admin", "The last administrator cannot be deactivated")
        user.is_active = body.active
        if not body.active:
            db.execute(delete(UserSession).where(UserSession.user_id == user.id))   # déconnexion immédiate
        db.commit()
        audit.info("%s: compte #%s %s", _who(request), user_id, "activé" if body.active else "désactivé")
        return {"user": _user_row(user)}


class NewUserIn(Strict):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)
    role: str = Field(default="user", pattern="^(user|admin)$")
    language: str = Field(default="de", pattern="^(de|en)$")


@router.post("/users")
def create_user(body: NewUserIn, request: Request):
    """Crée un compte déjà confirmé, SANS e-mail (serveur maison). Le mot de passe est transmis par l'admin à la personne."""
    email = body.email.strip().lower()
    if security.email_problem(email):
        raise ApiError(400, "invalid_email", "Invalid email address")
    problem = security.password_problem(body.password, email)
    if problem:
        raise ApiError(400, problem, "Password refused")
    with SessionLocal() as db:
        user = User(email=email, password_hash=security.hash_password(body.password), role=body.role, language=body.language,
                    email_confirmed_at=now())
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise ApiError(409, "user_exists", "An account with this email already exists")
        audit.info("%s: compte #%s créé (%s)", _who(request), user.id, body.role)
        return {"user": _user_row(user)}


class PasswordIn(Strict):
    password: str = Field(min_length=1, max_length=128)


@router.post("/users/{user_id}/password")
def set_password(user_id: int, body: PasswordIn, request: Request):
    """Nouveau mot de passe (sans e-mail, « mot de passe oublié » ne peut rien envoyer). Ferme les sessions et débloque le compte."""
    if user_id == request.state.auth.user_id:
        raise ApiError(409, "use_account_page", "Change your own password on the account page")
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None:
            raise ApiError(404, "not_found", "Not found")
        problem = security.password_problem(body.password, user.email)
        if problem:
            raise ApiError(400, problem, "Password refused")
        user.password_hash = security.hash_password(body.password)
        user.failed_logins, user.locked_until = 0, None
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))
        db.commit()
        audit.info("%s: mot de passe du compte #%s redéfini", _who(request), user_id)
        return {"user": _user_row(user)}


@router.post("/users/{user_id}/unlock")
def unlock(user_id: int, request: Request):
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None:
            raise ApiError(404, "not_found", "Not found")
        user.failed_logins, user.locked_until = 0, None
        db.commit()
        audit.info("%s: compte #%s débloqué", _who(request), user_id)
        return {"user": _user_row(user)}


# ---------------------------------------------------------------- invitations

class InviteIn(Strict):
    note: str = Field(default="", max_length=200)
    days: int = Field(default=14, ge=1, le=90)


def _invite_row(i: Invitation):
    state = "used" if i.used_at else ("expired" if i.expires_at <= now() else "open")
    return {"id": i.id, "note": i.note, "state": state, "created_at": i.created_at.isoformat(), "expires_at": i.expires_at.isoformat(),
            "used_at": i.used_at.isoformat() if i.used_at else None}


@router.get("/invitations")
def invitations():
    with SessionLocal() as db:
        return {"invitations": [_invite_row(i) for i in db.scalars(select(Invitation).order_by(Invitation.id.desc()).limit(200))]}


@router.post("/invitations")
def create_invitation(body: InviteIn, request: Request):
    code = security.new_token()[:24]
    with SessionLocal() as db:
        inv = Invitation(code_hash=security.hash_token(code), note=body.note, created_by=request.state.auth.user_id,
                         expires_at=now() + timedelta(days=body.days))
        db.add(inv)
        db.commit()
        audit.info("%s: invitation #%s créée", _who(request), inv.id)
        return {"code": code, "invitation": _invite_row(inv)}     # le code n'est affiché QU'ICI (seul son hash est stocké)


@router.delete("/invitations/{invitation_id}")
def revoke_invitation(invitation_id: int, request: Request):
    with SessionLocal() as db:
        inv = db.get(Invitation, invitation_id)
        if inv is None or inv.used_at is not None:
            raise ApiError(404, "not_found", "Not found")
        db.delete(inv)
        db.commit()
        audit.info("%s: invitation #%s révoquée", _who(request), invitation_id)
    return {"ok": True}


# ---------------------------------------------------------------- catalogue de modèles

class ModelIn(Strict):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._\-]+$")
    label: str = Field(min_length=1, max_length=120)
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=120)
    base_url: str | None = Field(default=None, max_length=300)
    input_usd_per_million: float = Field(default=0, ge=0, le=10000)
    output_usd_per_million: float = Field(default=0, ge=0, le=10000)
    active: bool = True
    sort_order: int = Field(default=0, ge=-1000, le=1000)


@router.get("/models")
def models():
    providers = {k: v["label"] for k, v in catalog.PROVIDERS.items() if v["kind"] is not None}
    return {"models": catalog.all_models(include_inactive=True), "providers": providers}


@router.put("/models")
def save_model(body: ModelIn, request: Request):
    values = body.model_dump()
    values["base_url"] = (values["base_url"] or "").strip() or None
    if values["base_url"] and not values["base_url"].startswith(("https://", "http://")):
        raise ApiError(400, "invalid_base_url", "base_url must be http(s)")
    try:
        catalog.upsert_model(values)
    except ValueError as exc:
        raise ApiError(400, "invalid_model", str(exc))
    audit.info("%s: modèle %s enregistré (actif=%s)", _who(request), body.id, body.active)
    return {"models": catalog.all_models(include_inactive=True)}


# ---------------------------------------------------------------- plafonds de coût

class LimitsIn(Strict):
    max_run_cost_usd: float = Field(ge=0, le=100000)
    max_user_month_cost_usd: float = Field(ge=0, le=100000)


@router.get("/limits")
def get_limits():
    return budget.limits()


@router.put("/limits")
def put_limits(body: LimitsIn, request: Request):
    budget.set_limit("max_run_cost_usd", body.max_run_cost_usd)
    budget.set_limit("max_user_month_cost_usd", body.max_user_month_cost_usd)
    audit.info("%s: plafonds modifiés (%.2f / %.2f)", _who(request), body.max_run_cost_usd, body.max_user_month_cost_usd)
    return budget.limits()
