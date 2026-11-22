# JobFinder

Lokale FastAPI-Anwendung zur Suche auf Karriereseiten und zum Einordnen passender Stellenangebote. Firmen-, Profil- und Bewerbungsdaten werden standardmäßig lokal in SQLite gespeichert. **Beispiel-/Konfigurationsdatei `models.json` enthält Modell-IDs und Preisrichtwerte, keine API-Geheimnisse.** `companies.json` ist eine leere Beispieldatei; persönliche lokale Daten und die Datenbank gehören nicht ins öffentliche Repository.

## Features
- Stellen-Crawling für Karriereseiten, einschließlich optionalem Playwright-Browser für JS-Portale
- Match-Bewertung per wählbarem externem oder lokalem KI-Modell
- Filter, manuelle Pflege, Favoriten, Statusverwaltung und Excel-Export
- Firmenentdeckung über OpenStreetMap; Google Maps optional
- Firmengrößen (Beta): kostenlos/ohne KI via JSON-LD, explizite Regex-Treffer und Wikidata; optionale KI-Fallbacks
- Manuelle Firmengrößen bleiben geschützt; vorhandene Werte werden nur mit aktivierter Checkbox neu geschätzt

## Voraussetzungen
Python 3.10 oder neuer (empfohlen: 3.11+), Internetverbindung und macOS/Linux/Windows. Playwright Chromium wird automatisch eingerichtet, sofern die Browser-Unterstützung benötigt wird. KI- und Google-Maps-Schlüssel sind optional.

## Quick Start
Repository-ZIP herunterladen/entpacken oder klonen, danach im Projektordner starten:
- **macOS:** `./start.command` (alternativ `bash start.sh`)
- **Windows:** `start.bat`
- **Manuell:** `python3 -m venv venv` (Windows: `py -3 -m venv venv`), aktivieren, `python -m pip install -r requirements.txt`, `python -m playwright install chromium`, `python -m uvicorn backend:app --host 127.0.0.1 --port 8000`; dann http://127.0.0.1:8000 öffnen.

Beim ersten Start wird `.env` aus `.env.example` erstellt. Werte dort nur bei Bedarf eintragen. `jobfinder.db` wird lokal angelegt und nie durch Setup-Skripte gelöscht. Profile erst auf dem eigenen Gerät eingeben.

## Konfiguration
`.env` akzeptiert `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `GROQ_API_KEY`, `DASHSCOPE_API_KEY`, optional `GOOGLE_MAPS_API_KEY`, `NOMINATIM_USER_AGENT`, `NOMINATIM_EMAIL`. Crawling-Limits: `JOBFINDER_MAX_PAGES`, `JOBFINDER_MAX_OFFERS`, `JOBFINDER_PAGE_TIMEOUT`. Nur Schlüssel der tatsächlich genutzten Dienste anlegen. `models.json` enthält öffentliche Modellkennungen und editierbare, unverbindliche Kosten-Richtwerte; vor Einsatz Anbieterpreise prüfen.

## Kosten
KI- und Kartendienst-Aufrufe können Gebühren verursachen. Ohne KI-Modus der Firmengrößenermittlung entstehen keine Modellkosten; Firmenwebsite/Wikidata-Anfragen nutzen weiterhin Internet. Lokale KI-Modelle vermeiden Anbieter-Tokengebühren, brauchen jedoch lokale Installation/Rechenleistung. Limits beim Anbieter setzen und erst kleine Läufe testen.

## Datenschutz
Die Anwendung bindet lokal an `127.0.0.1`. Datenbank, `.env`, Exporte und Backups sind per `.gitignore` ausgeschlossen. Bei KI-Funktionen werden Profil, Kriterien und/oder Webseiteninhalte an den gewählten Anbieter gesendet; für Google Maps und Geocoding gelten die jeweiligen Anbieter. Vor öffentlichem Push prüfen, dass keine persönlichen Profile, Kontaktdaten, Logs oder Datenbanken enthalten sind.

## Crawling und rechtlicher Hinweis
Nur Websites abrufen, deren Nutzung und Automatisierung nach geltendem Recht, Website-Regeln, Nutzungsbedingungen und `robots.txt` zulässig ist. Anfragen sparsam halten, Zugriffsbeschränkungen und Sperren respektieren; keine Umgehung von Login, Paywall, CAPTCHA oder technischen Schutzmaßnahmen. Keine Kununu-/LinkedIn-Seiten automatisiert abrufen; Suchlinks dienen nur der manuellen Recherche. Nutzer sind für rechtmäßige Nutzung, Datenschutz und Rechte Dritter verantwortlich. Dies ist keine Rechtsberatung.

## Lizenz
MIT; Copyright-Namens- und Jahresplatzhalter in `LICENSE` vor Veröffentlichung ersetzen.

## Bewertungsstatus „Nicht bewertbar“

KI-Scores werden auch aus numerischen Texten (z. B. `45%`) gelesen; gültige Werte werden auf 0–100 begrenzt, und **Score 0 ist ein regulärer Score**. Fehlende oder `null`-Scores bzw. widersprüchliche Stellen-IDs werden nach einem Einzel-Retry als `nicht bewertbar` mit leerem Datenbank-Score (`NULL`) und einer konkreten Diagnose gespeichert. Die Stelle bleibt in der Oberfläche sichtbar und wird nicht bei jedem Crawl erneut an die KI gesendet; nach Korrektur der Ursache kann der Status/Datensatz manuell geprüft werden.

## Fehlerbehebung

| Meldung / Symptom | Lösung |
|---|---|
| `uvicorn` oder Paket nicht gefunden | Erst `venv` aktivieren, dann `pip install -r requirements.txt` erneut ausführen. |
| `Address already in use` / Port 8000 belegt | Alte Serverinstanz mit `Ctrl+C` beenden oder `uvicorn backend:app --reload --port 8001` und `http://127.0.0.1:8001` verwenden. |
| Modell-API meldet 404 | Modell-ID oder Anbieter-Endpunkt kann veraltet/nicht für dein Konto freigeschaltet sein. `models.json` prüfen, einen anderen verfügbaren Eintrag wählen und Anbieter-Dokumentation kontrollieren. |
| Overpass meldet 502/503 | Öffentlicher Kartendienst zeitweise überlastet. Später erneut versuchen, kleinere Fahrzeit verwenden oder warten. |
| Nominatim meldet 403 | Anfragen nicht wiederholt spammen; `NOMINATIM_USER_AGENT` mit aussagekräftiger App-Kennung und `NOMINATIM_EMAIL` in `.env` setzen, Nutzungsregeln beachten und später erneut versuchen. |
| Schlüssel wird als fehlend angezeigt | `.env` liegt neben `backend.py`, Variablenname stimmt exakt, kein zusätzliches Leerzeichen; Server nach Änderung neu starten. |
| Browser-/Playwright-Fehler | `playwright install chromium` bei aktiviertem `venv` erneut ausführen oder Browser-Modus deaktivieren. |

## Lizenz

Dieses Projekt steht unter der **PolyForm Noncommercial License 1.0.0**; der vollständige Wortlaut steht in [`LICENSE`](LICENSE). Einfach gesagt: private/persönliche und andere nicht-kommerzielle Nutzung ist im Lizenzrahmen gestattet. Nutzung durch ein Unternehmen im kommerziellen Rahmen ist ohne vorherige schriftliche Vereinbarung mit dem Urheber untersagt; Kontakt: **<Kontakt à compléter>**. Andere kommerzielle Nutzung benötigt ebenfalls eine schriftliche Vereinbarung. Die Lizenz selbst enthält ausdrücklich geregelte Ausnahmen, darunter bestimmte gemeinnützige, Bildungs-, Forschungs- und öffentliche Einrichtungen. Bitte kläre insbesondere jede Unternehmensnutzung im konkreten Fall schriftlich.

Das ist **keine Open-Source-Lizenz im Sinne der OSI**: eine kommerzielle Nutzung wird beschränkt. Sie ist daher nicht mit MIT oder GPL gleichzusetzen. PolyForm NC passt besser zu einem Quellcode-Projekt, das nicht-kommerzielle Nutzung erlauben und kommerzielle Nutzung gesondert genehmigen möchte. CC BY-NC 4.0 ist für Software-Code weniger passend, weil es eine Creative-Commons-Lizenz für kreative Werke ist und keine speziell auf Software ausgelegte Lizenz. Dies ist eine kurze Orientierung und keine Rechtsberatung.

---

### Résumé en français

JobFinder est une application FastAPI locale de recherche et de classement d’offres. Installation : Python 3.11+, environnement virtuel `venv`, `pip install -r requirements.txt`, `playwright install chromium`, copier `.env.example` vers `.env`, ajouter si besoin les clés API, puis lancer `uvicorn backend:app --reload` et ouvrir http://127.0.0.1:8000. Les profils et résultats sont conservés dans `jobfinder.db`, ignorée par Git. Les modèles IA et Google Maps sont facultatifs. Licence PolyForm Noncommercial 1.0.0 : usage non commercial seulement ; ce projet n’est pas open source au sens OSI.

### Karriereseiten mit JavaScript / Spezial-Crawl

Für Seiten, deren Stellen erst im Browser erscheinen: im Bereich **Firmen** Browser-Modus aktivieren. Playwright ist optional; Installation (im aktiven virtuellen Environment): `pip install playwright` und danach `playwright install chromium`. Ohne Playwright bleibt der HTTPX-Fallback aktiv, erkennt aber Inhalte einer clientseitig gerenderten SPA möglicherweise nicht. Der Crawler versucht im Browser, Cookie-Hinweise und „Mehr laden“/Pagination zu bedienen und interne JSON-API-Antworten auszuwerten. Bei manueller Karriere-URL und fehlgeschlagenem Crawl wird die Firma automatisch mit **Komplexe Karriereseite** markiert; das ist getrennt von **Keine Karriereseite**. Der Chip lässt sich separat aktivieren/deaktivieren. Im Suchbereich kann dafür ein eigenes **Modell für komplexe Seiten** ausgewählt werden (leer = Laufmodell); Tag manuell setzen/entfernen unter **Bearbeiten**.

### Pagination großer Jobportale

Der Crawl liest zuerst nur Stellenkarten (Titel, Link, soweit erkennbar Ort) von der eingegebenen Karriere-/Listing-URL. Er folgt dort **nicht** den einzelnen Angebotslinks. Erkannte „Weiter/Next“-/Seitennummern-Links sowie übliche `startrow`, `offset` und `page`-Parameter werden seitenweise abgearbeitet; im Browser-Modus werden außerdem dynamische „Mehr laden“-/Weiter-Aktionen und empfangene JSON-Antworten einbezogen. Links werden dedupliziert. Standardgrenzen sind 60 Seiten, 1.500 Angebote je Firma und 45 Sekunden pro Seite. Per Umgebungsvariablen (vor dem Serverstart) änderbar: `JOBFINDER_MAX_PAGES`, `JOBFINDER_MAX_OFFERS`, `JOBFINDER_PAGE_TIMEOUT` (Sekunden); Werte werden auf sichere Obergrenzen begrenzt. Ein Fehler/Timeout einer späteren Seite erzeugt einen sichtbaren Teilcrawl und verwirft nicht die bereits gelesenen Seiten.

Neue Stellen werden in Gruppen bewertet; vollständig bewertete Job-IDs (Firma + normalisierter Titel) werden bei Folgeläufen nicht erneut an die KI gesendet. Fehlende Scores oder fehlende/als „noch prüfen“ markierte Begründungen lösen eine erneute Bewertung aus. Der UI-Schalter **Alle Stellen speichern** ist standardmäßig aktiviert: Auch niedrige Scores werden gespeichert und lassen sich über den Scorefilter ausblenden. Ist er aus, speichert die Anwendung nur Scores ab dem eingestellten Mindestwert. Bei direkten manuell eingegebenen Listing-URLs wird die Detailseite einer einzelnen Stelle nicht geöffnet; daher kann ein Timeout dort den Crawl anderer Anzeigen derselben Liste nicht blockieren. Crawl-Logs pro Firma nennen Angebote, Seiten, neue und bewertete Stellen sowie Teilcrawl-Fehler.


### Was sich am Crawl geändert hat

Vor dieser Version wurde keine vollständige Angebots-Paginierung durchgeführt: `career_text` nahm höchstens vier entdeckte Karriereseiten, ergänzte die Startseite, verarbeitete je Seite bis 18.000 Zeichen und sammelte höchstens 160 Ankerlinks. Danach folgten höchstens sechs Links zu Detail-/Karriereseiten. Der Gesamttext war auf 30.000 Zeichen begrenzt. Der LLM erhielt diesen Text und bestimmte selbst, welche Anzeigen zurückgegeben werden; gespeichert wurden nur die vom Modell gelieferten Jobs mit Score mindestens `min_score`. Eine unveränderte Seite wurde anhand eines Firmen-Text-Hashes übersprungen, nicht anhand einzelner Stellen-IDs. HTTP hatte 38 Sekunden je Versuch mit bis zu vier Versuchen; zusätzlich galten 82 Sekunden pro Firma, 90 Sekunden für die KI-Analyse und 90 Sekunden harte Worker-Grenze. Diese Grenzen und die Detailseiten-Verfolgung konnten Seiten abschneiden oder eine Firma abbrechen lassen.

Bei eingegebener Listen-URL arbeitet die neue Suche listing-first und öffnet keine Anzeige-Einzelseiten. Der alte Fallback über die Firmen-Startseite (wenn keine Stellenkarten auslesbar sind) bleibt für allgemeine Firmenhomepages bestehen; dieser kann weiter einzelne Links betrachten. Die Jobtabelle bleibt kompatibel: Es wurde keine destruktive DB-Änderung vorgenommen, und Identität/Existenz werden über die bestehende Job-ID (Domain plus normalisierter Titel) geprüft.


### Was sich am Crawl geändert hat

Vor dieser Version wurde keine vollständige Angebots-Paginierung durchgeführt: `career_text` nahm höchstens vier entdeckte Karriereseiten, ergänzte die Startseite, verarbeitete je Seite bis 18.000 Zeichen und sammelte höchstens 160 Ankerlinks. Danach folgten höchstens sechs Links zu Detail-/Karriereseiten. Der Gesamttext war auf 30.000 Zeichen begrenzt. Der LLM erhielt diesen Text und bestimmte selbst, welche Anzeigen zurückgegeben werden; gespeichert wurden nur die vom Modell gelieferten Jobs mit Score mindestens `min_score`. Eine unveränderte Seite wurde anhand eines Firmen-Text-Hashes übersprungen, nicht anhand einzelner Stellen-IDs. HTTP hatte 38 Sekunden je Versuch mit bis zu vier Versuchen; zusätzlich galten 82 Sekunden pro Firma, 90 Sekunden für die KI-Analyse und 90 Sekunden harte Worker-Grenze. Diese Grenzen und die Detailseiten-Verfolgung konnten Seiten abschneiden oder eine Firma abbrechen lassen.

Bei eingegebener Listen-URL arbeitet die neue Suche listing-first und öffnet keine Anzeige-Einzelseiten. Der alte Fallback über die Firmen-Startseite (wenn keine Stellenkarten auslesbar sind) bleibt für allgemeine Firmenhomepages bestehen; dieser kann weiter einzelne Links betrachten. Die Jobtabelle bleibt kompatibel: Es wurde keine destruktive DB-Änderung vorgenommen, und Identität/Existenz werden über die bestehende Job-ID (Domain plus normalisierter Titel) geprüft.


### Portal-spezifische Crawl-Hinweise (18.11.2026)

- Liebherr liefert die aktuelle 10er-Stellenseite serverseitig in `__NEXT_DATA__.props.pageProps.hydrationData.jlpData.jobs`; `totalJobs`, `pageIndex` und `pageSize` stehen daneben. Pagination nutzt `p` beginnend bei 1. Die Filter- und Länderparameter der Start-URL müssen beim Folgen von Seitenlinks erhalten bleiben, da die Portal-Links sie auslassen.
- Lindauer DORNIER stellt die Stellenkarte erst nach einem POST auf `/de/karriere/stellenportal/load_career_board_items/` bereit. Der HTTPX-Fetcher führt diesen Request vor einer optionalen Browser-Renderphase aus.


### Manuelle Pflege, Firmengröße und Filter (19.11.2026)

- Stellenkarten enthalten **Bearbeiten** für Score, KI-Zusammenfassung/-Begründung, Bewerbungs- und Absagedatum sowie Notiz. Ein manuell gesetzter Score bleibt bei Re-Analyse/Force erhalten und ist mit „manuell“ markiert; Score leeren setzt die KI-Bewertung wieder frei.
- Firmen können Mitarbeiterzahl, Größenklasse und Quelle/Notiz pflegen. Die Firmengrößenschätzung recherchiert zuerst die Unternehmenswebsite (Startseite, Über-uns-/Unternehmens-/Karriereseite und Impressum, soweit intern verlinkt; zusätzlich eine eingetragene Karriereseite auf derselben Domain). Kompakter Seitentext wird per Regex nach expliziten Mitarbeiterzahlen durchsucht; nur wenn dies erfolglos ist, fragt Haiku die Website-Auszüge ab. Ohne belastbaren Treffer folgt Modellwissen als gekennzeichneter Fallback. Quelle, Konfidenz und Standort-/Gesamtzahl-Hinweis werden in den bestehenden Mitarbeiterfeldern gespeichert. Keine Abrufe/Scrapes von Kununu oder LinkedIn; keine optionale Websuche implementiert. Externe Datenübermittlung beschränkt sich auf Abrufe der Firmenwebsites und (bei Bedarf) den konfigurierten LLM-Provider. Die Recherche hat Timeouts, Größenbegrenzung und moderate Parallelität (4), protokolliert Erfolg/Fehler pro Firma, zählt LLM-Calls/Tokens/Kosten und respektiert Stopp. Einzelne Firmenfehler brechen den Lauf nicht ab. Vorhandene KI-Werte werden nur mit aktivierter Checkbox neu geschätzt; manuelle Einträge sind immer geschützt.
- Größenfilter (Klassen sowie Min/Max), Stellen-Firmensuche und vorhandene Status-/Scorefilter sind kombinierbar; Filterzustände werden im Browser gespeichert. Excel-Bewerbungsexport enthält jetzt auch Absagedatum und Notiz.
- Additive, idempotente SQLite-Migration ergänzt Stellenfelder `note`, `manual_score_override` und Firmenfelder `employees_estimate`, `employees_source`, `employees_note`, `employees_class`. Vor dem Ersetzen einer `jobfinder.db` unbedingt eine Sicherungskopie anlegen. Das Programm verändert die vorhandene DB selbst ausschließlich durch `ALTER TABLE ... ADD COLUMN`, sofern Spalten fehlen.
- Neue API: `PATCH /api/jobs/{id}`; `POST /api/companies/estimate-size`. `GET /api/jobs` akzeptiert zusätzlich `company_q`, `min_score`, `max_score` für UND-verknüpfte Filter.
