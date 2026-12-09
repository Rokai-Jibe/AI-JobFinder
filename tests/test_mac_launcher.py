"""Tests of the macOS launchers (./jf guided / doctor / uninstall, JobFinder.command, Uninstall_JobFinder.command).

SAFETY: they never touch a real Docker, browser or folder of yours. Every external program (docker, open, osascript, sw_vers, sysctl,
uname) is replaced by a fake placed first on the PATH, HOME is a temporary folder, and every test checks that "docker" resolves to the fake.
They prove that the scripts build the right commands, refuse what must be refused and touch only what they list.
They do not replace a run on a real Mac with a real Docker Desktop. Run alone (no database needed):  pytest --noconftest tests/test_mac_launcher.py
"""
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")

FAKE_DOCKER = r"""#!/bin/bash
printf '%s\t' "$@" >> "$FAKE_DOCKER_LOG"; echo >> "$FAKE_DOCKER_LOG"
if [ "$1" = "info" ]; then
  [ "${FAKE_DOCKER_INFO_FAIL:-0}" = "1" ] && exit 1
  [ "${FAKE_DOCKER_NEEDS_START:-0}" = "1" ] && [ ! -f "$FAKE_STATE/docker_started" ] && exit 1
  exit 0
fi
if [ "$1" = "volume" ] && [ "$2" = "ls" ]; then printf 'jobfinder_pgdata\njobfinder_appdata\nsomeone_elses_volume\n'; exit 0; fi
args="$*"
if [[ "$args" == *" up "* && "${FAKE_UP_FAIL:-0}" == "1" ]]; then exit 5; fi
if [[ "$args" == *" ps "* && "$args" == *"{{.Health}}"* ]]; then echo "web ${FAKE_DOCKER_HEALTH:-healthy}"; exit 0; fi
if [[ "$args" == *"FORCE=1"* && "${FAKE_BACKUP_FAIL:-0}" == "1" ]]; then exit 3; fi
if [[ "$args" == *"FORCE=1"* ]]; then
  mkdir -p backups; n=$(ls backups 2>/dev/null | wc -l | tr -d ' ')
  printf 'x\n' | gzip > "backups/jobfinder-20261209-1200$(printf '%02d' "$n").sql.gz"
fi
exit 0
"""
FAKE_OPEN = r"""#!/bin/bash
printf '%s\t' "$@" >> "$FAKE_OPEN_LOG"; echo >> "$FAKE_OPEN_LOG"
for a in "$@"; do case "$a" in *Docker.app) touch "$FAKE_STATE/docker_started";; esac; done
exit 0
"""
FAKE_OSASCRIPT = "#!/bin/bash\nprintf '%s\\t' \"$@\" >> \"$FAKE_OSA_LOG\"; echo >> \"$FAKE_OSA_LOG\"\nexit 0\n"
FAKE_UNAME = '#!/bin/bash\ncase "$1" in -s) echo "${FAKE_UNAME:-Darwin}";; -m) echo arm64;; *) echo "${FAKE_UNAME:-Darwin}";; esac\n'
FAKE_SWVERS = "#!/bin/bash\necho 14.5\n"
FAKE_SYSCTL = '#!/bin/bash\necho "${FAKE_MEM:-17179869184}"\n'


def make_exec(path: Path, text: str):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


class Box:
    def __init__(self, tmp: Path):
        self.dir = tmp / "jf"
        self.dir.mkdir()
        for name in ("jf", ".env.home.example", "JobFinder.command", "Uninstall_JobFinder.command"):
            shutil.copy2(ROOT / name, self.dir / name)
        self.bin = tmp / "fakebin"
        self.bin.mkdir()
        for name, text in (("docker", FAKE_DOCKER), ("open", FAKE_OPEN), ("osascript", FAKE_OSASCRIPT), ("uname", FAKE_UNAME),
                           ("sw_vers", FAKE_SWVERS), ("sysctl", FAKE_SYSCTL)):
            make_exec(self.bin / name, text)
        self.state = tmp / "state"
        self.state.mkdir()
        self.log, self.openlog, self.osalog = tmp / "docker.log", tmp / "open.log", tmp / "osa.log"
        for f in (self.log, self.openlog, self.osalog):
            f.write_text("")
        self.home = tmp / "home"
        self.home.mkdir()
        self.apps = tmp / "apps"                       # stands for /Applications
        self.apps.mkdir()
        self.dockerapp = self.apps / "Docker.app"
        (self.dockerapp / "Contents/MacOS").mkdir(parents=True)
        self.uninst_log = tmp / "uninstaller.log"
        self.uninst_log.write_text("")
        make_exec(self.dockerapp / "Contents/MacOS/uninstall", f'#!/bin/bash\necho ran >> "{self.uninst_log}"\n')

    def run(self, *args, stdin="", script="jf", env_extra=None, home=None):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.home if home is None else home),
               "FAKE_DOCKER_LOG": str(self.log), "FAKE_OPEN_LOG": str(self.openlog), "FAKE_OSA_LOG": str(self.osalog),
               "FAKE_STATE": str(self.state), "JF_POLL_SLEEP": "0", "JF_DOCKER_BIN_DIR": "/nonexistent-for-tests", "JF_DOCKER_APP": str(self.dockerapp), "JF_APPS_DIR": str(self.apps),
               "TERM": "dumb"}
        env.update(env_extra or {})
        resolved = subprocess.run(["bash", "-c", "command -v docker"], env=env, capture_output=True, text=True).stdout.strip()
        assert resolved == str(self.bin / "docker"), f"SAFETY: docker would resolve to {resolved}, not the fake"
        return subprocess.run(["bash", str(self.dir / script), *args], cwd=self.dir, env=env, input=stdin, capture_output=True, text=True, timeout=120)

    def calls(self):
        return [l.rstrip("\t").split("\t") for l in self.log.read_text().splitlines() if l.strip()]

    def compose_calls(self):
        base = ["compose", "--env-file", ".env.home", "-f", "docker-compose.home.yml"]
        plain = ["compose", "-f", "docker-compose.home.yml"]
        out = []
        for c in self.calls():
            for b in (base, plain):
                if c[:len(b)] == b:
                    out.append(c[len(b):])
                    break
        return out

    def opens(self):
        return [l.rstrip("\t").split("\t") for l in self.openlog.read_text().splitlines() if l.strip()]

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


def add_chrome(box):
    (box.apps / "Google Chrome.app").mkdir()


# ------------------------------------------------------------------ existing commands keep working

def test_existing_commands_are_unchanged(ready):
    assert ready.run("start").returncode == 0                       # "start" is still the old alias of "up"
    assert ["up", "-d", "--build", "--remove-orphans"] in ready.compose_calls()
    h = ready.run("help")
    assert h.returncode == 0 and all(w in h.stdout for w in ("guided", "doctor", "uninstall", "init", "restore"))
    assert ready.run("admin", "boss@example.com").returncode == 0
    assert ["run", "--rm", "-T", "--no-deps", "web", "python", "manage.py", "create-admin", "--email", "boss@example.com"] in ready.compose_calls()


def test_up_waits_up_to_five_minutes_then_explains(ready):
    r = ready.run("up", env_extra={"FAKE_DOCKER_HEALTH": "starting"})
    assert r.returncode == 1 and "within 5 minutes" in r.stderr and "./jf status" in r.stderr
    assert len([c for c in ready.compose_calls() if c[:1] == ["ps"]]) == 150


# ------------------------------------------------------------------ guided start (JobFinder.command)

def test_guided_start_fresh_folder_with_chrome(box):
    add_chrome(box)
    r = box.run("guided", stdin="boss@example.com\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (box.dir / ".env.home").exists() and "APP_ENCRYPTION_KEY=" in r.stdout and "Next steps" not in r.stdout
    c = box.compose_calls()
    assert ["up", "-d", "--build", "--remove-orphans"] in c
    assert ["run", "--rm", "-T", "--no-deps", "web", "python", "manage.py", "create-admin", "--email", "boss@example.com"] in c
    assert ["-a", "Google Chrome", "http://127.0.0.1:8000"] in box.opens()
    assert "checking this computer" in r.stdout and "double-click JobFinder.command" in r.stdout


def test_guided_prefers_the_first_chromium_browser_found(box):
    (box.apps / "Brave Browser.app").mkdir()
    (box.apps / "Microsoft Edge.app").mkdir()
    box.run("guided", stdin="\n")
    assert box.opens() == [["-a", "Microsoft Edge", "http://127.0.0.1:8000"]]


def test_guided_without_chromium_offers_downloads_and_keeps_safari_working(box):
    r = box.run("guided", stdin="boss@example.com\n2\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Safari worked" in r.stdout and "Google Chrome" in r.stdout and "Brave" in r.stdout
    assert box.opens() == [["https://www.microsoft.com/edge"], ["http://127.0.0.1:8000"]]      # download page, then the app in the default browser
    box.openlog.write_text("")
    box.run("guided", stdin="\n\n")                                                            # Enter = just the default browser
    assert box.opens() == [["http://127.0.0.1:8000"]]
    for choice, url in (("1", "https://www.google.com/chrome/"), ("3", "https://brave.com/download/")):
        box.openlog.write_text("")
        box.run("guided", stdin=f"\n{choice}\n")
        assert box.opens()[0] == [url] and box.opens()[-1] == ["http://127.0.0.1:8000"]


def test_guided_again_keeps_secrets_and_can_skip_the_admin(box):
    box.run("guided", stdin="a@example.com\n\n")
    secret = box.env()["SECRET_KEY"]
    box.log.write_text("")
    r = box.run("guided", stdin="\n\n")
    assert r.returncode == 0 and box.env()["SECRET_KEY"] == secret
    assert not any("create-admin" in " ".join(c) for c in box.compose_calls())


def test_guided_starts_docker_desktop_when_it_is_not_running(box):
    r = box.run("guided", stdin="\n\n", env_extra={"FAKE_DOCKER_NEEDS_START": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Starting Docker Desktop" in r.stdout and ["-a", str(box.dockerapp)] in box.opens()


def test_guided_explains_when_docker_is_missing_or_will_not_start(box, tmp_path):
    shutil.rmtree(box.dockerapp)
    r = box.run("guided", stdin="\n\n", env_extra={"FAKE_DOCKER_NEEDS_START": "1"})
    assert r.returncode == 1 and "Docker does not answer" in r.stderr
    assert not any(c[0] == "compose" for c in box.calls())
    (box.bin / "docker").unlink()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(box.home), "JF_POLL_SLEEP": "0", "JF_DOCKER_BIN_DIR": "/nonexistent-for-tests"}
    r = subprocess.run(["bash", str(box.dir / "jf"), "guided"], cwd=box.dir, env=env, input="\n", capture_output=True, text=True)
    assert r.returncode == 1 and "Docker was not found" in r.stderr and "MACOS.md" in r.stderr


def test_doctor_reports_and_warns(box):
    r = box.run("doctor")
    assert r.returncode == 0 and "macOS   : 14.5 (arm64)" in r.stdout and "Memory  : 16.0 GB" in r.stdout and "Docker  : running" in r.stdout
    low = box.run("doctor", env_extra={"FAKE_MEM": str(2 * 1024 ** 3)})
    assert "Less than 4 GB of memory" in low.stdout and "point(s) to look at" in low.stdout
    off = box.run("doctor", env_extra={"FAKE_DOCKER_INFO_FAIL": "1"})
    assert "installed but not running" in off.stdout


# ------------------------------------------------------------------ uninstall

def make_home(box):
    for rel in (".docker/config.json", "Library/Group Containers/group.com.docker/settings.json"):
        f = box.home / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * 4096)
    for rel in ("Documents/important.txt", "Library/Group Containers/group.com.other/data", ".docker-notes/keep.txt", "Library/Containers/com.docker.docker/x"):
        f = box.home / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")


DOCKER_RESIDUAL = [".docker", "Library/Group Containers/group.com.docker"]
KEEP = ["Documents/important.txt", "Library/Group Containers/group.com.other/data", ".docker-notes/keep.txt", "Library/Containers/com.docker.docker/x"]


def alive(box, rels):
    return [r for r in rels if (box.home / r).exists()]


def test_uninstall_menu_cancel_and_invalid_choices_change_nothing(ready):
    for answer in ("0\n", "\n", "9\n", "yes\n"):
        r = ready.run("uninstall", stdin=answer)
        assert r.returncode == 0 and "Nothing was changed" in r.stdout, answer
    assert ready.compose_calls() == [] and ready.osalog.read_text() == ""


def test_uninstall_1_keeps_the_data(ready):
    r = ready.run("uninstall", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    c = ready.compose_calls()
    assert ["down"] in c and not any("-v" in x for x in c)
    assert ["image", "rm", "jobfinder:local"] in ready.calls() and (ready.dir / ".env.home").exists()


def test_uninstall_2_needs_the_word_DELETE(ready):
    for answer in ("n\ndelete\n", "n\nyes\n", "n\n\n"):
        r = ready.run("uninstall", "2", stdin=answer)
        assert r.returncode == 0 and "Cancelled" in r.stdout, answer
    assert not any(x[0] == "down" for x in ready.compose_calls()) and (ready.dir / ".env.home").exists()
    ok = ready.run("uninstall", "2", stdin="n\nDELETE\nno\n")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert ["down", "-v", "--rmi", "all", "--remove-orphans"] in ready.compose_calls()
    assert ["volume", "rm", "jobfinder_pgdata"] in ready.calls() and ["volume", "rm", "jobfinder_appdata"] in ready.calls()
    assert ["volume", "rm", "someone_elses_volume"] not in ready.calls()                  # only JobFinder's own two volumes
    assert "jobfinder_pgdata" in ok.stdout and "someone_elses_volume" not in ok.stdout     # the volumes concerned are shown first
    assert (ready.dir / ".env.home").exists() and ".env.home kept" in ok.stdout


def test_uninstall_2_backs_up_first_and_can_delete_the_secrets_file(ready):
    r = ready.run("uninstall", "2", stdin="y\nDELETE\nDELETE KEYS\n")
    assert r.returncode == 0, r.stdout + r.stderr
    c = ready.compose_calls()
    assert next(i for i, x in enumerate(c) if "FORCE=1" in x) < next(i for i, x in enumerate(c) if x[:2] == ["down", "-v"])
    assert not (ready.dir / ".env.home").exists() and list((ready.dir / "backups").glob("*.sql.gz"))


def test_uninstall_2_stops_if_the_backup_fails_and_you_do_not_insist(ready):
    r = ready.run("uninstall", "2", stdin="y\nno\n", env_extra={"FAKE_BACKUP_FAIL": "1"})
    assert "FAILED" in r.stdout and "Nothing was removed" in r.stdout
    assert not any(x[:2] == ["down", "-v"] for x in ready.compose_calls())


def test_uninstall_3_removes_only_docker_things(ready):
    make_home(ready)
    r = ready.run("uninstall", "3", stdin="REMOVE DOCKER\nYES\nTRASH\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert alive(ready, DOCKER_RESIDUAL) == [] and alive(ready, KEEP) == KEEP               # Docker's folders gone, everything else untouched
    assert ready.uninst_log.read_text().strip() == "ran"                                      # Docker's OFFICIAL uninstaller
    osa = ready.osalog.read_text()
    assert 'quit app "Docker Desktop"' in osa and "delete POSIX file" in osa and str(ready.dockerapp) in osa
    assert "Restart your Mac" in r.stdout and "Full Disk Access" in r.stdout


def test_uninstall_3_every_confirmation_can_be_refused(ready):
    make_home(ready)
    r = ready.run("uninstall", "3", stdin="remove docker\n")
    assert "Nothing was removed" in r.stdout and ready.uninst_log.read_text() == "" and len(alive(ready, DOCKER_RESIDUAL)) == 2
    r = ready.run("uninstall", "3", stdin="REMOVE DOCKER\nno\nno\n")                          # uninstaller runs; folders and the app are kept
    assert "kept" in r.stdout and len(alive(ready, DOCKER_RESIDUAL)) == 2
    assert "delete POSIX file" not in ready.osalog.read_text()                                 # never trashed without TRASH


def test_uninstall_4_removes_the_project_first_then_docker(ready):
    make_home(ready)
    r = ready.run("uninstall", "4", stdin="n\nDELETE\nDELETE KEYS\nREMOVE DOCKER\nYES\nTRASH\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.index("JobFinder containers, images and data were removed") < r.stdout.index("Removing Docker Desktop")
    assert alive(ready, DOCKER_RESIDUAL) == [] and not (ready.dir / ".env.home").exists()


def test_uninstall_4_stops_if_the_data_deletion_is_cancelled(ready):
    make_home(ready)
    r = ready.run("uninstall", "4", stdin="n\nnope\n")
    assert "Cancelled" in r.stdout and "Removing Docker Desktop" not in r.stdout
    assert len(alive(ready, DOCKER_RESIDUAL)) == 2 and ready.uninst_log.read_text() == ""


def test_removing_docker_desktop_is_refused_outside_macos(ready):
    make_home(ready)
    for choice in ("3", "4"):
        r = ready.run("uninstall", choice, stdin="n\nDELETE\nDELETE KEYS\nREMOVE DOCKER\nYES\nTRASH\n", env_extra={"FAKE_UNAME": "Linux"})
        assert r.returncode == 1 and "only offered on macOS" in r.stderr, choice
    assert len(alive(ready, DOCKER_RESIDUAL)) == 2 and ready.uninst_log.read_text() == ""
    assert ready.run("uninstall", "1", env_extra={"FAKE_UNAME": "Linux"}).returncode == 0     # stopping JobFinder is fine on Linux


def test_uninstall_never_builds_a_path_from_an_empty_home(ready):
    make_home(ready)
    r = ready.run("uninstall", "3", stdin="REMOVE DOCKER\nYES\nTRASH\n", home="")
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(alive(ready, DOCKER_RESIDUAL)) == 2 and alive(ready, KEEP) == KEEP


def test_uninstall_without_docker_installed_is_harmless(ready):
    (ready.bin / "docker").unlink()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(ready.home), "JF_POLL_SLEEP": "0", "JF_DOCKER_APP": str(ready.apps / "nope.app"),
           "JF_DOCKER_BIN_DIR": "/nonexistent-for-tests"}
    r = subprocess.run(["bash", str(ready.dir / "jf"), "uninstall", "1"], cwd=ready.dir, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "Docker is not installed" in r.stdout


# ------------------------------------------------------------------ the double-click files

def test_command_files_are_executable_lf_and_call_jf():
    for name, sub in (("JobFinder.command", "./jf guided"), ("Uninstall_JobFinder.command", "./jf uninstall")):
        p = ROOT / name
        raw = p.read_bytes()
        assert os.access(p, os.X_OK), f"{name} is not executable (a double-click would do nothing)"
        assert b"\r" not in raw and raw.startswith(b"#!/bin/bash\n"), name
        text = raw.decode("ascii")
        assert 'cd "$(dirname "$0")"' in text and sub in text and "read -r _" in text      # runs in its own folder, keeps the window open
        assert subprocess.run(["bash", "-n", str(p)]).returncode == 0


def test_double_click_files_work_end_to_end(box):
    add_chrome(box)
    r = box.run(script="JobFinder.command", stdin="boss@example.com\n\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert ["-a", "Google Chrome", "http://127.0.0.1:8000"] in box.opens() and "Press Return to close this window" in r.stdout
    u = box.run(script="Uninstall_JobFinder.command", stdin="0\n\n")
    assert u.returncode == 0 and "Nothing was changed" in u.stdout and "Press Return" in u.stdout


def test_macos_documentation_matches_the_script():
    script = (ROOT / "jf").read_text(encoding="utf-8")
    for guide in ("MACOS.md", "MACOS.de.md"):
        text = (ROOT / guide).read_text(encoding="utf-8")
        for cmd in set(re.findall(r"`\./jf ([a-z]+)", text)):
            assert re.search(rf"(^|[ |;(]){cmd}\)", script, re.M) or f"{cmd})" in script, f"{guide}: `./jf {cmd}` does not exist"
        assert "JobFinder.command" in text and "Uninstall_JobFinder.command" in text
    assert "](MACOS.md)" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "](MACOS.de.md)" in (ROOT / "README.de.md").read_text(encoding="utf-8")
