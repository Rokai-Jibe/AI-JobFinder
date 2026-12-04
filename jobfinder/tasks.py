"""Tâches de fond : mise en file, progression, arrêt (côté web) et prise en charge (côté worker)."""
from sqlalchemy import text

from .database import SessionLocal
from .repo import Repo

KINDS = ("search", "classify", "size", "discover", "reassess")
UI_STATUS = {"queued": "queued", "running": "running", "succeeded": "completed", "stopped": "stopped",
             "failed": "failed", "interrupted": "interrupted"}


class ActiveTaskExists(Exception):
    pass


def enqueue(user_id: int, kind: str, params: dict) -> dict:
    if kind not in KINDS:
        raise ValueError("Unbekannte Aufgabe")
    repo = Repo(user_id)
    task_id = repo.enqueue_task(kind, params)
    if task_id is None:
        raise ActiveTaskExists()
    return {"task_id": task_id, "queue_position": repo.queue_position(task_id)}


def has_active(user_id: int) -> bool:
    return Repo(user_id).active_task() is not None


def request_stop(user_id: int):
    return Repo(user_id).request_stop()


def progress_view(user_id: int) -> dict:
    """Ce que l'interface affiche : uniquement la tâche de CET utilisateur."""
    repo = Repo(user_id)
    t = repo.latest_task()
    base = {"running": False, "status": "idle", "done": 0, "total": 0, "current": "", "log": [], "calls": 0, "skipped": 0,
            "input_tokens": 0, "output_tokens": 0, "estimated_usd": 0.0, "model": None, "run_started": 0.0,
            "queue_position": None, "task_kind": None, "error": None,
            "reassessment": {"active": False, "done": 0, "total": 0, "current": "", "stopped": False, "errors": 0}}
    if t is None:
        return base
    st = t["state"] or {}
    active = t["status"] in ("queued", "running")
    view = {**base, **{k: st[k] for k in ("done", "total", "current", "calls", "skipped", "input_tokens", "output_tokens",
                                         "estimated_usd", "model", "run_started") if k in st}}
    view.update(running=active, status=UI_STATUS.get(t["status"], t["status"]), log=t["log"] or [], task_kind=t["kind"], error=t["error"])
    if t["status"] == "queued":
        view["queue_position"] = repo.queue_position(t["id"])
        view["log"] = []
    if t["kind"] == "reassess":
        view["reassessment"] = {**base["reassessment"], **(t["reassess"] or {}), "active": active}
    return view


# ---------------------------------------------------------------- côté worker (voient la file de tous, via des fonctions SQL contrôlées)

def claim(worker_id: str, max_running: int):
    with SessionLocal() as db:
        row = db.execute(text("SELECT * FROM claim_next_task(:w, :m)"), {"w": worker_id, "m": max_running}).first()
        db.commit()
    return None if row is None else {"id": row[0], "user_id": row[1], "kind": row[2], "params": row[3]}


def recover(stale_seconds: int = 120, everything: bool = False) -> int:
    with SessionLocal() as db:
        n = db.execute(text("SELECT recover_stale_tasks(:s, :a)"), {"s": stale_seconds, "a": everything}).scalar()
        db.commit()
    return n


def purge_old(days: int = 30) -> int:
    with SessionLocal() as db:
        n = db.execute(text("SELECT purge_old_tasks(:d)"), {"d": days}).scalar()
        db.commit()
    return n
