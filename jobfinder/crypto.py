"""Chiffrement des clés API des utilisateurs (Fernet = AES-128-CBC + HMAC-SHA256, authentifié).

 - Clé maître : APP_ENCRYPTION_KEY (variable d'environnement, jamais en base ni dans le code).
 - Rotation : APP_ENCRYPTION_KEY_OLD (une ou plusieurs anciennes clés, séparées par des virgules) permet
   de déchiffrer pendant la transition ; `manage.py rotate-encryption-key` re-chiffre tout avec la clé courante.
 - Chaque secret est lié à (utilisateur, fournisseur) : un texte chiffré copié vers un autre compte est refusé.
"""
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from .config import get_settings


class CryptoError(Exception):
    pass


def generate_key() -> str:
    return Fernet.generate_key().decode()


def _fernets():
    cfg = get_settings()
    keys = [cfg.encryption_key, *cfg.encryption_keys_old]
    try:
        return [Fernet(k.encode()) for k in keys if k]
    except Exception as exc:
        raise CryptoError("APP_ENCRYPTION_KEY invalide (générer avec : python manage.py generate-key)") from exc


def fingerprint(key: str | None = None) -> str:
    """Empreinte courte (non réversible) de la clé maître : sert à savoir quelles lignes utilisent quelle clé."""
    k = key if key is not None else get_settings().encryption_key
    return hashlib.sha256(b"jf-fp:" + k.encode()).hexdigest()[:12]


def _bind(user_id: int, provider: str) -> bytes:
    return f"jf1|{int(user_id)}|{provider}|".encode()


def encrypt(plaintext: str, user_id: int, provider: str) -> str:
    fs = _fernets()
    if not fs:
        raise CryptoError("APP_ENCRYPTION_KEY n'est pas défini")
    return fs[0].encrypt(_bind(user_id, provider) + plaintext.encode()).decode()


def decrypt(token: str, user_id: int, provider: str) -> str:
    fs = _fernets()
    if not fs:
        raise CryptoError("APP_ENCRYPTION_KEY n'est pas défini")
    try:
        raw = MultiFernet(fs).decrypt(token.encode())
    except InvalidToken as exc:
        raise CryptoError("Déchiffrement impossible (mauvaise clé maître ?)") from None
    prefix = _bind(user_id, provider)
    if not raw.startswith(prefix):
        raise CryptoError("Secret lié à un autre compte ou fournisseur")
    return raw[len(prefix):].decode()


def reencrypt(token: str) -> str:
    """Rotation : déchiffre avec n'importe quelle clé connue, re-chiffre avec la clé courante."""
    fs = _fernets()
    try:
        return MultiFernet(fs).rotate(token.encode()).decode()
    except InvalidToken:
        raise CryptoError("Déchiffrement impossible pendant la rotation") from None
