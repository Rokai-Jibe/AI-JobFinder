"""Paquet « serveur maison » : le durcissement ne doit pas pouvoir être affaibli sans qu'un test échoue."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "docker-compose.home.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.home.example").read_text(encoding="utf-8")
APP_ENV = COMPOSE["x-app"]["environment"]


def test_compose_services_and_networks():
    assert set(SERVICES) == {"db", "migrate", "web", "worker", "backup"}
    assert COMPOSE["networks"]["internal"]["internal"] is True              # réseau sans accès Internet
    assert SERVICES["db"]["networks"] == ["internal"]                      # la base n'est QUE sur le réseau interne
    assert "ports" not in SERVICES["db"] and "ports" not in SERVICES["worker"] and "ports" not in SERVICES["backup"]
    assert "outside" in COMPOSE["x-app"]["networks"] and "internal" in COMPOSE["x-app"]["networks"]


def test_only_the_web_port_is_published_and_on_loopback_by_default():
    ports = SERVICES["web"]["ports"]
    assert len(ports) == 1 and ports[0].startswith("${JOBFINDER_BIND:-127.0.0.1}:")
    assert "JOBFINDER_BIND=127.0.0.1" in ENV_EXAMPLE


@pytest.mark.parametrize("name", ["web", "worker", "migrate"])
def test_app_containers_are_locked_down(name):
    svc = SERVICES[name]
    assert svc["read_only"] is True and svc["cap_drop"] == ["ALL"] and "no-new-privileges:true" in svc["security_opt"]
    assert not svc.get("privileged") and "cap_add" not in svc and "network_mode" not in svc
    assert svc["tmpfs"] and any(t.startswith("/tmp") for t in svc["tmpfs"])
    assert svc["mem_limit"] if name != "migrate" else True


def test_resource_limits_fit_a_raspberry_pi_4():
    def mb(v):
        return int(v[:-1]) * (1024 if v.endswith("g") else 1)
    total = sum(mb(SERVICES[s]["mem_limit"]) for s in ("db", "web", "worker", "backup"))
    assert total <= 3072                                                   # reste de la marge sur 4 Go partagés avec Home Assistant
    assert APP_ENV["MAX_CONCURRENT_RUNS"].startswith("${MAX_CONCURRENT_RUNS:-1}")      # une recherche à la fois par défaut
    assert SERVICES["worker"]["shm_size"]


def test_production_safe_settings_are_forced():
    assert APP_ENV["APP_ENV"] == "production" and APP_ENV["SIGNUP_MODE"] == "closed" and APP_ENV["EMAIL_BACKEND"] == "disabled"
    assert APP_ENV["COOKIE_SECURE"] == "true" and "ALLOW_PRIVATE_TARGETS" not in APP_ENV and "ALLOW_PRIVATE_TARGETS" not in str(COMPOSE)
    assert APP_ENV["CHROMIUM_NO_SANDBOX"] == "true"
    for secret in ("SECRET_KEY", "APP_ENCRYPTION_KEY", "APP_DB_PASSWORD"):
        assert re.fullmatch(r"\$\{[A-Z_]+\}", APP_ENV[secret]), secret       # lus dans .env.home, jamais écrits dans le fichier compose
    assert "password" not in (ROOT / "docker-compose.home.yml").read_text(encoding="utf-8").lower().replace("postgres_password", "").replace("app_db_password", "").replace("pgpassword", "").replace("password}", "")


def test_the_worker_is_the_only_service_that_needs_chromium_memory_and_shm():
    assert "shm_size" in SERVICES["worker"] and "shm_size" not in SERVICES["web"]
    assert SERVICES["worker"]["command"] == ["python", "-m", "jobfinder.worker"]


def test_backup_and_migrations_ordering():
    assert SERVICES["web"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert SERVICES["worker"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert SERVICES["backup"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"    # pas de sauvegarde d'une base vide
    assert SERVICES["migrate"]["restart"] == "no"


def test_dockerfile_runs_as_non_root_and_copies_no_secrets():
    assert re.search(r"^USER app$", DOCKERFILE, re.M) and "useradd --uid 10001" in DOCKERFILE
    assert "COPY . " not in DOCKERFILE and "COPY .env" not in DOCKERFILE                 # jamais « tout copier »
    copied = " ".join(re.findall(r"^COPY .*", DOCKERFILE, re.M))
    for forbidden in (".env", "jobfinder.db", "private", "backup", "companies.json", "geocode_cache", "tests"):
        assert forbidden not in copied, forbidden
    assert "--proxy-headers" not in DOCKERFILE                              # l'IP des clients n'est pas usurpable
    assert "playwright install --with-deps --only-shell chromium" in DOCKERFILE and "libatomic1" in DOCKERFILE
    assert "ENTRYPOINT" in DOCKERFILE and "tini" in DOCKERFILE


def test_dockerignore_keeps_personal_data_out_of_the_image():
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for entry in (".env", "*.db", "private/", "backups/", ".git", "venv/", "tests/", "geocode_cache.json", "companies.json"):
        assert entry in ignore.splitlines(), entry


def test_env_example_has_no_real_secret_and_every_variable_the_compose_needs():
    for key in ("POSTGRES_PASSWORD", "APP_DB_PASSWORD", "SECRET_KEY", "APP_ENCRYPTION_KEY"):
        assert re.search(rf"^{key}=$", ENV_EXAMPLE, re.M), f"{key} doit être vide dans l'exemple"
    text = (ROOT / "docker-compose.home.yml").read_text(encoding="utf-8")
    without_default = set(re.findall(r"\$\{([A-Z_]+)\}", text))                      # ${VAR} sans valeur par défaut : OBLIGATOIRE
    defined = set(re.findall(r"^([A-Z_]+)=", ENV_EXAMPLE, re.M))
    assert without_default <= defined, without_default - defined
    with_default = set(re.findall(r"\$\{([A-Z_]+):-", text))
    assert {"JOBFINDER_BIND", "JOBFINDER_PORT", "MAX_CONCURRENT_RUNS", "BACKUP_DIR"} <= with_default and {"JOBFINDER_BIND", "BACKUP_DIR"} <= defined


def test_gitignore_hides_the_real_env_but_keeps_the_example():
    lines = [l.strip() for l in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
    assert ".env.*" in lines and "!.env.home.example" in lines and "!.env.example" in lines     # works without git (ZIP download)
    assert "/backups/" in lines and "*.db" in lines and "private/" in lines
    if (ROOT / ".git").exists():                                                              # when a repository exists, git itself must agree
        assert subprocess.run(["git", "check-ignore", ".env.home"], cwd=ROOT, capture_output=True).returncode == 0
        assert subprocess.run(["git", "check-ignore", ".env.home.example"], cwd=ROOT, capture_output=True).returncode == 1
        assert subprocess.run(["git", "check-ignore", "backups/x.sql.gz"], cwd=ROOT, capture_output=True).returncode == 0


def test_dependencies_are_pinned_exactly():
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines()
    pins = [l for l in lock if l and not l.startswith("#")]
    assert len(pins) >= 40 and all(re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][A-Za-z0-9.\-+]*", l) for l in pins), [l for l in pins if "==" not in l]
    names = {l.split("==")[0].lower().replace("_", "-") for l in pins}
    for required in ("fastapi", "uvicorn", "playwright", "sqlalchemy", "alembic", "psycopg", "psycopg-binary", "cryptography", "argon2-cffi", "httpx", "anthropic"):
        assert required in names, required


def test_shell_scripts_are_syntactically_valid():
    for script in ("jf",):
        assert subprocess.run(["bash", "-n", str(ROOT / script)]).returncode == 0
    assert subprocess.run(["sh", "-n", str(ROOT / "scripts" / "backup-loop.sh")]).returncode == 0
    assert subprocess.run(["python3", "-m", "py_compile", str(ROOT / "scripts" / "prepare_db.py")]).returncode == 0


def test_backup_script_verifies_the_dump_before_keeping_it():
    s = (ROOT / "scripts" / "backup-loop.sh").read_text(encoding="utf-8")
    assert "gzip -t" in s and "PostgreSQL database dump complete" in s and 'mv "$f.part" "$f"' in s and "umask 077" in s
    assert "--no-owner" in s and "-mmin" in s and "-mtime" in s


def test_prepare_db_creates_an_unprivileged_role_and_refuses_a_weak_password():
    s = (ROOT / "scripts" / "prepare_db.py").read_text(encoding="utf-8")
    assert "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE" in s and "len(password) < 16" in s and "rolbypassrls" in s


def test_jf_never_prints_secrets_except_the_one_to_back_up():
    s = (ROOT / "jf").read_text(encoding="utf-8")
    assert "chmod 600" in s and "gunzip -t" in s and "YES" in s                # restauration : fichier validé + confirmation explicite
    assert 'SECRET_KEY=$(' in s and "cat \"$ENV_FILE\"" not in s


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker absent")
def test_docker_compose_config_is_valid(tmp_path):
    env = tmp_path / "env"
    env.write_text(ENV_EXAMPLE.replace("POSTGRES_PASSWORD=", "POSTGRES_PASSWORD=x" * 1).replace("APP_DB_PASSWORD=", "APP_DB_PASSWORD=y").replace("SECRET_KEY=", "SECRET_KEY=z").replace("APP_ENCRYPTION_KEY=", "APP_ENCRYPTION_KEY=k"))
    r = subprocess.run(["docker", "compose", "--env-file", str(env), "-f", str(ROOT / "docker-compose.home.yml"), "config", "-q"], capture_output=True, text=True, cwd=ROOT)
    if "Cannot connect" in r.stderr:
        pytest.skip("docker ne répond pas")
    assert r.returncode == 0, r.stderr


def test_dev_and_home_compose_projects_can_never_collide():
    """Le projet de développement a un nom fixe (sinon il dépend du nom du dossier : un dossier « JobFinder » écraserait le serveur maison)."""
    dev = yaml.safe_load((ROOT / "docker-compose.dev.yml").read_text(encoding="utf-8"))
    assert dev["name"] == "copieai-jobfinder" and COMPOSE["name"] == "jobfinder" and dev["name"] != COMPOSE["name"]
    assert "ports" not in SERVICES["db"] and dev["services"]["db"]["ports"] == ["127.0.0.1:5433:5432"]


def test_key_rotation_variable_reaches_the_containers_and_is_documented_in_the_example():
    """Sans cette variable, la rotation de la clé maître est impossible sous Docker (testé en réel : voir docs/OPERATIONS.md)."""
    assert APP_ENV["APP_ENCRYPTION_KEY_OLD"].startswith("${APP_ENCRYPTION_KEY_OLD:-}")
    assert re.search(r"^APP_ENCRYPTION_KEY_OLD=$", ENV_EXAMPLE, re.M)
    for svc in ("web", "worker", "migrate"):                                     # (le web sert aussi à lancer `manage.py rotate-encryption-key`)
        assert "APP_ENCRYPTION_KEY_OLD" in SERVICES[svc]["environment"], svc
