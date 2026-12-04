"""Plafonds de coût : par lancement et par utilisateur et par mois (réglables par l'administrateur).

Le contrôle est fait dans llm.complete(), donc AVANT chaque appel payant, quelle que soit la route ou la tâche :
 - plafond par lancement : somme des appels de la tâche en cours (Run.spent_usd) ; dépassement → la tâche reçoit l'ordre d'arrêt ;
 - plafond mensuel : coût déjà enregistré ce mois-ci (run_totals) + coût de la tâche en cours (pas encore enregistré).
Un appel déjà parti peut dépasser le plafond d'au plus UN appel (tailles bornées par max_tokens et max_prompt_chars).
"""
import time
from datetime import datetime, timezone

from .config import get_settings
from .context import current_user_id
from .repo import Repo
from .runctx import current_run

KEYS = {"max_run_cost_usd": "Plafond par lancement (USD)", "max_user_month_cost_usd": "Plafond par utilisateur et par mois (USD)"}
EST_INPUT_TOKENS_PER_COMPANY = 7000     # estimation de planification (analyse de plusieurs lots d'offres)
EST_OUTPUT_TOKENS_PER_COMPANY = 1800
_cache = {"at": 0.0, "values": {}}


class BudgetExceeded(Exception):
    """Plafond de coût atteint : l'appel n'est PAS envoyé."""


def invalidate():
    _cache["at"] = 0.0


def limits() -> dict:
    """Plafonds en vigueur : valeur de l'administrateur (app_settings) sinon variable d'environnement."""
    if time.monotonic() - _cache["at"] > 30:
        from .database import SessionLocal
        from .models import AppSetting
        values = {}
        try:
            with SessionLocal() as db:
                for row in db.query(AppSetting).filter(AppSetting.key.in_(KEYS)):
                    try:
                        values[row.key] = float(row.value)
                    except ValueError:
                        pass
        except Exception:
            values = {}
        _cache.update(at=time.monotonic(), values=values)
    cfg = get_settings()
    return {"max_run_cost_usd": _cache["values"].get("max_run_cost_usd", cfg.max_run_cost_usd),
            "max_user_month_cost_usd": _cache["values"].get("max_user_month_cost_usd", cfg.max_user_month_cost_usd)}


def set_limit(key: str, value: float):
    if key not in KEYS or not 0 <= value <= 100000:
        raise ValueError("Unbekanntes oder unzulässiges Limit")
    from .database import SessionLocal
    from .models import AppSetting
    with SessionLocal() as db:
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=repr(float(value))))
        else:
            row.value = repr(float(value))
        db.commit()
    invalidate()


def month_start_epoch() -> float:
    n = datetime.now(timezone.utc)
    return datetime(n.year, n.month, 1, tzinfo=timezone.utc).timestamp()


def month_cost(user_id: int) -> float:
    spent = Repo(user_id).cost_since(month_start_epoch())
    run = current_run.get()
    return spent + (run.spent_usd if run is not None and run.user_id == user_id else 0.0)


def month_status(user_id: int) -> dict:
    lim = limits()
    used = month_cost(user_id)
    return {"month_usd": used, "month_limit_usd": lim["max_user_month_cost_usd"], "run_limit_usd": lim["max_run_cost_usd"],
            "month_remaining_usd": max(0.0, lim["max_user_month_cost_usd"] - used)}


def check_before_call():
    """Lève BudgetExceeded si le plafond est déjà atteint. Dans une tâche : demande aussi l'arrêt de la tâche."""
    lim = limits()
    uid = current_user_id()
    run = current_run.get()
    if run is not None and run.spent_usd >= lim["max_run_cost_usd"] > 0:
        msg = f"Kostenlimit pro Lauf erreicht ({run.spent_usd:.2f} $ / {lim['max_run_cost_usd']:.2f} $): Lauf angehalten."
        _stop(run, msg)
        raise BudgetExceeded(msg)
    if month_cost(uid) >= lim["max_user_month_cost_usd"] > 0:
        msg = f"Monatliches Kostenlimit erreicht ({lim['max_user_month_cost_usd']:.2f} $): keine weiteren KI-Aufrufe in diesem Monat."
        if run is not None:
            _stop(run, msg)
        raise BudgetExceeded(msg)


def _stop(run, msg):
    if run.budget_stop is None:
        run.budget_stop = msg
        run.stop_event.set()
        run.state["log"].append(msg)


def record_cost(usd: float):
    run = current_run.get()
    if run is not None:
        run.spent_usd += max(0.0, float(usd))


def estimate_run_cost(model_info: dict, companies: int) -> float:
    return companies * (EST_INPUT_TOKENS_PER_COMPANY * model_info["input_usd_per_million"]
                        + EST_OUTPUT_TOKENS_PER_COMPANY * model_info["output_usd_per_million"]) / 1_000_000
