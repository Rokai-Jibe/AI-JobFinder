"""File d'attente, worker, limites, arrêt, chien de garde, reprise après redémarrage, isolation des tâches."""
import asyncio
import time

import psycopg
import pytest
from sqlalchemy import text

import jobfinder.worker as worker_mod
from jobfinder import tasks
from jobfinder.config import reload_settings
from jobfinder.database import SessionLocal, user_session
from jobfinder.logsafe import register_secret
from jobfinder.repo import Repo
from jobfinder.runctx import STATE, STOP_EVENT
from .conftest import ADMIN_URL, TEST_DB
from .test_isolation import Person, alice, bob, legacy_app, owner_sql  # noqa: F401

KEY = "sk-ant-api03-TASKTEST-KEY-VALUE-0001"


@pytest.fixture
def carol(legacy_app):
    p = Person(legacy_app, "carol@example.com")
    yield p
    p.c.__exit__(None, None, None)


@pytest.fixture(autouse=True)
def fast_worker(monkeypatch):
    monkeypatch.setattr(worker_mod, "FLUSH_EVERY", 0.05)
    monkeypatch.setenv("MAX_CONCURRENT_RUNS", "2")
    reload_settings()
    yield
    worker_mod.RUNNERS = None


def fake_runners(delay=0.05, steps=3, marker=None, ignore_stop=False, boom=None):
    def make(kind, params):
        async def go():
            STATE.update(running=True, status="running", total=steps, done=0, model="fake", current=params.get("name", ""))
            STATE["log"].append(f"{params.get('name', '?')}: gestartet {params.get('secret', '')}")
            if boom:
                raise RuntimeError(boom)
            for _ in range(steps):
                if STOP_EVENT.is_set() and not ignore_stop:
                    STATE["status"] = "stopped"
                    return
                await asyncio.sleep(delay)
                STATE["done"] += 1
                STATE["calls"] += params.get("calls", 1)
            STATE["status"] = "completed"
        return go()
    worker_mod.RUNNERS = make


def owner_exec(query, params=()):
    with psycopg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB, autocommit=True) as c:
        c.execute(query, params)


def status_of(task_id):
    return owner_sql("SELECT status FROM tasks WHERE id=%s", (task_id,))[0][0]


async def wait_until(cond, timeout=10):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if await asyncio.to_thread(cond):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("délai dépassé")


# ---------------------------------------------------------------- file d'attente (API)

def test_one_active_task_per_user_with_visible_position(alice, bob):
    alice.put("/api/account/keys/anthropic", {"key": KEY})
    bob.put("/api/account/keys/anthropic", {"key": KEY + "2"})
    ra = alice.post("/api/classify", {"model": "claude-haiku-5-5"})
    rb = bob.post("/api/classify", {"model": "claude-haiku-5-5"})
    assert ra.status_code == rb.status_code == 200
    assert (ra.json()["queue_position"], rb.json()["queue_position"]) == (1, 2)
    assert alice.post("/api/classify", {"model": "claude-haiku-5-5"}).status_code == 409   # déjà une tâche active
    assert alice.post("/api/companies/discover").status_code == 409
    pa, pb = alice.get("/api/progress").json(), bob.get("/api/progress").json()
    assert (pa["status"], pa["running"], pa["queue_position"]) == ("queued", True, 1)
    assert (pb["status"], pb["queue_position"]) == ("queued", 2)
    assert bob.post("/api/stop").json() == {"stopping": False, "cancelled": True}
    assert alice.get("/api/progress").json()["queue_position"] == 1                          # Bob n'a pas touché à la tâche d'Alice
    assert bob.get("/api/progress").json()["status"] == "stopped" and bob.get("/api/progress").json()["running"] is False
    assert bob.post("/api/classify", {"model": "claude-haiku-5-5"}).status_code == 200      # Bob peut relancer
    assert alice.post("/api/stop").json()["cancelled"] is True


def test_start_routes_validate_before_queueing(alice):
    assert alice.post("/api/classify", {"model": "claude-haiku-5-5"}).status_code == 400    # pas de clé : rien n'est mis en file
    assert owner_sql("SELECT count(*) FROM tasks")[0][0] == 0
    assert alice.post("/api/search", {"profile": "", "model": "claude-haiku-5-5"}).status_code in (400, 422)


# ---------------------------------------------------------------- exécution par le worker

def test_progress_log_and_costs_are_per_user(alice, bob):
    fake_runners()
    tasks.enqueue(alice.id, "search", {"name": "ALICE", "secret": "ALICE-SECRET-LOG", "calls": 2})
    tasks.enqueue(bob.id, "search", {"name": "BOB", "calls": 5})

    async def scenario():
        w = worker_mod.Worker()
        await w.tick()
        await asyncio.gather(*w.running.values())
        return w
    asyncio.run(scenario())
    pa, pb = alice.get("/api/progress").json(), bob.get("/api/progress").json()
    assert (pa["status"], pa["done"], pa["calls"], pa["model"]) == ("completed", 3, 6, "fake")
    assert (pb["status"], pb["done"], pb["calls"]) == ("completed", 3, 15)
    assert any("ALICE-SECRET-LOG" in l for l in pa["log"]) and "ALICE" not in str(pb["log"])
    assert pa["current"] == "ALICE" and pb["current"] == "BOB"   # chaque tâche voit son propre contexte


def test_global_concurrency_limit_and_fifo(alice, bob, carol):
    fake_runners(delay=0.3, steps=2)
    ids = [tasks.enqueue(p.id, "search", {"name": p.email})["task_id"] for p in (alice, bob, carol)]

    async def scenario():
        w = worker_mod.Worker()
        await w.tick()
        assert [status_of(i) for i in ids] == ["running", "running", "queued"]            # 2 au maximum en même temps
        assert carol.get("/api/progress").json()["queue_position"] == 1
        await w.tick()
        assert status_of(ids[2]) == "queued"                                              # toujours en attente tant que c'est plein
        await wait_until(lambda: status_of(ids[0]) == "succeeded")
        await w.tick()
        await wait_until(lambda: status_of(ids[2]) in ("running", "succeeded"))           # libéré : la 3e démarre
        await asyncio.gather(*w.running.values())
    asyncio.run(scenario())
    assert {status_of(i) for i in ids} == {"succeeded"}


def test_stop_only_affects_own_task(alice, bob):
    fake_runners(delay=0.1, steps=30)
    ta = tasks.enqueue(alice.id, "search", {"name": "A"})["task_id"]
    tb = tasks.enqueue(bob.id, "search", {"name": "B"})["task_id"]

    async def scenario():
        w = worker_mod.Worker()
        await w.tick()
        await wait_until(lambda: bob.get("/api/progress").json()["done"] >= 1)
        r = await asyncio.to_thread(bob.post, "/api/stop")
        assert r.json()["stopping"] is True
        await wait_until(lambda: status_of(tb) == "stopped")
        assert status_of(ta) == "running"                                                 # Alice continue
        await asyncio.to_thread(alice.post, "/api/stop")
        await wait_until(lambda: status_of(ta) == "stopped")
        await asyncio.gather(*w.running.values())
    asyncio.run(scenario())


def test_failed_task_error_is_redacted_and_isolated(alice, bob):
    register_secret("exact-secret-in-error-message")
    fake_runners(boom="échec avec exact-secret-in-error-message et sk-ant-api03-LEAKYLEAKYLEAKY")
    tasks.enqueue(alice.id, "search", {"name": "A"})

    async def scenario():
        w = worker_mod.Worker()
        await w.tick()
        await asyncio.gather(*w.running.values())
    asyncio.run(scenario())
    p = alice.get("/api/progress").json()
    assert p["status"] == "failed" and p["error"]
    assert "exact-secret" not in str(p) and "LEAKYLEAKY" not in str(p)
    assert bob.get("/api/progress").json()["status"] == "idle"


# ---------------------------------------------------------------- chiens de garde

def test_max_task_duration_watchdog(alice, monkeypatch):
    monkeypatch.setenv("TASK_MAX_SECONDS", "1")
    reload_settings()
    fake_runners(delay=10, steps=1)
    t = tasks.enqueue(alice.id, "search", {"name": "A"})["task_id"]

    async def scenario():
        w = worker_mod.Worker()
        await w.tick()
        await asyncio.gather(*w.running.values())
    asyncio.run(scenario())
    assert status_of(t) == "failed"
    assert "Maximale Laufzeit" in alice.get("/api/progress").json()["error"]


def test_forced_cancel_when_task_ignores_stop(alice, monkeypatch):
    monkeypatch.setenv("STOP_GRACE_SECONDS", "1")
    reload_settings()
    fake_runners(delay=10, steps=1, ignore_stop=True)
    t = tasks.enqueue(alice.id, "search", {"name": "A"})["task_id"]

    async def scenario():
        w = worker_mod.Worker()
        await w.tick()
        await wait_until(lambda: status_of(t) == "running")
        await asyncio.to_thread(Repo(alice.id).request_stop)
        await asyncio.gather(*w.running.values())
    t0 = time.monotonic()
    asyncio.run(scenario())
    assert status_of(t) == "stopped" and time.monotonic() - t0 < 8


def test_blocked_company_is_skipped_and_next_one_processed(alice, monkeypatch):
    """Vrai code de recherche : un faux crawler se bloque sur une entreprise ; le chien de garde passe à la suivante."""
    import backend
    alice.put("/api/account/keys/anthropic", {"key": KEY})
    repo = Repo(alice.id)
    repo.add_company({"name": "A-bloquee", "url": "https://hang.example", "career_url": "https://hang.example/jobs"})
    repo.add_company({"name": "B-normale", "url": "https://ok.example", "career_url": "https://ok.example/jobs"})

    class StubCrawler:
        def __init__(self, use_browser=True):
            pass

        async def start(self):
            pass

        async def stop(self):
            pass

        async def crawl_jobs(self, root, **kw):
            if "hang" in root:
                await asyncio.sleep(3600)
            return {"jobs": [], "pages": 1, "errors": [], "truncated": False}
    monkeypatch.setattr(backend, "Crawler", StubCrawler)
    monkeypatch.setattr(backend, "COMPANY_TIMEOUT", 1)
    worker_mod.RUNNERS = None
    req = backend.SearchRequest(profile="mon profil", model="claude-haiku-5-5", parallelism=1).model_dump()
    t = tasks.enqueue(alice.id, "search", req)["task_id"]

    async def scenario():
        w = worker_mod.Worker()
        await w.tick()
        await asyncio.wait_for(asyncio.gather(*w.running.values()), 30)
    asyncio.run(scenario())
    assert status_of(t) == "succeeded"
    companies = {c["name"]: c for c in repo.list_companies()}
    assert companies["A-bloquee"]["last_status"] == "Zeitlimit"
    assert companies["B-normale"]["last_status"] == "keine Stellen"                        # la suivante a bien été traitée
    p = alice.get("/api/progress").json()
    assert p["done"] == 2 and p["total"] == 2 and any("⏱" in l for l in p["log"])


# ---------------------------------------------------------------- reprise après redémarrage, pas de recherche fantôme

def test_restart_marks_running_tasks_interrupted(alice, bob):
    ta = tasks.enqueue(alice.id, "search", {"name": "A"})["task_id"]
    tb = tasks.enqueue(bob.id, "search", {"name": "B"})["task_id"]
    assert tasks.claim("ancien-worker", 5)["id"] == ta            # Alice « en cours »… puis le serveur redémarre
    assert status_of(ta) == "running" and status_of(tb) == "queued"
    worker_mod.Worker().start()                                  # démarrage du nouveau worker
    assert status_of(ta) == "interrupted" and status_of(tb) == "queued"
    p = alice.get("/api/progress").json()
    assert p["status"] == "interrupted" and p["running"] is False and "unterbrochen" in p["error"].lower()
    r = alice.c.post("/api/stop", headers={"Origin": "https://testserver", "X-CSRF-Token": alice.csrf})
    assert r.json()["stopping"] is False                          # rien de fantôme à arrêter
    assert tasks.enqueue(alice.id, "search", {"name": "A2"})["task_id"]   # Alice peut relancer tout de suite


def test_task_without_heartbeat_is_recovered(alice, bob):
    ta = tasks.enqueue(alice.id, "search", {"name": "A"})["task_id"]
    tb = tasks.enqueue(bob.id, "search", {"name": "B"})["task_id"]
    tasks.claim("w", 5)
    tasks.claim("w", 5)
    owner = ADMIN_URL.rsplit("/", 1)[0] + "/" + TEST_DB
    with psycopg.connect(owner, autocommit=True) as c:
        c.execute("UPDATE tasks SET heartbeat_at = now() - interval '10 minutes' WHERE id=%s", (ta,))
    assert tasks.recover(120, False) == 1
    assert status_of(ta) == "interrupted" and status_of(tb) == "running"


def test_inactive_users_tasks_are_not_started(alice):
    tasks.enqueue(alice.id, "search", {"name": "A"})
    owner_exec("UPDATE users SET is_active=false WHERE id=%s", (alice.id,))
    assert tasks.claim("w", 5) is None


def test_old_finished_tasks_are_purged(alice, bob):
    ta = tasks.enqueue(alice.id, "search", {"name": "A"})["task_id"]
    tb = tasks.enqueue(bob.id, "search", {"name": "B"})["task_id"]
    Repo(alice.id).task_finish(ta, "stopped")
    Repo(bob.id).task_finish(tb, "stopped")
    owner_exec("UPDATE tasks SET finished_at = now() - interval '40 days' WHERE id=%s", (ta,))
    assert tasks.purge_old(30) == 1
    assert owner_sql("SELECT count(*) FROM tasks")[0][0] == 1


# ---------------------------------------------------------------- isolation en base

def test_tasks_are_protected_by_row_level_security(alice, bob):
    ta = tasks.enqueue(alice.id, "search", {"name": "A", "secret": "SECRET-PARAM"})["task_id"]
    s = user_session(bob.id)
    assert s.execute(text("SELECT count(*) FROM tasks")).scalar() == 0
    assert s.execute(text("UPDATE tasks SET status='stopped'")).rowcount == 0
    assert s.execute(text("DELETE FROM tasks")).rowcount == 0
    assert s.execute(text("SELECT task_queue_position(:i)"), {"i": ta}).scalar() is None   # pas même la position d'une tâche d'autrui
    s.close()
    anon = SessionLocal()
    assert anon.execute(text("SELECT count(*) FROM tasks")).scalar() == 0
    anon.close()
    assert Repo(bob.id).get_task(ta) is None and Repo(bob.id).latest_task() is None
    assert status_of(ta) == "queued"


def test_only_one_active_task_enforced_by_database(alice):
    assert Repo(alice.id).enqueue_task("search", {}) is not None
    assert Repo(alice.id).enqueue_task("classify", {}) is None


def test_no_global_run_state_left_in_backend():
    import backend
    from jobfinder.runctx import DictProxy, StopProxy
    assert isinstance(backend.STATE, DictProxy) and isinstance(backend.STOP_EVENT, StopProxy)
    src = open("backend.py", encoding="utf-8").read()
    assert "asyncio.create_task(run_" not in src and "global STOP_EVENT" not in src and "ACTIVE_COMPANY_TASKS" not in src
