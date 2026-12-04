"""Utilisateur courant (propagé automatiquement aux tâches asyncio et aux threads de la requête)."""
from contextvars import ContextVar

_current_user_id: ContextVar[int | None] = ContextVar("current_user_id", default=None)


def set_current_user(user_id):
    return _current_user_id.set(user_id)


def reset_current_user(token):
    _current_user_id.reset(token)


def current_user_id() -> int:
    """Échoue (au lieu de deviner) si aucune requête authentifiée n'est en cours."""
    uid = _current_user_id.get()
    if uid is None:
        raise PermissionError("Aucun utilisateur authentifié dans ce contexte")
    return uid
