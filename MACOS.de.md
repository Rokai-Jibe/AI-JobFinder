# JobFinder unter macOS

[English version → MACOS.md](MACOS.md) · [Zurück zur README](README.de.md) · Windows: [WINDOWS.de.md](WINDOWS.de.md)

> **Status: Beta.** Täglich im Einsatz auf einem **Intel-Mac mit macOS 15** und Docker Desktop. **Apple Silicon (M1/M2/M3 ...) ist nicht geprüft** (das Programm-Image wird für den Prozessor deines Macs gebaut, aber dort hat es noch niemand getestet).

**Kurz:** Docker Desktop installieren, ZIP herunterladen und entpacken, **`JobFinder.command` doppelklicken**. Es erledigt alles (siehe unten). Zum vollständigen Entfernen `Uninstall_JobFinder.command` doppelklicken.

## Was dein Mac braucht

| | |
|---|---|
| Docker | **Docker Desktop**: <https://www.docker.com/products/docker-desktop/> (für private Nutzung kostenlos) |
| Arbeitsspeicher | mindestens **4 GB** (8 GB oder mehr sind für Suchen mit dem Browser angenehmer) |
| Festplatte | etwa **5 GB** frei (das Programm-Image hat ~1,5 GB) |
| Browser | Chrome, Edge oder Brave (die bekanntesten), oder **Safari** (funktionierte auf dem Mac des Autors) |

`./jf doctor` (in einem Terminal im JobFinder-Ordner) prüft deinen Mac und ändert nichts.

## Installation (Schritt für Schritt)

1. **Docker Desktop installieren**, öffnen, die Bedingungen akzeptieren und warten, bis die Engine läuft.
2. **ZIP herunterladen** (`JobFinder-<Version>.zip`) von der [Releases-Seite](https://github.com/Rokai-Jibe/AI-JobFinder/releases) und per Doppelklick entpacken. Den entpackten Ordner dorthin legen, wo JobFinder bleiben soll (z. B. Programme oder Dokumente; **danach nicht löschen**: die Daten liegen in Docker, die Skripte aber hier).
3. **`JobFinder.command` doppelklicken.**
   - **Nur beim ersten Mal:** macOS meldet, die Datei „nicht überprüfen“ zu können, weil sie aus dem Internet stammt und nicht mit einem Apple-Entwicklerkonto signiert ist. **Rechtsklick auf `JobFinder.command` > Öffnen > Öffnen.** (Oder: Systemeinstellungen > Datenschutz & Sicherheit > „Trotzdem öffnen“.) Die Datei ist reiner Text: du kannst sie vorher im Editor lesen. Passiert gar nichts, öffne ein Terminal im Ordner und führe `chmod +x JobFinder.command jf` aus.
   - Ein Terminal-Fenster öffnet sich und das Skript: prüft deinen Mac; startet Docker Desktop, falls es nicht läuft; erzeugt `.env.home` mit zufälligen Geheimnissen (**die Zeile `APP_ENCRYPTION_KEY=` in deinen Passwortmanager kopieren**: ohne sie kann eine wiederhergestellte Sicherung die gespeicherten API-Schlüssel nicht lesen); baut und startet JobFinder (**der erste Bau dauert mehrere Minuten: das Fenster nicht schließen**); fragt nach einem E-Mail-förmigen Namen für dein Administratorkonto (irgendein `name@example.com`, es wird nie eine E-Mail gesendet) und einem Passwort; und öffnet die App in Chrome, Edge oder Brave, falls du einen hast. Hast du keinen, bietet es die Download-Seiten an und öffnet sonst deinen Standardbrowser (Safari).
4. Weiter mit **Erste Schritte in der App** in der [README](README.de.md).

## Alltag

Docker Desktop muss laufen. Nach einem Neustart startest du JobFinder wieder mit einem **Doppelklick auf `JobFinder.command`** (Geheimnisse und Daten bleiben erhalten, Erledigtes wird übersprungen). In Docker Desktop > Settings > General *Start Docker Desktop when you sign in* anhaken: die Container starten dann von selbst und die App ist einfach da.

Wie eine App nutzen: Adresse in Safari öffnen und **Ablage > Zum Dock hinzufügen**, oder in Chrome/Edge *Installieren* (siehe README).

In einem Terminal im JobFinder-Ordner:

| Befehl | Wirkung |
|---|---|
| `./jf guided` | der geführte Start (was der Doppelklick tut) |
| `./jf status` | Zustand der Dienste und letzte Sicherung |
| `./jf url` | die zu öffnende Adresse |
| `./jf stop` / `./jf down` | anhalten (behält alles) / Container entfernen (behält deine Daten) |
| `./jf admin you@example.com` | Administrator anlegen oder befördern |
| `./jf user friend@example.com` | normales Konto anlegen |
| `./jf backup` | Datenbank jetzt sichern, nach `backups/` |
| `./jf logs web` | Protokolle (`web`, `worker`, `db`, `backup`) |
| `./jf doctor` | diesen Mac prüfen |
| `./jf uninstall` | siehe unten |

### Offline-Nutzung

Das Programm braucht kein Internet, um deine Stellen anzuzeigen: Bei laufendem Docker öffnest du **`http://127.0.0.1:8000`** (beachte: `127.0.0.1`, nicht `127.0.0.0`) und meldest dich dort neu an (eine Sitzung gehört zu einer Adresse). Suchen und KI-Analysen brauchen Internet; die Tailscale-Adresse funktioniert ohne Verbindung nicht.

## Deinstallation

**`Uninstall_JobFinder.command`** doppelklicken (beim ersten Mal: Rechtsklick > Öffnen) oder `./jf uninstall` ausführen. Nichts wird entfernt, ohne dass du ein Bestätigungswort tippst:

1. JobFinder anhalten und seine Container entfernen, **meine Daten behalten**;
2. JobFinder **mit allen Daten** entfernen (bietet vorher eine Sicherung an; der Ordner `backups/` wird nie gelöscht). Es zeigt die Docker-Volumes, die gelöscht werden, und entfernt nur die zwei Volumes von JobFinder;
3. **Docker Desktop** entfernen: es startet Dockers offiziellen Deinstaller (fragt nach deinem Mac-Passwort) und entfernt Dockers eigene Restordner `~/.docker` und `~/Library/Group Containers/group.com.docker`. **Das löscht alle Docker-Container, -Images und -Volumes auf diesem Mac**, nicht nur die von JobFinder. Danach kann es `Docker.app` in den Papierkorb legen. Diese Option läuft nur auf macOS;
4. alles: 2, dann 3.

Danach den Mac neu starten. Ein kleiner Ordner `~/Library/Containers/com.docker.docker` kann übrig bleiben (macOS schützt ihn; zum Löschen braucht es Vollzugriff auf die Festplatte). Den JobFinder-Ordner anschließend von Hand löschen.

> Nutzt du auf demselben Mac noch ein anderes JobFinder oder andere Docker-Projekte, lies genau, was Option 2 und 3 auflisten, bevor du das Bestätigungswort tippst.

## Fehlerbehebung

| Symptom | Lösung |
|---|---|
| „JobFinder.command kann nicht geöffnet werden“ | Rechtsklick > Öffnen > Öffnen (beim ersten Mal). Oder `chmod +x JobFinder.command jf` im Terminal |
| „Docker was not found“ / „Docker does not answer“ | Docker Desktop installieren und starten; warten, bis die Engine läuft; erneut doppelklicken |
| „did not become healthy within 5 minutes“ | Der Mac ist ausgelastet oder langsam: eine Minute warten, `./jf status`; sonst `./jf logs web` |
| Port 8000 belegt | `JOBFINDER_PORT=` in `.env.home` ändern, dann `./jf up` |
| Ich kann mich unter `127.0.0.1` im Browser nicht anmelden | Chrome, Edge oder Brave probieren; Adresse prüfen (`http://127.0.0.1:8000`) |
| Eine Suche endet mit Speichermangel | Andere Programme schließen; `MAX_PARALLELISM=1` in `.env.home` lassen; weniger Firmen |

## Was nicht geprüft ist

Geprüft auf einem Intel-Mac (macOS 15): Docker-Start, Installation und normale Nutzung; Safari unter `127.0.0.1`. Die Logik der Skripte wird außerdem automatisch mit falschen `docker`-, `open`- und `osascript`-Programmen getestet (`tests/test_mac_launcher.py`).

**Nicht geprüft:** Apple-Silicon-Macs; andere macOS-Versionen; Firefox; der geführte Start und die Deinstallation auf einem Mac, auf dem JobFinder noch nie lief (die automatischen Tests prüfen die Logik, nicht Docker selbst).
