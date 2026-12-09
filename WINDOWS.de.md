# JobFinder unter Windows

[English version → WINDOWS.md](WINDOWS.md) · [Zurück zur README](README.de.md)

> **Status: Beta.** Geprüft auf **einem** PC: Windows 10 22H2, 8 GB Arbeitsspeicher, Intel Core m3 (ein langsamer, sparsamer Prozessor), Docker Desktop mit WSL-2-Backend. Die Installation dauerte dort etwa 5 Minuten; Anmeldung und normale Nutzung funktionierten. **Windows 11 ist ungetestet**, ARM-PCs ebenso. Siehe [Was nicht geprüft ist](#was-nicht-geprüft-ist).

Unter Windows läuft JobFinder wie auf dem Mac: in Docker. Statt `./jf` benutzt du **`jf.cmd`**. Dahinter steckt ein kleines, lesbares PowerShell-Skript (`jf.ps1`), das nichts außerhalb dieses Ordners und von Docker anfasst.

## Was dein PC braucht

Das sind die Anforderungen von Docker Desktop selbst (prüfe die [offizielle Seite](https://docs.docker.com/desktop/setup/install/windows-install/), sie ändern sich):

| | |
|---|---|
| Windows | 10 64-Bit **22H2 (Build 19045)** oder Windows 11. Windows 10 hat seit Oktober 2025 keinen regulären Microsoft-Support mehr; Docker unterstützt nur Windows-Versionen, die Microsoft noch pflegt. Unter Windows 10 ist also damit zu rechnen, dass die Unterstützung endet. |
| Arbeitsspeicher | **8 GB** (Mindestangabe von Docker). Mit 4–6 GB startet das Programm vielleicht, aber eine Suche mit dem Browser kann den Speicher sprengen. |
| Prozessor | 64-Bit mit **aktivierter Virtualisierung** im BIOS/UEFI (Intel VT-x / AMD-V). |
| Festplatte | etwa **10 GB** frei (allein das Programm-Image hat ~1,5 GB). |
| Edition | Dockers Liste nennt Pro, Enterprise und Education. Home wird meist mit dem WSL-2-Backend genutzt, steht aber nicht in dieser Liste. |

**`jf.cmd doctor`** prüft deinen PC jederzeit und ändert nichts.

## Installation (Schritt für Schritt)

1. **Docker Desktop installieren:** <https://www.docker.com/products/docker-desktop/>.
   - Wähle das **WSL-2**-Backend und, falls gefragt, die Installation nur für deinen Benutzer (kein Administrator nötig, außer einmalig zum Aktivieren von WSL 2: Windows verlangt eventuell einen Neustart).
   - Docker Desktop starten, die Bedingungen akzeptieren (für private Nutzung kostenlos) und warten, bis **Engine running** erscheint.
   - In einem Terminal sollte `wsl --version` Version 2.1.5 oder neuer zeigen; sonst `wsl --update` in einem als Administrator geöffneten Terminal.
2. **JobFinder holen:** die ZIP-Datei (`JobFinder-<Version>.zip`) von der [Releases-Seite](https://github.com/Rokai-Jibe/AI-JobFinder/releases) herunterladen.
   - Rechtsklick auf die ZIP > **Eigenschaften** > **Zulassen** anhaken > OK (sonst markiert Windows jede Datei), dann Rechtsklick > **Alle extrahieren**.
   - Die entpackten Ordner öffnen, bis du `jf.cmd` siehst, und **diesen Ordner in einen kurzen Pfad ohne Sonderzeichen verschieben**, zum Beispiel `C:\JobFinder` (kein `&`).
3. **`jf.cmd` doppelklicken.** Es:
   - prüft deinen PC (wie `jf.cmd doctor`),
   - erzeugt `.env.home` mit zufälligen Geheimnissen (**die Zeile `APP_ENCRYPTION_KEY=` in deinen Passwortmanager kopieren**: ohne sie kann eine wiederhergestellte Sicherung die gespeicherten API-Schlüssel nicht lesen),
   - baut und startet alles (der erste Bau lädt etwa 1 GB: **5 Minuten bei guter Verbindung, bis zu 30 auf einem langsamen PC; das Fenster nicht schließen**),
   - fragt nach einem E-Mail-förmigen Namen für dein Administratorkonto (irgendein `name@example.com`; es wird nie eine E-Mail gesendet) und einem Passwort,
   - öffnet <http://127.0.0.1:8000> im Browser.

   *Windows SmartScreen kann „Der Computer wurde durch Windows geschützt“ melden, weil die Skripte nicht signiert sind: **Weitere Informationen > Trotzdem ausführen**. Die Skripte sind reiner Text: Öffne `jf.cmd` und `jf.ps1` im Editor, wenn du sie vorher lesen möchtest.*
4. Weiter mit **Erste Schritte in der App** in der [README](README.de.md).

Nutze **Edge oder Chrome** mit <http://127.0.0.1:8000> (Firefox ist ungetestet).

## Alltag

Docker Desktop muss laufen. Nach einem Neustart startest du JobFinder wieder mit einem **Doppelklick auf `jf.cmd`** (Geheimnisse und Daten bleiben erhalten). In Docker Desktop > Settings > General kannst du *Start Docker Desktop when you sign in* anhaken; die Container starten dann von selbst.

In einem Terminal im JobFinder-Ordner:

| Befehl | Wirkung |
|---|---|
| `jf.cmd` | geführter Start (auch was ein Doppelklick tut) |
| `jf.cmd status` | Zustand der Dienste und letzte Sicherung |
| `jf.cmd url` | die zu öffnende Adresse |
| `jf.cmd stop` / `jf.cmd down` | anhalten (behält alles) / Container entfernen (behält deine Daten) |
| `jf.cmd admin you@example.com` | Administrator anlegen oder befördern |
| `jf.cmd user friend@example.com` | normales Konto anlegen |
| `jf.cmd passwd EMAIL` / `jf.cmd users` | Passwort ändern / Konten auflisten |
| `jf.cmd backup` | Datenbank jetzt sichern, nach `backups\` |
| `jf.cmd logs web` | Protokolle (`web`, `worker`, `db`, `backup`) |
| `jf.cmd doctor` | diesen PC prüfen |
| `jf.cmd uninstall` | siehe unten |

Suchen laufen **nacheinander** und brauchen Speicher. Auf einem kleinen PC: andere Programme schließen, `MAX_PARALLELISM=1` in `.env.home` lassen und mit wenigen Firmen beginnen.

### Offline-Nutzung

Das Programm selbst braucht kein Internet: Bei laufendem Docker öffnest du **<http://127.0.0.1:8000>** (beachte: `127.0.0.1`) im Browser, um deine Stellen und Bewerbungsstände anzusehen. Dort meldest du dich neu an (eine Sitzung gehört zu einer Adresse). Suchen und KI-Analysen brauchen Internet. Die Tailscale-Adresse funktioniert ohne Verbindung nicht.

### Zugriff vom Handy

Wie auf dem Mac: Tailscale auf PC und Handy installieren, in einem Terminal `tailscale serve --bg 8000` ausführen, die ausgegebene Adresse bei `APP_BASE_URL=` in `.env.home` eintragen, dann `jf.cmd up`. (Unter Windows nicht geprüft; es gilt der README-Abschnitt „Vom Handy und anderen Rechnern nutzen: Tailscale“.) Der PC muss eingeschaltet und wach sein.

## Sicherungen, Updates

- Sicherungen entstehen täglich in `backups\` neben `jf.cmd` (14 Tage aufbewahrt). **Kopiere diesen Ordner und deinen `APP_ENCRYPTION_KEY` an einen sicheren Ort.**
- **Update:** neue ZIP-Datei herunterladen, zulassen und entpacken, ihre Dateien **über** den alten Ordner kopieren (`.env.home` und `backups\` behalten) und `jf.cmd up` ausführen.
- `jf.cmd restore backups\DATEI.sql.gz` und `jf.cmd import alt.db you@example.com` gibt es, sind aber **unter Windows nicht geprüft**: vorher sichern und die Ausgabe lesen.

## Deinstallation

**`uninstall.cmd`** doppelklicken (oder `jf.cmd uninstall`). Nichts wird entfernt, ohne dass du ein Bestätigungswort tippst:

1. JobFinder anhalten und seine Container entfernen, **meine Daten behalten**;
2. JobFinder **mit allen Daten** entfernen (bietet vorher eine Sicherung an; der Ordner `backups\` wird nie gelöscht);
3. **Docker Desktop** und die dabei erzeugten Linux-Daten entfernen: das gibt Speicherplatz und Arbeitsspeicher frei. **Es löscht alle Docker-Container, -Images und -Volumes auf diesem PC**, nicht nur die von JobFinder;
4. alles: 2, dann 3.

Es zeigt, was entfernt wird und wie groß es ist, startet Dockers offiziellen Deinstaller und entfernt nur Dockers eigene Ordner und die zwei WSL-Systeme, die Docker anlegt (`docker-desktop`, `docker-desktop-data`). **Andere WSL-Systeme (Ubuntu ...) werden nie angefasst.** WSL selbst und das Windows-Feature *Virtual Machine Platform* bleiben installiert (klein; andere Programme können sie brauchen). Danach Windows neu starten. Auf einem Mac oder unter Linux weigert es sich zu laufen. Den JobFinder-Ordner anschließend von Hand löschen.

## Tipps zum Arbeitsspeicher

Docker Desktop mit WSL 2 nimmt standardmäßig bis zur Hälfte des Arbeitsspeichers. Zum Begrenzen die Datei `C:\Users\DU\.wslconfig` anlegen:

```
[wsl2]
memory=4GB
```

danach `wsl --shutdown` ausführen und Docker Desktop neu starten.

## Fehlerbehebung

| Symptom | Lösung |
|---|---|
| „Docker was not found“ / „Docker does not answer“ | Docker Desktop installieren und starten; auf *Engine running* warten; erneut ausführen |
| Docker meldet deaktivierte Virtualisierung | Intel VT-x / AMD-V (SVM) im BIOS/UEFI aktivieren |
| Meldungen zu „WSL 2 ... update“ | `wsl --update` in einem als Administrator geöffneten Terminal, dann Docker Desktop neu starten |
| `jf.cmd`-Fenster schließt sofort / „Ausführung von Skripts ist deaktiviert“ | Die Datei `jf.cmd` selbst benutzen (sie umgeht diese Einstellung für ihr eigenes Skript); `jf.ps1` nicht per Doppelklick starten |
| „did not become healthy within 5 minutes“ | Der PC ist langsam: eine Minute warten, `jf.cmd status`; sonst `jf.cmd logs web` |
| Port 8000 belegt | `JOBFINDER_PORT=` in `.env.home` ändern, dann `jf.cmd up` |
| Der erste Bau schlägt fehl oder bricht ab | Freien Speicher (10 GB) und Verbindung prüfen, `jf.cmd up` erneut ausführen (es setzt fort) |
| Eine Suche endet mit Speichermangel | Andere Programme schließen; `MAX_PARALLELISM=1`; weniger Firmen; siehe *Tipps zum Arbeitsspeicher* |
| Der Virenscanner blockiert die Skripte | Sie sind reiner, unsignierter Text: freigeben oder vorher lesen |

## Was nicht geprüft ist

Geprüft auf einem Windows-10-22H2-PC (8 GB, sparsamer Intel Core m3): Installation, Start, Anmeldung, normale Nutzung, geführte Deinstallation (Option 4). Die Logik des Starters wird außerdem automatisch ohne Windows getestet (PowerShell 7 und ein falsches `docker`).

**Nicht geprüft:** Windows 11; ARM-PCs; PCs mit weniger als 8 GB (eine Suche mit dem Browser kann scheitern); `jf.cmd import` und `jf.cmd restore`; Tailscale unter Windows; Dockers Hyper-V- und „Docker VMM“-Backends (nutze WSL 2); Windows Home.
