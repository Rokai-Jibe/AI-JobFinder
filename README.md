[![Buy Me A Coffee](https://img.shields.io/badge/Buy_Me_A_Coffee-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/RokaiJibe)
# JobFinder

**Self-hosted, multi-user AI job search assistant.** JobFinder discovers companies near you, reads their career pages, and scores every open position against *your* profile and criteria, so you read the 20 jobs that matter instead of browsing 2,000.

[Deutsche Version → README.de.md](README.de.md)

![Version](https://img.shields.io/badge/version-2026.12.1--beta-blueviolet) ![License](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue) ![Self-hosted](https://img.shields.io/badge/self--hosted-Docker-informational)

![JobFinder dashboard](docs/screenshots/dashboard.png)

> **Status: beta.** It works and is used daily by its author, but expect rough edges (see [Known limitations](#known-limitations)). Back up your data, and check your AI provider's pricing before large runs.

---

## What it does

- **Finds companies** around a place you choose (OpenStreetMap; Google Maps optional) and groups them by industry.
- **Reads career pages**, including pages that need JavaScript (headless Chromium), paginated listings and common job portals. It is a *polite* crawler: obeys `robots.txt`, waits between requests, caches public pages, and identifies itself.
- **Scores jobs with AI** using *your own* API key (Anthropic Claude, Google Gemini, OpenAI, DeepSeek, OpenRouter, Qwen/DashScope, Agnes AI). Each job gets an overall, a profile and a criteria score with a short reasoning. Jobs that were already scored are not scored again.
- **Keeps you in control of cost**: a cost estimate before a run, a per-run limit, a monthly limit per user, and a live cost counter.
- **Tracks your applications**: statuses (open, saved, applied, rejected, hidden), notes, dates, manual edits that the AI never overwrites, Excel export.
- **Runs in the background**: start a search from your phone, close the screen, come back later. A progress bar stays at the top of the page.
- **Multi-user**: every account only ever sees its own data (enforced by PostgreSQL row-level security, not just by application code). The administrator manages accounts, limits and AI models but **cannot see anyone's profile, companies, jobs or API keys**.
- **Private by design**: self-hosted, API keys stored encrypted, no analytics, no third-party scripts.
- **Mobile friendly** and installable like an app. German and English interface.

## Screenshots

| Search running (progress, cost, log) | Preferences (collapsible) |
|---|---|
| ![Search running](docs/screenshots/search-running.png) | ![Preferences](docs/screenshots/preferences.png) |

| On your phone | Dark mode |
|---|---|
| <img src="docs/screenshots/mobile.png" width="300" alt="Mobile view"> | ![Dark mode](docs/screenshots/dashboard-dark.png) |

| Account: API keys, export, import | Administration |
|---|---|
| ![Account page](docs/screenshots/account.png) | ![Admin page](docs/screenshots/admin.png) |

*All screenshots use fictional demo data.*

## How it works

```
 phone / laptop ──(Tailscale, encrypted)──▶ HTTPS ──▶ [ web ] ──▶ [ PostgreSQL ]   (internal network, no Internet)
                                                          │              ▲
                                                          ▼              │
                                                   [ worker ] ───────────┘   searches, crawling, headless Chromium
                                                                              (all requests filtered, private networks blocked)
                                                   [ backup ] ──▶ ./backups    (daily database dump)
```

Everything runs in Docker on one machine of yours. You reach it from your other devices through a private VPN (recommended: Tailscale, see below). Nothing is exposed to the Internet.

## Requirements

- A computer that you can leave running: **macOS** (tested), **Windows 10/11** (beta: verified on one Windows 10 PC, see [WINDOWS.md](WINDOWS.md)), **Linux** (expected to work, not tested). A Raspberry Pi 4/5 (64-bit) *may* work but is **not verified**.
- **Docker** (Docker Desktop on Mac/Windows, Docker Engine + Compose on Linux).
- At least **4 GB RAM** and about **3 GB** free disk space (the image is ~1.5 GB). On Windows, Docker Desktop itself asks for **8 GB** RAM and about 10 GB of disk: see [WINDOWS.md](WINDOWS.md).
- An **API key** from at least one AI provider. A search is billed by *your* provider. In the author's experience a full search with a small model costs a few cents, but this depends on the model and the number of companies: JobFinder shows an estimate and enforces your limits.
- *Optional but recommended:* [Tailscale](https://tailscale.com) to use JobFinder from your phone.

## Quick start (step by step)

> **Easiest:** after installing Docker Desktop, **double-click** `JobFinder.command` on a Mac ([MACOS.md](MACOS.md)) or `jf.cmd` on Windows ([WINDOWS.md](WINDOWS.md)). It checks your computer, creates the secrets, starts everything, creates your administrator and opens the app. The manual steps below do the same in a Terminal (macOS / Linux); on Windows `jf.cmd` replaces `./jf`.

1. **Install Docker** and start it. Wait until Docker reports it is running.
   - macOS / Windows: <https://www.docker.com/products/docker-desktop/>
   - Linux: <https://docs.docker.com/engine/install/> (with the Compose plugin)
2. **Get JobFinder** and open a terminal in its folder:
   ```bash
   git clone https://github.com/Rokai-Jibe/AI-JobFinder.git
   cd AI-JobFinder
   ```
   (or download the ZIP from GitHub, unpack it, and `cd` into the folder).
3. **Create the configuration** (random secrets are generated for you):
   ```bash
   ./jf init
   ```
   **Copy the `APP_ENCRYPTION_KEY=…` line it prints into your password manager.** Without it, a restored backup cannot read the stored API keys.
4. **Start everything** (the first run builds the image: several minutes):
   ```bash
   ./jf up
   ```
5. **Create your administrator account** (any address of the form `name@example.com`; no email is ever sent):
   ```bash
   ./jf admin you@example.com
   ```
6. **Open the app** in your browser: <http://127.0.0.1:8000> and sign in. Chrome, Edge and Brave are the best-known; **Safari** also worked at this address (verified on one Mac); Firefox is untested.
   *For use from other devices, set up Tailscale HTTPS first (next section).*

   **Offline (no Internet, e.g. on a train):** the program does not need the Internet to show your jobs. With Docker running, open **`http://127.0.0.1:8000`** (note: `127.0.0.1`, not `127.0.0.0`) in your browser and sign in again (a session belongs to one address). The Tailscale address does not work offline; searches and AI analyses need the Internet. Tip: tick *Start Docker Desktop when you sign in* in Docker Desktop so the program is up after a restart.

### First steps in the app

1. **My account → API keys:** paste the key of your AI provider (it is stored encrypted and never shown again).
2. **1. My profile:** paste your CV or skills. **2. Search settings:** your location, maximum travel time and what the ideal job looks like.
3. **3. Companies:** add companies manually, or use *Discover companies* to find some near your location.
4. **4. AI model:** pick a model (cheap ones are fine to start). Select a few companies and click **Start search**.
5. Watch the bar at the top. When it finishes, sort by score and open the best jobs with **View job**.

Coming from the old single-user version? Import your old `jobfinder.db`: **My account → Import data** (preview first, nothing is written until you confirm), or `./jf import path/to/jobfinder.db you@example.com --dry-run`.

## Use it from your phone and other computers: Tailscale (recommended)

[Tailscale](https://tailscale.com) is a private VPN between *your* devices. It needs no domain name, no router configuration and no open port, and its free plan is enough. It also provides real HTTPS certificates, which JobFinder needs (it uses secure cookies).

1. Install Tailscale on the machine that runs JobFinder **and** on your phone/laptop, and sign in with the same account.
2. In the Tailscale admin console (<https://login.tailscale.com/admin/dns>) enable **MagicDNS** and **HTTPS Certificates**.
3. On the JobFinder machine, publish the app privately inside your tailnet:
   ```bash
   tailscale serve --bg 8000
   ```
   It prints an address like `https://my-computer.tail1234.ts.net`. (On macOS the app does not put `tailscale` in your PATH; run `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg 8000`.)
4. Tell JobFinder its address. For a fresh install run `./jf init https://my-computer.tail1234.ts.net`; for an existing one, edit `APP_BASE_URL` in `.env.home` and run `./jf up`.
5. Open that address on your phone (Tailscale must be connected there). Sign in.

> ⚠️ **It only works while the VPN is up and the computer is on.** JobFinder is reachable only when (a) the computer running it is **powered on and awake**, (b) Docker is running, and (c) Tailscale is connected on both devices. If the computer goes to sleep, the app becomes unreachable and a search in progress is **interrupted** ("Unterbrochen"): start it again when the computer is back. Nothing can wake a sleeping computer from your phone. For long searches keep the machine awake (macOS: `caffeinate -i` in a terminal, or the "prevent sleeping" power setting; Windows/Linux: your power settings), or run JobFinder on a small always-on machine.
>
> Do **not** use `tailscale funnel`: that would expose JobFinder to the public Internet.

*Browser tip:* browsers with a built-in VPN or "secure DNS" (for example Opera) may be unable to resolve `*.ts.net` names. Turn those features off for this site, or use Safari/Chrome.

## Use it like a native app (optional)

JobFinder can be installed as an app: its own window and Dock/Start icon, no address bar, no tabs, no bookmarks, full screen possible, and your normal browser stays separate.

- **Mac – Safari (macOS 14 Sonoma or later):** open your JobFinder address in Safari, sign in, then **File → Add to Dock…**, keep the name "JobFinder", **Add**. Full screen: green button or `Ctrl`+`Cmd`+`F`. Switch with `Cmd`+`Tab` or trackpad gestures like any app.
- **Mac / Windows / Linux – Chrome or Edge:** open the address, then the install icon in the address bar, or menu **⋮ → Cast, save and share → Install JobFinder…** (Edge: **Apps → Install this site as an app**).
- **iPhone / iPad – Safari:** **Share → Add to Home Screen.**
- **Android – Chrome:** **⋮ → Install app.**

Notes: the installed app keeps its own session, so you sign in once inside it. Links to job postings open in your default browser (Safari) or in a small window (Chrome). It still needs the computer, Docker and Tailscale to be running, exactly as above.

## Everyday commands

Run them from the project folder.

| Command | What it does |
|---|---|
| `./jf up` | Build and start (also applies updates and database migrations) |
| `./jf status` | State of the services and the latest backup |
| `./jf stop` / `./jf down` | Stop / remove the containers (your data is kept) |
| `./jf logs [web\|worker\|db\|backup]` | Show logs |
| `./jf admin EMAIL` | Create or promote an administrator |
| `./jf user EMAIL` | Create an ordinary account (no email needed) |
| `./jf passwd EMAIL` | Set a new password for an account |
| `./jf users` | List accounts |
| `./jf backup` | Back up the database now |
| `./jf restore FILE` | Restore a backup (a safety backup is made first) |
| `./jf import DB EMAIL [--dry-run\|--replace]` | Import an old `jobfinder.db` |

### Accounts

Sign-up is **closed** by default: the administrator creates accounts, on the **Admin** page (*Add user*) or with `./jf user`. Each account only sees its own data. There is no email server, so "forgot password" is hidden: the administrator sets a new password (*Set password* or `./jf passwd`). If you want sign-up by email, see `docs/OPERATIONS.md`.

### Backups

A backup of the database is written **automatically** to `./backups` at least every 24 hours (also after the computer wakes up) and kept for 14 days. Point `BACKUP_DIR` in `.env.home` at a folder that your NAS or cloud sync picks up. A backup contains all users' data, the API keys (**encrypted**) and password hashes, but **not** `.env.home`.

**Keep two things outside the machine:** the `APP_ENCRYPTION_KEY` line and a copy of `.env.home`. Test a restore once (`./jf restore backups/jobfinder-….sql.gz`) so you know it works.

### Updating

```bash
./jf backup
git pull          # or download the new version
./jf up
```

More (moving the folder, key rotation, all settings, troubleshooting): [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Configuration

`./jf init` writes `.env.home` from [`.env.home.example`](.env.home.example). The most useful settings:

| Setting | Default | Meaning |
|---|---|---|
| `APP_BASE_URL` | `https://localhost` | The HTTPS address you open the app with (your Tailscale address) |
| `MAX_RUN_COST_USD` / `MAX_USER_MONTH_COST_USD` | 5 / 30 | AI cost limits (also editable on the Admin page) |
| `MAX_CONCURRENT_RUNS` / `MAX_PARALLELISM` | 1 / 2 | How many searches at once / companies in parallel (raise on bigger machines) |
| `JOBFINDER_MAX_PAGES` / `JOBFINDER_MAX_OFFERS` | 20 / 300 | Default pages and offers read per company (also settable per search in the form; max 100 / 5000) |
| `BACKUP_DIR`, `BACKUP_KEEP_DAYS` | `./backups`, 14 | Where backups go and how long they are kept |
| `CRAWLER_CONTACT` | *(project URL)* | **Put your own contact here.** It is sent to websites in the crawler's User-Agent |

Settings in your shell environment override `.env.home` when Docker starts, so check `env | grep JOBFINDER` if a value does not seem to apply.

## Costs and AI providers

You pay your AI provider directly; JobFinder adds no fee. Keys are entered per user on the account page and are encrypted at rest. Supported providers: Anthropic (Claude), Google (Gemini), OpenAI, DeepSeek, OpenRouter, DashScope (Qwen), Agnes AI; Google Maps is optional for company discovery. The model list and the prices (USD per million tokens) live in the database and are editable on the **Admin** page; the bundled prices ([`models.json`](models.json)) are **indicative and not guaranteed to be current: check your provider's price list**.

Cost controls: estimate before every run (with a confirmation if it exceeds your limit), a hard limit per run (the run stops itself), a monthly limit per user, and a live counter in the top bar.

## Privacy and security

- **Your data stays on your machine.** What leaves it: your profile text, criteria and extracts of job postings are sent to the AI provider you chose (using your key); requests to company websites; location text to OpenStreetMap/Nominatim and, only if you add a key, Google Maps.
- **Isolation between users** is enforced inside PostgreSQL (row-level security). The administrator sees accounts and totals only.
- **API keys** are encrypted (Fernet) with a master key that is not in the database, never returned by the API and masked in logs.
- **Hardened containers:** non-root, read-only filesystem, no Linux capabilities. The database has no Internet access and no published port.
- **Crawler safety:** requests to private/internal addresses are blocked (including DNS-rebinding tricks); the headless browser is forced through a filtering proxy.
- **Strict content-security policy**, CSRF protection, rate limiting, login lockout.

Design details and limits: [docs/SECURITY-DESIGN.md](docs/SECURITY-DESIGN.md). To report a vulnerability see [SECURITY.md](SECURITY.md).

The `/legal` and `/privacy` pages are **templates** (`static/legal.html`, `static/privacy.html`) with highlighted placeholders. If you give other people access, fill them in and have them reviewed.

## Responsible crawling

Only fetch websites whose terms and `robots.txt` allow automated access. JobFinder obeys `robots.txt`, waits at least 2 seconds between requests to the same site (shared across all users), caches public pages for 12 hours and identifies itself with your `CRAWLER_CONTACT`. It does not bypass logins, paywalls, CAPTCHAs or other protections, and it does not scrape LinkedIn or Kununu. You are responsible for lawful use. This is not legal advice.

## Known limitations

- **Beta software.** Interfaces and data formats may still change between versions.
- The interface is German with a partial English translation; a few labels stay German in English mode. AI reasoning texts are written in German.
- Some internal log messages and code comments are in French or German.
- Career sites differ a lot. Some need *Browser mode* (slower, uses more memory); a few cannot be read at all. A job portal's own search page is not the same as a company career page.
- AI scores are suggestions and can be wrong. Always read the posting.
- Tested on macOS with Docker Desktop, and on one Windows 10 PC (see [WINDOWS.md](WINDOWS.md) for what is and is not verified there). Linux and Raspberry Pi are not verified.
- The headless browser runs without its sandbox inside Docker (not possible there). Mitigations are described in the security notes.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `./jf: no such file or directory` | You are not in the project folder: `cd` into it first |
| "Cross-site request refused" when signing in | `APP_BASE_URL` does not match the address you use. Fix it in `.env.home`, then `./jf up` |
| Page does not load on the phone | Computer asleep, Docker stopped, or Tailscale off (`./jf status`, Tailscale icon) |
| Address works in one browser but not another | Built-in VPN / secure DNS in that browser (see browser tip above) |
| Search shows "Unterbrochen" | The computer slept or Docker restarted: start the search again |
| No AI model can be selected | Save your provider key under *My account → API keys* |
| `robots.txt untersagt …` in the log | The site forbids robots: this is intentional |
| `./jf up` says the web service is not healthy | `./jf logs web`; usually a wrong value in `.env.home` |

## Development

```bash
docker compose -f docker-compose.dev.yml up -d db   # PostgreSQL for tests on port 5433
python3 -m venv .venv-dev && .venv-dev/bin/pip install -r requirements-dev.txt
.venv-dev/bin/python -m pytest -q                   # ~350 tests
./start-dev.sh                                      # run with hot reload on http://127.0.0.1:8000
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Version history: [CHANGELOG.md](CHANGELOG.md).

## License

JobFinder is licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)**. In plain words: you may use, study and modify it for **personal and other non-commercial purposes** (hobby and private use, research, education, charities, public institutions). **Use by a company for commercial purposes requires my prior written permission**: contact me through my GitHub profile, [@Rokai-Jibe](https://github.com/Rokai-Jibe). This is a *source-available* licence, **not** an OSI-approved open-source licence. This summary is not legal advice; the licence text applies.

## Disclaimer

JobFinder is an independent project and is not affiliated with any employer, job board or AI provider. Results are generated automatically and may be incomplete or wrong. The software is vibe coded using AI.
