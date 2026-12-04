"""Mots de passe, jetons, adresse IP du client."""
import hashlib
import hmac
import ipaddress
import re
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .config import get_settings

_hasher = PasswordHasher()   # argon2id, paramètres par défaut de la bibliothèque
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")
PASSWORD_MIN, PASSWORD_MAX = 10, 128


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Toujours un calcul argon2, même si le compte n'existe pas (temps de réponse constant)."""
    try:
        return _hasher.verify(stored_hash or _DUMMY_HASH, password) and stored_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)


def password_problem(password: str, email: str = "") -> str | None:
    """Renvoie un code d'erreur si le mot de passe est refusé, sinon None."""
    if len(password) < PASSWORD_MIN:
        return "password_too_short"
    if len(password) > PASSWORD_MAX:
        return "password_too_long"
    if email and password.casefold() == email.casefold():
        return "password_same_as_email"
    if len(set(password)) < 4 or re.fullmatch(r"\d+", password):
        return "password_too_weak"
    return None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """HMAC-SHA256 avec SECRET_KEY : en base on ne garde jamais le jeton lui-même."""
    return hmac.new(get_settings().secret_key.encode(), token.encode(), hashlib.sha256).hexdigest()


def safe_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def client_ip(request) -> str:
    """IP réelle. X-Forwarded-For n'est lu que si la requête vient d'un proxy de confiance."""
    peer = request.client.host if request.client else ""
    trusted = get_settings().trusted_proxies
    if not trusted or not _in_networks(peer, trusted):
        return peer or "unknown"
    forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    for candidate in reversed(forwarded):
        if not _in_networks(candidate, trusted):
            return candidate
    return peer or "unknown"


def _in_networks(ip: str, networks) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for net in networks:
        try:
            if addr in ipaddress.ip_network(net, strict=False):
                return True
        except ValueError:
            continue
    return False


def email_problem(email: str) -> str | None:
    """Même règle que la page de connexion (EmailStr) : un compte créé avec une adresse refusée ici serait impossible à connecter."""
    from email_validator import EmailNotValidError, validate_email
    try:
        validate_email(email, check_deliverability=False)
        return None
    except EmailNotValidError:
        return "invalid_email"
