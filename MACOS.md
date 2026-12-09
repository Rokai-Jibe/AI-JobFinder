# JobFinder on macOS

[Deutsche Version → MACOS.de.md](MACOS.de.md) · [Back to the README](README.md) · Windows: [WINDOWS.md](WINDOWS.md)

> **Status: beta.** Used daily on an **Intel Mac with macOS 15** and Docker Desktop. **Apple Silicon (M1/M2/M3...) is not verified** (the program image is built for your Mac's processor, but nobody has tested it there yet).

**Short version:** install Docker Desktop, download the ZIP, extract it, **double-click `JobFinder.command`**. It does everything (see below). To remove everything again, double-click `Uninstall_JobFinder.command`.

## What your Mac needs

| | |
|---|---|
| Docker | **Docker Desktop**: <https://www.docker.com/products/docker-desktop/> (free for personal use) |
| Memory | at least **4 GB** (8 GB or more is more comfortable for searches with the browser) |
| Disk | about **5 GB** free (the program image is ~1.5 GB) |
| Browser | Chrome, Edge or Brave (the best-known), or **Safari** (it worked on the author's Mac) |

`./jf doctor` (in a Terminal, in the JobFinder folder) checks your Mac and changes nothing.

## Install (step by step)

1. **Install Docker Desktop**, open it, accept the terms, and wait until it says the engine is running.
2. **Download the ZIP** (`JobFinder-<version>.zip`) from the [Releases page](https://github.com/Rokai-Jibe/AI-JobFinder/releases) and double-click it to extract. Move the extracted folder where you want to keep JobFinder (for example your Applications or Documents folder; **do not delete it afterwards**: your data is stored by Docker, but the scripts live here).
3. **Double-click `JobFinder.command`.**
   - **First time only:** macOS says it "cannot verify" the file, because it comes from the Internet and is not signed with an Apple developer account. **Right-click `JobFinder.command` > Open > Open.** (Or: System Settings > Privacy & Security > "Open Anyway".) The file is plain text: you can read it in TextEdit first. If nothing happens at all, open a Terminal in the folder and run `chmod +x JobFinder.command jf`.
   - A Terminal window opens and the script: checks your Mac; starts Docker Desktop if it is not running; creates `.env.home` with random secrets (**copy the `APP_ENCRYPTION_KEY=` line it prints into your password manager**: without it a restored backup cannot read the stored API keys); builds and starts JobFinder (**the first build takes several minutes: do not close the window**); asks for an e-mail-style name for your administrator account (any `name@example.com`, no e-mail is ever sent) and a password; and opens the app in Chrome, Edge or Brave if you have one. If you have none, it offers the download pages and otherwise opens your default browser (Safari).
4. Continue with **First steps in the app** in the [README](README.md#first-steps-in-the-app).

## Everyday use

Docker Desktop must be running. **Double-click `JobFinder.command`** to start JobFinder again after a restart (it keeps your secrets and data and skips what is already done). In Docker Desktop > Settings > General, tick *Start Docker Desktop when you sign in*: the containers then restart on their own and the app is simply there.

To use it like an app: open the address in Safari and **File > Add to Dock**, or in Chrome/Edge *Install* (see the README).

In a Terminal opened in the JobFinder folder:

| Command | What it does |
|---|---|
| `./jf guided` | the guided start (what the double-click does) |
| `./jf status` | state of the services and of the latest backup |
| `./jf url` | the address to open |
| `./jf stop` / `./jf down` | stop (keeps everything) / remove the containers (keeps your data) |
| `./jf admin you@example.com` | create or promote an administrator |
| `./jf user friend@example.com` | create an ordinary account |
| `./jf backup` | back up the database now, into `backups/` |
| `./jf logs web` | logs (`web`, `worker`, `db`, `backup`) |
| `./jf doctor` | check this Mac |
| `./jf uninstall` | see below |

### Offline use

The program does not need the Internet to show your jobs: with Docker running, open **`http://127.0.0.1:8000`** (note: `127.0.0.1`, not `127.0.0.0`) and sign in again there (a session belongs to one address). Searches and AI analyses need the Internet; the Tailscale address does not work without a connection.

## Uninstall

Double-click **`Uninstall_JobFinder.command`** (first time: right-click > Open) or run `./jf uninstall`. Nothing is removed unless you type a confirmation word:

1. stop JobFinder and remove its containers, **keep my data**;
2. remove JobFinder **and all its data** (it offers a backup first; the `backups/` folder is never deleted). It shows the Docker volumes it will delete, and only JobFinder's two volumes are removed;
3. remove **Docker Desktop**: it runs Docker's official uninstaller (it asks for your Mac password) and removes Docker's own leftover folders `~/.docker` and `~/Library/Group Containers/group.com.docker`. **This deletes every Docker container, image and volume on this Mac**, not only JobFinder's. It can then move `Docker.app` to the Trash. This option only runs on macOS;
4. everything: 2, then 3.

Restart the Mac afterwards. A small folder `~/Library/Containers/com.docker.docker` may remain (macOS protects it; deleting it needs Full Disk Access). Then delete the JobFinder folder by hand.

> If you also run another JobFinder or other Docker projects on the same Mac, read what option 2 and 3 list before typing the confirmation word.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "JobFinder.command cannot be opened" | Right-click > Open > Open (first time). Or `chmod +x JobFinder.command jf` in a Terminal |
| "Docker was not found" / "Docker does not answer" | Install and start Docker Desktop; wait until it says the engine is running; double-click again |
| "did not become healthy within 5 minutes" | The Mac is busy or slow: wait a minute and run `./jf status`; otherwise `./jf logs web` |
| Port 8000 already used | Change `JOBFINDER_PORT=` in `.env.home`, then `./jf up` |
| I cannot sign in at `127.0.0.1` in my browser | Try Chrome, Edge or Brave; check the address (`http://127.0.0.1:8000`) |
| A search stops with an out-of-memory error | Close other programs; keep `MAX_PARALLELISM=1` in `.env.home`; fewer companies |

## What is not verified

Verified on one Intel Mac (macOS 15): Docker start-up, install and everyday use; Safari at `127.0.0.1`. The scripts' logic is also tested automatically with fake `docker`, `open` and `osascript` programs (`tests/test_mac_launcher.py`).

**Not verified:** Apple Silicon Macs; other macOS versions; Firefox; the guided start and the uninstall on a Mac that has never had JobFinder (the automatic tests cover the logic, not Docker itself).
