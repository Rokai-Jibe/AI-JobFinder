[![Buy Me A Coffee](https://img.shields.io/badge/Buy_Me_A_Coffee-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/RokaiJibe)

# JobFinder

**Selbst gehosteter KI-Assistent für die Jobsuche, mehrbenutzerfähig.** JobFinder findet Unternehmen in deiner Nähe, liest deren Karriereseiten und bewertet jede offene Stelle anhand *deines* Profils und *deiner* Kriterien. So liest du die 20 passenden Stellen statt 2.000 Anzeigen durchzublättern.

[English version → README.md](README.md)

![Version](https://img.shields.io/badge/Version-2026.12.1--beta-blueviolet) ![Lizenz](https://img.shields.io/badge/Lizenz-PolyForm%20Noncommercial%201.0.0-blue) ![Selbst gehostet](https://img.shields.io/badge/selbst%20gehostet-Docker-informational)

![JobFinder Übersicht](docs/screenshots/dashboard-de.png)

> **Status: Beta.** Es funktioniert und wird vom Autor täglich genutzt, hat aber noch Ecken und Kanten (siehe [Bekannte Einschränkungen](#bekannte-einschränkungen)). Sichere deine Daten und prüfe die Preise deines KI-Anbieters, bevor du große Läufe startest.

---

## Was JobFinder kann

- **Unternehmen finden** rund um einen Ort deiner Wahl (OpenStreetMap, optional Google Maps), nach Branche gruppiert.
- **Karriereseiten lesen**, auch solche mit JavaScript (Headless-Chromium), mit Seitenumbruch und gängigen Jobportalen. Der Crawler ist *höflich*: beachtet `robots.txt`, wartet zwischen Anfragen, speichert öffentliche Seiten zwischen und nennt seine Kontaktadresse.
- **Stellen mit KI bewerten** mit *deinem eigenen* API-Schlüssel (Anthropic Claude, Google Gemini, OpenAI, DeepSeek, OpenRouter, Qwen/DashScope, Agnes AI): Gesamt-, Profil- und Kriterien-Score samt kurzer Begründung. Bereits bewertete Stellen werden nicht erneut bewertet.
- **Kosten im Griff**: Kostenschätzung vor jedem Lauf, Limit pro Lauf, Monatslimit pro Nutzer und ein Live-Kostenzähler.
- **Bewerbungen verwalten**: Status (offen, gemerkt, beworben, Absage, ausgeblendet), Notizen, Daten, manuelle Änderungen, die die KI nie überschreibt, Excel-Export.
- **Läuft im Hintergrund**: Suche vom Handy starten, Bildschirm aus, später zurückkommen. Ein Fortschrittsbalken bleibt oben sichtbar.
- **Mehrbenutzerfähig**: Jedes Konto sieht ausschließlich seine eigenen Daten (durchgesetzt durch PostgreSQL Row-Level-Security, nicht nur durch Anwendungscode). Die Administration verwaltet Konten, Limits und KI-Modelle, **sieht aber weder Profile, Firmen, Stellen noch API-Schlüssel**.
- **Privat von Grund auf**: selbst gehostet, API-Schlüssel verschlüsselt gespeichert, keine Analyse-Tools, keine Fremd-Skripte.
- **Mobil nutzbar** und wie eine App installierbar. Oberfläche auf Deutsch und Englisch.

## Screenshots

| Suche läuft (Fortschritt, Kosten, Protokoll) | Einstellungen (einklappbar) |
|---|---|
| ![Suche läuft](docs/screenshots/search-running-de.png) | ![Einstellungen](docs/screenshots/preferences.png) |

| Auf dem Handy | Dunkler Modus |
|---|---|
| <img src="docs/screenshots/mobile.png" width="300" alt="Mobile Ansicht"> | ![Dunkler Modus](docs/screenshots/dashboard-dark.png) |

| Konto: API-Schlüssel, Export, Import | Administration |
|---|---|
| ![Konto](docs/screenshots/account.png) | ![Admin](docs/screenshots/admin.png) |

*Alle Screenshots zeigen erfundene Demodaten (teils englische Oberfläche).*

## So funktioniert es

```
 Handy / Laptop ──(Tailscale, verschlüsselt)──▶ HTTPS ──▶ [ web ] ──▶ [ PostgreSQL ]   (internes Netz, kein Internet)
                                                             │              ▲
                                                             ▼              │
                                                      [ worker ] ───────────┘   Suchläufe, Crawling, Headless-Chromium
                                                                                (alle Anfragen gefiltert, private Netze gesperrt)
                                                      [ backup ] ──▶ ./backups    (tägliche Datenbanksicherung)
```

Alles läuft in Docker auf *einem* Rechner von dir. Von deinen anderen Geräten erreichst du es über ein privates VPN (Empfehlung: Tailscale, siehe unten). Nichts wird ins Internet freigegeben.

## Voraussetzungen

- Ein Rechner, den du laufen lassen kannst: **macOS** (getestet), **Windows 10/11** (Beta: auf einem Windows-10-PC geprüft, siehe [WINDOWS.de.md](WINDOWS.de.md)), **Linux** (sollte funktionieren, ungetestet). Ein Raspberry Pi 4/5 (64 Bit) *könnte* funktionieren, ist aber **nicht verifiziert**.
- **Docker** (Docker Desktop unter Mac/Windows, Docker Engine + Compose unter Linux).
- Mindestens **4 GB RAM** und etwa **3 GB** freier Speicher (das Image hat ~1,5 GB). Unter Windows verlangt Docker Desktop selbst **8 GB** RAM und etwa 10 GB Festplatte: siehe [WINDOWS.de.md](WINDOWS.de.md).
- Ein **API-Schlüssel** mindestens eines KI-Anbieters. Die Kosten stellt *dein* Anbieter in Rechnung. Nach Erfahrung des Autors kostet ein kompletter Lauf mit einem kleinen Modell wenige Cent; das hängt aber von Modell und Firmenzahl ab. JobFinder zeigt eine Schätzung und erzwingt deine Limits.
- *Optional, aber empfohlen:* [Tailscale](https://tailscale.com), um JobFinder vom Handy zu nutzen.

## Schnellstart (Schritt für Schritt)

> **Am einfachsten:** nach der Installation von Docker Desktop **doppelklickst** du auf dem Mac `JobFinder.command` ([MACOS.de.md](MACOS.de.md)) bzw. unter Windows `jf.cmd` ([WINDOWS.de.md](WINDOWS.de.md)). Es prüft deinen Rechner, erzeugt die Geheimnisse, startet alles, legt deinen Administrator an und öffnet die App. Die manuellen Schritte unten tun dasselbe im Terminal (macOS / Linux); unter Windows ersetzt `jf.cmd` das `./jf`.

1. **Docker installieren** und starten. Warten, bis Docker „läuft“ anzeigt.
   - macOS / Windows: <https://www.docker.com/products/docker-desktop/>
   - Linux: <https://docs.docker.com/engine/install/> (mit Compose-Plugin)
2. **JobFinder holen** und ein Terminal im Ordner öffnen:
   ```bash
   git clone https://github.com/Rokai-Jibe/AI-JobFinder.git
   cd AI-JobFinder
   ```
   (oder ZIP von GitHub laden, entpacken und in den Ordner wechseln).
3. **Konfiguration erzeugen** (zufällige Geheimnisse werden automatisch erstellt):
   ```bash
   ./jf init
   ```
   **Kopiere die ausgegebene Zeile `APP_ENCRYPTION_KEY=…` in deinen Passwortmanager.** Ohne sie kann eine wiederhergestellte Sicherung die gespeicherten API-Schlüssel nicht mehr lesen.
4. **Alles starten** (beim ersten Mal wird das Image gebaut: mehrere Minuten):
   ```bash
   ./jf up
   ```
5. **Administrator-Konto anlegen** (eine Adresse der Form `name@example.com`; es wird nie eine E-Mail verschickt):
   ```bash
   ./jf admin du@example.com
   ```
6. **App öffnen** im Browser: <http://127.0.0.1:8000> und anmelden. Chrome, Edge und Brave sind am bekanntesten; **Safari** funktionierte unter dieser Adresse ebenfalls (auf einem Mac geprüft); Firefox ist ungetestet.
   *Für andere Geräte zuerst Tailscale-HTTPS einrichten (nächster Abschnitt).*

   **Offline (ohne Internet, z. B. im Zug):** Das Programm braucht kein Internet, um deine Stellen anzuzeigen. Bei laufendem Docker öffnest du **`http://127.0.0.1:8000`** (beachte: `127.0.0.1`, nicht `127.0.0.0`) im Browser und meldest dich neu an (eine Sitzung gehört zu einer Adresse). Die Tailscale-Adresse funktioniert offline nicht; Suchen und KI-Analysen brauchen Internet. Tipp: In Docker Desktop *Start Docker Desktop when you sign in* anhaken, damit das Programm nach einem Neustart bereitsteht.

### Erste Schritte in der App

1. **Mein Konto → API-Schlüssel:** Schlüssel deines KI-Anbieters einfügen (wird verschlüsselt gespeichert und nie wieder angezeigt).
2. **1. Mein Profil:** Lebenslauf oder Kompetenzen einfügen. **2. Sucheinstellungen:** Standort, maximale Fahrzeit und Beschreibung der idealen Stelle.
3. **3. Firmen:** Firmen manuell hinzufügen oder mit *Firmen neu entdecken* Firmen in deiner Nähe finden.
4. **4. KI-Modell:** ein Modell wählen (zum Start reicht ein günstiges). Ein paar Firmen auswählen und **Suche starten** klicken.
5. Fortschritt im Balken oben beobachten. Danach nach Score sortieren und die besten Stellen mit **Zur Stelle** öffnen.

Du kommst von der alten Einzelplatz-Version? Alte `jobfinder.db` importieren: **Mein Konto → Daten importieren** (erst Vorschau, nichts wird ohne Bestätigung geschrieben) oder `./jf import pfad/zur/jobfinder.db du@example.com --dry-run`.

## Vom Handy und anderen Rechnern nutzen: Tailscale (empfohlen)

[Tailscale](https://tailscale.com) ist ein privates VPN zwischen *deinen* Geräten. Es braucht keinen Domainnamen, keine Router-Konfiguration und keinen offenen Port; der kostenlose Tarif genügt. Außerdem liefert es echte HTTPS-Zertifikate, die JobFinder benötigt (sichere Cookies).

1. Tailscale auf dem Rechner mit JobFinder **und** auf Handy/Laptop installieren und mit demselben Konto anmelden.
2. In der Tailscale-Verwaltung (<https://login.tailscale.com/admin/dns>) **MagicDNS** und **HTTPS Certificates** aktivieren.
3. Auf dem JobFinder-Rechner die App privat im eigenen Tailnet veröffentlichen:
   ```bash
   tailscale serve --bg 8000
   ```
   Es erscheint eine Adresse wie `https://mein-rechner.tail1234.ts.net`. (Unter macOS legt die App `tailscale` nicht in den PATH; nutze `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg 8000`.)
4. JobFinder die Adresse mitteilen. Neu: `./jf init https://mein-rechner.tail1234.ts.net`; bestehend: `APP_BASE_URL` in `.env.home` ändern und `./jf up` ausführen.
5. Diese Adresse auf dem Handy öffnen (Tailscale muss dort verbunden sein) und anmelden.

> ⚠️ **Es funktioniert nur, solange das VPN aktiv und der Rechner eingeschaltet ist.** JobFinder ist nur erreichbar, wenn (a) der Rechner **eingeschaltet und wach** ist, (b) Docker läuft und (c) Tailscale auf beiden Geräten verbunden ist. Geht der Rechner in den Ruhezustand, ist die App nicht mehr erreichbar und ein laufender Suchlauf wird **unterbrochen** („Unterbrochen“): einfach erneut starten, sobald der Rechner wieder wach ist. Vom Handy aus lässt sich ein schlafender Rechner nicht aufwecken. Bei langen Läufen den Rechner wach halten (macOS: `caffeinate -i` im Terminal oder die Energiespar-Einstellung; Windows/Linux: Energieoptionen) oder JobFinder auf einem kleinen, durchlaufenden Gerät betreiben.
>
> **Kein** `tailscale funnel` verwenden: Damit wäre JobFinder öffentlich im Internet erreichbar.

*Browser-Tipp:* Browser mit eingebautem VPN oder „sicherem DNS“ (z. B. Opera) können `*.ts.net`-Namen oft nicht auflösen. Diese Funktionen für die Seite ausschalten oder Safari/Chrome nutzen.

## Wie eine native App nutzen (optional)

JobFinder lässt sich als App installieren: eigenes Fenster und Dock-/Startsymbol, ohne Adressleiste, Tabs und Lesezeichen, Vollbild möglich, dein normaler Browser bleibt getrennt.

- **Mac – Safari (macOS 14 Sonoma oder neuer):** JobFinder-Adresse in Safari öffnen, anmelden, dann **Ablage → Zum Dock hinzufügen…**, Namen „JobFinder“ behalten, **Hinzufügen**. Vollbild: grüner Knopf oder `Ctrl`+`Cmd`+`F`. Wechseln mit `Cmd`+`Tab` oder Trackpad-Gesten wie bei jeder App.
- **Mac / Windows / Linux – Chrome oder Edge:** Adresse öffnen, dann Installieren-Symbol in der Adressleiste oder Menü **⋮ → Streamen, speichern und teilen → JobFinder installieren…** (Edge: **Apps → Diese Website als App installieren**).
- **iPhone / iPad – Safari:** **Teilen → Zum Home-Bildschirm.**
- **Android – Chrome:** **⋮ → App installieren.**

Hinweise: Die installierte App hat eine eigene Sitzung, du meldest dich also einmal darin an. Links zu Stellenanzeigen öffnen sich im Standardbrowser (Safari) bzw. in einem kleinen Fenster (Chrome). Rechner, Docker und Tailscale müssen weiterhin laufen, genau wie oben.

## Alltägliche Befehle

Im Projektordner ausführen.

| Befehl | Wirkung |
|---|---|
| `./jf up` | Bauen und starten (wendet auch Updates und Datenbank-Migrationen an) |
| `./jf status` | Zustand der Dienste und letzte Sicherung |
| `./jf stop` / `./jf down` | Stoppen / Container entfernen (Daten bleiben erhalten) |
| `./jf logs [web\|worker\|db\|backup]` | Protokolle anzeigen |
| `./jf admin EMAIL` | Administrator anlegen oder befördern |
| `./jf user EMAIL` | Normales Konto anlegen (ohne E-Mail) |
| `./jf passwd EMAIL` | Neues Passwort für ein Konto setzen |
| `./jf users` | Konten auflisten |
| `./jf backup` | Datenbank jetzt sichern |
| `./jf restore DATEI` | Sicherung wiederherstellen (vorher wird eine Sicherheitskopie erstellt) |
| `./jf import DB EMAIL [--dry-run\|--replace]` | Alte `jobfinder.db` importieren |

### Konten

Die Registrierung ist standardmäßig **geschlossen**: Die Administration legt Konten an, auf der **Admin**-Seite (*Benutzer anlegen*) oder mit `./jf user`. Jedes Konto sieht nur seine eigenen Daten. Es gibt keinen E-Mail-Server; „Passwort vergessen“ ist daher ausgeblendet, die Administration setzt ein neues Passwort (*Passwort setzen* oder `./jf passwd`). Registrierung per E-Mail: siehe `docs/OPERATIONS.md`.

### Sicherungen

Eine Datenbanksicherung wird **automatisch** mindestens alle 24 Stunden nach `./backups` geschrieben (auch nach dem Aufwachen des Rechners) und 14 Tage aufbewahrt. Setze `BACKUP_DIR` in `.env.home` auf einen Ordner, den dein NAS oder dein Cloud-Sync erfasst. Eine Sicherung enthält alle Nutzerdaten, die API-Schlüssel (**verschlüsselt**) und Passwort-Hashes, aber **nicht** `.env.home`.

**Zwei Dinge gehören außerhalb des Rechners:** die Zeile `APP_ENCRYPTION_KEY` und eine Kopie von `.env.home`. Teste einmal eine Wiederherstellung (`./jf restore backups/jobfinder-….sql.gz`).

### Aktualisieren

```bash
./jf backup
git pull          # oder neue Version herunterladen
./jf up
```

Mehr (Ordner verschieben, Schlüsselrotation, alle Einstellungen, Fehlersuche): [docs/OPERATIONS.md](docs/OPERATIONS.md) (englisch).

## Konfiguration

`./jf init` erzeugt `.env.home` aus [`.env.home.example`](.env.home.example). Die wichtigsten Einstellungen:

| Einstellung | Standard | Bedeutung |
|---|---|---|
| `APP_BASE_URL` | `https://localhost` | HTTPS-Adresse, unter der du die App öffnest (deine Tailscale-Adresse) |
| `MAX_RUN_COST_USD` / `MAX_USER_MONTH_COST_USD` | 5 / 30 | KI-Kostenlimits (auch auf der Admin-Seite änderbar) |
| `MAX_CONCURRENT_RUNS` / `MAX_PARALLELISM` | 1 / 2 | Gleichzeitige Läufe / Firmen parallel (auf größeren Rechnern erhöhen) |
| `JOBFINDER_MAX_PAGES` / `JOBFINDER_MAX_OFFERS` | 20 / 300 | Standard für gelesene Seiten und Angebote je Firma (auch je Suche im Formular einstellbar; max. 100 / 5000) |
| `BACKUP_DIR`, `BACKUP_KEEP_DAYS` | `./backups`, 14 | Ziel und Aufbewahrungsdauer der Sicherungen |
| `CRAWLER_CONTACT` | *(Projekt-URL)* | **Trage hier deinen eigenen Kontakt ein.** Er wird Websites im User-Agent des Crawlers mitgeteilt |

Variablen in deiner Shell überschreiben `.env.home`, wenn Docker startet. Prüfe bei unerwarteten Werten `env | grep JOBFINDER`.

## Kosten und KI-Anbieter

Du zahlst deinen KI-Anbieter direkt; JobFinder berechnet nichts. Schlüssel werden pro Nutzer auf der Kontoseite eingegeben und verschlüsselt gespeichert. Unterstützt: Anthropic (Claude), Google (Gemini), OpenAI, DeepSeek, OpenRouter, DashScope (Qwen), Agnes AI; Google Maps ist für die Firmensuche optional. Modellliste und Preise (USD je Million Tokens) liegen in der Datenbank und sind auf der **Admin**-Seite änderbar; die mitgelieferten Preise ([`models.json`](models.json)) sind **Richtwerte und nicht garantiert aktuell: prüfe die Preisliste deines Anbieters**.

Kostenkontrolle: Schätzung vor jedem Lauf (mit Bestätigung bei Überschreitung deines Limits), hartes Limit pro Lauf (der Lauf stoppt selbst), Monatslimit pro Nutzer und Live-Zähler in der oberen Leiste.

## Datenschutz und Sicherheit

- **Deine Daten bleiben auf deinem Rechner.** Den Rechner verlassen: Profiltext, Kriterien und Auszüge von Stellenanzeigen gehen an den gewählten KI-Anbieter (mit deinem Schlüssel); Anfragen an Firmenwebsites; Ortsangaben an OpenStreetMap/Nominatim und, nur mit eigenem Schlüssel, an Google Maps.
- **Trennung der Nutzer** erzwingt PostgreSQL selbst (Row-Level-Security). Die Administration sieht nur Konten und Summen.
- **API-Schlüssel** sind verschlüsselt (Fernet) mit einem Hauptschlüssel, der nicht in der Datenbank liegt, werden nie über die API zurückgegeben und in Protokollen maskiert.
- **Gehärtete Container:** Nicht-Root, schreibgeschütztes Dateisystem, keine Linux-Capabilities. Die Datenbank hat keinen Internetzugang und keinen veröffentlichten Port.
- **Crawler-Schutz:** Anfragen an private/interne Adressen werden blockiert (auch DNS-Rebinding-Tricks); der Headless-Browser wird durch einen filternden Proxy geleitet.
- **Strikte Content-Security-Policy**, CSRF-Schutz, Ratenbegrenzung, Anmelde-Sperre.

Details und Grenzen: [docs/SECURITY-DESIGN.md](docs/SECURITY-DESIGN.md) (englisch). Sicherheitslücken melden: [SECURITY.md](SECURITY.md).

Die Seiten `/legal` und `/privacy` sind **Vorlagen** (`static/legal.html`, `static/privacy.html`) mit markierten Platzhaltern. Wenn du anderen Personen Zugang gibst, fülle sie aus und lass sie prüfen.

## Verantwortungsvolles Crawling

Rufe nur Websites ab, deren Nutzungsbedingungen und `robots.txt` automatisierten Zugriff erlauben. JobFinder beachtet `robots.txt`, wartet mindestens 2 Sekunden zwischen Anfragen an dieselbe Seite (für alle Nutzer gemeinsam), speichert öffentliche Seiten 12 Stunden zwischen und nennt deinen `CRAWLER_CONTACT`. Es umgeht keine Logins, Paywalls, CAPTCHAs oder andere Schutzmaßnahmen und ruft weder LinkedIn noch Kununu ab. Du bist für die rechtmäßige Nutzung verantwortlich. Dies ist keine Rechtsberatung.

## Bekannte Einschränkungen

- **Beta-Software.** Oberflächen und Datenformate können sich zwischen Versionen noch ändern.
- Die Oberfläche ist deutsch mit teilweiser englischer Übersetzung; einzelne Beschriftungen bleiben im englischen Modus deutsch. Die KI-Begründungen sind auf Deutsch.
- Manche interne Protokollmeldungen und Code-Kommentare sind französisch oder deutsch.
- Karriereseiten unterscheiden sich stark. Manche brauchen den *Browser-Modus* (langsamer, mehr Speicher); einige lassen sich gar nicht lesen. Die Suchseite eines Jobportals ist nicht dasselbe wie die Karriereseite einer Firma.
- KI-Scores sind Vorschläge und können falsch sein. Lies immer die Anzeige.
- Getestet unter macOS mit Docker Desktop und auf einem Windows-10-PC (siehe [WINDOWS.de.md](WINDOWS.de.md) dazu, was dort geprüft ist und was nicht). Linux und Raspberry Pi sind nicht verifiziert.
- Der Headless-Browser läuft in Docker ohne seine Sandbox (dort nicht möglich). Gegenmaßnahmen stehen in den Sicherheitshinweisen.

## Fehlersuche

| Symptom | Wahrscheinliche Ursache / Lösung |
|---|---|
| `./jf: no such file or directory` | Du bist nicht im Projektordner: zuerst mit `cd` hineinwechseln |
| „Cross-site request refused“ beim Anmelden | `APP_BASE_URL` passt nicht zur genutzten Adresse. In `.env.home` korrigieren, dann `./jf up` |
| Seite lädt auf dem Handy nicht | Rechner im Ruhezustand, Docker gestoppt oder Tailscale aus (`./jf status`, Tailscale-Symbol) |
| Adresse klappt in einem Browser, in einem anderen nicht | Eingebautes VPN / sicheres DNS in diesem Browser (siehe Browser-Tipp) |
| Suchlauf zeigt „Unterbrochen“ | Rechner schlief oder Docker wurde neu gestartet: Lauf erneut starten |
| Kein KI-Modell wählbar | Schlüssel unter *Mein Konto → API-Schlüssel* speichern |
| `robots.txt untersagt …` im Protokoll | Die Seite verbietet Roboter: das ist so gewollt |
| `./jf up` meldet, der Web-Dienst sei nicht gesund | `./jf logs web`; meist ein falscher Wert in `.env.home` |

## Entwicklung

```bash
docker compose -f docker-compose.dev.yml up -d db   # PostgreSQL für Tests auf Port 5433
python3 -m venv .venv-dev && .venv-dev/bin/pip install -r requirements-dev.txt
.venv-dev/bin/python -m pytest -q                   # ~350 Tests
./start-dev.sh                                      # mit Hot-Reload auf http://127.0.0.1:8000
```

Siehe [CONTRIBUTING.md](CONTRIBUTING.md). Versionshistorie: [CHANGELOG.md](CHANGELOG.md).

## Lizenz

JobFinder steht unter der **[PolyForm Noncommercial License 1.0.0](LICENSE)**. Einfach gesagt: Du darfst es für **private und andere nicht-kommerzielle Zwecke** nutzen, studieren und ändern (Hobby und Privatgebrauch, Forschung, Bildung, gemeinnützige und öffentliche Einrichtungen). **Die Nutzung durch ein Unternehmen zu kommerziellen Zwecken braucht meine vorherige schriftliche Zustimmung**: Kontakt über mein GitHub-Profil, [@Rokai-Jibe](https://github.com/Rokai-Jibe). Es ist eine *Source-available*-Lizenz, **keine** von der OSI anerkannte Open-Source-Lizenz. Diese Zusammenfassung ist keine Rechtsberatung; maßgeblich ist der Lizenztext.

## Haftungsausschluss

JobFinder ist ein unabhängiges Projekt und steht in keiner Verbindung zu Arbeitgebern, Jobbörsen oder KI-Anbietern. Ergebnisse werden automatisch erzeugt und können unvollständig oder falsch sein.
