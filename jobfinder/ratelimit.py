"""Limitation de débit en fenêtre glissante, stockée en base (fonctionne avec plusieurs processus)."""
import hashlib
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

from .errors import ApiError
from .models import RateEvent


def _key(scope: str, value: str) -> str:
    return f"{scope}:{hashlib.sha256(value.encode()).hexdigest()[:40]}"


def hit(db, scope: str, value: str, limit: int, window_seconds: int):
    """Enregistre un événement ; lève 429 si la limite est déjà atteinte dans la fenêtre."""
    key = _key(scope, value)
    now = datetime.now(timezone.utc)
    since = now - timedelta(seconds=window_seconds)
    count = db.scalar(select(func.count()).select_from(RateEvent).where(RateEvent.key == key, RateEvent.created_at > since))
    if count >= limit:
        oldest = db.scalar(select(func.min(RateEvent.created_at)).where(RateEvent.key == key, RateEvent.created_at > since))
        retry = max(1, int(window_seconds - (now - oldest).total_seconds())) if oldest else window_seconds
        db.commit()
        raise ApiError(429, "rate_limited", "Too many requests, try again later", {"Retry-After": str(retry)})
    db.add(RateEvent(key=key, created_at=now))
    db.commit()


def purge(db, older_than_seconds: int = 86400):
    db.execute(delete(RateEvent).where(RateEvent.created_at < datetime.now(timezone.utc) - timedelta(seconds=older_than_seconds)))
