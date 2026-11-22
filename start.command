#!/bin/bash
cd "$(dirname "$0")" || exit 1
LOG="$PWD/setup.log"
fail(){ echo "FEHLER: $*" | tee -a "$LOG"; osascript -e 'on run argv' -e 'display dialog (item 1 of argv) buttons {"OK"} default button "OK" with icon stop' -e 'end run' "$*" 2>/dev/null || true; echo "Logdatei: $LOG"; read -r -p "Enter zum Schließen …"; exit 1; }
exec 3>&1 4>&2
exec > >(tee -a "$LOG") 2>&1
PY="$(command -v python3)" || fail "Python 3 fehlt. Installiere Python 3.10+ von https://www.python.org/downloads/"
"$PY" -c 'import sys;raise SystemExit(0 if sys.version_info >= (3,10) else 1)' || fail "Python 3.10+ wird benötigt. Installiere es von https://www.python.org/downloads/"
if [ ! -d venv ]; then "$PY" -m venv venv || fail "Virtuelle Umgebung konnte nicht erstellt werden."; fi
VPY="$PWD/venv/bin/python"
[ -x "$VPY" ] || fail "venv-Interpreter fehlt: $VPY"
HASH="$(shasum -a 256 requirements.txt | awk '{print $1}')"
if [ ! -f venv/.requirements.sha256 ] || [ "$(cat venv/.requirements.sha256)" != "$HASH" ]; then "$VPY" -m pip install -r requirements.txt || fail "Paketinstallation fehlgeschlagen."; printf '%s' "$HASH" > venv/.requirements.sha256; fi
if ! "$VPY" -c 'from playwright.sync_api import sync_playwright' >/dev/null 2>&1; then "$VPY" -m playwright install chromium || fail "Playwright Chromium Installation fehlgeschlagen."; fi
if [ ! -f .env ]; then cp .env.example .env || fail ".env konnte nicht aus .env.example erstellt werden."; osascript -e 'display dialog "Eine neue .env wurde angelegt. Optionale API-Schlüssel kannst du dort später eintragen." buttons {"OK"} default button "OK"' >/dev/null 2>&1 || true; fi
if /usr/sbin/lsof -nP -iTCP:8000 -sTCP:LISTEN >/dev/null 2>&1; then fail "Port 8000 ist belegt. Beende den anderen Server und starte erneut."; fi
"$VPY" -m uvicorn backend:app --host 127.0.0.1 --port 8000 >>"$LOG" 2>&1 & PID=$!
for i in {1..60}; do if curl -fsS http://127.0.0.1:8000/ >/dev/null; then open http://127.0.0.1:8000; wait "$PID"; exit $?; fi; if ! kill -0 "$PID" 2>/dev/null; then fail "Serverstart fehlgeschlagen."; fi; sleep 1; done
kill "$PID" 2>/dev/null || true
fail "Server wurde innerhalb einer Minute nicht erreichbar."
