# Operations guide

Everything here assumes the Docker setup from the [README](../README.md) and that you run the commands in the project folder.

## Where things live

| What | Where |
|---|---|
| Configuration and secrets | `.env.home` (created by `./jf init`; never commit it; readable by you only) |
| Database | Docker volume `jobfinder_pgdata` (independent of the project folder) |
| Small app cache (geocoding) | Docker volume `jobfinder_appdata` |
| Backups | `./backups` (or `BACKUP_DIR` in `.env.home`) |
| Logs | `./jf logs [web\|worker\|db\|backup]` |

Because the data lives in Docker volumes, you can move or rename the project folder freely (see below).

## Moving or renaming the project folder

1. `./jf backup`, then `./jf stop`.
2. Move the folder (for example to `~/Applications/JobFinder`).
3. `cd` into the new location and run `./jf up`: the containers are recreated with the new paths; your data is untouched.
4. `./jf status`, then open the app.

Put it somewhere under your home folder. On macOS, Docker Desktop shares `/Users` with containers by default but normally **not** `/Applications`, and the backup service needs to read `scripts/` and write `backups/`. The Python environments (`venv`, `.venv-dev`) hold absolute paths and stop working after a move; they are only needed for development and can be deleted or recreated.

## Backups and restore

- **What:** `pg_dump` of the whole database, gzip-compressed, verified before it is kept. It contains all users' data, the API keys (**encrypted**) and password hashes, but not `.env.home`. Backup files are created with mode 600 (on macOS they belong to you; on Linux they belong to `root`, so read them with `sudo`).
- **When:** at least every `BACKUP_EVERY_HOURS` (default 24); the check runs every 30 minutes, so a computer that was asleep catches up after waking. Kept `BACKUP_KEEP_DAYS` (default 14). `./jf backup` makes one immediately.
- **Where:** `BACKUP_DIR` in `.env.home`. Point it at a folder that your NAS or cloud sync copies.
- **Restore:** `./jf restore backups/jobfinder-YYYYMMDD-HHMMSS.sql.gz`. It validates the file, makes a safety backup (`jobfinder-before-restore-…`), asks you to type `YES`, replaces the database, applies migrations and restarts. Check afterwards with `./jf status`.
- **New machine:** install Docker, copy the project and your `.env.home` (same secrets), `./jf up`, then `./jf restore …`. If you lost `.env.home`, a restore still works but the stored API keys cannot be decrypted: users re-enter them.
- Test a restore once, on purpose.

## Updating

```bash
./jf backup
git pull          # or download the new release and copy your .env.home next to it
./jf up           # rebuilds the image, applies database migrations automatically
```

Pending migrations run in the `migrate` service before the web and worker start. If anything fails, `./jf logs migrate` shows why, and your backup is the way back.

## Accounts and sign-up

The Docker setup fixes `SIGNUP_MODE=closed` and `EMAIL_BACKEND=disabled`: the administrator creates accounts (Admin page → *Add user*, or `./jf user EMAIL`) and sets passwords (*Set password* or `./jf passwd EMAIL`). Email addresses are only login names; a valid form such as `name@example.com` is required (`.local`, `.test`, `localhost` and addresses without a dot after the `@` are refused because the sign-in page would refuse them too).

To allow self-service sign-up you need a mail server: edit the `environment:` block of `docker-compose.home.yml` and set `EMAIL_BACKEND=smtp` with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_SECURITY`, `MAIL_FROM`, and `SIGNUP_MODE=invite` (invitation codes from the Admin page) or `open`. Public sign-up is only advisable with HTTPS on a real domain and filled-in legal pages.

## API keys and the master key

- Each user stores keys under *My account → API keys*. They are encrypted (Fernet) with `APP_ENCRYPTION_KEY`, bound to the user and the provider, never returned by the API (only e.g. `sk-ant-…a1b2`), decrypted only for the duration of a provider call, and masked in logs and error messages.
- Keys placed in the server environment (`ANTHROPIC_API_KEY`, …) are **ignored**; a warning is logged at start-up if any are set.
- **If a user's key leaked,** revoke it at the provider (they control it) and replace it in JobFinder.

### Rotating the master key (yearly, or if it may have leaked)

1. Generate a new key: `openssl rand -base64 32 | tr '+/' '-_'` (or `python manage.py generate-key`).
2. In `.env.home`: set `APP_ENCRYPTION_KEY=<new key>` and **add or edit** the line `APP_ENCRYPTION_KEY_OLD=<old key>` (installations created before this variable existed do not have the line yet).
3. `./jf up`. Everything keeps working (the old key decrypts, the new one encrypts).
4. `docker compose --env-file .env.home -f docker-compose.home.yml run --rm --no-deps web python manage.py keys-status` shows how many keys still use the old key.
5. Re-encrypt: `docker compose --env-file .env.home -f docker-compose.home.yml run --rm --no-deps web python manage.py rotate-encryption-key`. It must report `still on the old key: 0`.
6. Empty `APP_ENCRYPTION_KEY_OLD=` in `.env.home`, run `./jf up`, and store the new key in your password manager. Destroy the old one.

## Importing an old `jobfinder.db`

*My account → Import data* (or `./jf import FILE EMAIL`). Modes:

- **Merge** (default, safe): adds what is missing (companies, jobs, analysis states, cost history). **Nothing that already exists is changed**, so your statuses, notes and scores stay. Companies are skipped if the account already has the same address, name or domain.
- **Replace:** deletes the account's companies, jobs, analysis states and costs first, then imports. Requires explicit confirmation.

Always start with the preview (`--dry-run` on the command line): it computes exactly what would be added, already present, skipped or deleted, and writes nothing. The import is one transaction, so a failure leaves the account unchanged, and it can be repeated without creating duplicates. API keys are never imported. Imported cost history that falls in the current month counts toward the monthly limit. Limits: 100 MB per file (`MAX_IMPORT_BYTES`), 20,000 companies, 200,000 jobs. The file is opened read-only and deleted from the server after the request.

## Cost limits

Per-run and per-user-monthly limits are enforced before every AI call. Change them on the Admin page or with `python manage.py set-limit max_run_cost_usd 2` (run through `docker compose … run --rm --no-deps web python manage.py …`). The run-time estimate is a planning value (it cannot know how many jobs a site has); the limits are what protect you.

## Settings reference

Set in `.env.home` (Docker) or `.env` (manual setup). Defaults in parentheses.

| Variable | Meaning |
|---|---|
| `APP_BASE_URL` | HTTPS address of the app (must start with `https://` in production) |
| `SECRET_KEY`, `APP_ENCRYPTION_KEY`, `APP_ENCRYPTION_KEY_OLD` | Session/CSRF secret; API-key master key; old key(s) during rotation |
| `POSTGRES_PASSWORD`, `APP_DB_PASSWORD` | Database owner / unprivileged application role |
| `JOBFINDER_BIND` (127.0.0.1), `JOBFINDER_PORT` (8000) | Where the web port is published on the host |
| `TRUSTED_PROXIES` (172.16.0.0/12,127.0.0.1) | Proxies whose `X-Forwarded-For` is trusted (the Docker gateway, so `tailscale serve` clients are told apart) |
| `MAX_CONCURRENT_RUNS` (1), `MAX_PARALLELISM` (2) | Simultaneous runs on the server; companies processed in parallel per run |
| `JOBFINDER_MAX_PAGES` (20), `JOBFINDER_MAX_OFFERS` (300), `JOBFINDER_PAGE_TIMEOUT` (45) | Per-company crawl defaults (hard maximum 100 pages, 5000 offers; the search form can override) |
| `CRAWL_DELAY_SECONDS` (2), `CRAWL_CACHE_TTL_HOURS` (12), `RESPECT_ROBOTS` (true) | Politeness: minimum delay per site (shared by all users), page cache lifetime, `robots.txt` |
| `CRAWLER_CONTACT` | Contact published in the crawler's User-Agent (**set your own**; required in production) |
| `MAX_RUN_COST_USD` (5), `MAX_USER_MONTH_COST_USD` (30) | Default AI cost limits (the Admin page overrides them) |
| `MAX_PROMPT_CHARS` (100000), `MAX_RESPONSE_BYTES` (3000000), `MAX_BODY_BYTES` (2000000), `MAX_IMPORT_BYTES` (100000000) | Size limits |
| `COMPANY_TIMEOUT_SECONDS` (900), `TASK_MAX_SECONDS` (28800), `STOP_GRACE_SECONDS` (60), `TASK_RETENTION_DAYS` (30) | Watchdogs and log retention |
| `SESSION_IDLE_DAYS` (7), `SESSION_ABSOLUTE_DAYS` (30), `MAX_FAILED_LOGINS` (5), `LOCKOUT_MINUTES` (15) | Sessions and sign-in lockout |
| `BACKUP_DIR`, `BACKUP_KEEP_DAYS`, `BACKUP_EVERY_HOURS` | Backups |
| `ALLOW_PRIVATE_TARGETS` | **Never in production.** Disables the protection against requests to internal networks; the app refuses to start with it in production |

Docker Compose reads variables from your shell **before** `.env.home`, so a stale `export JOBFINDER_MAX_PAGES=80` in your shell wins. Check with `env | grep -E 'JOBFINDER|MAX_'`.

## Small hardware (Raspberry Pi, mini PCs)

The whole stack idles at roughly 160 MB. A search that uses the headless browser adds about 0.5–1 GB, so keep `MAX_CONCURRENT_RUNS=1` and leave *Browser mode* off unless a site needs it. The image builds for `linux/arm64` (all dependencies and Chromium libraries install), but running it on real ARM hardware is **not verified**. Home Assistant OS does not offer a free-form `docker compose`; it would need a local add-on.

## Troubleshooting

| Symptom | Check |
|---|---|
| Sign-in fails with "Cross-site request refused" | `APP_BASE_URL` must match the address in the browser's address bar (scheme and host) |
| `./jf up`: web service not healthy | `./jf logs web`, `./jf logs migrate` |
| Worker does nothing | `./jf logs worker`; only one run (`MAX_CONCURRENT_RUNS`) is processed at a time, others wait in the queue ("Warteschlange · Position n") |
| A site returns nothing | Try *Browser mode*; check the log for `robots.txt untersagt` (blocked on purpose) or a timeout |
| Everything is slow | Docker Desktop memory limit too low (give it ≥ 4 GB), or too many parallel companies (`MAX_PARALLELISM`) |
| "Unterbrochen" after waking the computer | Expected: start the run again |
| Disk full | `docker system df`; old images with `docker image prune`; old backups in `BACKUP_DIR` |

## Uninstall

`./jf down` removes the containers but keeps your data. **`docker compose --env-file .env.home -f docker-compose.home.yml down -v` also deletes the database volume: do it only after a backup you have checked.**

> **Windows:** every `./jf ...` command above is `jf.cmd ...` on Windows (same arguments). `import` and `restore` are not verified there. See [WINDOWS.md](../WINDOWS.md).
