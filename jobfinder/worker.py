"""Worker : exécute les tâches de fond en file (python -m jobfinder.worker).

 - prend les tâches une par une dans PostgreSQL (SKIP LOCKED), au plus MAX_CONCURRENT_RUNS en même temps sur le serveur ;
 - chaque tâche tourne avec le contexte de SON utilisateur (données, clés, progression, arrêt) ;
 - battement de cœur toutes les 2 s : progression + journal écrits en base, demande d'arrêt lue ;
 - chiens de garde : durée maximale par tâche, annulation forcée si un arrêt n'est pas pris en compte,
   détection des tâches « mortes » (plus de battement de cœur) ;
 - au démarrage : les tâches restées « en cours » d'un ancien worker sont marquées « interrompues ».
"""
import asyncio
import logging
import os
import socket
import time
import uuid

from . import tasks
from .config import get_settings
from .context import reset_current_user, set_current_user
from .logsafe import safe_error
from .repo import Repo
from .runctx import Run, current_run

log = logging.getLogger("jobfinder.worker")
FLUSH_EVERY = float(os.environ.get("WORKER_FLUSH_SECONDS", "2"))


def _runners():
    """Les anciennes fonctions de traitement (backend.py), appelées dans le contexte de la tâche."""
    import backend

    def make(kind, p):
        if kind == "search":
            return backend.run_search(backend.SearchRequest(**p))
        if kind == "classify":
            return backend.run_classification(backend.ClassificationRequest(**p))
        if kind == "size":
            return backend.run_size_estimation(backend.SizeEstimateRequest(**p))
        if kind == "discover":
            return backend.run_company_discovery(int(p["max_minutes"]))
        if kind == "reassess":
            return backend._run_reassessment_batch(p["model"], list(p["ids"]))
        raise ValueError(f"Tâche inconnue : {kind}")
    return make


def _slim(state):
    return {k: v for k, v in state.items() if k != "log"}


RUNNERS = None   # remplaçable dans les tests : fonction (kind, params) -> coroutine


class Worker:
    def __init__(self):
        self.id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.running: dict[int, asyncio.Task] = {}

    def start(self):
        n = tasks.recover(everything=True)   # un seul worker : tout ce qui était « en cours » appartient à un worker mort
        if n:
            log.warning("%d tâche(s) interrompue(s) par un redémarrage ont été marquées comme telles", n)
        tasks.purge_old(get_settings().task_retention_days)

    async def tick(self):
        """Une itération : nettoie, puis prend autant de tâches que la limite le permet."""
        cfg = get_settings()
        for tid, t in list(self.running.items()):
            if t.done():
                self.running.pop(tid)
        await asyncio.to_thread(tasks.recover, 120, False)   # tâches sans battement de cœur
        while len(self.running) < cfg.max_concurrent_runs:
            task = await asyncio.to_thread(tasks.claim, self.id, cfg.max_concurrent_runs)
            if task is None:
                break
            self.running[task["id"]] = asyncio.create_task(self.execute(task), name=f"task-{task['id']}")

    async def execute(self, task):
        cfg = get_settings()
        uid, tid = task["user_id"], task["id"]
        repo = Repo(uid)
        run = Run(tid, uid)
        tok_u, tok_r = set_current_user(uid), current_run.set(run)
        status, error = "failed", None
        runner = asyncio.create_task(self._run(task, run))
        stop_at = None
        started = time.monotonic()
        try:
            while not runner.done():
                await asyncio.wait({runner}, timeout=FLUSH_EVERY)
                stop = await asyncio.to_thread(repo.task_flush, tid, _slim(run.state), dict(run.reassess), list(run.state["log"]))
                if stop and not run.stop_event.is_set():
                    run.stop_event.set()
                    stop_at = time.monotonic()
                if stop_at and not runner.done() and time.monotonic() - stop_at > cfg.stop_grace_seconds:
                    run.state["log"].append("Zwangsabbruch: Die Aufgabe hat nicht rechtzeitig gestoppt.")
                    runner.cancel()
                    break
                if time.monotonic() - started > cfg.task_max_seconds and not runner.done():
                    error = f"Maximale Laufzeit von {cfg.task_max_seconds // 60} Minuten überschritten: Aufgabe abgebrochen."
                    run.state["log"].append(error)
                    runner.cancel()
                    break
            await asyncio.gather(runner, return_exceptions=True)
            if run.budget_stop:
                error = run.budget_stop
            if runner.cancelled() or (runner.done() and runner.exception() is not None and isinstance(runner.exception(), asyncio.CancelledError)):
                status = "stopped" if run.stop_event.is_set() and not error else "failed"
            elif runner.exception() is not None:
                status, error = "failed", safe_error(runner.exception())
                run.state["log"].append(f"Fehler: {error}")
            else:
                st = run.state.get("status")
                status = {"stopped": "stopped", "failed": "failed"}.get(st, "stopped" if run.stop_event.is_set() else "succeeded")
                if status == "failed" and not error:
                    error = "Der Lauf ist fehlgeschlagen (siehe Protokoll)."
        except asyncio.CancelledError:   # arrêt du worker lui-même : la tâche sera marquée « interrompue » au prochain démarrage
            runner.cancel()
            raise
        finally:
            run.state["running"] = False
            try:
                await asyncio.to_thread(repo.task_flush, tid, _slim(run.state), dict(run.reassess), list(run.state["log"]))
                await asyncio.to_thread(repo.task_finish, tid, status, error)
            except Exception as exc:
                log.error("Fin de tâche %s non enregistrée (%s)", tid, type(exc).__name__)
            current_run.reset(tok_r)
            reset_current_user(tok_u)

    async def _run(self, task, run):
        make = RUNNERS or _runners()
        return await make(task["kind"], task["params"])

    async def run_forever(self, interval=2.0):
        self.start()
        log.info("Worker %s démarré (max %d tâches simultanées)", self.id, get_settings().max_concurrent_runs)
        try:
            while True:
                try:
                    await self.tick()
                except Exception as exc:
                    log.error("Erreur du worker (%s)", type(exc).__name__)
                await asyncio.sleep(interval)
        finally:
            for t in self.running.values():
                t.cancel()


def main():
    from dotenv import load_dotenv
    load_dotenv()
    from .logsafe import setup_logging
    setup_logging()
    from . import catalog
    catalog.seed_if_missing()
    try:
        asyncio.run(Worker().run_forever())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
