"""Contexte d'une tâche de fond : progression, journal, coûts et arrêt PROPRES À CETTE TÂCHE.

Remplace les anciennes variables globales (STATE, STOP_EVENT…) : STATE / REASSESS_STATE / STOP_EVENT sont des
« mandataires » qui pointent vers la tâche en cours dans le contexte asyncio courant. Deux tâches (donc deux
utilisateurs) ne partagent plus rien, et les sous-tâches asyncio héritent automatiquement du bon contexte.
"""
import asyncio
import copy
from collections.abc import MutableMapping
from contextvars import ContextVar

STATE_DEFAULTS = {"running": False, "status": "idle", "done": 0, "total": 0, "current": "", "log": [], "run_started": 0.0,
                  "calls": 0, "skipped": 0, "input_tokens": 0, "output_tokens": 0, "estimated_usd": 0.0, "model": None}
REASSESS_DEFAULTS = {"active": False, "done": 0, "total": 0, "current": "", "stopped": False, "errors": 0}


class Run:
    def __init__(self, task_id: int, user_id: int):
        self.task_id, self.user_id = task_id, user_id
        self.state = copy.deepcopy(STATE_DEFAULTS)
        self.reassess = copy.deepcopy(REASSESS_DEFAULTS)
        self.stop_event = asyncio.Event()
        self.spent_usd = 0.0          # coût des appels IA de CETTE tâche (pour le plafond par lancement)
        self.budget_stop = None       # message si la tâche a été arrêtée par un plafond


current_run: ContextVar["Run | None"] = ContextVar("current_run", default=None)
_scratch: ContextVar[dict | None] = ContextVar("run_scratch", default=None)   # requêtes HTTP ordinaires (pas de tâche)


class DictProxy(MutableMapping):
    def __init__(self, attr, defaults):
        self._attr, self._defaults = attr, defaults

    def _d(self):
        run = current_run.get()
        if run is not None:
            return getattr(run, self._attr)
        scratch = _scratch.get()
        if scratch is None:
            scratch = {}
            _scratch.set(scratch)
        return scratch.setdefault(self._attr, copy.deepcopy(self._defaults))

    def __getitem__(self, k):
        return self._d()[k]

    def __setitem__(self, k, v):
        self._d()[k] = v

    def __delitem__(self, k):
        del self._d()[k]

    def __iter__(self):
        return iter(self._d())

    def __len__(self):
        return len(self._d())


class StopProxy:
    """Même interface que asyncio.Event pour les parties du code qui testent `STOP_EVENT.is_set()`."""
    _never = asyncio.Event()

    def _e(self):
        run = current_run.get()
        return run.stop_event if run is not None else self._never

    def is_set(self):
        return self._e().is_set()

    def set(self):
        run = current_run.get()
        if run is not None:
            run.stop_event.set()

    def __bool__(self):
        return True

    async def wait(self):
        await self._e().wait()


STATE = DictProxy("state", STATE_DEFAULTS)
REASSESS_STATE = DictProxy("reassess", REASSESS_DEFAULTS)
STOP_EVENT = StopProxy()
REASSESS_STOP = STOP_EVENT
