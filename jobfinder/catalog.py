"""Fournisseurs d'IA et catalogue de modèles (géré par l'administrateur)."""
import json
import threading
import time
from pathlib import Path

from sqlalchemy import select

from .database import SessionLocal
from .models import AppSetting, CatalogModel

SEED_FILE = Path(__file__).resolve().parent.parent / "models.json"

# kind : façon de parler au fournisseur. needs_key : l'utilisateur doit enregistrer une clé.
# prefixes : formats publics des clés (pour l'affichage « sk-ant-…a1b2 », jamais pour valider).
PROVIDERS = {
    "anthropic": {"label": "Anthropic (Claude)", "kind": "anthropic", "needs_key": True, "prefixes": ["sk-ant-"], "models_url": "https://api.anthropic.com/v1/models"},
    "openai": {"label": "OpenAI (ChatGPT)", "kind": "openai", "needs_key": True, "prefixes": ["sk-proj-", "sk-"], "models_url": "https://api.openai.com/v1/models"},
    "gemini": {"label": "Google Gemini", "kind": "openai_compat", "needs_key": True, "prefixes": ["AIza"], "models_url": "https://generativelanguage.googleapis.com/v1beta/openai/models"},
    "deepseek": {"label": "DeepSeek", "kind": "openai_compat", "needs_key": True, "prefixes": ["sk-"], "models_url": "https://api.deepseek.com/models"},
    "dashscope": {"label": "DashScope (Qwen)", "kind": "openai_compat", "needs_key": True, "prefixes": ["sk-"]},
    "openrouter": {"label": "OpenRouter", "kind": "openai_compat", "needs_key": True, "prefixes": ["sk-or-v1-", "sk-or-"]},
    # Agnes AI : API compatible OpenAI. Pas d'adresse « liste des modèles » documentée -> le test de clé fait une mini-requête de chat.
    # Modèles « reasoning » : une partie de max_tokens sert à réfléchir (headroom = marge de sortie) et la réponse peut être lente (timeout).
    "agnes": {"label": "Agnes AI", "kind": "openai_compat", "needs_key": True, "prefixes": [], "headroom": 4, "timeout": 150},
    "ollama": {"label": "Ollama (lokales Modell des Servers)", "kind": "openai_compat", "needs_key": False, "prefixes": []},
    "google_maps": {"label": "Google Maps", "kind": None, "needs_key": True, "prefixes": ["AIza"]},
}
KEY_PROVIDERS = [p for p, v in PROVIDERS.items() if v["needs_key"]]

_cache = {"at": 0.0, "rows": None}
_lock = threading.Lock()


def seed_if_missing():
    """Ajoute les modèles de models.json absents de la base (ne modifie jamais ce que l'admin a changé)."""
    data = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    with SessionLocal() as db:
        known = set(db.scalars(select(CatalogModel.id)))
        for i, m in enumerate(data["models"]):
            if m["id"] not in known:
                db.add(CatalogModel(id=m["id"], label=m["label"], provider=m["provider"], model=m["model"], base_url=m.get("base_url"),
                                    input_usd_per_million=m["input_usd_per_million"], output_usd_per_million=m["output_usd_per_million"],
                                    active=m.get("active", True), sort_order=i))
        if db.get(AppSetting, "pricing_note") is None:
            db.add(AppSetting(key="pricing_note", value=data.get("pricing_note", "")))
        db.commit()
    invalidate()


def invalidate():
    with _lock:
        _cache["rows"] = None


def _load():
    with _lock:
        if _cache["rows"] is not None and time.time() - _cache["at"] < 30:
            return _cache["rows"]
    with SessionLocal() as db:
        rows = [{c.name: getattr(m, c.name) for c in m.__table__.columns if c.name != "updated_at"}
                for m in db.scalars(select(CatalogModel).order_by(CatalogModel.sort_order, CatalogModel.id))]
    with _lock:
        _cache.update(rows=rows, at=time.time())
    return rows


def all_models(include_inactive=False):
    return [dict(m) for m in _load() if include_inactive or m["active"]]


def get_model(model_id, include_inactive=False):
    for m in _load():
        if m["id"] == model_id and (m["active"] or include_inactive):
            return dict(m)
    raise ValueError(f"Unbekanntes oder deaktiviertes Modell: {model_id}")


def pricing_note():
    with SessionLocal() as db:
        row = db.get(AppSetting, "pricing_note")
        return row.value if row else ""


def upsert_model(values: dict):
    """Ajout / modification par l'administrateur."""
    required = {"id", "label", "provider", "model"}
    if not required <= set(values):
        raise ValueError("Champs obligatoires : " + ", ".join(sorted(required)))
    if values["provider"] not in PROVIDERS or PROVIDERS[values["provider"]]["kind"] is None:
        raise ValueError("Fournisseur inconnu")
    for k in ("input_usd_per_million", "output_usd_per_million"):
        if k in values and not 0 <= float(values[k]) <= 10000:
            raise ValueError(f"{k} hors limites")
    with SessionLocal() as db:
        row = db.get(CatalogModel, values["id"])
        if row is None:
            row = CatalogModel(id=values["id"], label=values["label"], provider=values["provider"], model=values["model"])
            db.add(row)
        for k in ("label", "provider", "model", "base_url", "input_usd_per_million", "output_usd_per_million", "active", "sort_order"):
            if k in values:
                setattr(row, k, values[k])
        db.commit()
    invalidate()
