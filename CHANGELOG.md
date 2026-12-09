# Changelog

## 2026.12.1-beta - Windows support and one-click launchers (beta)

JobFinder can now be installed on **Windows with Docker Desktop**, and on **macOS** you simply double-click a file. Windows: verified on **one** Windows 10 22H2 PC only; Windows 11 should work but is untested (see [WINDOWS.md](WINDOWS.md)). macOS: verified on one Intel Mac (see [MACOS.md](MACOS.md)); Apple Silicon is untested.

**New**
- **macOS: double-click `JobFinder.command`** (and `Uninstall_JobFinder.command`): the same guided start and guided uninstall as on Windows. New `./jf` commands: `guided`, `doctor`, `uninstall` (existing commands are unchanged; `./jf start` is still an alias of `up`). The guided start opens Chrome, Edge or Brave if installed, and otherwise offers their download pages (Safari also works at `127.0.0.1`). Removing Docker Desktop uses Docker's official uninstaller. `./jf up` now waits up to 5 minutes for the web service on slow computers.
- **Windows launcher** `jf.cmd` (+ `jf.ps1`): the same commands as `./jf` for macOS/Linux. Double-click it for a guided start: PC check, secrets, build and start, administrator account, browser. Plain PowerShell 5.1 (built into Windows), no installer, nothing runs outside the folder and Docker.
- `jf.cmd doctor`: checks memory, Windows version, virtualization, free disk and Docker before you start.
- **Guided uninstall** `uninstall.cmd` / `jf.cmd uninstall`: remove JobFinder (keeping or deleting its data) and/or Docker Desktop with the Linux data it created. Shows what will be removed and its size, and asks you to type a word for every removal. Refuses to run outside Windows.
- `.gitattributes`: LF line endings everywhere (a CRLF shell script cannot run in the Linux containers), Windows launchers kept as CRLF.
- Tests for the launcher that run without Windows or Docker (PowerShell 7 and a fake `docker`): `tests/test_windows_launcher.py`.
- **Agnes AI** added as a provider (model Agnes 3.0 Pro).
- README and `WINDOWS.md`: offline use, memory advice for small PCs.

**Fixed**
- The **Account and Admin links were hidden on phones** and small windows. The header now wraps instead of hiding them.

**Not verified on macOS:** Apple Silicon, Firefox, other macOS versions.

**Not verified on Windows:** `jf.cmd import` and `jf.cmd restore` (they mount a file with a `C:/...` path), Tailscale on Windows, Windows 11, ARM PCs.

## 2026.12.beta - multi-user, self-hosted release

First release of the rewritten, multi-user version. It replaces the earlier single-user SQLite version (kept in the history below).

**New**
- **Multi-user accounts** with administrator role; per-user data isolation enforced by PostgreSQL row-level security; the administrator cannot see users' data or API keys.
- **Per-user encrypted API keys** (Fernet, master-key rotation) instead of keys in the server environment.
- **Background task queue and worker** (searches, discovery, classification, size estimates, reassessment): per-user progress, stop button, one active task per user, global concurrency limit, watchdogs, recovery after restarts.
- **Docker "home server" package**: hardened containers, PostgreSQL on an internal network, automatic backups, restore with safety backup, `./jf` helper, Tailscale-friendly HTTPS setup, installable as an app (web app manifest).
- **Redesigned interface**: status bar that is always visible, collapsible preference panels with summaries, notifications instead of alert boxes, German and English, mobile layout, dark mode, Admin page, account page (keys, password, JSON export, account deletion).
- **Import** of an old `jobfinder.db` from the interface or the command line (merge without overwriting, or replace; preview first; single transaction).
- **Cost control**: estimate before a run with confirmation, per-run and per-user monthly limits enforced before every AI call, live counters.
- **Crawl settings per search**: pages and offers per company.
- **Polite crawler**: `robots.txt`, shared per-site delay, shared cache of public pages, identifying User-Agent.

**Security**
- Protection against server-side request forgery for every fetch (address validation, DNS pinning, redirect checks, size caps); headless Chromium forced through a validating proxy.
- Strict content-security policy without inline scripts, CSRF protection, rate limiting and lockout, strict input validation, Excel formula neutralisation, key redaction in logs.
- See `docs/SECURITY-DESIGN.md`.

**Changed**
- Requires PostgreSQL (provided by the Docker setup) instead of SQLite.
- Command-line tools and scripts speak English.
- Default crawl limits are 20 pages and 300 offers per company (adjustable per search, up to 100 / 5000).

**Known limitations**: see the README.

---

# Earlier versions (single-user, SQLite)

## 2026-11-19 – Manuelle Stellenpflege & Firmengröße
- Additive, idempotente DB-Spalten für manuelle Stellen-Notiz/Score-Marker und Firmengrößenwert, Quelle, Notiz und Klasse. Vor einem Ersetzen der jobfinder.db Sicherung erstellen.
- Stellenkarten mit Bearbeiten-Dialog für Score, KI-Texte, Bewerbungs-/Absagedatum und Notiz; manuelle Scorewerte bleiben bei Re-Analyse geschützt. Bewerbungsstatus-Daten werden bei Statuswechseln nicht mehr unnötig gelöscht.
- Firmengrößenpflege und batchweise LLM-Schätzung aus Modellwissen mit Kosten-/Tokenzählung, Stopp-Unterstützung und Schutz manueller Werte. Keine Live-Abfrage von Kununu/LinkedIn.
- Größenchips und MA Min/Max in der Firmenliste; persistente Kombination mit Branchen-/Suchfiltern. Suchfeld für Firmenname/Stellentitel ergänzt, UND-kombiniert mit Status und Score. Export enthält Absagedatum und Notiz.


## 2026-11-20 – Recherchebasierte Firmengrößenschätzung
- Firmengrößen zuerst aus öffentlichen Unternehmenswebseiten recherchieren: Startseite, intern verlinkte Über-uns/Unternehmen/Karriere/Impressum-Seiten sowie die hinterlegte Karriere-URL derselben Domain. Nur HTML/Texte, mit Timeouts, begrenzter Antwortgröße, geprüften öffentlichen HTTP(S)-Zielen und Parallelität 4. Keine Kununu-/LinkedIn-Scrapes; keine externe Websuche.
- Mitarbeiterzahl-Regex vor LLM; bei ausbleibendem Treffer Haiku zur Extraktion aus kompakten Website-Auszügen, danach einzeln Modellwissen als Fallback. Quelle, Konfidenz und Standort- oder Gesamtzahlhinweis in den bestehenden `employees_*`-Feldern.
- Fehlerhafte/markdown-umgebene Antworten, Objekt-/Array-Ausgaben sowie Fehler pro Firma werden toleriert; Einzelfehler stoppen Folgeverarbeitung nicht. Einzel-Firmen-Prompts, großzügiges Tokenbudget, Timeouts, moderater Parallelismus, Fortschrittslogs und Kosten-/Tokenzählung. Checkbox-Verhalten und manueller Schutz bleiben bestehen.


## 2026-11-18 – Robuste Stellenbewertung
- Score-Auswertung akzeptiert Zahlen und numerische Texte einschließlich Prozentzeichen/Dezimalkomma; null/fehlende Werte bleiben ungültig, Score 0 ist gültig und Werte außerhalb 0–100 werden begrenzt. Gängige Score-Schlüssel werden erkannt.
- Stellen-Zuordnung toleriert fehlende Modell-IDs nur bei eindeutiger URL/Titel-Übereinstimmung; ID-Konflikte werden diagnostiziert. Batch-Retries betreffen nur unvollständige Stellen.
- Nach fehlgeschlagenem Einzel-Retry wird der Datensatz mit SQL-NULL-Score, Status „nicht bewertbar“ und gekürzter Begründung gespeichert; Titel und konkreter Rohfehler erscheinen im Log. Dieser Endstatus wird bei Folgeläufen nicht endlos erneut bewertet.
- Keine Schema-Migration oder Datenlöschung erforderlich; SQLite-Änderungen sind additiv und Score 0 bleibt von NULL unterscheidbar.

## 2026-11-18
- Reparierte Live-Firmensuche: Enter, Umlaute/Accents, Ort, Branche, Domain, Ergebniszähler und Löschen.
- Crawl-Unterstützung für dynamische Karriereseiten verbessert: Playwright-Scroll/Buttons/Cookie-Hinweise, XHR-JSON, kompakte Stellenlinks und HTTPX-Fallback.
- Toleranteres Stellen-JSON mit Schlüsselalternativen, leeren Ergebnissen, Repair-Retry, Chunk-Verarbeitung und Deduplizierung.
- Neue additive SQLite-Spalte und UI-Chip „Komplexe Karriereseite“ sowie optionales Spezial-Modell.
- Neue Listing-first-Suche: paginierte Listing-Seiten statt Verfolgen einzelner Angebotsseiten; bis zu 40 Seiten/1.500 Angebote, pro Seite begrenztes Timeout und Teilcrawl mit Erhalt bereits gefundener/offline ausgewerteter Angebote.
- Neue Angebote werden dedupliziert und nur einmal an die KI zur Bewertung gesendet; bekannte Stellen werden nicht erneut bewertet. UI-Schalter „Alle Stellen speichern“ (Standard an) oder nur Stellen ab Mindest-Score.
- Crawl-Protokoll meldet pro Firma gefundene Angebote/Seiten, neu und bewertet; Grenzwerte per JOBFINDER_MAX_PAGES, JOBFINDER_MAX_OFFERS und JOBFINDER_PAGE_TIMEOUT konfigurierbar.

## 2026-11-18 – Crawl-Zuverlaessigkeit
- Seiten-Timeout standardmaessig auf 45 Sekunden (bis 60 Sekunden konfigurierbar) angehoben; pro Seite begrenzte Retries und DOMContentLoaded-Start fuer Browser-Crawls.
- Pagination erkennt jetzt `p`, Seitennummern und SuccessFactors-`startrow`; Crawl beendet wiederholte/duplikatgleiche Seiten, bevor Seitenlimits aufgebraucht werden.
- Liebherr: Next.js-SSR-Hydration (`__NEXT_DATA__.hydrationData.jlpData.jobs`) wird extrahiert; relative `jobDetailPageUrl`, `externalTitle` und Ortsobjekte werden verarbeitet.
- Lindauer DORNIER: POST-Endpunkt `load_career_board_items/` wird ohne Browser-Renderwartezeit abgefragt.
- Bewertung in 8er-Batches mit eindeutiger Stellen-ID, strukturiertem JSON-Objekt und Retry/Halbierung bei fehlerhaften/fehlenden Scores. Angebote ohne gueltige Bewertung werden nicht mit erfundenem Score gespeichert oder als bewertet gezaehlt.

## 2026-11-18 – Portal-Crawl-Fix & erneute Bewertung
- Liebherr: Query-Parameter (insbesondere `filter` und `jobcountry`) bleiben bei `p`-Pagination erhalten. Die canonicalen SSR-Objekte aus `jlpData.jobs` werden ohne Navigation/Fasset-JSON ausgewertet; Standard-Seitenlimit auf 60 (415 Filtertreffer brauchen 42 Seiten) angehoben.
- Dornier: POST auf `load_career_board_items/` wird jetzt bereits im HTTP-Fetcher ausgeführt, bevor Browser-Rendering erwogen wird; explizite Stellenportal-URL wird auch ohne HTML-Erkennungsmarker erkannt.
- Bewertungs-Deduplizierung: bekannte Stellen mit fehlendem Score oder fehlender/„noch prüfen“-Begründung werden erneut an die Bewertung gegeben; vollständig bewertete IDs bleiben dedupliziert. Log zeigt Anzahl übersprungener bewerteter Datensätze.
- Live-Verifiziert über `Crawler.crawl_jobs`: Liebherr 414 gefundene eindeutige Stellen in 43 Seiten, Dornier 17 in 1 Seite; siehe bekannte Einschränkung (Liebherr-Anzahl weicht von SSR-Trefferzähler ab).

## 2026-11-20 – Größenmodus ohne KI und GitHub-Vorbereitung
- Firmengrößenermittlung um Modus „Ohne KI (kostenlos)“ erweitert: JSON-LD `numberOfEmployees`, deutsch/englische Regex-Treffer und vorsichtige Wikidata-P1128-Abfrage mit User-Agent, Einzelanfrage-Limit und eindeutigem Label-Match. KI-Auswertung/Modellwissen nur auf ausdrückliche Auswahl als Fallback.
- Unterseiten-Auswahl erweitert, Redirects erlaubt; Größenquelle wird im Firmenlisten-Chip/Titel angezeigt. Kununu/LinkedIn werden nicht automatisiert abgerufen; manuelle Google-Suchlinks im Firmenlisten-Popup. Schätzbutton trägt „Beta“.
- README, MIT-Platzhalter-Lizenz, .gitignore, .env.example, Abhängigkeiten sowie Startskripte für macOS/Linux/Windows ergänzt. Setup erstellt `.env` ohne Secrets und löscht keine Datenbank.
