"""Clés API des utilisateurs : enregistrement chiffré, affichage masqué, déchiffrement au dernier moment."""
import re

from . import catalog, crypto
from .logsafe import register_secret
from .repo import Repo

KEY_RE = re.compile(r"^[A-Za-z0-9._\-~+/=:]{8,300}$")


class KeyError_(ValueError):
    pass


def _prefix_for(provider: str, key: str) -> str:
    matches = [p for p in catalog.PROVIDERS[provider]["prefixes"] if key.startswith(p)]
    return max(matches, key=len) if matches else ""


def display(prefix: str, last4: str) -> str:
    return f"{prefix}…{last4}"


def save_key(user_id: int, provider: str, raw: str):
    if provider not in catalog.KEY_PROVIDERS:
        raise KeyError_("unknown_provider")
    key = (raw or "").strip()
    if not KEY_RE.match(key):
        raise KeyError_("invalid_key_format")
    register_secret(key)
    Repo(user_id).put_key(provider, crypto.encrypt(key, user_id, provider), _prefix_for(provider, key), key[-4:], crypto.fingerprint())


def get_plain_key(user_id: int, provider: str) -> str | None:
    """Déchiffre UNIQUEMENT pour un appel au fournisseur, en mémoire ; la valeur est enregistrée pour être masquée dans les logs."""
    cipher = Repo(user_id).get_cipher(provider)
    if cipher is None:
        return None
    key = crypto.decrypt(cipher, user_id, provider)
    register_secret(key)
    return key


def public_view(user_id: int):
    have = {k["provider"]: k for k in Repo(user_id).list_keys()}
    out = []
    for p in catalog.KEY_PROVIDERS:
        k = have.get(p)
        out.append({"provider": p, "label": catalog.PROVIDERS[p]["label"], "configured": k is not None,
                    "display": display(k["prefix"], k["last4"]) if k else None,
                    "updated_at": k["updated_at"].isoformat() if k else None,
                    "last_tested_at": k["last_tested_at"].isoformat() if k and k["last_tested_at"] else None,
                    "last_test_ok": k["last_test_ok"] if k else None})
    return out


def configured_providers(user_id: int) -> set[str]:
    return {k["provider"] for k in Repo(user_id).list_keys()}


def rotate_all():
    """Rotation de APP_ENCRYPTION_KEY : re-chiffre les clés de TOUS les utilisateurs (un utilisateur à la fois, sous son identité)."""
    from sqlalchemy import select
    from .database import SessionLocal
    from .models import User
    fp = crypto.fingerprint()
    with SessionLocal() as db:
        ids = list(db.scalars(select(User.id)))
    rotated = sum(Repo(uid).rotate_keys(crypto.reencrypt, fp) for uid in ids)
    remaining = sum(1 for uid in ids for f in Repo(uid).key_fingerprints().values() if f != fp)
    return {"rotated": rotated, "remaining_on_old_key": remaining}


def status_all():
    from collections import Counter
    from sqlalchemy import select
    from .database import SessionLocal
    from .models import User
    with SessionLocal() as db:
        ids = list(db.scalars(select(User.id)))
    fp = crypto.fingerprint()
    counts = Counter("current key" if f == fp else "OLD key" for uid in ids for f in Repo(uid).key_fingerprints().values())
    return dict(counts)
