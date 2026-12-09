# JobFinder on Windows

[Deutsche Version → WINDOWS.de.md](WINDOWS.de.md) · [Back to the README](README.md)

> **Status: beta.** Verified on **one** PC: Windows 10 22H2, 8 GB of memory, an Intel Core m3 (a slow, low-power processor), Docker Desktop with the WSL 2 backend. Installation took about 5 minutes there; sign-in and normal use worked. **Windows 11 is untested**, ARM PCs are untested. See [what is not verified](#what-is-not-verified).

On Windows JobFinder runs exactly as on a Mac: in Docker. You use **`jf.cmd`** instead of `./jf`. It is a small, readable PowerShell script (`jf.ps1`) that starts nothing outside this folder and Docker.

## What your PC needs

These are Docker Desktop's own requirements (check the [official page](https://docs.docker.com/desktop/setup/install/windows-install/), they change):

| | |
|---|---|
| Windows | 10 64-bit **22H2 (build 19045)**, or Windows 11. Windows 10 is no longer in Microsoft's mainstream support: Docker only supports Windows versions that Microsoft still maintains, so on Windows 10 expect it to stop being supported. |
| Memory | **8 GB** (Docker's stated minimum). With 4-6 GB the program may start, but a search with the browser can run out of memory. |
| Processor | 64-bit with **virtualization enabled** in the BIOS/UEFI (Intel VT-x / AMD-V). |
| Disk | about **10 GB** free (the program image alone is ~1.5 GB). |
| Edition | Docker's list names Pro, Enterprise and Education. Home is generally used with the WSL 2 backend, but is not named in that list. |

Run **`jf.cmd doctor`** at any time to check your PC. It changes nothing.

## Install (step by step)

1. **Install Docker Desktop**: <https://www.docker.com/products/docker-desktop/>.
   - Choose the **WSL 2** backend and, if asked, the per-user installation (no administrator needed, except once to switch on WSL 2: Windows may ask to restart).
   - Start Docker Desktop, accept its terms (free for personal use), and wait until it says **Engine running**.
   - In a terminal, `wsl --version` should show version 2.1.5 or later; if not, run `wsl --update` in a terminal opened as administrator.
2. **Get JobFinder**: download the ZIP (`JobFinder-<version>.zip`) from the [Releases page](https://github.com/Rokai-Jibe/AI-JobFinder/releases).
   - Right-click the ZIP > **Properties** > tick **Unblock** > OK (otherwise Windows flags every file), then right-click > **Extract all**.
   - Open the extracted folders until you see `jf.cmd`, and **move that folder to a short path without special characters**, for example `C:\JobFinder` (no `&`).
3. **Double-click `jf.cmd`.** It:
   - checks your PC (the same as `jf.cmd doctor`),
   - creates `.env.home` with random secrets (**copy the `APP_ENCRYPTION_KEY=` line it prints into your password manager**: without it a restored backup cannot read the stored API keys),
   - builds and starts everything (the first build downloads about 1 GB: **5 minutes on a good connection, up to 30 on a slow PC; do not close the window**),
   - asks for an e-mail-style name for your administrator account (any `name@example.com`; no e-mail is ever sent) and a password,
   - opens <http://127.0.0.1:8000> in your browser.

   *Windows SmartScreen may say "Windows protected your PC" because the scripts are not signed: click **More info > Run anyway**. The scripts are plain text: open `jf.cmd` and `jf.ps1` in Notepad if you want to read them first.*
4. Continue with **First steps in the app** in the [README](README.md#first-steps-in-the-app).

Use **Edge or Chrome** on <http://127.0.0.1:8000> (Firefox is untested).

## Everyday use

Docker Desktop must be running. **Double-click `jf.cmd`** to start JobFinder again after a restart (it keeps your secrets and data). In Docker Desktop > Settings > General you can tick *Start Docker Desktop when you sign in*; the containers then restart on their own.

In a terminal opened in the JobFinder folder:

| Command | What it does |
|---|---|
| `jf.cmd` | guided start (also what a double-click does) |
| `jf.cmd status` | state of the services and the latest backup |
| `jf.cmd url` | the address to open |
| `jf.cmd stop` / `jf.cmd down` | stop (keeps everything) / remove containers (keeps your data) |
| `jf.cmd admin you@example.com` | create or promote an administrator |
| `jf.cmd user friend@example.com` | create an ordinary account |
| `jf.cmd passwd EMAIL` / `jf.cmd users` | change a password / list accounts |
| `jf.cmd backup` | back up the database now, into `backups\` |
| `jf.cmd logs web` | logs (`web`, `worker`, `db`, `backup`) |
| `jf.cmd doctor` | check this PC |
| `jf.cmd uninstall` | see below |

Searches run **one at a time** and use memory. On a small PC: close other programs, keep `MAX_PARALLELISM=1` in `.env.home`, and start with a few companies.

### Offline use

The program itself does not need the Internet: with Docker running, open **<http://127.0.0.1:8000>** (note: `127.0.0.1`) in your browser to look at your jobs and application statuses. You sign in again there (a session belongs to one address). Searches and AI analyses need the Internet. The Tailscale address does not work without a connection.

### Phone access

Same as on a Mac: install Tailscale on the PC and the phone, run `tailscale serve --bg 8000` in a terminal, put the address it prints into `APP_BASE_URL=` in `.env.home`, then `jf.cmd up`. (Not verified on Windows; the README section "Use it from your phone and other computers: Tailscale" applies.) The PC must be on and awake.

## Backups, updates

- Backups are made daily into `backups\` next to `jf.cmd` (kept 14 days). **Copy that folder and your `APP_ENCRYPTION_KEY` somewhere safe.**
- **Update:** download the new ZIP, unblock and extract it, then copy its files **over** the old folder (keep `.env.home` and `backups\`), and run `jf.cmd up`.
- `jf.cmd restore backups\FILE.sql.gz` and `jf.cmd import old.db you@example.com` exist but are **not verified on Windows**: make a backup first and read the output.

## Uninstall

Double-click **`uninstall.cmd`** (or `jf.cmd uninstall`). Nothing is removed without you typing a confirmation word:

1. stop JobFinder and remove its containers, **keep my data**;
2. remove JobFinder **and all its data** (it offers a backup first; the `backups\` folder is never deleted);
3. remove **Docker Desktop** and the Linux data it created: this frees disk space and memory. **It deletes every Docker container, image and volume on this PC**, not only JobFinder's;
4. everything: 2, then 3.

It shows what it will remove and how big it is, runs Docker's official uninstaller, and removes only Docker's own folders and the two WSL systems Docker creates (`docker-desktop`, `docker-desktop-data`). **Other WSL systems (Ubuntu...) are never touched.** WSL itself and the Windows feature *Virtual Machine Platform* stay installed (small; other programs may use them). Restart Windows afterwards. It refuses to run on a Mac or Linux. Then delete the JobFinder folder by hand.

## Memory tips

Docker Desktop with WSL 2 takes up to half of the PC's memory by default. To cap it, create `C:\Users\YOU\.wslconfig`:

```
[wsl2]
memory=4GB
```

then run `wsl --shutdown` and start Docker Desktop again.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Docker was not found" / "Docker does not answer" | Install and start Docker Desktop; wait for *Engine running*; run again |
| Docker says virtualization is disabled | Enable Intel VT-x / AMD-V (SVM) in the BIOS/UEFI settings |
| "WSL 2 ... update" messages | `wsl --update` in a terminal opened as administrator, then restart Docker Desktop |
| `jf.cmd` window closes at once / "running scripts is disabled" | Use the `jf.cmd` file itself (it bypasses that setting for its own script); do not run `jf.ps1` by double-click |
| "did not become healthy within 5 minutes" | The PC is slow: wait a minute, `jf.cmd status`; otherwise `jf.cmd logs web` |
| Port 8000 already used | Change `JOBFINDER_PORT=` in `.env.home`, then `jf.cmd up` |
| The first build fails or stops | Check free disk space (10 GB) and your connection, run `jf.cmd up` again (it resumes) |
| A search stops with an out-of-memory error | Close other programs; `MAX_PARALLELISM=1`; fewer companies; see *Memory tips* |
| The antivirus blocks the scripts | They are plain text and unsigned: allow them, or read them first |

## What is not verified

Verified on one Windows 10 22H2 PC (8 GB, low-power Intel Core m3): install, start, sign-in, normal use, guided uninstall (option 4). The launcher's logic is also tested automatically without Windows (PowerShell 7 and a fake `docker`).

**Not verified:** Windows 11; ARM PCs; PCs with less than 8 GB (a search with the browser may fail); `jf.cmd import` and `jf.cmd restore`; Tailscale on Windows; Docker's Hyper-V and "Docker VMM" backends (use WSL 2); Windows Home.
