# Contributing

Thanks for your interest! JobFinder is a small, opinionated project. Bug reports, ideas and focused pull requests are welcome.

**Licence note:** the project is under the [PolyForm Noncommercial License 1.0.0](LICENSE). By submitting a contribution you confirm that you have the right to submit it and that it may be distributed under that licence.

## Before you start

- Open an issue first for anything larger than a small fix, so we agree on the direction.
- Security problems: see [SECURITY.md](SECURITY.md), not a public issue.

## Development setup

```bash
git clone https://github.com/Rokai-Jibe/AI-JobFinder.git && cd AI-JobFinder
docker compose -f docker-compose.dev.yml up -d db       # PostgreSQL 16 for tests (port 5433)
python3 -m venv .venv-dev && .venv-dev/bin/pip install -r requirements-dev.txt
.venv-dev/bin/python -m pytest -q                       # the whole suite (~350 tests, a few minutes)
./start-dev.sh                                          # app + worker with hot reload on http://127.0.0.1:8000
```

The tests create and drop their own database and need PostgreSQL (row-level security and the job queue cannot be tested on SQLite). Row-level security is only meaningful when the app connects as an unprivileged role; the test setup does this.

## Ground rules (they are enforced by tests)

- **Per-user data only through `jobfinder/repo.py`.** Never import the business models elsewhere.
- **Every outgoing request that depends on user or web input goes through `jobfinder/netguard.py`** (and the browser through `jobfinder/browser.py`). Do not create your own `httpx` client.
- **No inline JavaScript or `onclick=`** in HTML (strict CSP). Use `data-click="functionName"` and friends, see `static/app.js`.
- **Never log or return a secret.** Use `safe_error()` / `redact()`.
- **New routes need isolation tests** (A cannot see B) and, if they accept input, strict models (`extra="forbid"`).
- Don't let a local variable called `t` shadow the translation function in `static/app.js`.

## Style

Small, readable changes that match the surrounding code. New code and comments in English; some older comments are French or German. Add or update tests with your change, and run the whole suite before opening a pull request. User-visible texts need German and English (see the `I18N` tables in `static/app.js`, `static/account.js`, `static/admin.js`, `static/auth.js`).

## Releases

Version number: `jobfinder/__init__.py` (`__version__`), mirrored in the Dockerfile label and `CHANGELOG.md`.

## macOS launchers (`JobFinder.command`, `Uninstall_JobFinder.command`, `./jf guided|doctor|uninstall`)

- `*.command` files must be **executable** (mode 755) and **LF**; they only `cd` into their folder and call `./jf`. Keep `./jf` working with bash 3.2 (the macOS default): no associative arrays, no `${var,,}`.
- Their tests use **fake** `docker`, `open`, `osascript`, `sw_vers`, `sysctl` and `uname` and a temporary `HOME`: `python -m pytest --noconftest tests/test_mac_launcher.py`. **Never make a test call a real Docker or touch a real folder**: the helper refuses to run unless `docker` resolves to the fake.
- Same rules as below for anything that deletes files: show it, ask for a typed word, fixed list of paths, one test per refusal.

## Windows launcher (`jf.cmd`, `jf.ps1`, `uninstall.cmd`)

- `jf.ps1` must stay **plain ASCII** and run on **Windows PowerShell 5.1** (no `??`, `?.`, `&&`, ternary, `-Parallel`). It has no `param()` block on purpose: words such as `--dry-run` must reach it untouched.
- `*.cmd` files are stored with **CRLF** endings (see `.gitattributes`); everything else is LF. A CRLF shell script cannot run in the Linux containers.
- The tests run without Windows or Docker, using PowerShell 7 and a fake `docker`: `PWSH=/path/to/pwsh python -m pytest --noconftest tests/test_windows_launcher.py` (skipped when `pwsh` is missing). They do not replace a run on a real Windows PC.
- Anything that deletes files (`uninstall`) must show what it will remove, ask the user to type a word, touch only a fixed list of paths, and have a test for each refusal.

