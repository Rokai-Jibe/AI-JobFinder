"""Comptes, sessions, confirmation d'e-mail, réinitialisation du mot de passe."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from . import mailer, ratelimit, security
from .config import get_settings
from .database import SessionLocal
from .errors import ApiError
from .models import EmailToken, Invitation, User, UserSession

router = APIRouter(prefix="/api/auth", tags=["auth"])


def now():
    return datetime.now(timezone.utc)


def cookie_name():
    return "__Host-jf_session" if get_settings().cookie_secure else "jf_session"


# ---------- contexte d'authentification (utilisé par le middleware) ----------

@dataclass(frozen=True)
class AuthContext:
    user_id: int
    email: str
    role: str
    language: str
    csrf_token: str
    session_id: int


def load_auth(token: str | None) -> AuthContext | None:
    if not token:
        return None
    cfg = get_settings()
    with SessionLocal() as db:
        row = db.execute(select(UserSession, User).join(User, User.id == UserSession.user_id)
                         .where(UserSession.token_hash == security.hash_token(token))).first()
        if not row:
            return None
        sess, user = row
        t = now()
        if sess.expires_at <= t or sess.absolute_expires_at <= t or not user.is_active or not user.email_confirmed_at:
            db.execute(delete(UserSession).where(UserSession.id == sess.id))
            db.commit()
            return None
        if (t - sess.last_seen_at).total_seconds() > 60:   # expiration glissante, sans écrire à chaque requête
            sess.last_seen_at = t
            sess.expires_at = min(t + timedelta(days=cfg.session_idle_days), sess.absolute_expires_at)
            db.commit()
        return AuthContext(user.id, user.email, user.role, user.language, sess.csrf_token, sess.id)


def _create_session(db, user: User, request: Request, response: Response) -> str:
    cfg = get_settings()
    token = security.new_token()
    csrf = security.new_token()
    t = now()
    db.add(UserSession(user_id=user.id, token_hash=security.hash_token(token), csrf_token=csrf,
                       expires_at=t + timedelta(days=cfg.session_idle_days),
                       absolute_expires_at=t + timedelta(days=cfg.session_absolute_days),
                       ip=security.client_ip(request)[:64], user_agent=(request.headers.get("user-agent") or "")[:200]))
    response.set_cookie(cookie_name(), token, max_age=cfg.session_absolute_days * 86400, httponly=True,
                        secure=cfg.cookie_secure, samesite="lax", path="/")
    return csrf


def _issue_token(db, user_id: int, purpose: str, ttl: timedelta) -> str:
    token = security.new_token()
    db.add(EmailToken(user_id=user_id, purpose=purpose, token_hash=security.hash_token(token), expires_at=now() + ttl))
    return token


def _consume_token(db, token: str, purpose: str) -> int:
    """Marque le jeton comme utilisé (une seule fois, atomique) et renvoie l'id utilisateur."""
    row = db.execute(update(EmailToken).where(EmailToken.token_hash == security.hash_token(token),
                                              EmailToken.purpose == purpose, EmailToken.used_at.is_(None),
                                              EmailToken.expires_at > now())
                     .values(used_at=now()).returning(EmailToken.user_id)).first()
    if not row:
        raise ApiError(400, "invalid_token", "Link invalid, expired or already used")
    return row[0]


def _link(path: str, token: str) -> str:
    return f"{get_settings().app_base_url}{path}#token={token}"   # dans le fragment : jamais envoyé au serveur ni aux logs


# ---------- schémas ----------

class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=security.PASSWORD_MAX + 50)
    invite_code: str | None = Field(default=None, max_length=100)
    language: str = Field(default="de", pattern="^(de|en)$")


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=security.PASSWORD_MAX + 50)


class EmailIn(BaseModel):
    email: EmailStr


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class ResetIn(TokenIn):
    new_password: str = Field(max_length=security.PASSWORD_MAX + 50)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=security.PASSWORD_MAX + 50)
    new_password: str = Field(max_length=security.PASSWORD_MAX + 50)


class PasswordIn(BaseModel):
    password: str = Field(max_length=security.PASSWORD_MAX + 50)


def _norm(email: str) -> str:
    return email.strip().lower()


def _ip_limit(request, db, scope, limit, window):
    ratelimit.hit(db, scope + ":ip", security.client_ip(request), limit, window)


# ---------- routes ----------

@router.get("/config")
def public_config():
    cfg = get_settings()
    from . import __version__
    return {"signup_mode": cfg.signup_mode, "email_enabled": cfg.email_backend != "disabled", "version": __version__}


@router.post("/register")
def register(body: RegisterIn, request: Request, background: BackgroundTasks):
    cfg = get_settings()
    email = _norm(body.email)
    if cfg.signup_mode == "closed":
        raise ApiError(403, "signup_closed", "Registration is closed")
    with SessionLocal() as db:
        _ip_limit(request, db, "register", 5, 3600)
        ratelimit.hit(db, "register:email", email, 3, 3600)
        problem = security.password_problem(body.password, email)
        if problem:
            raise ApiError(400, problem, "Password refused")
        password_hash = security.hash_password(body.password)   # avant tout test d'existence (temps constant)
        invite_code = (body.invite_code or "").strip()
        if cfg.signup_mode == "invite" and not invite_code:
            raise ApiError(400, "invite_required", "An invitation code is required")
        existing = db.scalar(select(User).where(User.email == email))
        if existing:
            if cfg.signup_mode == "invite" and not _invite_valid(db, invite_code):
                raise ApiError(400, "invite_invalid", "Invitation code invalid, expired or used")
            background.add_task(mailer.send_mail, email, "exists", existing.language, f"{cfg.app_base_url}/forgot")
            return _register_ok()
        user = User(email=email, password_hash=password_hash, language=body.language)
        db.add(user)
        try:
            db.flush()
            if cfg.signup_mode == "invite":
                used = db.execute(update(Invitation).where(Invitation.code_hash == security.hash_token(invite_code),
                                                           Invitation.used_at.is_(None), Invitation.expires_at > now())
                                  .values(used_at=now(), used_by=user.id).returning(Invitation.id)).first()
                if not used:
                    db.rollback()
                    raise ApiError(400, "invite_invalid", "Invitation code invalid, expired or used")
            token = _issue_token(db, user.id, "confirm", timedelta(hours=cfg.confirm_ttl_hours))
            db.commit()
        except IntegrityError:   # deux inscriptions simultanées avec le même e-mail
            db.rollback()
            return _register_ok()
        background.add_task(mailer.send_mail, email, "confirm", body.language, _link("/confirm", token))
    return _register_ok()


def _invite_valid(db, code: str) -> bool:
    return db.scalar(select(Invitation.id).where(Invitation.code_hash == security.hash_token(code),
                                                 Invitation.used_at.is_(None), Invitation.expires_at > now())) is not None


def _register_ok():
    return {"ok": True, "message": "If the address can be used, a confirmation email was sent."}


@router.post("/resend-confirmation")
def resend_confirmation(body: EmailIn, request: Request, background: BackgroundTasks):
    cfg = get_settings()
    email = _norm(body.email)
    with SessionLocal() as db:
        _ip_limit(request, db, "resend", 5, 3600)
        ratelimit.hit(db, "resend:email", email, 3, 3600)
        user = db.scalar(select(User).where(User.email == email))
        if user and user.is_active and not user.email_confirmed_at:
            token = _issue_token(db, user.id, "confirm", timedelta(hours=cfg.confirm_ttl_hours))
            db.commit()
            background.add_task(mailer.send_mail, email, "confirm", user.language, _link("/confirm", token))
    return {"ok": True}


@router.post("/confirm")
def confirm(body: TokenIn, request: Request):
    with SessionLocal() as db:
        _ip_limit(request, db, "confirm", 20, 3600)
        user_id = _consume_token(db, body.token, "confirm")
        db.execute(update(User).where(User.id == user_id, User.email_confirmed_at.is_(None)).values(email_confirmed_at=now()))
        db.commit()
    return {"ok": True}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    cfg = get_settings()
    email = _norm(body.email)
    generic = ApiError(401, "invalid_credentials", "Invalid credentials or account temporarily locked")
    with SessionLocal() as db:
        _ip_limit(request, db, "login", 20, 900)
        user = db.scalar(select(User).where(User.email == email))
        locked = bool(user and user.locked_until and user.locked_until > now())
        ok = security.verify_password(body.password, user.password_hash if user else None)
        if not user or locked or not ok:
            if user and not locked:
                user.failed_logins += 1
                if user.failed_logins >= cfg.max_failed_logins:
                    user.locked_until = now() + timedelta(minutes=cfg.lockout_minutes)
                    user.failed_logins = 0
                db.commit()
            raise generic
        if not user.is_active:
            raise generic
        if not user.email_confirmed_at:
            raise ApiError(403, "email_not_confirmed", "Please confirm your email address first")
        if security.needs_rehash(user.password_hash):
            user.password_hash = security.hash_password(body.password)
        user.failed_logins, user.locked_until = 0, None
        user.login_count += 1
        user.last_login_at = now()
        old = request.cookies.get(cookie_name())
        if old:   # rotation : l'ancienne session est supprimée
            db.execute(delete(UserSession).where(UserSession.token_hash == security.hash_token(old)))
        csrf = _create_session(db, user, request, response)
        db.commit()
        return {"ok": True, "csrf_token": csrf, "email": user.email, "role": user.role}


@router.post("/logout")
def logout(request: Request, response: Response):
    ctx = request.state.auth
    if ctx:
        with SessionLocal() as db:
            db.execute(delete(UserSession).where(UserSession.id == ctx.session_id))
            db.commit()
    response.delete_cookie(cookie_name(), path="/", secure=get_settings().cookie_secure, httponly=True, samesite="lax")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    ctx = request.state.auth
    if not ctx:
        raise ApiError(401, "not_authenticated", "Not authenticated")
    return {"id": ctx.user_id, "email": ctx.email, "role": ctx.role, "language": ctx.language, "csrf_token": ctx.csrf_token}


@router.post("/forgot")
def forgot(body: EmailIn, request: Request, background: BackgroundTasks):
    cfg = get_settings()
    email = _norm(body.email)
    with SessionLocal() as db:
        _ip_limit(request, db, "forgot", 5, 3600)
        ratelimit.hit(db, "forgot:email", email, 3, 3600)
        user = db.scalar(select(User).where(User.email == email))
        if user and user.is_active and user.email_confirmed_at:
            token = _issue_token(db, user.id, "reset", timedelta(minutes=cfg.reset_ttl_minutes))
            db.commit()
            background.add_task(mailer.send_mail, email, "reset", user.language, _link("/reset", token))
    return {"ok": True, "message": "If an account exists, an email was sent."}


@router.post("/reset")
def reset(body: ResetIn, request: Request):
    with SessionLocal() as db:
        _ip_limit(request, db, "reset", 20, 3600)
        user_id = _consume_token(db, body.token, "reset")
        user = db.get(User, user_id)
        problem = security.password_problem(body.new_password, user.email)
        if problem:
            db.rollback()   # le jeton n'est pas consommé : l'utilisateur peut réessayer
            raise ApiError(400, problem, "Password refused")
        user.password_hash = security.hash_password(body.new_password)
        user.failed_logins, user.locked_until = 0, None
        db.execute(delete(UserSession).where(UserSession.user_id == user_id))
        db.execute(update(EmailToken).where(EmailToken.user_id == user_id, EmailToken.purpose == "reset",
                                            EmailToken.used_at.is_(None)).values(used_at=now()))
        db.commit()
    return {"ok": True}


@router.post("/change-password")
def change_password(body: ChangePasswordIn, request: Request, response: Response):
    ctx = request.state.auth
    with SessionLocal() as db:
        _ip_limit(request, db, "chpw", 10, 3600)
        ratelimit.hit(db, "chpw:user", str(ctx.user_id), 10, 3600)
        user = db.get(User, ctx.user_id)
        if not security.verify_password(body.current_password, user.password_hash):
            raise ApiError(400, "wrong_password", "Current password is wrong")
        problem = security.password_problem(body.new_password, user.email)
        if problem:
            raise ApiError(400, problem, "Password refused")
        user.password_hash = security.hash_password(body.new_password)
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))   # toutes les sessions sont fermées
        csrf = _create_session(db, user, request, response)
        db.commit()
    return {"ok": True, "csrf_token": csrf}


@router.post("/delete-account")
def delete_account(body: PasswordIn, request: Request, response: Response):
    ctx = request.state.auth
    with SessionLocal() as db:
        ratelimit.hit(db, "delacct:user", str(ctx.user_id), 5, 3600)
        user = db.get(User, ctx.user_id)
        if not security.verify_password(body.password, user.password_hash):
            raise ApiError(400, "wrong_password", "Password is wrong")
        if user.role == "admin":
            admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))
            if admins <= 1:
                raise ApiError(409, "last_admin", "The last administrator cannot be deleted")
        db.delete(user)   # ON DELETE CASCADE supprime toutes les données de l'utilisateur
        db.commit()
    response.delete_cookie(cookie_name(), path="/", secure=get_settings().cookie_secure, httponly=True, samesite="lax")
    return {"ok": True}


def purge_expired():
    """Nettoyage : sessions/jetons expirés, événements de limitation, comptes jamais confirmés (7 j)."""
    from .models import User as U
    with SessionLocal() as db:
        t = now()
        db.execute(delete(UserSession).where((UserSession.expires_at < t) | (UserSession.absolute_expires_at < t)))
        db.execute(delete(EmailToken).where(EmailToken.expires_at < t - timedelta(days=1)))
        db.execute(delete(U).where(U.email_confirmed_at.is_(None), U.created_at < t - timedelta(days=7)))
        ratelimit.purge(db)
        db.commit()
    try:
        from . import polite
        polite.purge_cache()
    except Exception:
        pass
