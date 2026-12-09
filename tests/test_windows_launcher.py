"""Tests of the Windows launcher (jf.ps1 / jf.cmd) WITHOUT Windows and WITHOUT Docker.

PowerShell 7 (pwsh) runs jf.ps1 on any system; a fake "docker" program records every call and answers "OK".
Needs pwsh: set PWSH=/path/to/pwsh (or have pwsh on the PATH). Without it these tests are skipped.
They do not prove that Docker Desktop works on Windows: they prove that the script builds the right commands,
creates valid secrets and handles errors. Windows-only commands (icacls, Get-CimInstance) are not exercised here.
Run alone (no database needed):  pytest --noconftest tests/test_windows_launcher.py
"""
import base64
import gzip
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PWSH = os.environ.get("PWSH") or shutil.which("pwsh")
pytestmark = pytest.mark.skipif(not PWSH or not Path(PWSH).exists(), reason="PowerShell 7 (pwsh) not available")

FAKE_DOCKER = r"""#!/bin/bash
# Fake docker: logs its arguments (tab separated) and pretends everything works.
printf '%s\t' "$@" >> "$FAKE_DOCKER_LOG"; echo >> "$FAKE_DOCKER_LOG"
case "$1" in
  info) [ "${FAKE_DOCKER_INFO_FAIL:-0}" = "1" ] && exit 1; exit 0;;
esac
args="$*"
if [[ "$args" == *" up "* && "${FAKE_UP_FAIL:-0}" == "1" ]]; then exit 5; fi
if [[ "$args" == *" ps "* && "$args" == *"{{.Health}}"* ]]; then echo "web ${FAKE_DOCKER_HEALTH:-healthy}"; exit 0; fi
if [[ "$args" == *"FORCE=1"* && "${FAKE_BACKUP_FAIL:-0}" == "1" ]]; then exit 3; fi
if [[ "$args" == *"FORCE=1"* ]]; then
  mkdir -p backups; n=$(ls backups 2>/dev/null | wc -l | tr -d ' ')
  printf 'SELECT 1;\n-- PostgreSQL database dump complete\n' | gzip > "backups/jobfinder-20261208-1200$(printf '%02d' "$n").sql.gz"
fi
exit 0
"""

FAKE_WSL = r"""#!/bin/bash
printf '%s\t' "$@" >> "$FAKE_WSL_LOG"; echo >> "$FAKE_WSL_LOG"
if [ "$1" = "-l" ]; then
  for d in ${FAKE_DISTROS:-Ubuntu docker-desktop docker-desktop-data}; do
    if [ "${FAKE_WSL_NUL:-0}" = "1" ]; then printf '%s' "$d" | sed 's/./&\x00/g' | tr -d '\n'; printf '\n'; else echo "$d"; fi
  done
fi
exit 0
"""

HARNESS = r"""# Test harness: replaces the two interactive/side-effect cmdlets, then runs jf.ps1 unchanged.
$global:FakeAnswers = @(); if ($env:FAKE_ANSWERS) { $global:FakeAnswers = @($env:FAKE_ANSWERS -split '\|') }
$global:FakeIndex = 0
function Read-Host { param([string]$Prompt) Add-Content -LiteralPath $env:FAKE_PS_LOG -Value "READ|$Prompt"; if ($global:FakeIndex -lt $global:FakeAnswers.Count) { $a = $global:FakeAnswers[$global:FakeIndex]; $global:FakeIndex++; return $a }; return '' }
function Start-Process { param([string]$FilePath, [string[]]$ArgumentList, [switch]$Wait) Add-Content -LiteralPath $env:FAKE_PS_LOG -Value ("OPEN|$FilePath|" + ($ArgumentList -join ' ')) }
& (Join-Path $PSScriptRoot 'jf.ps1') @args
exit $LASTEXITCODE
"""


class Box:
    def __init__(self, tmp: Path):
        self.dir = tmp / "jf"
        self.dir.mkdir()
        for name in ("jf.ps1", ".env.home.example"):
            shutil.copy(ROOT / name, self.dir / name)
        (self.dir / "harness.ps1").write_text(HARNESS)
        self.bin = tmp / "fakebin"
        self.bin.mkdir()
        d = self.bin / "docker"
        d.write_text(FAKE_DOCKER)
        d.chmod(d.stat().st_mode | stat.S_IEXEC)
        self.log = tmp / "docker.log"
        self.pslog = tmp / "ps.log"
        self.log.write_text("")
        self.pslog.write_text("")
        w = self.bin / "wsl.exe"
        w.write_text(FAKE_WSL)
        w.chmod(w.stat().st_mode | stat.S_IEXEC)
        self.wslog = tmp / "wsl.log"
        self.wslog.write_text("")
        # a fake Windows user profile: every folder the uninstaller may touch lives here
        self.win = tmp / "win"
        self.winenv = {"ProgramData": str(self.win / "ProgramData"), "ProgramFiles": str(self.win / "ProgramFiles"),
                       "LOCALAPPDATA": str(self.win / "Users/me/AppData/Local"), "APPDATA": str(self.win / "Users/me/AppData/Roaming"),
                       "USERPROFILE": str(self.win / "Users/me"), "FAKE_WSL_LOG": str(self.wslog)}

    def run(self, *args, answers="", fake_docker=True, env_extra=None, harness=False):
        env = {"PATH": (f"{self.bin}:" if fake_docker else "") + "/usr/bin:/bin", "HOME": str(self.dir),
               "FAKE_DOCKER_LOG": str(self.log), "FAKE_PS_LOG": str(self.pslog), "FAKE_ANSWERS": answers, "NO_COLOR": "1",
               "JF_TEST_ALLOW_NON_WINDOWS": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "POWERSHELL_UPDATECHECK": "Off", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
        env.update(self.winenv)
        env.update(env_extra or {})
        script = "harness.ps1" if harness else "jf.ps1"
        return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(self.dir / script), *args], cwd=self.dir,
                              env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)

    def calls(self):
        """Docker calls as lists of arguments."""
        return [line.rstrip("\t").split("\t") for line in self.log.read_text().splitlines() if line.strip()]

    def compose_calls(self):
        base = ["compose", "--env-file", ".env.home", "-f", "docker-compose.home.yml"]
        return [c[len(base):] for c in self.calls() if c[:len(base)] == base]

    def env(self):
        return dict(l.split("=", 1) for l in (self.dir / ".env.home").read_text().splitlines() if re.match(r"^[A-Z_]+=", l))


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


@pytest.fixture
def ready(box):
    assert box.run("init").returncode == 0
    box.log.write_text("")
    return box


# ------------------------------------------------------------------ help, errors

def test_help_lists_commands_and_unknown_command_fails(box):
    r = box.run("help")
    assert r.returncode == 0 and all(w in r.stdout for w in ("init", "up", "restore", "import", "doctor", "jf.cmd"))
    assert box.run().returncode == 0                       # no argument = help
    bad = box.run("nonsense")
    assert bad.returncode == 1 and "jf - JobFinder" in bad.stdout


def test_commands_need_the_env_file(box):
    for cmd in ("up", "status", "stop", "down", "admin", "users", "backup"):
        r = box.run(cmd, "a@example.com") if cmd == "admin" else box.run(cmd)
        assert r.returncode == 1 and ".env.home does not exist" in r.stderr, cmd
    assert box.compose_calls() == []                       # nothing was sent to Docker


def test_docker_not_installed_or_not_running(ready):
    r = ready.run("up", fake_docker=False)
    assert r.returncode == 1 and "Docker was not found" in r.stderr and "WINDOWS.md" in r.stderr
    r = ready.run("up", env_extra={"FAKE_DOCKER_INFO_FAIL": "1"})
    assert r.returncode == 1 and "Docker does not answer" in r.stderr
    assert not any(c[0] == "compose" for c in ready.calls())


# ------------------------------------------------------------------ init

def test_init_creates_valid_secrets(box):
    r = box.run("init")
    assert r.returncode == 0, r.stderr
    raw = (box.dir / ".env.home").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw        # UTF-8 without BOM, LF only (what Docker Compose expects)
    e = box.env()
    assert e["APP_BASE_URL"] == "https://localhost"
    assert re.fullmatch(r"[A-Za-z0-9]{32}", e["POSTGRES_PASSWORD"]) and re.fullmatch(r"[A-Za-z0-9]{32}", e["APP_DB_PASSWORD"])
    assert re.fullmatch(r"[A-Za-z0-9]{64}", e["SECRET_KEY"])
    assert len({e["POSTGRES_PASSWORD"], e["APP_DB_PASSWORD"], e["SECRET_KEY"]}) == 3
    key = e["APP_ENCRYPTION_KEY"]
    assert len(key) == 44 and re.fullmatch(r"[A-Za-z0-9_\-]{43}=", key) and len(base64.urlsafe_b64decode(key)) == 32
    from cryptography.fernet import Fernet
    Fernet(key.encode())                                                   # accepted by the very library the app uses
    assert f"APP_ENCRYPTION_KEY={key}" in r.stdout and "password manager" in r.stdout
    # everything else of the template is kept (comments, defaults)
    template = (ROOT / ".env.home.example").read_text().splitlines()
    kept = (box.dir / ".env.home").read_text().splitlines()
    assert len(kept) == len(template) and [l for l in template if l.startswith("MAX_PARALLELISM=")] == [l for l in kept if l.startswith("MAX_PARALLELISM=")]


def test_init_twice_never_overwrites(box):
    box.run("init")
    before = (box.dir / ".env.home").read_text()
    r = box.run("init")
    assert r.returncode == 1 and "already exists" in r.stderr
    assert (box.dir / ".env.home").read_text() == before


def test_two_inits_give_different_secrets(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a, b = Box(tmp_path / "a"), Box(tmp_path / "b")
    a.run("init")
    b.run("init")
    assert a.env()["SECRET_KEY"] != b.env()["SECRET_KEY"] and a.env()["APP_ENCRYPTION_KEY"] != b.env()["APP_ENCRYPTION_KEY"]


def test_init_with_a_url(box):
    assert box.run("init", "https://pc.tail1234.ts.net").returncode == 0
    assert box.env()["APP_BASE_URL"] == "https://pc.tail1234.ts.net"


# ------------------------------------------------------------------ docker commands

def test_up_builds_and_waits_until_healthy(ready):
    r = ready.run("up")
    assert r.returncode == 0 and "JobFinder is ready" in r.stdout
    assert ["up", "-d", "--build", "--remove-orphans"] in ready.compose_calls()
    assert any(c[:1] == ["ps"] and "web" in c for c in ready.compose_calls())


def test_up_reports_a_failed_start(ready):
    r = ready.run("up", env_extra={"FAKE_UP_FAIL": "1"})
    assert r.returncode == 1 and "start-up failed" in r.stderr


def test_manage_commands(ready):
    assert ready.run("admin", "boss@example.com").returncode == 0
    assert ready.run("user", "friend@example.com").returncode == 0
    assert ready.run("passwd", "friend@example.com").returncode == 0
    assert ready.run("users").returncode == 0
    c = ready.compose_calls()
    prefix = ["run", "--rm", "-T", "--no-deps", "web", "python", "manage.py"]        # no terminal attached here -> -T
    assert prefix + ["create-admin", "--email", "boss@example.com"] in c
    assert prefix + ["create-user", "--email", "friend@example.com"] in c
    assert prefix + ["set-password", "--email", "friend@example.com"] in c
    assert ["run", "--rm", "--no-deps", "web", "python", "manage.py", "list-users"] in c
    for cmd in ("admin", "user", "passwd"):
        r = ready.run(cmd)
        assert r.returncode == 1 and "usage" in r.stderr


def test_lifecycle_commands(ready):
    for cmd in ("stop", "down"):
        assert ready.run(cmd).returncode == 0
    assert ready.run("logs", "web", "worker").returncode == 0
    assert ready.run("logs").returncode == 0
    c = ready.compose_calls()
    assert ["stop"] in c and ["down"] in c
    assert ["logs", "--tail", "100", "-f", "web", "worker"] in c and ["logs", "--tail", "100", "-f"] in c
    s = ready.run("status")
    assert s.returncode == 0 and "No backup yet" in s.stdout
    assert any(x[0] == "ps" and "table {{.Service}}\\t{{.Status}}" in x for x in ready.compose_calls())
    u = ready.run("url")
    assert u.returncode == 0 and "http://127.0.0.1:8000" in u.stdout


def test_backup_and_status_shows_latest(ready):
    r = ready.run("backup")
    assert r.returncode == 0
    assert ["run", "--rm", "--no-deps", "-e", "FORCE=1", "backup"] in ready.compose_calls()
    assert "Latest backup" in ready.run("status").stdout
    bad = ready.run("backup", env_extra={"FAKE_BACKUP_FAIL": "0"})
    assert bad.returncode == 0


def test_import_keeps_every_flag(ready, tmp_path):
    db = tmp_path / "old jobfinder.db"
    db.write_bytes(b"sqlite")
    r = ready.run("import", str(db), "me@example.com", "--dry-run")
    assert r.returncode == 0, r.stderr
    call = [c for c in ready.compose_calls() if "import-sqlite" in c][0]
    assert f"{db}:/import/jobfinder.db:ro" in call                         # path with a space survives as ONE argument
    assert call[call.index("--user") + 1] == "me@example.com" and call[-1] == "--dry-run"
    assert ready.run("import", str(tmp_path / "missing.db"), "me@example.com").returncode == 1
    assert ready.run("import").returncode == 1


# ------------------------------------------------------------------ restore

def make_backup(path):
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(gzip.compress(b"-- PostgreSQL database dump complete\n"))
    return path


def test_restore_full_sequence_with_safety_backup(ready):
    f = make_backup(ready.dir / "old" / "jobfinder-20260101-000000.sql.gz")
    r = ready.run("restore", str(f), harness=True, answers="YES")
    assert r.returncode == 0, r.stdout + r.stderr
    c = ready.compose_calls()
    order = [next(i for i, x in enumerate(c) if pred(x)) for pred in (
        lambda x: x == ["up", "-d", "db"],
        lambda x: "FORCE=1" in x,                                         # safety backup first
        lambda x: x == ["stop", "web", "worker", "backup"],
        lambda x: "psql" in x and "DROP DATABASE IF EXISTS jobfinder WITH (FORCE)" in x,
        lambda x: "--entrypoint" in x and "gunzip -c /restore/in.sql.gz | psql -h db -U jobfinder -d jobfinder -v ON_ERROR_STOP=1 -q > /dev/null" in x,
        lambda x: x[-1] == "migrate",
        lambda x: x == ["up", "-d"])]
    assert order == sorted(order)
    mount = [x for x in c if "--entrypoint" in x][0]
    assert f"{f}:/restore/in.sql.gz:ro" in mount and "Safety backup:" in r.stdout and "Restore finished" in r.stdout


def test_restore_is_cancelled_unless_you_type_YES(ready):
    f = make_backup(ready.dir / "b.sql.gz")
    for answer in ("yes", "y", "", "NO"):
        r = ready.run("restore", str(f), harness=True, answers=answer)
        assert r.returncode == 1 and "cancelled" in r.stderr, answer
    assert not any("psql" in x for x in ready.compose_calls())            # the database was never touched


def test_restore_refuses_bad_files(ready, tmp_path):
    assert ready.run("restore").returncode == 1
    assert ready.run("restore", str(tmp_path / "nope.sql.gz")).returncode == 1
    junk = tmp_path / "junk.sql.gz"
    junk.write_text("this is not gzip")
    r = ready.run("restore", str(junk), harness=True, answers="YES")
    assert r.returncode == 1 and "not a valid gzip" in r.stderr
    assert ready.compose_calls() == []


def test_restore_stops_if_the_safety_backup_fails(ready):
    f = make_backup(ready.dir / "b.sql.gz")
    r = ready.run("restore", str(f), harness=True, answers="YES", env_extra={"FAKE_BACKUP_FAIL": "1"})
    assert r.returncode == 1 and "safety backup failed" in r.stderr
    assert not any("DROP DATABASE" in " ".join(x) for x in ready.compose_calls())


# ------------------------------------------------------------------ guided start (what a double-click does)

def test_guided_start_on_a_fresh_folder(box):
    r = box.run("start", harness=True, answers="boss@example.com")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (box.dir / ".env.home").exists() and "APP_ENCRYPTION_KEY=" in r.stdout
    c = box.compose_calls()
    assert ["up", "-d", "--build", "--remove-orphans"] in c
    assert ["run", "--rm", "-T", "--no-deps", "web", "python", "manage.py", "create-admin", "--email", "boss@example.com"] in c
    assert "OPEN|http://127.0.0.1:8000" in box.pslog.read_text()
    assert "Windows" in r.stdout or "checking this PC" in r.stdout          # the PC check ran


def test_guided_start_again_keeps_secrets_and_can_skip_the_admin(box):
    box.run("start", harness=True, answers="a@example.com")
    secret = box.env()["SECRET_KEY"]
    box.log.write_text("")
    r = box.run("start", harness=True, answers="")
    assert r.returncode == 0 and box.env()["SECRET_KEY"] == secret
    assert not any("create-admin" in x for x in box.compose_calls())


def test_doctor_never_fails(box):
    r = box.run("doctor", fake_docker=False)
    assert r.returncode == 0 and "checking this PC" in r.stdout


# ------------------------------------------------------------------ static checks (old PowerShell 5.1 must run it)

def test_script_is_plain_ascii_and_has_no_powershell7_only_syntax():
    text = (ROOT / "jf.ps1").read_text(encoding="ascii")                    # raises on any non-ASCII character
    code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))
    forbidden = {r"\?\?": "null-coalescing ??", r"\?\.": "null-conditional ?.", r"&&|\|\|": "pipeline chain && / ||",
                 r"-AsHashtable": "-AsHashtable", r"ForEach-Object\s+-Parallel": "-Parallel", r"\$IsWindows|\$IsMacOS|\$IsLinux": "$Is* variables",
                 r"Join-String": "Join-String", r"\bGet-Error\b": "Get-Error", r"\bclean\s*\{": "clean block"}
    for pattern, name in forbidden.items():
        hit = re.search(pattern, code)
        assert not hit, f"PowerShell 7-only syntax: {name}"
    assert not re.search(r"^\s*param\s*\(", code, re.I | re.M)                                      # no param block: flags like --dry-run must reach the script untouched
    r = subprocess.run([PWSH, "-NoProfile", "-Command",
                        "$t=$null;$e=$null;[System.Management.Automation.Language.Parser]::ParseFile($env:JF_PS1,[ref]$t,[ref]$e)|Out-Null;$e.Count"],
                       capture_output=True, text=True, env={**os.environ, "JF_PS1": str(ROOT / "jf.ps1")})
    assert r.stdout.strip() == "0"


def test_cmd_launcher_is_crlf_and_calls_the_script():
    raw = (ROOT / "jf.cmd").read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n") and b"\r\n" in raw         # every line ends with CRLF (Windows batch files need it)
    text = raw.decode("ascii")
    assert "-ExecutionPolicy Bypass" in text and '"%~dp0jf.ps1"' in text and "start" in text and "%*" in text


def test_line_ending_rules_exist():
    attrs = (ROOT / ".gitattributes").read_text()
    for rule in ("*.sh text eol=lf", "*.cmd -text", "Dockerfile text eol=lf"):
        assert rule in attrs
    for p in (ROOT / "scripts").glob("*.sh"):
        assert b"\r" not in p.read_bytes(), f"{p.name} has CRLF line endings"


# ------------------------------------------------------------------ uninstall

DOCKER_FOLDERS = ["ProgramData/Docker", "ProgramData/DockerDesktop", "ProgramFiles/Docker", "Users/me/AppData/Local/Docker",
                  "Users/me/AppData/Local/Programs/DockerDesktop", "Users/me/AppData/Roaming/Docker",
                  "Users/me/AppData/Roaming/Docker Desktop", "Users/me/.docker"]
UNTOUCHED = ["Users/me/Documents/important.txt", "ProgramData/OtherApp/data.txt", "ProgramFiles/OtherApp/app.exe", "Users/me/AppData/Local/OtherApp/x.txt",
             "Users/me/AppData/Roaming/DockerFan/notes.txt", "ProgramData/Docker2/keep.txt"]


@pytest.fixture
def windows_pc(ready):
    for rel in DOCKER_FOLDERS + UNTOUCHED:
        f = ready.win / rel / "file.bin" if rel in DOCKER_FOLDERS else ready.win / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * 2048)
    inst = ready.win / "Users/me/AppData/Local/Programs/DockerDesktop/Docker Desktop Installer.exe"
    inst.write_bytes(b"installer")
    return ready


def alive(box, rels):
    return [r for r in rels if (box.win / r).exists()]


def test_uninstall_menu_cancel_and_invalid_choices_change_nothing(windows_pc):
    for answer in ("0", "", "9", "yes"):
        r = windows_pc.run("uninstall", harness=True, answers=answer)
        assert r.returncode == 0 and "Nothing was changed" in r.stdout, answer
    assert windows_pc.compose_calls() == [] and windows_pc.wslog.read_text() == ""
    assert len(alive(windows_pc, DOCKER_FOLDERS)) == len(DOCKER_FOLDERS)


def test_uninstall_1_keeps_the_data(windows_pc):
    r = windows_pc.run("uninstall", "1", harness=True)
    assert r.returncode == 0, r.stdout + r.stderr
    c = windows_pc.compose_calls()
    assert ["down"] in c and not any("-v" in x for x in c)                       # no volume removal
    assert ["image", "rm", "jobfinder:local"] in windows_pc.calls()
    assert (windows_pc.dir / ".env.home").exists()


def test_uninstall_2_data_needs_the_word_DELETE(windows_pc):
    for answer in ("n|delete", "n|yes", "n|"):                                   # no backup, then a WRONG confirmation word
        r = windows_pc.run("uninstall", "2", harness=True, answers=answer)
        assert r.returncode == 0 and "Cancelled" in r.stdout, answer
    assert not any(x[0] == "down" for x in windows_pc.compose_calls())
    assert (windows_pc.dir / ".env.home").exists()
    ok = windows_pc.run("uninstall", "2", harness=True, answers="n|DELETE|no")  # no backup, confirmed, keep .env.home
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert ["down", "-v", "--rmi", "all", "--remove-orphans"] in windows_pc.compose_calls()
    assert ["volume", "rm", "jobfinder_pgdata"] in windows_pc.calls() and ["volume", "rm", "jobfinder_appdata"] in windows_pc.calls()
    assert (windows_pc.dir / ".env.home").exists() and ".env.home kept" in ok.stdout


def test_uninstall_2_can_back_up_first_and_delete_the_secrets_file(windows_pc):
    r = windows_pc.run("uninstall", "2", harness=True, answers="y|DELETE|DELETE KEYS")
    assert r.returncode == 0, r.stdout + r.stderr
    c = windows_pc.compose_calls()
    first_backup = next(i for i, x in enumerate(c) if "FORCE=1" in x)
    down = next(i for i, x in enumerate(c) if x[:2] == ["down", "-v"])
    assert first_backup < down                                                  # the backup happens BEFORE anything is deleted
    assert not (windows_pc.dir / ".env.home").exists()
    assert list((windows_pc.dir / "backups").glob("*.sql.gz"))                  # and the backup file is never deleted


def test_uninstall_2_stops_if_the_backup_fails_and_you_do_not_insist(windows_pc):
    r = windows_pc.run("uninstall", "2", harness=True, answers="y|no", env_extra={"FAKE_BACKUP_FAIL": "1"})
    assert "FAILED" in r.stdout and "Nothing was removed" in r.stdout
    assert not any(x[:2] == ["down", "-v"] for x in windows_pc.compose_calls())


def test_uninstall_3_removes_only_docker_things(windows_pc):
    r = windows_pc.run("uninstall", "3", harness=True, answers="REMOVE DOCKER|UNREGISTER|YES")
    assert r.returncode == 0, r.stdout + r.stderr
    assert alive(windows_pc, DOCKER_FOLDERS) == []                               # all the known Docker folders are gone ...
    assert alive(windows_pc, UNTOUCHED) == UNTOUCHED                             # ... and NOTHING else (look-alike names included)
    wsl = [l.rstrip("\t").split("\t") for l in windows_pc.wslog.read_text().splitlines()]
    assert ["--shutdown"] in wsl
    assert ["--unregister", "docker-desktop"] in wsl and ["--unregister", "docker-desktop-data"] in wsl
    assert not any(c[:1] == ["--unregister"] and c[1] == "Ubuntu" for c in wsl)   # another Linux system on the PC is never touched
    assert "Ubuntu" in r.stdout and "UNTOUCHED" in r.stdout
    opens = [l for l in windows_pc.pslog.read_text().splitlines() if l.startswith("OPEN|")]
    assert len(opens) == 1 and opens[0].endswith("Docker Desktop Installer.exe|uninstall")   # the OFFICIAL uninstaller
    assert "Restart Windows" in r.stdout and "WSL itself" in r.stdout


def test_uninstall_3_every_confirmation_can_be_refused(windows_pc):
    r = windows_pc.run("uninstall", "3", harness=True, answers="remove docker")        # wrong case: refused
    assert "Nothing was removed" in r.stdout
    assert windows_pc.wslog.read_text().count("--unregister") == 0 and len(alive(windows_pc, DOCKER_FOLDERS)) == len(DOCKER_FOLDERS)
    r = windows_pc.run("uninstall", "3", harness=True, answers="REMOVE DOCKER|no|no")  # uninstaller runs, but WSL data and folders are kept
    assert "kept" in r.stdout
    assert "--unregister" not in windows_pc.wslog.read_text() and len(alive(windows_pc, DOCKER_FOLDERS)) == len(DOCKER_FOLDERS)


def test_uninstall_4_removes_the_project_first_then_docker(windows_pc):
    r = windows_pc.run("uninstall", "4", harness=True, answers="n|DELETE|DELETE KEYS|REMOVE DOCKER|UNREGISTER|YES")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.index("JobFinder containers, images and data were removed") < r.stdout.index("Removing Docker Desktop")
    assert alive(windows_pc, DOCKER_FOLDERS) == [] and not (windows_pc.dir / ".env.home").exists()


def test_uninstall_4_stops_if_the_data_deletion_is_cancelled(windows_pc):
    r = windows_pc.run("uninstall", "4", harness=True, answers="n|nope")
    assert "Cancelled" in r.stdout and "Removing Docker Desktop" not in r.stdout
    assert len(alive(windows_pc, DOCKER_FOLDERS)) == len(DOCKER_FOLDERS) and windows_pc.wslog.read_text() == ""


def test_wsl_names_printed_as_utf16_are_understood(windows_pc):
    r = windows_pc.run("uninstall", "3", harness=True, answers="REMOVE DOCKER|UNREGISTER|YES", env_extra={"FAKE_WSL_NUL": "1"})
    assert r.returncode == 0 and "--unregister\tdocker-desktop\t" in windows_pc.wslog.read_text()


def test_uninstall_never_builds_a_path_from_an_empty_variable(windows_pc):
    r = windows_pc.run("uninstall", "3", harness=True, answers="REMOVE DOCKER|UNREGISTER|YES",
                       env_extra={"ProgramData": "", "APPDATA": "", "ProgramFiles": "", "LOCALAPPDATA": "", "USERPROFILE": ""})
    assert r.returncode == 0, r.stdout + r.stderr
    assert alive(windows_pc, DOCKER_FOLDERS) == DOCKER_FOLDERS                  # nothing deleted: no path could be built safely


def test_uninstall_without_wsl_or_docker_installed_is_harmless(windows_pc):
    (windows_pc.bin / "wsl.exe").unlink()
    r = windows_pc.run("uninstall", "3", harness=True, answers="REMOVE DOCKER|YES")
    assert r.returncode == 0 and alive(windows_pc, DOCKER_FOLDERS) == []
    r = windows_pc.run("uninstall", "1", harness=True, fake_docker=False)
    assert r.returncode == 0 and "Docker is not installed" in r.stdout


def test_uninstall_launcher_is_crlf_and_help_mentions_it():
    raw = (ROOT / "uninstall.cmd").read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n") and b"jf.ps1" in raw and b"uninstall" in raw
    box_help = subprocess.run([PWSH, "-NoProfile", "-File", str(ROOT / "jf.ps1"), "help"], capture_output=True, text=True).stdout
    assert "jf.cmd uninstall" in box_help


def test_uninstall_refuses_to_run_outside_windows(windows_pc):
    """On a Mac or Linux the script must never touch Docker Desktop or any folder, whatever you type."""
    for choice in ("1", "2", "3", "4"):
        r = windows_pc.run("uninstall", choice, harness=True, answers="n|DELETE|DELETE KEYS|REMOVE DOCKER|UNREGISTER|YES",
                           env_extra={"JF_TEST_ALLOW_NON_WINDOWS": "0"})
        assert r.returncode == 1 and "only works on Windows" in r.stderr, choice
    assert windows_pc.compose_calls() == [] and windows_pc.wslog.read_text() == ""
    assert len(alive(windows_pc, DOCKER_FOLDERS)) == len(DOCKER_FOLDERS) and (windows_pc.dir / ".env.home").exists()


def test_slow_pc_settings_in_script():
    code = (ROOT / "jf.ps1").read_text(encoding="ascii")
    assert "$ram -lt 7.5" in code                                   # an 8 GB PC reports ~7.9 GB: no false warning
    assert "$i -lt 150" in code and "within 5 minutes" in code      # up to 5 minutes for the web service to become healthy


def test_documentation_matches_the_script():
    """Every command the Windows guides mention exists in jf.ps1; both guides and READMEs point at each other."""
    script = (ROOT / "jf.ps1").read_text(encoding="ascii")
    for guide in ("WINDOWS.md", "WINDOWS.de.md"):
        text = (ROOT / guide).read_text(encoding="utf-8")
        for cmd in set(re.findall(r"`jf\.cmd ([a-z]+)", text)):
            assert f"'{cmd}'" in script, f"{guide}: `jf.cmd {cmd}` does not exist in jf.ps1"
    for readme, guide in (("README.md", "WINDOWS.md"), ("README.de.md", "WINDOWS.de.md")):
        assert f"]({guide})" in (ROOT / readme).read_text(encoding="utf-8")
    assert "](WINDOWS.de.md)" in (ROOT / "WINDOWS.md").read_text(encoding="utf-8")
    assert "](WINDOWS.md)" in (ROOT / "WINDOWS.de.md").read_text(encoding="utf-8")


def test_version_is_the_same_everywhere():
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "jobfinder/__init__.py").read_text()).group(1)
    assert f'version="{version}"' in (ROOT / "Dockerfile").read_text()
    assert f"## {version}" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for readme in ("README.md", "README.de.md"):
        assert version.replace("-", "--") in (ROOT / readme).read_text(encoding="utf-8")
    assert version in (ROOT / "SECURITY.md").read_text(encoding="utf-8")
