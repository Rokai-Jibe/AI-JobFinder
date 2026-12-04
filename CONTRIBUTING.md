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
