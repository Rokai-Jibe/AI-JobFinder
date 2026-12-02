import asyncio
import hashlib
import json
import os
import re
import time
import threading
import ipaddress
import socket
from urllib.parse import urljoin, urlparse
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
import httpx
from bs4 import BeautifulSoup
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

import db
import llm
import classifier
from crawler import Crawler, visible_text

BASE = Path(__file__).parent
load_dotenv(BASE / ".env")
STATE = {"running": False, "status": "idle", "done": 0, "total": 0, "current": "", "log": [],
         "run_started": 0.0, "calls": 0, "skipped": 0, "input_tokens": 0, "output_tokens": 0,
         "estimated_usd": 0.0, "model": None}
STOP_EVENT = None
ACTIVE_COMPANY_TASKS = set()
STATE_LOCK = threading.Lock()



@asynccontextmanager
async def lifespan(app):
    defaults = {
        "criteria": (BASE / "default_criteria.txt").read_text(encoding="utf-8")
                    if (BASE / "default_criteria.txt").exists() else "",
        "profile": (BASE / "default_profile.txt").read_text(encoding="utf-8")
                   if (BASE / "default_profile.txt").exists() else "",
    }
    db.init(BASE / "companies.json", default_settings=defaults)
    yield


app = FastAPI(lifespan=lifespan)


class SearchRequest(BaseModel):
    profile: str = Field(min_length=1, max_length=8000)
    criteria: str = Field(default="", max_length=4000)
    tags: list[str] = Field(default_factory=list, max_length=50)
    max_minutes: int = Field(default=35, ge=1, le=240)
    min_score: int = Field(default=0, ge=0, le=100)
    company_urls: list[str] = Field(default_factory=list, max_length=2000)
    company_selection_active: bool = False
    use_browser: bool = True
    model: str = "claude-haiku-5-5"
    complex_model: str | None = None
    force: bool = False
    home_location: str | None = None
    parallelism: int = Field(default=4, ge=1, le=8)
    save_all_jobs: bool = True


class ClassificationRequest(BaseModel):
    model: str = "claude-haiku-5-5"
    force: bool = False


class BrancheRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    branche: str | None = None


class BulkActiveRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=10000)
    active: bool


class StatusRequest(BaseModel):
    status: str = Field(min_length=1, max_length=32)


class CompanyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=2048)
    ort: str = Field(default="", max_length=200)


class CompanyEditRequest(CompanyRequest):
    career_url: str = Field(default="", max_length=2048)
    branche: str | None = Field(default=None, max_length=100)
    tags: list[str] = Field(default_factory=list, max_length=50)
    active: bool = True
    favorite: bool = False
    no_careers: bool = False
    complex_career: bool = False
    notes: str = Field(default="", max_length=10000)
    contact_name: str = Field(default="", max_length=200)
    contact_email: str = Field(default="", max_length=320)
    employees_estimate: int | None = Field(default=None, ge=0, le=10000000)
    employees_source: str = Field(default="", max_length=500)
    employees_note: str = Field(default="", max_length=3000)
    employees_class: str = Field(default="", max_length=30)


class ManualJobRequest(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    company_url: str = Field(default="", max_length=2048)
    title: str = Field(min_length=1, max_length=300)
    url: str | None = Field(default=None, max_length=2048)
    location: str = Field(default="", max_length=300)
    summary: str = Field(default="", max_length=12000)
    reason: str = Field(default="", max_length=12000)
    contact_name: str = Field(default="", max_length=200)
    score: int | None = Field(default=None, ge=0, le=100)
    score_profile: int | None = Field(default=None, ge=0, le=100)
    score_criteria: int | None = Field(default=None, ge=0, le=100)
    note: str = Field(default="", max_length=10000)
    tags_matched: list[str] = Field(default_factory=list, max_length=50)
    model_used: str = Field(default="manuell", max_length=120)


class ReassessRequest(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    overwrite_manual: bool = False


class ManualJobAnalyzeRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    company: str = Field(default="", max_length=200)
    model: str = Field(min_length=1, max_length=120)


class JobEditRequest(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    score: int | None = Field(default=None, ge=0, le=100)
    score_profile: int | None = Field(default=None, ge=0, le=100)
    score_criteria: int | None = Field(default=None, ge=0, le=100)
    summary: str | None = Field(default=None, max_length=12000)
    reason: str | None = Field(default=None, max_length=12000)
    applied_date: str | None = Field(default=None, max_length=10)
    rejected_date: str | None = Field(default=None, max_length=10)
    note: str | None = Field(default=None, max_length=10000)


class SizeEstimateRequest(BaseModel):
    mode: str = Field(default="free", pattern="^(free|ai)$")
    model: str = "claude-haiku-5-5"
    all_companies: bool = False


class SettingsRequest(BaseModel):
    home_location: str = Field(default="Stadt, Land", min_length=1, max_length=300)
    max_minutes: int = Field(default=35, ge=1, le=240)


class TextSettingsRequest(BaseModel):
    profile: str = Field(max_length=8000)
    criteria: str = Field(max_length=4000)


SYSTEM_PROMPT = """Du bist ein Karriereberater. Antworte auf Deutsch. Finde alle aktuell offenen Stellen (nur echte Anzeigen). Bewerte jede Stelle getrennt mit drei Scores von 0 bis 100: score (Gesamtpassung und Hauptsortierung), score_profile (Passung zu Profil/Kompetenzen) und score_criteria (Passung zu Suchkriterien und Tags). Gesamtwert soll ein eigenständiger Gesamteindruck sein. Gib zusätzlich Begründung und passende Zusatz-Tags an. Berücksichtige verwandte Aufgaben/Branchen. Ergebnis ausschließlich als JSON-Objekt, ohne Markdown, im Schema:
{{"jobs":[{{"title":"...","url":null,"location":"...","summary":"...","score":0,"score_profile":0,"score_criteria":0,"reason":"...","tags_matched":[]}}]}}
Wenn keine erkennbaren Stellen vorliegen: {{"jobs":[]}}.
Profil: {profile}
Kriterien: {criteria}
Zusatz-Tags: {tags}
Suchstandort (nur Kontext): {home_location}
"""
COMPANY_PROMPT = "Firma: {company}\nKarriereseiten-URL (Basis für relative Stellenlinks): {company_url}\nKarriereseitentext: {text}"
MAX_LISTING_PAGES = max(1, min(int(os.getenv("JOBFINDER_MAX_PAGES", "60")), 100))
MAX_LISTING_OFFERS = max(1, min(int(os.getenv("JOBFINDER_MAX_OFFERS", "1500")), 5000))
LISTING_PAGE_TIMEOUT = max(5, min(int(os.getenv("JOBFINDER_PAGE_TIMEOUT", "45")), 60))


def load_companies():
    return db.list_companies()


def log(message):
    print(message)
    STATE["log"].append(message)
    STATE["log"] = STATE["log"][-200:]


def _settings_hash(req):
    payload = {"profile": req.profile, "criteria": req.criteria, "tags": sorted(req.tags),
               "home_location": req.home_location or db.get_setting("home_location", "Stadt, Land"),
               "min_score": req.min_score, "save_all_jobs": req.save_all_jobs}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _text_hash(text):
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def _prompt(company, text, req):
    return PROMPT.format(profile=req.profile[:8000], criteria=req.criteria or "keine",
                         tags=", ".join(req.tags) or "keine", home_location=req.home_location or db.get_setting("home_location", "Stadt, Land"),
                         company=company["name"], company_url=company["url"], text=text[:30000])


def _llm_text(text):
    """Drop HTML artefacts/embedded active-content and compact whitespace before prompting."""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(text or "", "html.parser")
        for node in soup(["script", "style", "nav", "footer", "noscript", "svg"]):
            node.decompose()
        text = soup.get_text(" ")
    except Exception:
        text = re.sub(r"<(?:(?:script|style|nav|footer|noscript)\b)[^>]*>.*?</(?:script|style|nav|footer|noscript)\s*>", " ", text or "", flags=re.I|re.S)
        text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text or "").strip()[:30000]


def _prompts(company, text, req):
    system = SYSTEM_PROMPT.format(profile=req.profile[:8000], criteria=req.criteria or "keine",
        tags=", ".join(req.tags) or "keine",
        home_location=req.home_location or db.get_setting("home_location", "Stadt, Land"))
    user = COMPANY_PROMPT.format(company=company["name"], company_url=company["url"], text=_llm_text(text))
    return system, user


async def analyze(company, text, req, model_id=None):
    model_id = model_id or req.model
    system_prompt, user_prompt = _prompts(company, text, req)
    result, input_tokens, output_tokens, calls = await llm.complete(model_id, user_prompt, 5000,
                                                                    system_prompt=system_prompt)
    # Single critical section protects exact totals if this implementation is later threaded.
    with STATE_LOCK:
        STATE["calls"] += calls
        STATE["input_tokens"] += input_tokens
        STATE["output_tokens"] += output_tokens
        model = llm.model_info(model_id)
        STATE["estimated_usd"] += (input_tokens * model["input_usd_per_million"] + output_tokens * model["output_usd_per_million"]) / 1_000_000
    return result


def _decode_json_candidate(text):
    text = str(text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Try each complete object/array block; tolerate explanatory text around JSON.
    decoder = json.JSONDecoder()
    for i, char in enumerate(text):
        if char in "[{":
            try:
                value, _ = decoder.raw_decode(text[i:])
                return value
            except json.JSONDecodeError:
                continue
    try:
        return llm.extract_json(text)
    except Exception:
        return None


def parse_job_payload(payload):
    """Tolerant JSON normalization; an explicit empty jobs array is a valid result."""
    if isinstance(payload, str):
        payload = _decode_json_candidate(payload)
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        keys = ("jobs", "job", "stellen", "stellenangebote", "offers", "results", "items",
                "vacancies", "positions", "data", "records", "angebote")
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        for key, value in payload.items():
            if re.search(r"jobs?|stellen|offers?|results?|items|vacanc|positions|records|angebote", str(key), re.I) and isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    raise ValueError("JSON-Antwort enthält kein erkennbares Stellen-Array")


async def analyze_with_repair(company, text, req, model_id):
    # Keep each prompt bounded and merge overlapping listings from adjacent chunks.
    chunks=[]
    source=(text or "").strip()
    if len(source)<=22000: chunks=[source]
    else:
        pos=0
        while pos<len(source) and len(chunks)<5:
            stop=min(len(source),pos+22000)
            if stop<len(source):
                boundary=source.rfind("\n",pos+12000,stop)
                if boundary>pos: stop=boundary
            chunks.append(source[pos:stop]);pos=stop
        if pos<len(source): chunks[-1]+= "\n"+source[-min(3000,len(source)):]
    merged=[]
    for chunk in chunks:
        try:
            payload=parse_job_payload(await analyze(company, chunk, req, model_id))
        except Exception as first:
            system_prompt, user_prompt = _prompts(company, chunk, req)
            repair = (user_prompt + "\n\nKORREKTUR: Deine vorige Antwort war kein gültiges Stellen-JSON. "
                      "Gib ausschließlich ein JSON-Objekt {\"jobs\":[...]} aus; wenn keine Stellen erkennbar sind, exakt {\"jobs\":[]}. "
                      "Jede Stelle braucht title, url, location, summary, score, score_profile, score_criteria, reason, tags_matched. Fehler: " + str(first)[:300])
            result, input_tokens, output_tokens, calls = await llm.complete(model_id, repair, 5000, system_prompt=system_prompt)
            with STATE_LOCK:
                STATE["calls"] += calls; STATE["input_tokens"] += input_tokens; STATE["output_tokens"] += output_tokens
                model = llm.model_info(model_id)
                STATE["estimated_usd"] += (input_tokens * model["input_usd_per_million"] + output_tokens * model["output_usd_per_million"]) / 1_000_000
            try: payload=parse_job_payload(result)
            except Exception as exc: raise ValueError(f"JSON unbrauchbar nach Reparaturversuch: {exc}") from first
        merged.extend(payload)
    unique=[];seen=set()
    for job in merged:
        key=str(job.get("url") or job.get("title") or json.dumps(job,sort_keys=True,ensure_ascii=False)).strip().casefold()
        if key and key not in seen: seen.add(key);unique.append(job)
    return unique


def _parse_score(value):
    """Parse model scores conservatively; zero is valid and outliers are clamped."""
    if value is None or isinstance(value, bool):
        raise ValueError("score fehlt oder ist null")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", ".")
        match = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", text)
        if not match:
            raise ValueError(f"score nicht numerisch: {value!r}")
        number = float(match.group(0))
    else:
        raise ValueError(f"unzulässiger score-Typ: {type(value).__name__}")
    if not (number == number and abs(number) != float("inf")):
        raise ValueError("score ist nicht endlich")
    return max(0, min(100, int(round(number))))


def _score_value(candidate):
    """Accept common casing/aliases while preserving explicit null as invalid."""
    if not isinstance(candidate, dict):
        raise ValueError("KI-Antwort ist kein Stellenobjekt")
    aliases = {"score", "matchscore", "scorepercent", "scorepercentage", "percentage",
               "fit_score", "match", "passung", "bewertung", "scorevalue"}
    for key, value in candidate.items():
        normalized_key = re.sub(r"[^a-z0-9]", "", str(key).casefold())
        if normalized_key in {re.sub(r"[^a-z0-9]", "", item) for item in aliases}:
            return _parse_score(value)
    raise ValueError("Feld score fehlt")


def _optional_score(candidate, names):
    """Optional backward-compatible score: missing/malformed means unknown (NULL), not retry failure."""
    aliases = {re.sub(r"[^a-z0-9]", "", name.casefold()) for name in names}
    for key, value in candidate.items():
        if re.sub(r"[^a-z0-9]", "", str(key).casefold()) in aliases:
            try:
                return _parse_score(value)
            except (TypeError, ValueError, OverflowError):
                return None
    return None


def _short_raw(value, limit=320):
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = repr(value)
    return text[:limit] + ("…" if len(text) > limit else "")


async def _score_listing_batch(company, rows, req, model_id):
    """Score listings with bounded retries; persist a diagnostic fallback per failed row."""
    if not rows:
        return []
    tagged = [{**row, "jobfinder_id": str(row.get("jobfinder_id") or f"row-{i}")}
              for i, row in enumerate(rows)]
    payload = json.dumps(tagged, ensure_ascii=False)
    context = ("Bewerte JEDE Stelle individuell auf Profilpassung. Ausgabe ausschließlich als JSON-Objekt "
               "{\"jobs\":[...]}. Übernimm pro Eintrag das Feld jobfinder_id exakt (es ist die eindeutige Zuordnung), "
               "sowie Titel, URL und Ort; ergänze score als Zahl 0-100, reason und tags_matched. "
               "Lasse keinen Eingabeeintrag aus. Eingaben:\n" + payload)

    diagnostics = {}
    try:
        result = await analyze_with_repair(company, context, req, model_id)
    except Exception as exc:
        result = []
        for row in tagged:
            diagnostics[row["jobfinder_id"]] = f"KI-Antwort nicht lesbar: {type(exc).__name__}: {exc}"

    matched, failed = [], []
    for row in tagged:
        jid = row["jobfinder_id"]
        candidate = next((j for j in result if isinstance(j, dict) and
                          j.get("jobfinder_id") is not None and str(j.get("jobfinder_id")) == jid), None)
        if candidate is None:
            # For responses omitting the technical ID, use unique URL/title identity.
            no_id = [j for j in result if isinstance(j, dict) and j.get("jobfinder_id") is None]
            row_url = str(row.get("url") or "").casefold().rstrip("/")
            row_title = re.sub(r"\W+", " ", str(row.get("title") or "")).strip().casefold()
            candidate = next((j for j in no_id if row_url and
                              str(j.get("url") or "").casefold().rstrip("/") == row_url), None)
            if candidate is None:
                candidate = next((j for j in no_id if row_title and
                                  re.sub(r"\W+", " ", str(j.get("title") or "")).strip().casefold() == row_title), None)
        if candidate is None:
            contradictory = next((j for j in result if isinstance(j, dict) and
                                  (str(j.get("url") or "").casefold().rstrip("/") == str(row.get("url") or "").casefold().rstrip("/")
                                   or str(j.get("title") or "").strip().casefold() == str(row.get("title") or "").strip().casefold())), None)
            if contradictory and contradictory.get("jobfinder_id") is not None:
                diagnostics[jid] = f"ID unpassend ({contradictory.get('jobfinder_id')!r}); Rohantwort: {_short_raw(contradictory)}"
            else:
                diagnostics.setdefault(jid, "Stelle in KI-Antwort nicht gefunden")
            failed.append(row)
            continue
        try:
            score = _score_value(candidate)
            matched.append({**row, **candidate, "score": score,
                            "score_profile": _optional_score(candidate, ("score_profile", "profile_score", "scoreProfile")),
                            "score_criteria": _optional_score(candidate, ("score_criteria", "criteria_score", "scoreCriteria"))})
        except (TypeError, ValueError, OverflowError) as exc:
            diagnostics[jid] = f"{exc}; Rohantwort: {_short_raw(candidate)}"
            failed.append(row)

    if not failed:
        return matched
    if len(failed) > 1:
        # Preserve successful results and recursively split only the incomplete listings.
        mid = max(1, len(failed) // 2)
        return (matched + await _score_listing_batch(company, failed[:mid], req, model_id)
                + await _score_listing_batch(company, failed[mid:], req, model_id))
    if len(failed) == 1:
        # Isolate the sole incomplete row for the bounded single-record retry below.
        tagged = failed
        row = failed[0]
        jid = row["jobfinder_id"]
        first_issue = diagnostics.get(jid, "kein valider Score in der Batch-Antwort")

    row = tagged[0]
    jid = row["jobfinder_id"]
    first_issue = diagnostics.get(jid, "kein valider Score in der Batch-Antwort")
    candidate = None
    try:
        retry = await analyze_with_repair(
            company, context + "\nAntworte diesmal ausschließlich mit einem validen Score fuer genau diese eine ID.",
            req, model_id)
        candidate = next((j for j in retry if isinstance(j, dict) and
                          j.get("jobfinder_id") is not None and str(j.get("jobfinder_id")) == jid), None)
        if candidate is None:
            # Missing IDs are acceptable only when a unique URL/title identifies this one row.
            no_id = [j for j in retry if isinstance(j, dict) and j.get("jobfinder_id") is None]
            candidate = next((j for j in no_id if row.get("url") and
                              str(j.get("url") or "").casefold().rstrip("/") == str(row.get("url") or "").casefold().rstrip("/")), None)
            if candidate is None:
                title = re.sub(r"\W+", " ", str(row.get("title") or "")).strip().casefold()
                candidate = next((j for j in no_id if title and
                                  re.sub(r"\W+", " ", str(j.get("title") or "")).strip().casefold() == title), None)
        if candidate is not None:
            score = _score_value(candidate)
            return [{**row, **candidate, "score": score,
                     "score_profile": _optional_score(candidate, ("score_profile", "profile_score", "scoreProfile")),
                     "score_criteria": _optional_score(candidate, ("score_criteria", "criteria_score", "scoreCriteria"))}]
        retry_issue = "Einzel-Retry enthielt keine eindeutig zuordenbare Stelle"
        retry_raw = _short_raw(retry)
    except Exception as exc:
        retry_issue = f"Einzel-Retry {type(exc).__name__}: {exc}"
        retry_raw = _short_raw(candidate) if candidate is not None else ""

    reason = f"{first_issue}; {retry_issue}" + (f"; Retry-Rohantwort: {retry_raw}" if retry_raw else "")
    reason = reason[:900]
    log(f"⚠ {company.get('name', 'Firma')}: nicht bewertbar – {row.get('title') or '(Titel fehlt)'}: {reason[:420]}")
    return [{**row, "score": None, "assessment_status": "nicht bewertbar",
             "reason": f"Nicht bewertbar: {reason}", "tags_matched": []}]


def _consume_task_exception(task):
    """Retrieve unexpected background-task exceptions rather than leaving asyncio warnings."""
    try:
        exc = task.exception()
    except asyncio.CancelledError:
        return
    if exc is not None:
        log(f"Unerwarteter Hintergrundfehler: {type(exc).__name__}: {exc}")
        STATE.update(running=False, status="failed", current="")


def _finish_run():
    if STATE["model"]:
        db.save_run_totals(STATE["run_started"], STATE["model"], STATE["calls"], STATE["skipped"],
                           STATE["input_tokens"], STATE["output_tokens"], STATE["estimated_usd"])


async def run_search(req: SearchRequest):
    global ACTIVE_COMPANY_TASKS
    STATE.update(running=True, status="running", done=0, total=0, log=[], run_started=time.time(), current="",
                 calls=0, skipped=0, input_tokens=0, output_tokens=0, estimated_usd=0.0, model=req.model)
    crawler = None
    try:
        companies = [c for c in load_companies() if c.get("active", 1)
                     and (not req.company_selection_active or c["url"] in req.company_urls)
                     and (req.company_selection_active or not c.get("no_careers"))
                     and (c.get("minutes") is None or c["minutes"] <= req.max_minutes)]
        STATE["total"] = len(companies)
        crawler = Crawler(use_browser=req.use_browser)
        await crawler.start()
        settings_hash = _settings_hash(req)
        log(f"Crawl-Limits: {MAX_LISTING_PAGES} Seiten/Firma, {MAX_LISTING_OFFERS} Angebote/Firma, {LISTING_PAGE_TIMEOUT}s/Seite; Speicherung: {'alle Stellen' if req.save_all_jobs else 'nur Score >= Mindestwert'}")
        queue = asyncio.Queue()
        for company in companies: queue.put_nowait(company)
        active_names = set()
        def update_current():
            STATE["current"] = ", ".join(sorted(active_names))

        async def process(company):
            active_names.add(company["name"]); update_current()
            try:
                explicit = company.get("career_url") or ""
                root = explicit.strip() or company["url"]
                result = await crawler.crawl_jobs(root, max_pages=MAX_LISTING_PAGES,
                                                  max_offers=MAX_LISTING_OFFERS,
                                                  page_timeout=LISTING_PAGE_TIMEOUT)
                rows = result["jobs"]
                # A direct manually supplied URL is treated as a listing, never followed into
                # individual job pages; the old detail-link crawl caused unrelated job timeouts.
                if not rows and not explicit:
                    try:
                        text = await asyncio.wait_for(crawler.career_text(company["url"]), timeout=55)
                    except asyncio.TimeoutError:
                        text = None
                    if text:
                        source_match = re.search(r"=== Karriereseite:\s*(https?://\S+?)\s*===", text)
                        rows = []
                        # Fallback legacy page analysis is reserved for homepages where no listing was found.
                        db.set_company_crawl(company["url"], "wird analysiert", "")
                        selected_model = req.complex_model if company.get("complex_career") and req.complex_model else req.model
                        jobs_payload = await asyncio.wait_for(analyze_with_repair(company, text, req, selected_model), timeout=90)
                        page_base = source_match.group(1) if source_match else root
                        saved = 0
                        for job in jobs_payload:
                            if not isinstance(job, dict): continue
                            score = int(job.get("score") or 0)
                            if not 0 <= score <= 100 or (not req.save_all_jobs and score < req.min_score): continue
                            job = {**job, "url": db.normalize_job_url(job.get("url"), page_base),
                                   "company": company["name"], "company_url": company["url"], "minutes": company.get("minutes")}
                            db.upsert_job(job, STATE["run_started"], selected_model); saved += 1
                        db.set_company_crawl(company["url"], f"{len(jobs_payload)} Stellen (analyse de page)", "")
                        log(f"✓ {company['name']}: {len(jobs_payload)} Stellen gefunden, {saved} gespeichert (analyse de page); URL {root}")
                        return
                total_found = len(rows)
                if not rows:
                    reason = "; ".join(result["errors"][:2]) or "Aucune offre extraite de la page liste"
                    if not explicit and getattr(crawler, "last_career_status", "") == "no_careers":
                        db.set_no_careers(company["url"])
                        db.set_company_crawl(company["url"], "no_careers", reason)
                    else:
                        db.set_company_crawl(company["url"], "keine Stellen" if not result["errors"] else "Teilcrawl", reason)
                    if explicit: db.set_complex_career(company["url"], True)
                    log(f"– {company['name']}: 0 Stellen gefunden auf {result['pages']} Seiten; 0 neu, 0 bewertet" + (f"; {reason}" if result["errors"] else ""))
                    return
                selected_model = req.complex_model if company.get("complex_career") and req.complex_model else req.model
                # Known jobs with NULL scores or placeholder/missing assessment text
                # remain eligible; fully assessed IDs are deduplicated across crawls.
                fresh = [row for row in rows if db.job_needs_scoring(company["url"], row["title"])]
                if len(fresh) < len(rows):
                    log(f"ℹ {company['name']}: {len(rows)-len(fresh)} bereits bewertet/gespeichert übersprungen")
                evaluated = 0
                for offset in range(0, len(fresh), 8):
                    if STOP_EVENT.is_set(): break
                    batch = fresh[offset:offset+8]
                    try:
                        identified = [{**row, "jobfinder_id": f"{offset+i}"} for i, row in enumerate(batch)]
                        scored = await asyncio.wait_for(_score_listing_batch(company, identified, req, selected_model), timeout=180)
                    except Exception as exc:
                        scored = []
                        log(f"⚠ {company['name']}: Bewertungsfehler für {len(batch)} Angebote: {type(exc).__name__}: {exc}; Angebote nicht als bewertet gezählt")
                    by_url = {str(j.get("url") or "").casefold(): j for j in scored if isinstance(j, dict)}
                    by_title = {re.sub(r"\W+", " ", str(j.get("title") or "")).strip().casefold(): j for j in scored if isinstance(j, dict)}
                    for row in batch:
                        if STOP_EVENT.is_set(): break
                        candidate = by_url.get(row["url"].casefold()) or by_title.get(re.sub(r"\W+", " ", row["title"]).strip().casefold())
                        if candidate is None:
                            # Do not persist offers with an invented/default score.
                            continue
                        score_value = candidate.get("score")
                        job = {**candidate, "title": row["title"], "url": row["url"],
                               "location": candidate.get("location") or row.get("location", ""),
                               "company": company["name"], "company_url": company["url"],
                               "minutes": company.get("minutes"), "score": score_value}
                        if score_value is None or candidate.get("assessment_status") == "nicht bewertbar":
                            # Retain failed assessments explicitly without fabricating a zero score.
                            job["assessment_status"] = "nicht bewertbar"
                            db.upsert_job(job, STATE["run_started"], selected_model)
                            continue
                        score = _parse_score(score_value)
                        evaluated += 1
                        if not req.save_all_jobs and score < req.min_score: continue
                        job["score"] = score
                        db.upsert_job(job, STATE["run_started"], selected_model)
                # Partial page/API failures are visible, but earlier pages stay collected/scored.
                status = "Teilcrawl" if result["errors"] or result["truncated"] else "Crawl abgeschlossen"
                error = "; ".join(result["errors"][:3])
                if result["truncated"]: error = (error + "; " if error else "") + "Angebotslimit erreicht"
                db.set_company_crawl(company["url"], status, error)
                log(f"✓ {company['name']}: {total_found} Stellen gefunden auf {result['pages']} Seiten, {len(fresh)} neu, {evaluated} bewertet" + (f"; Teilcrawl: {error}" if error else ""))
            except asyncio.TimeoutError:
                db.set_company_crawl(company["url"], "Teilcrawl", "Zeitlimit bei Bewertung; bisherige Angebote bleiben gespeichert")
                log(f"⏱ {company['name']}: Zeitlimit bei Bewertung; bisherige Angebote bleiben gespeichert")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                db.set_company_crawl(company["url"], "Fehler", f"{type(exc).__name__}: {exc}")
                log(f"✗ {company['name']}: {type(exc).__name__}: {exc}; URL {getattr(crawler,'last_career_url',root if 'root' in locals() else company['url'])}")
            finally:
                active_names.discard(company["name"]); update_current()
                STATE["done"] += 1

        async def worker():
            while not STOP_EVENT.is_set():
                try: company = queue.get_nowait()
                except asyncio.QueueEmpty: return
                try:
                    if not STOP_EVENT.is_set(): await asyncio.wait_for(process(company), timeout=10800)
                except asyncio.TimeoutError:
                    log(f"⏱ {company['name']}: harte 10800-s-Firmengrenze; übersprungen, kein Keine-Karriereseite-Flag gesetzt")
                    # The process coroutine's finally block increments done after cancellation.
                finally:
                    queue.task_done()

        workers = [asyncio.create_task(worker(), name=f"jobfinder-worker-{i+1}")
                   for i in range(min(req.parallelism, len(companies)))]
        ACTIVE_COMPANY_TASKS = set(workers)
        await asyncio.gather(*workers)
    except Exception as exc:
        STATE["status"] = "failed"
        log(f"Fehler im Lauf: {type(exc).__name__}: {exc}")
    finally:
        ACTIVE_COMPANY_TASKS = set()
        if crawler is not None:
            try: await crawler.stop()
            except Exception as exc: log(f"Crawler-Aufräumen: {type(exc).__name__}: {exc}")
        stopped = bool(STOP_EVENT and STOP_EVENT.is_set())
        if STATE["status"] != "failed": STATE["status"] = "stopped" if stopped else "completed"
        STATE.update(running=False, current="")
        try: _finish_run()
        except Exception as exc: log(f"Statistik konnte nicht gespeichert werden: {type(exc).__name__}: {exc}")
        log("Gestoppt." if stopped else "Fertig." if STATE["status"] == "completed" else "Lauf fehlgeschlagen.")


SIZE_ESTIMATE_CONCURRENCY = 4
SIZE_WEBSITE_TIMEOUT = 10.0
SIZE_MAX_PAGE_BYTES = 1_000_000
SIZE_TEXT_LIMIT = 12_000
SIZE_LINK_TERMS = ("ueber-uns", "über-uns", "unternehmen", "karriere", "zahlen", "fakten", "impressum", "about", "company", "career", "facts", "legal")
_WIKIDATA_LOCK = asyncio.Lock()
_WIKIDATA_LAST = 0.0


def _safe_company_url(value):
    """Accept only public HTTP(S) targets; never fetch local/private IP hosts."""
    parsed = urlparse(str(value or ""))
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return None
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return None
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
        except (OSError, ValueError):
            addresses = set()
    if addresses and any(not address.is_global for address in addresses):
        return None
    return parsed.geturl()


def _extract_company_text(html):
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style", "noscript", "svg", "iframe", "nav", "footer"]):
        node.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()


def _parse_count(raw):
    text=str(raw or "").strip().replace("\u00a0"," ").replace("’","").replace("'","")
    compact=re.sub(r"\s+","",text)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+",compact): compact=re.sub(r"[.,]","",compact)
    if not re.fullmatch(r"\d{1,7}",compact): return None
    value=int(compact)
    return value if value<=10_000_000 else None


def _employee_regex(text):
    num=r"\d{1,3}(?:(?:[.,]\d{3})|(?:\s+\d{3}))*|\d{1,7}"
    words=r"(?:Mitarbeiter(?:innen)?|Mitarbeitende(?:n|r)?|Beschäftigte(?:n|r)?|Angestellte(?:n|r)?|employees|staff|people|colleagues)"
    qual=r"(?:über|mehr als|rund|etwa|ca\.?|circa|approximately|around|more than|over)"
    match=re.search(rf"(?:(?:{qual})\s+)?(?P<a>{num})(?:\s*(?:bis|[-–—]|to)\s*(?P<b>{num}))?\s*(?:\+\s*)?{words}",text or "",re.I)
    if not match:return None
    low=_parse_count(match.group("a"));high=_parse_count(match.group("b")) if match.group("b") else None
    if low is None:return None
    val=(low+high)//2 if high is not None else low
    return {"employees_estimate":val,"confidence":"mittel","note":"Regex: "+(text[max(0,match.start()-80):match.end()+80])}


def _employee_jsonld(html):
    soup=BeautifulSoup(html or "","html.parser")
    def visit(obj):
        if isinstance(obj,dict):
            for k,v in obj.items():
                if str(k).rsplit("/",1)[-1].rsplit(":",1)[-1].lower()=="numberofemployees":
                    if isinstance(v,dict): v=v.get("value",v.get("minValue"))
                    parsed=_parse_count(v)
                    if parsed is not None:return parsed
            for v in obj.values():
                z=visit(v)
                if z is not None:return z
        elif isinstance(obj,list):
            for v in obj:
                z=visit(v)
                if z is not None:return z
        return None
    for tag in soup.find_all("script",attrs={"type":re.compile("ld\+json",re.I)}):
        try:z=visit(json.loads(tag.string or tag.get_text()))
        except Exception:continue
        if z is not None:return z
    return None


async def _wikidata_employee_lookup(client,name):
    global _WIKIDATA_LAST
    safe=str(name).replace("\\","\\\\").replace('"','\\"')
    query='SELECT ?item ?label ?count WHERE { ?item rdfs:label ?label . FILTER(LANG(?label)="de" || LANG(?label)="en") FILTER(LCASE(STR(?label))=LCASE("'+safe+'")) ?item wdt:P1128 ?count . } LIMIT 3'
    async with _WIKIDATA_LOCK:
        delay=1-(time.monotonic()-_WIKIDATA_LAST)
        if delay>0: await asyncio.sleep(delay)
        try:
            r=await client.get("https://query.wikidata.org/sparql",params={"query":query,"format":"json"},headers={"User-Agent":"JobFinder/1.0 (optional headcount lookup)","Accept":"application/sparql-results+json"},timeout=6)
            _WIKIDATA_LAST=time.monotonic();r.raise_for_status()
            hits=[x for x in r.json().get("results",{}).get("bindings",[]) if x.get("label",{}).get("value","").casefold()==str(name).casefold()]
            if len(hits)!=1:return None
            val=_parse_count(hits[0].get("count",{}).get("value"))
            return {"employees_estimate":val,"source":"Wikidata (P1128)","note":hits[0].get("item",{}).get("value","")} if val is not None else None
        except Exception:
            _WIKIDATA_LAST=time.monotonic();return None


def _size_reply_item(result, company_id):
    """Normalize LLM object, object.items and top-level-array reply shapes."""
    if isinstance(result, list): candidates = result
    elif isinstance(result, dict): candidates = result.get("items", result.get("companies", [result]))
    else: return {}
    if isinstance(candidates, dict): candidates = [candidates]
    if not isinstance(candidates, list): return {}
    for item in candidates:
        if not isinstance(item, dict): continue
        if item.get("id") is None or str(item.get("id")) == str(company_id): return item
    return {}


async def _fetch_company_research(client, company):
    base = _safe_company_url(company.get("url"))
    if not base: return [], "Website-URL ungültig oder nicht öffentlich erreichbar"
    urls = [base]
    career = _safe_company_url(company.get("career_url"))
    if career and urlparse(career).hostname == urlparse(base).hostname: urls.append(career)
    texts, seen = [], set()
    for index in range(6):
        if STOP_EVENT and STOP_EVENT.is_set(): break
        target = urls[index] if index < len(urls) else None
        if target is None: break
        try:
            async with client.stream("GET", target, headers={"User-Agent":"JobFinder-size-research/1.0 (company website lookup)"}) as response:
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()
                if "html" not in content_type and "text/" not in content_type: continue
                chunks = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > SIZE_MAX_PAGE_BYTES: break
                    chunks.append(chunk)
                html = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
                page_text = _extract_company_text(html)
                if page_text: texts.append((str(response.url), page_text[:5000]))
                if index == 0:
                    soup = BeautifulSoup(html, "html.parser")
                    for link in soup.find_all("a", href=True):
                        label = (link.get_text(" ", strip=True) + " " + link["href"]).lower()
                        if any(term in label for term in SIZE_LINK_TERMS):
                            candidate = _safe_company_url(urljoin(str(response.url), link["href"]))
                            if candidate and urlparse(candidate).hostname == urlparse(base).hostname and candidate not in urls:
                                urls.append(candidate)
                                if len(urls) >= 7: break
        except (httpx.HTTPError, UnicodeError, ValueError) as exc:
            log(f"  Website {target}: {type(exc).__name__}: {exc}")
        except Exception as exc:
            log(f"  Website {target}: {type(exc).__name__}: {exc}")
    combined=[]
    for url, text in texts:
        if text not in seen:
            seen.add(text); combined.append(f"Quelle: {url}\n{text}")
    return combined, ""


async def run_size_estimation(req: SizeEstimateRequest):
    STATE.update(running=True, status="running", done=0, total=0, current="Firmengrößen recherchieren", log=[],
                 run_started=time.time(), calls=0, skipped=0, input_tokens=0, output_tokens=0,
                 estimated_usd=0.0, model=req.model)
    companies=db.list_companies()
    targets=[c for c in companies if (req.all_companies or c.get("employees_estimate") is None)
             and (c.get("employees_source") or "")!="Manuell"]
    STATE["total"]=len(targets)
    log(f"Größenmodus {'mit KI-Modell' if req.mode == 'ai' else 'Ohne KI (kostenlos)'}; JSON-LD/Regex/Wikidata; {len(targets)} Firmen.")
    pricing=llm.model_info(req.model) if req.mode == "ai" else {"input_usd_per_million":0,"output_usd_per_million":0}
    semaphore=asyncio.Semaphore(SIZE_ESTIMATE_CONCURRENCY)
    timeout=httpx.Timeout(SIZE_WEBSITE_TIMEOUT, connect=5.0)
    limits=httpx.Limits(max_connections=SIZE_ESTIMATE_CONCURRENCY, max_keepalive_connections=SIZE_ESTIMATE_CONCURRENCY)

    async def account(inp, out, calls):
        with STATE_LOCK:
            STATE["calls"]+=calls; STATE["input_tokens"]+=inp; STATE["output_tokens"]+=out
            STATE["estimated_usd"]+=(inp*pricing["input_usd_per_million"]+out*pricing["output_usd_per_million"])/1_000_000

    async def ask(prompt, system):
        try:
            result, inp, out, calls=await asyncio.wait_for(llm.complete(req.model,prompt,700,system_prompt=system), timeout=75)
        except Exception as exc:
            await account(int(getattr(exc,"input_tokens",0) or 0),int(getattr(exc,"output_tokens",0) or 0),int(getattr(exc,"calls",0) or 0))
            raise
        await account(inp,out,calls)
        return result

    async def process(client, company):
        name=company.get("name", "(unbekannt)")
        async with semaphore:
            if STOP_EVENT and STOP_EVENT.is_set(): return
            STATE["current"]=name
            try:
                pages, _ = await _fetch_company_research(client, company)
                research="\n\n".join(pages)[:SIZE_TEXT_LIMIT]
                estimate=None;confidence="mittel";note="";source=""
                # JSON-LD lookup over the same small set of internal research pages.
                for url,_ in pages:
                    try:
                        r=await client.get(url,headers={"User-Agent":"JobFinder-size-research/1.0 (website facts)"})
                        if r.status_code<400 and "html" in r.headers.get("content-type","").lower(): estimate=_employee_jsonld(r.text[:SIZE_MAX_PAGE_BYTES])
                        if estimate is not None:source="Website (JSON-LD)";note="schema.org numberOfEmployees";break
                    except Exception:continue
                if estimate is None and research:
                    item=_employee_regex(research)
                    if item:estimate=item["employees_estimate"];source="Website (Regex)";note=item["note"]
                if estimate is None:
                    wiki=await _wikidata_employee_lookup(client,name)
                    if wiki:estimate=wiki["employees_estimate"];source=wiki["source"];note=wiki["note"]
                if estimate is None and req.mode=="ai" and not (STOP_EVENT and STOP_EVENT.is_set()):
                    if research:
                        try:
                            prompt=f"Extrahiere nur explizite Mitarbeiterzahl aus Website-Auszügen, keine Schätzung. Firma {name}; Text: {research}. JSON mit employees_estimate (Integer/null), confidence und note."
                            item=_size_reply_item(await ask(prompt,"Extrahiere explizite Fakten, erfinde nichts. Ausgabe nur JSON."),company.get("id"))
                            estimate=item.get("employees_estimate")
                            if isinstance(estimate,bool) or not isinstance(estimate,int) or not 0<=estimate<=10_000_000:estimate=None
                            confidence=str(item.get("confidence") or "niedrig")[:30];note=str(item.get("note") or "")[:700]
                            if estimate is not None:source="Website · KI-Modell"
                        except Exception as exc:log(f"  {name}: Website-KI fehlgeschlagen: {type(exc).__name__}: {exc}")
                    if estimate is None and not (STOP_EVENT and STOP_EVENT.is_set()):
                        try:
                            prompt=f"Vorsichtige Mitarbeiterzahl aus Modellwissen für {name} ({company.get('ort') or 'Ort unbekannt'}), bei Unsicherheit null. JSON: employees_estimate, confidence, note."
                            item=_size_reply_item(await ask(prompt,"Nur Modellwissen, keine Live-Daten/Quellen behaupten. JSON."),company.get("id"))
                            estimate=item.get("employees_estimate")
                            if isinstance(estimate,bool) or not isinstance(estimate,int) or not 0<=estimate<=10_000_000:estimate=None
                            confidence=str(item.get("confidence") or "niedrig")[:30];note=str(item.get("note") or "")[:500]
                            if estimate is not None:source="Modellwissen · "+req.model
                        except Exception as exc:log(f"  {name}: Modellwissen-Fallback fehlgeschlagen: {type(exc).__name__}: {exc}")
                if STOP_EVENT and STOP_EVENT.is_set(): return
                if estimate is not None:
                    summary=f"Konfidenz: {confidence}. {note}"[:2900]
                    saved=db.update_company_size(company["id"],estimate,source,summary,only_if_empty=not req.all_companies)
                    log(f"✓ {name}: {estimate:,} MA · {source} · {confidence}".replace(",","." ) if saved else f"↷ {name}: Wert inzwischen vorhanden/manuell geschützt")
                else:
                    log(f"— {name}: keine belastbare Mitarbeiterzahl ermittelt")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log(f"✗ {name}: {type(exc).__name__}: {exc}; nächste Firma wird fortgesetzt")
            finally:
                STATE["done"]+=1

    try:
        async with httpx.AsyncClient(timeout=timeout, limits=limits, follow_redirects=True) as client:
            tasks=[asyncio.create_task(process(client, c)) for c in targets]
            for task in asyncio.as_completed(tasks):
                try: await task
                except asyncio.CancelledError: pass
                except Exception as exc: log(f"Einzelfehler: {type(exc).__name__}: {exc}")
                if STOP_EVENT and STOP_EVENT.is_set():
                    for pending in tasks:
                        if not pending.done(): pending.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    break
        STATE["status"]="stopped" if STOP_EVENT and STOP_EVENT.is_set() else "completed"
        log("Firmengrößenschätzung gestoppt." if STATE["status"]=="stopped" else "Firmengrößenschätzung abgeschlossen.")
    except Exception as exc:
        STATE["status"]="failed";log(f"Firmengrößenschätzung fehlgeschlagen: {type(exc).__name__}: {exc}")
    finally:
        STATE.update(running=False,current="");_finish_run()


async def run_classification(req: ClassificationRequest):
    STATE.update(running=True, status="running", done=0, total=0, current="Branchen sortieren", log=[],
                 run_started=time.time(), calls=0, skipped=0, input_tokens=0, output_tokens=0,
                 estimated_usd=0.0, model=req.model)
    try:
        await classifier.classify_companies(req.model, req.force, STOP_EVENT, STATE)
        STATE["status"] = "stopped" if STOP_EVENT.is_set() else "completed"
        log("Branchensortierung gestoppt." if STOP_EVENT.is_set() else "Branchensortierung fertig.")
    except Exception as exc:
        STATE["status"] = "failed"
        log(f"Fehler bei der Branchensortierung: {type(exc).__name__}: {exc}")
    finally:
        STATE.update(running=False, current="")
        _finish_run()


async def run_company_discovery(max_minutes):
    STATE.update(running=True, status="running", done=0, total=0, current="Unternehmenssuche", log=[],
                 run_started=time.time(), calls=0, skipped=0, input_tokens=0, output_tokens=0, estimated_usd=0.0, model=None)
    try:
        from build_companies import discover_companies
        home = db.get_setting("home_location", "Stadt, Land")
        log(f"Unternehmen werden für {home} und bis {max_minutes} Fahrminuten gesucht …")
        def discovery_log(message): log(f"Discovery: {message}")
        discovered = await discover_companies(max_minutes, home_location=home, stop_event=STOP_EVENT, progress=discovery_log)
        STATE["total"] = len(discovered)
        added = 0
        for company in discovered:
            if STOP_EVENT.is_set():
                break
            if db.add_company(company):
                added += 1
            STATE["done"] += 1
        STATE["status"] = "stopped" if STOP_EVENT.is_set() else "completed"
        log(f"Entdeckung {'gestoppt' if STOP_EVENT.is_set() else 'beendet'}: {added} neu, {len(discovered)} Treffer.")
    except asyncio.CancelledError:
        STATE["status"] = "stopped"
        log("Entdeckung abgebrochen; bisherige Firmen bleiben erhalten.")
    except Exception as exc:
        STATE["status"] = "failed"
        log(f"Fehler bei der Entdeckung; vorhandene Firmen bleiben erhalten: {type(exc).__name__}: {exc}")
    finally:
        STATE.update(running=False, current="")


@app.get("/")
def index():
    return FileResponse(BASE / "index.html")


@app.get("/api/companies")
def companies():
    return load_companies()


@app.get("/api/categories")
def categories():
    return db.categories()


@app.post("/api/companies/estimate-size")
async def estimate_company_sizes(body: SizeEstimateRequest):
    global STOP_EVENT
    if STATE["running"]: raise HTTPException(409, "Ein anderer Lauf ist bereits aktiv")
    if body.mode == "ai":
        try: model=llm.model_info(body.model)
        except ValueError as exc: raise HTTPException(400, str(exc))
        env=model.get("api_key_env")
        if env and not os.environ.get(env): raise HTTPException(400, f"{env} ist nicht gesetzt")
    STOP_EVENT=asyncio.Event()
    task=asyncio.create_task(run_size_estimation(body))
    task.add_done_callback(_consume_task_exception)
    return {"started": True}


@app.put("/api/companies/{company_id}")
def edit_company(company_id: int, body: CompanyEditRequest):
    name, url, career_url = body.name.strip(), body.url.strip(), body.career_url.strip()
    if url and not re.match(r"^https?://", url, re.I): url = "https://" + url
    if career_url and not re.match(r"^https?://", career_url, re.I): career_url = "https://" + career_url
    from urllib.parse import urlparse
    for value in (url, career_url):
        if value:
            parsed = urlparse(value)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
                raise HTTPException(400, "Ungültige oder unsichere HTTP(S)-URL")
    if body.contact_email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", body.contact_email.strip()):
        raise HTTPException(400, "Ungültige Kontakt-E-Mail")
    vals = body.model_dump() if hasattr(body, "model_dump") else body.dict()
    if body.employees_estimate is not None:
        vals["employees_source"]="Manuell"
    vals.update(name=name, url=url, career_url=career_url, ort=body.ort.strip(),
                branche=body.branche.strip() if body.branche else None,
                tags=[t.strip() for t in body.tags if t.strip()], notes=body.notes.strip(),
                contact_name=body.contact_name.strip(), contact_email=body.contact_email.strip(),
                employees_source=body.employees_source.strip(), employees_note=body.employees_note.strip(),
                employees_class=body.employees_class.strip() or db.employee_class(body.employees_estimate))
    if not db.update_company(company_id, vals): raise HTTPException(404, "Unternehmen nicht gefunden")
    return {"ok": True}


class NoCareersRequest(BaseModel):
    url: str | None = None


@app.post("/api/companies/no-careers/reset")
def reset_no_careers(body: NoCareersRequest):
    return {"ok": True, "reset": db.reset_no_careers(body.url)}


@app.post("/api/companies")
def create_company(body: CompanyRequest):
    name, url = body.name.strip(), body.url.strip()
    if not name or not url:
        raise HTTPException(400, "Name und Karriere-URL sind erforderlich")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(400, "Ungültige oder unsichere HTTP(S)-URL")
    try:
        added = db.add_company({"name": name, "url": url, "ort": body.ort})
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not added:
        raise HTTPException(409, "Unternehmen bereits vorhanden (Name oder Domain)")
    return {"ok": True, "company": {"name": name, "url": url, "ort": body.ort.strip()}}


@app.get("/api/models")
def models():
    return {"models": llm.model_availability(), "pricing_note": json.loads(llm.CONFIG_PATH.read_text(encoding="utf-8")).get("pricing_note", "")}


@app.get("/api/settings")
def get_settings():
    return {"home_location": db.get_setting("home_location", "Stadt, Land"),
            "max_minutes": db.get_setting("max_minutes", 35),
            "profile": db.get_setting("profile", ""),
            "criteria": db.get_setting("criteria", "")}


@app.put("/api/settings")
def update_settings(body: SettingsRequest):
    location = body.home_location.strip()
    if not location or not 1 <= body.max_minutes <= 240:
        raise HTTPException(400, "Standort erforderlich; Fahrzeit muss 1–240 Minuten betragen")
    db.set_settings({"home_location": location, "max_minutes": body.max_minutes})
    return get_settings()


@app.put("/api/settings/texts")
def update_text_settings(body: TextSettingsRequest):
    db.set_settings({"profile": body.profile, "criteria": body.criteria})
    return get_settings()

@app.post("/api/settings/reset-texts")
def reset_text_settings():
    """Reset profile and criteria to editable project text files."""
    defaults = {}
    for key, filename in (("profile", "default_profile.txt"), ("criteria", "default_criteria.txt")):
        path = BASE / filename
        defaults[key] = path.read_text(encoding="utf-8") if path.exists() else ""
    db.set_settings(defaults)
    return get_settings()


@app.post("/api/companies/discover")
async def discover_companies_route(max_minutes: int | None = None):
    global STOP_EVENT
    if STATE["running"]:
        raise HTTPException(409, "Ein Lauf ist bereits aktiv")
    minutes = max_minutes if max_minutes is not None else int(db.get_setting("max_minutes", 35))
    if not 1 <= minutes <= 240:
        raise HTTPException(400, "Fahrzeit muss 1–240 Minuten betragen")
    STOP_EVENT = asyncio.Event()
    task = asyncio.create_task(run_company_discovery(minutes))
    task.add_done_callback(_consume_task_exception)
    return {"started": True}


@app.put("/api/companies/branche")
def set_branche(body: BrancheRequest):
    branche = body.branche
    if branche is not None and (not branche.strip() or len(branche.strip()) > 48):
        raise HTTPException(400, "Ungültige Branche (1–48 Zeichen)")
    if not db.set_company_branche(body.url, branche, manual=branche is not None):
        raise HTTPException(404, "Unternehmen nicht gefunden")
    return {"ok": True, "branche": branche, "branche_manual": int(branche is not None)}


@app.put("/api/companies/active/bulk")
def bulk_company_active(body: BulkActiveRequest):
    return {"ok": True, "updated": db.set_companies_active(body.urls, body.active)}


@app.post("/api/classify")
async def classify_route(req: ClassificationRequest):
    global STOP_EVENT
    if STATE["running"]:
        raise HTTPException(409, "Ein Lauf ist bereits aktiv")
    try:
        model = llm.model_info(req.model)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    env = model.get("api_key_env")
    if env and not os.environ.get(env):
        raise HTTPException(400, f"Modell nicht verfügbar: {env} ist nicht gesetzt")
    STOP_EVENT = asyncio.Event()
    task = asyncio.create_task(run_classification(req))
    task.add_done_callback(_consume_task_exception)
    return {"started": True}


@app.post("/api/search")
async def search(req: SearchRequest):
    global STOP_EVENT
    if STATE["running"]:
        raise HTTPException(409, "Suche läuft bereits")
    try:
        model = llm.model_info(req.model)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    env = model.get("api_key_env")
    if env and not os.environ.get(env):
        raise HTTPException(400, f"Modell nicht verfügbar: {env} ist nicht gesetzt")
    if req.complex_model:
        try: complex_model = llm.model_info(req.complex_model)
        except ValueError as exc: raise HTTPException(400, str(exc))
        if complex_model.get("api_key_env") and not os.environ.get(complex_model["api_key_env"]):
            raise HTTPException(400, f"Komplex-Seiten-Modell nicht verfügbar: {complex_model['api_key_env']} ist nicht gesetzt")
    if len(req.profile.strip()) < 1:
        raise HTTPException(400, "Profil darf nicht leer sein")
    if not 1 <= req.max_minutes <= 240:
        raise HTTPException(400, "Fahrzeit muss 1–240 Minuten betragen")
    updates = {"profile": req.profile, "criteria": req.criteria}
    if req.home_location:
        updates.update({"home_location": req.home_location, "max_minutes": req.max_minutes})
    db.set_settings(updates)
    STOP_EVENT = asyncio.Event()
    task = asyncio.create_task(run_search(req))
    task.add_done_callback(_consume_task_exception)
    return {"started": True}


@app.post("/api/stop")
def stop():
    if REASSESS_STATE["active"] and REASSESS_STOP is not None:
        REASSESS_STOP.set()
        return {"stopping": True, "reassessment": True}
    if not STATE["running"]:
        return {"stopping": False, "status": STATE["status"]}
    if STOP_EVENT is not None:
        STOP_EVENT.set()
    return {"stopping": True}


@app.get("/api/progress")
def progress():
    return {**{k: STATE[k] for k in ("running", "status", "done", "total", "current", "log", "calls", "skipped", "input_tokens", "output_tokens", "estimated_usd", "model")},
            "reassessment": {**REASSESS_STATE},
            "cumulative": db.cumulative_totals(),
            "jobs": [{**job, "is_new": (job["first_seen"] or 0) >= STATE["run_started"] > 0} for job in db.list_jobs()]}


def _manual_job_safe_url(value):
    safe = _safe_company_url(value)
    if not safe:
        raise HTTPException(400, "Bitte eine öffentliche HTTP(S)-URL ohne Zugangsdaten eingeben")
    return safe



REASSESS_STATE = {"active": False, "done": 0, "total": 0, "current": "", "stopped": False, "errors": 0}
REASSESS_STOP = None


REASSESS_MIN_TEXT = 300


def _assessment_prompt(job, source_text=None):
    profile = str(db.get_setting("profile", "") or "")[:8000]
    criteria = str(db.get_setting("criteria", "") or "")[:4000]
    description = str(source_text if source_text is not None else (job.get("summary") or "")).strip()
    if len(description) < REASSESS_MIN_TEXT:
        raise ValueError("zu wenig Stellentext (mindestens 300 Zeichen erforderlich)")
    context = "\n".join((f"Firma: {job.get('company') or ''}", f"Titel: {job.get('title') or ''}",
        f"Ort: {job.get('location') or ''}", f"Stellenbeschreibung/Volltext ({len(description)} Zeichen):\n{description}"))[:32000]
    system = ("Du bist ein Karriereberater. Bewerte genau die übergebene Stellenanzeige anhand des Profils und der Kriterien. "
        "Erfinde keine fehlenden Angaben. Antworte ausschließlich als JSON: {\"jobs\":[{\"score\":0,\"score_profile\":0,\"score_criteria\":0,\"summary\":\"...\",\"reason\":\"...\"}]}. "
        "Alle Scores sind ganze Zahlen von 0 bis 100. Gesamt-Score eigenständig beurteilen; Profilscore ist Kompetenzen/Erfahrung, Kriterienscore Suchwünsche. Texte auf Deutsch. "
        "summary und reason müssen aussagekräftige, nicht leere deutsche Texte sein.\n"
        f"Profil (maßgeblich für score_profile):\n{profile or 'nicht angegeben'}\n"
        f"Kriterien (maßgeblich für score_criteria):\n{criteria or 'keine'}")
    return system, context


async def _reassess_source_text(job):
    description = str(job.get("summary") or "").strip()
    if len(description) >= REASSESS_MIN_TEXT:
        return description
    url = _manual_job_safe_url(job.get("url")) if job.get("url") else None
    if not url:
        raise ValueError("zu wenig Stellentext; gespeicherter Text ist zu kurz und es gibt keine abrufbare Stellen-URL")
    crawler = Crawler(use_browser=True)
    try:
        await crawler.start()
        html, final_url = await crawler.fetch(url)
        # Validate redirect destination too; do not use content redirected to a private host.
        if final_url and not _safe_company_url(final_url):
            raise ValueError("Stellen-URL leitete auf ein nicht öffentliches Ziel um")
        fetched = visible_text(html or "", 30000).strip()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"zu wenig Stellentext; Stellen-URL konnte nicht abgerufen werden ({type(exc).__name__})") from exc
    finally:
        try:
            await crawler.stop()
        except Exception:
            pass
    if len(fetched) < REASSESS_MIN_TEXT:
        raise ValueError("zu wenig Stellentext; Stellen-URL lieferte keine ausreichende Stellenbeschreibung")
    return fetched


async def _reassess_one(jid, model_id, overwrite_manual=False):
    job = db.get_job(jid)
    if not job:
        raise HTTPException(404, "Stelle nicht gefunden")
    protected_score_fields = [field for field, flag in (("score", "manual_score_override"),
        ("score_profile", "manual_score_profile_override"), ("score_criteria", "manual_score_criteria_override"))
        if (job.get("is_manual") or job.get(flag)) and not overwrite_manual]
    if protected_score_fields:
        raise ValueError("Geschützte manuelle Scores können ohne Überschreibungsfreigabe nicht neu bewertet werden: " + ", ".join(protected_score_fields))
    source_text = await _reassess_source_text(job)
    system, context = _assessment_prompt(job, source_text)
    result, inp, out, calls = await llm.complete(model_id, context, 2200, system_prompt=system)
    try:
        candidates = parse_job_payload(result)
        if not candidates:
            raise ValueError("Antwort enthält kein Bewertungsobjekt")
        item = candidates[0]
        values = {"score": _score_value(item),
                  "score_profile": _optional_score(item, ("score_profile", "profile_score", "scoreProfile")),
                  "score_criteria": _optional_score(item, ("score_criteria", "criteria_score", "scoreCriteria")),
                  "summary": str(item.get("summary") or "").strip()[:12000],
                  "reason": str(item.get("reason") or "").strip()[:12000]}
        if values["score_profile"] is None or values["score_criteria"] is None:
            raise ValueError("Profil- und Kriterien-Score müssen beide als gültige Zahlen angegeben werden")
        if not values["summary"] or not values["reason"]:
            raise ValueError("KI-Antwort muss nicht leere summary- und reason-Texte enthalten")
    except Exception as exc:
        raise ValueError(f"KI-Antwort konnte nicht sicher übernommen werden: {exc}")
    info = llm.model_info(model_id)
    cost = (inp * info["input_usd_per_million"] + out * info["output_usd_per_million"]) / 1_000_000
    with STATE_LOCK:
        STATE["calls"] += calls; STATE["input_tokens"] += inp; STATE["output_tokens"] += out; STATE["estimated_usd"] += cost
    db.save_run_totals(time.time(), model_id, calls, 0, inp, out, cost)
    applied = db.apply_reassessment(jid, values, model_id, overwrite_manual=overwrite_manual)
    if not applied or not all(field in applied.get("written_fields", []) for field in ("score", "score_profile", "score_criteria")):
        missing = [field for field in ("score", "score_profile", "score_criteria") if not applied or field not in applied.get("written_fields", [])]
        raise ValueError("Bewertung nicht gespeichert; Scores geschützt oder Datensatz nicht aktualisiert: " + ", ".join(missing))
    updated_job = db.get_job(jid)
    return {"ok": True, "cost": cost, "changed_fields": applied["changed_fields"],
            "written_fields": applied["written_fields"],
            "scores": {field: updated_job.get(field) for field in ("score", "score_profile", "score_criteria")},
            "summary": updated_job.get("summary"), "reason": updated_job.get("reason"),
            "protected": [field for field, flag in (("score", "manual_score_override"), ("score_profile", "manual_score_profile_override"), ("score_criteria", "manual_score_criteria_override"), ("summary", "manual_summary_override"), ("reason", "manual_reason_override")) if (job.get("is_manual") or job.get(flag)) and not overwrite_manual]}


async def _run_reassessment_batch(model_id, ids):
    global REASSESS_STATE
    REASSESS_STATE.update(active=True, done=0, total=len(ids), current="", stopped=False, errors=0)
    with STATE_LOCK:
        STATE.update(running=True, status="running", done=0, total=len(ids), current="Wiederbewertung", log=[],
                     run_started=time.time(), calls=0, skipped=0, input_tokens=0, output_tokens=0, estimated_usd=0.0, model=model_id)
    try:
        for jid in ids:
            if REASSESS_STOP.is_set():
                REASSESS_STATE["stopped"] = True
                break
            job = db.get_job(jid)
            REASSESS_STATE["current"] = (f"{job.get('company','')}: {job.get('title','')}" if job else jid)
            STATE["current"] = REASSESS_STATE["current"]
            try:
                await _reassess_one(jid, model_id, False)
                log(f"✓ neu bewertet: {REASSESS_STATE['current']}")
            except Exception as exc:
                REASSESS_STATE["errors"] += 1
                log(f"✗ übersprungen/Fehler: {REASSESS_STATE['current']}: {exc}")
            REASSESS_STATE["done"] += 1
            STATE["done"] = REASSESS_STATE["done"]
        STATE["status"] = "stopped" if REASSESS_STATE["stopped"] else "completed"
    except Exception as exc:
        STATE["status"] = "failed"
        log(f"Fehler bei Wiederbewertung: {type(exc).__name__}: {exc}")
    finally:
        REASSESS_STATE.update(active=False, current="")
        STATE.update(running=False, current="")



@app.get("/api/jobs/reassess/preview")
def reassess_preview(model: str):
    if STATE["running"] or REASSESS_STATE["active"]:
        raise HTTPException(409, "Ein anderer Lauf ist aktiv; Wiederbewertung kann dann nicht gestartet werden.")
    try: info = llm.model_info(model)
    except ValueError as exc: raise HTTPException(400, str(exc))
    env = info.get("api_key_env")
    if env and not os.environ.get(env): raise HTTPException(400, f"Modell nicht verfügbar: {env} ist nicht gesetzt")
    candidates = db.reassessment_candidates()
    with_text = [j for j in candidates if len(str(j.get("summary") or "").strip()) >= REASSESS_MIN_TEXT or bool(j.get("url"))]
    assessable = [j for j in candidates if not (j.get("is_manual") or j.get("manual_score_override") or j.get("manual_score_profile_override") or j.get("manual_score_criteria_override"))]
    protected = sum(bool(j.get("is_manual") or j.get("manual_score_override") or j.get("manual_score_profile_override") or j.get("manual_score_criteria_override") or j.get("manual_summary_override") or j.get("manual_reason_override")) for j in candidates)
    # Planning estimate only, based on 1,800 input / 400 output tokens per listing.
    estimated = len(assessable) * (1800 * info["input_usd_per_million"] + 400 * info["output_usd_per_million"]) / 1_000_000
    return {"count": len(assessable), "without_text": len(candidates)-len(with_text), "protected": protected,
            "estimated_usd": estimated, "model": model}


@app.post("/api/jobs/reassess/batch")
async def reassess_batch(body: ReassessRequest):
    global REASSESS_STOP
    if STATE["running"] or REASSESS_STATE["active"]:
        raise HTTPException(409, "Ein anderer Lauf ist bereits aktiv; bitte warten, bis er beendet ist.")
    try: info = llm.model_info(body.model)
    except ValueError as exc: raise HTTPException(400, str(exc))
    env = info.get("api_key_env")
    if env and not os.environ.get(env): raise HTTPException(400, f"Modell nicht verfügbar: {env} ist nicht gesetzt")
    candidates = db.reassessment_candidates()
    ids = [j["id"] for j in candidates if not (j.get("is_manual") or j.get("manual_score_override") or j.get("manual_score_profile_override") or j.get("manual_score_criteria_override"))]
    if not ids: raise HTTPException(400, "Keine ungeschützten fehlenden Profil-/Kriterien-Scores vorhanden.")
    with STATE_LOCK:
        if STATE["running"] or REASSESS_STATE["active"]:
            raise HTTPException(409, "Ein anderer Lauf ist bereits aktiv; bitte warten, bis er beendet ist.")
        REASSESS_STATE.update(active=True, done=0, total=len(ids), current="", stopped=False, errors=0)
        STATE.update(running=True, status="running", done=0, total=len(ids), current="Wiederbewertung", log=[], run_started=time.time(), calls=0, skipped=0, input_tokens=0, output_tokens=0, estimated_usd=0.0, model=body.model)
    REASSESS_STOP = asyncio.Event()
    task = asyncio.create_task(_run_reassessment_batch(body.model, ids))
    task.add_done_callback(_consume_task_exception)
    return {"started": True, "total": len(ids)}


@app.post("/api/jobs/reassess/stop")
def stop_reassessment():
    if not REASSESS_STATE["active"] or REASSESS_STOP is None:
        return {"stopping": False}
    REASSESS_STOP.set()
    return {"stopping": True}


@app.post("/api/jobs/manual/analyze")
async def analyze_manual_job(body: ManualJobAnalyzeRequest):
    page_url = _manual_job_safe_url(body.url)
    try:
        info = llm.model_info(body.model)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if info.get("api_key_env") and not os.environ.get(info["api_key_env"]):
        raise HTTPException(400, f"Modell nicht verfügbar: {info['api_key_env']} ist nicht gesetzt")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8), follow_redirects=False,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0)"}) as client:
            current = page_url
            response = None
            for _ in range(6):
                _manual_job_safe_url(current)
                response = await client.get(current)
                if response.is_redirect:
                    target = response.headers.get("location")
                    if not target: raise HTTPException(400, "Die Seite leitete auf ein ungültiges Ziel weiter")
                    current = urljoin(str(response.url), target)
                    continue
                break
            if response is None or response.is_redirect:
                raise HTTPException(400, "Zu viele Weiterleitungen")
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if "html" not in content_type.lower() and "text/plain" not in content_type.lower():
                raise HTTPException(400, "Die URL liefert keine lesbare HTML- oder Textseite")
            page_html = response.text[:2_000_000]
            final_url = str(response.url)
    except HTTPException:
        raise
    except (httpx.HTTPError, UnicodeError, ValueError) as exc:
        raise HTTPException(400, f"Seite nicht ladbar: {type(exc).__name__}: {exc}")
    page_text = _llm_text(page_html)
    if len(page_text) < 250:
        # Optional Playwright fallback for SPA listings. Every browser request is
        # checked before navigation to avoid turning this into a private-network proxy.
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                try:
                    context = await browser.new_context(locale="de-DE")
                    async def guard_manual_request(route):
                        try:
                            _manual_job_safe_url(route.request.url)
                        except HTTPException:
                            await route.abort()
                        else:
                            await route.continue_()
                    await context.route("**/*", guard_manual_request)
                    page = await context.new_page()
                    await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=5000)
                    except Exception:
                        pass
                    rendered_html = await page.content()
                    rendered_url = page.url
                    _manual_job_safe_url(rendered_url)
                    rendered_text = _llm_text(rendered_html)
                    if len(rendered_text) > len(page_text):
                        page_html, page_text, final_url = rendered_html, rendered_text, rendered_url
                finally:
                    await browser.close()
        except ImportError:
            pass
        except HTTPException:
            raise
        except Exception:
            # Keep the actionable ordinary-page result/error if optional browser rendering fails.
            pass
    if len(page_text) < 60:
        raise HTTPException(400, "Auf der Seite wurde nicht genügend lesbarer Text gefunden. JavaScript-Seiten bitte manuell erfassen.")
    settings = {key: db.get_setting(key, "") for key in ("profile", "criteria")}
    if not str(settings["profile"] or "").strip():
        raise HTTPException(400, "Bitte zuerst ein Profil in den Sucheinstellungen hinterlegen")
    title_node = BeautifulSoup(page_html, "html.parser").title
    name = body.company.strip() or (title_node.get_text(" ", strip=True) if title_node else "Unbekannt")
    prompt = ("Extrahiere aus dieser konkreten Stellenanzeige genau ein Stellenobjekt als JSON, Schema: "
              '{"title":"", "company":"", "location":"", "summary":"", "reason":"", "score":0, '
              '"score_profile":0, "score_criteria":0, "tags_matched":[]}. Keine Fakten erfinden; '
              "Scores jeweils 0–100. Nutze alle drei Scores getrennt. Profil: " + str(settings["profile"])[:8000] +
              "\nKriterien: " + str(settings["criteria"])[:4000] + "\nBekannte Firma: " + name +
              "\nURL: " + final_url + "\nStellentext: " + page_text[:24000])
    system = ("Du bist ein Karriereberater. Analysiere nur diese eine Stellenanzeige. Berücksichtige Profil und Kriterien "
              "getrennt für drei Scores. Antworte ausschließlich als gültiges JSON-Objekt mit den verlangten Feldern.")
    try:
        result, input_tokens, output_tokens, calls = await llm.complete(body.model, prompt, 1800, system_prompt=system)
        item = result.get("job", result)
        if isinstance(item, list): item = item[0] if item else {}
        if not isinstance(item, dict): raise ValueError("Keine Stellenfelder in der Modellantwort")
        title = str(item.get("title") or "").strip()
        if not title: raise ValueError("Das Modell lieferte keinen Stellentitel")
        def valid_score(key):
            value = item.get(key)
            if value is None: return None
            number = _parse_score(value)
            if not 0 <= number <= 100: raise ValueError(f"{key} außerhalb 0–100")
            return number
        scores = {key: valid_score(key) for key in ("score", "score_profile", "score_criteria")}
        if any(value is None for value in scores.values()): raise ValueError("Das Modell lieferte nicht alle drei Scores")
    except Exception as exc:
        with STATE_LOCK:
            STATE["calls"] += int(getattr(exc, "calls", 0)); STATE["input_tokens"] += int(getattr(exc, "input_tokens", 0)); STATE["output_tokens"] += int(getattr(exc, "output_tokens", 0))
        raise HTTPException(502, f"Stellenanalyse fehlgeschlagen: {exc}")
    cost = (input_tokens * info["input_usd_per_million"] + output_tokens * info["output_usd_per_million"]) / 1_000_000
    with STATE_LOCK:
        STATE["calls"] += calls; STATE["input_tokens"] += input_tokens; STATE["output_tokens"] += output_tokens
        STATE["estimated_usd"] += cost
    db.save_run_totals(time.time(), body.model, calls, 0, input_tokens, output_tokens, cost)
    return {"company": str(item.get("company") or name), "company_url": final_url,
            "title": title, "url": final_url, "location": str(item.get("location") or "")[:300],
            "summary": str(item.get("summary") or "")[:12000], "reason": str(item.get("reason") or "")[:12000],
            "score": scores["score"], "score_profile": scores["score_profile"], "score_criteria": scores["score_criteria"],
            "tags_matched": item.get("tags_matched") if isinstance(item.get("tags_matched"), list) else [],
            "model_used": body.model, "contact_name": "", "note": ""}


@app.post("/api/jobs/manual")
def create_manual_job(body: ManualJobRequest):
    company = body.company.strip()
    company_url = body.company_url.strip()
    if company_url:
        found = next((c for c in db.list_companies() if c["url"].casefold() == company_url.casefold()), None)
        if found:
            company = found["name"]
        elif not _safe_company_url(company_url):
            raise HTTPException(400, "Ungültige oder unsichere Firmen-URL")
    safe_job_url = _manual_job_safe_url(body.url) if body.url else ""
    if safe_job_url and any(str(j.get("url") or "").casefold() == safe_job_url.casefold() for j in db.list_jobs()):
        raise HTTPException(409, "Diese URL ist bereits als Stelle gespeichert")
    job = body.model_dump() if hasattr(body, "model_dump") else body.dict()
    job.update(company=company, company_url=company_url or (urljoin(safe_job_url, "/") if safe_job_url else ""), url=safe_job_url)
    try:
        jid = db.add_manual_job(job)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True, "id": jid}


@app.get("/api/jobs")
def jobs(status: str | None = None, statuses: str | None = None,
        company_q: str | None = None, q: str | None = None, min_score: int | None = None, max_score: int | None = None,
        min_score_profile: int | None = None, max_score_profile: int | None = None,
        min_score_criteria: int | None = None, max_score_criteria: int | None = None):
    raw = statuses if statuses is not None else status
    selected = [s.strip().lower() for s in raw.split(",") if s.strip()] if raw else None
    allowed = {"offen", "gemerkt", "beworben", "uninteressant", "absage", "nicht bewertbar"}
    if selected and any(s not in allowed for s in selected):
        raise HTTPException(400, "Ungültiger Statusfilter")
    for label, low, high in (("score", min_score, max_score), ("score_profile", min_score_profile, max_score_profile), ("score_criteria", min_score_criteria, max_score_criteria)):
        if low is not None and not 0 <= low <= 100: raise HTTPException(400, f"{label}-Minimum muss 0–100 sein")
        if high is not None and not 0 <= high <= 100: raise HTTPException(400, f"{label}-Maximum muss 0–100 sein")
        if low is not None and high is not None and low > high: raise HTTPException(400, f"{label}-Minimum größer als Maximum")
    items=db.list_jobs(list(dict.fromkeys(selected)) if selected else None)
    query = company_q if company_q is not None else q
    if query:
        normalized_query=normalize_search(query)
        items=[j for j in items if normalized_query in normalize_search(j.get("company") or "") or normalized_query in normalize_search(j.get("title") or "")]
    for field, low, high in (("score", min_score, max_score), ("score_profile", min_score_profile, max_score_profile), ("score_criteria", min_score_criteria, max_score_criteria)):
        if low is not None or high is not None:
            items=[j for j in items if (j.get(field) is None and low == 0 and high == 100) or (j.get(field) is not None and (low is None or j[field] >= low) and (high is None or j[field] <= high))]
    return items


def normalize_search(value):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", str(value or "")) if not unicodedata.combining(ch)).casefold().strip()


@app.patch("/api/jobs/{jid}")
@app.put("/api/jobs/{jid}")
def edit_job(jid: str, body: JobEditRequest):
    vals=body.model_dump(exclude_unset=True) if hasattr(body, "model_dump") else body.dict(exclude_unset=True)
    if "title" in vals:
        title = vals["title"].strip() if isinstance(vals["title"], str) else ""
        if not title:
            raise HTTPException(422, "Stellentitel darf nicht leer sein")
        if len(title) > 300:
            raise HTTPException(422, "Stellentitel darf höchstens 300 Zeichen haben")
        vals["title"] = title
    for date_key, db_key in (("applied_date", "applied_at"), ("rejected_date", "rejected_at")):
        if date_key in vals:
            raw=vals.pop(date_key)
            if raw in (None, ""):
                vals[db_key]=None
            else:
                try:
                    from datetime import date, datetime, time as datetime_time
                    vals[db_key]=datetime.combine(date.fromisoformat(raw), datetime_time.min).timestamp()
                except (ValueError, TypeError): raise HTTPException(422, f"{date_key}: Datum muss ein gültiges Datum im Format YYYY-MM-DD sein")
    if "score" in vals: vals["manual_score_override"]=vals["score"] is not None
    if not vals: raise HTTPException(400, "Keine Änderungen angegeben")
    try: updated=db.update_job(jid, vals)
    except ValueError as exc: raise HTTPException(422, str(exc))
    if not updated: raise HTTPException(404, "Stelle nicht gefunden")
    return {"ok": True}


@app.post("/api/jobs/{jid}/status")
def status(jid: str, body: StatusRequest):
    if body.status not in ("offen", "gemerkt", "beworben", "uninteressant", "absage", "nicht bewertbar"):
        raise HTTPException(400, "Ungültiger Status")
    if not db.set_status(jid, body.status):
        raise HTTPException(404, "Stelle nicht gefunden")
    return {"ok": True}


@app.get("/api/export/beworben.xlsx")
def export_beworben():
    jobs = [j for j in db.list_jobs() if j.get("status") in ("beworben", "absage") and j.get("applied_at")]
    companies = {c["url"]: c for c in db.list_companies()}
    wb = Workbook(); ws = wb.active; ws.title = "Bewerbungen"
    headers = ["Firma", "Stellentitel", "Ort", "Ansprechpartner", "Beworben am", "Absage am", "Status", "Tags aktuell", "Score %", "Profil-Score %", "Kriterien-Score %", "Notiz", "Link"]
    ws.append(headers)
    for cell in ws[1]: cell.font = Font(bold=True)
    for job in jobs:
        company = companies.get(job.get("company_url"), {})
        contact = next((job.get(k) for k in ("contact_name", "contact_person", "contact") if job.get(k)), None) or company.get("contact_name", "")
        try: tags = json.loads(job.get("tags_matched") or "[]") if isinstance(job.get("tags_matched"), str) else (job.get("tags_matched") or [])
        except (TypeError, json.JSONDecodeError): tags = []
        ws.append([job.get("company", ""), job.get("title", ""), job.get("location", ""), contact,
                   time.strftime("%d.%m.%Y", time.localtime(job["applied_at"])),
                   time.strftime("%d.%m.%Y", time.localtime(job["rejected_at"])) if job.get("rejected_at") else "",
                   job.get("status", ""), ", ".join(str(t) for t in tags), job.get("score", 0), job.get("note", ""), job.get("url", "")])
    ws.auto_filter.ref = ws.dimensions; ws.freeze_panes = "A2"
    for col in ws.columns:
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(max(len(str(cell.value or "")) for cell in col) + 2, 12), 60)
    output = BytesIO(); wb.save(output); output.seek(0)
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=beworbene_stellen.xlsx"})



@app.get("/api/test-crawl")
async def test_crawl(url: str, browser: bool = True):
    crawler = Crawler(use_browser=browser)
    await crawler.start()
    try:
        text = await crawler.career_text(url)
    finally:
        await crawler.stop()
    return JSONResponse({"chars": len(text or ""), "preview": (text or "")[:3000]})


@app.post("/api/jobs/reassess/{jid}")
async def reassess_job(jid: str, body: ReassessRequest):
    if STATE["running"] or REASSESS_STATE["active"]:
        raise HTTPException(409, "Ein anderer Lauf ist aktiv; Wiederbewertung kann dann nicht gestartet werden.")
    try: info = llm.model_info(body.model)
    except ValueError as exc: raise HTTPException(400, str(exc))
    env = info.get("api_key_env")
    if env and not os.environ.get(env): raise HTTPException(400, f"Modell nicht verfügbar: {env} ist nicht gesetzt")
    job = db.get_job(jid)
    if not job: raise HTTPException(404, "Stelle nicht gefunden")
    protected = bool(job.get("is_manual") or any(job.get(k) for k in ("manual_score_override", "manual_score_profile_override", "manual_score_criteria_override", "manual_summary_override", "manual_reason_override")))
    if protected and not body.overwrite_manual:
        # Analyze and refresh unprotected values only; explicit confirmation is required to replace protected data.
        pass
    with STATE_LOCK:
        if STATE["running"] or REASSESS_STATE["active"]:
            raise HTTPException(409, "Ein anderer Lauf ist bereits aktiv; bitte warten, bis er beendet ist.")
        STATE.update(running=True, status="running", done=0, total=1, current=job.get("title") or jid, run_started=time.time(), calls=0, skipped=0, input_tokens=0, output_tokens=0, estimated_usd=0.0, model=body.model)
    try:
        result = await _reassess_one(jid, body.model, body.overwrite_manual)
        STATE.update(done=1, status="completed")
        return result
    except ValueError as exc:
        STATE["status"] = "failed"
        raise HTTPException(422, str(exc))
    except HTTPException:
        STATE["status"] = "failed"
        raise
    except Exception as exc:
        STATE["status"] = "failed"
        raise HTTPException(502, f"Wiederbewertung fehlgeschlagen: {exc}")
    finally:
        STATE.update(running=False, current="")


@app.post("/api/jobs/manual/analyze")
async def analyze_manual_job(body: ManualJobAnalyzeRequest):
    page_url = _manual_job_safe_url(body.url)
    try:
        info = llm.model_info(body.model)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if info.get("api_key_env") and not os.environ.get(info["api_key_env"]):
        raise HTTPException(400, f"Modell nicht verfügbar: {info['api_key_env']} ist nicht gesetzt")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8), follow_redirects=False,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0)"}) as client:
            current = page_url
            response = None
            for _ in range(6):
                _manual_job_safe_url(current)
                response = await client.get(current)
                if response.is_redirect:
                    target = response.headers.get("location")
                    if not target: raise HTTPException(400, "Die Seite leitete auf ein ungültiges Ziel weiter")
                    current = urljoin(str(response.url), target)
                    continue
                break
            if response is None or response.is_redirect:
                raise HTTPException(400, "Zu viele Weiterleitungen")
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if "html" not in content_type.lower() and "text/plain" not in content_type.lower():
                raise HTTPException(400, "Die URL liefert keine lesbare HTML- oder Textseite")
            page_html = response.text[:2_000_000]
            final_url = str(response.url)
    except HTTPException:
        raise
    except (httpx.HTTPError, UnicodeError, ValueError) as exc:
        raise HTTPException(400, f"Seite nicht ladbar: {type(exc).__name__}: {exc}")
    page_text = _llm_text(page_html)
    if len(page_text) < 250:
        # Optional Playwright fallback for SPA listings. Every browser request is
        # checked before navigation to avoid turning this into a private-network proxy.
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                try:
                    context = await browser.new_context(locale="de-DE")
                    async def guard_manual_request(route):
                        try:
                            _manual_job_safe_url(route.request.url)
                        except HTTPException:
                            await route.abort()
                        else:
                            await route.continue_()
                    await context.route("**/*", guard_manual_request)
                    page = await context.new_page()
                    await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=5000)
                    except Exception:
                        pass
                    rendered_html = await page.content()
                    rendered_url = page.url
                    _manual_job_safe_url(rendered_url)
                    rendered_text = _llm_text(rendered_html)
                    if len(rendered_text) > len(page_text):
                        page_html, page_text, final_url = rendered_html, rendered_text, rendered_url
                finally:
                    await browser.close()
        except ImportError:
            pass
        except HTTPException:
            raise
        except Exception:
            # Keep the actionable ordinary-page result/error if optional browser rendering fails.
            pass
    if len(page_text) < 60:
        raise HTTPException(400, "Auf der Seite wurde nicht genügend lesbarer Text gefunden. JavaScript-Seiten bitte manuell erfassen.")
    settings = {key: db.get_setting(key, "") for key in ("profile", "criteria")}
    if not str(settings["profile"] or "").strip():
        raise HTTPException(400, "Bitte zuerst ein Profil in den Sucheinstellungen hinterlegen")
    title_node = BeautifulSoup(page_html, "html.parser").title
    name = body.company.strip() or (title_node.get_text(" ", strip=True) if title_node else "Unbekannt")
    prompt = ("Extrahiere aus dieser konkreten Stellenanzeige genau ein Stellenobjekt als JSON, Schema: "
              '{"title":"", "company":"", "location":"", "summary":"", "reason":"", "score":0, '
              '"score_profile":0, "score_criteria":0, "tags_matched":[]}. Keine Fakten erfinden; '
              "Scores jeweils 0–100. Nutze alle drei Scores getrennt. Profil: " + str(settings["profile"])[:8000] +
              "\nKriterien: " + str(settings["criteria"])[:4000] + "\nBekannte Firma: " + name +
              "\nURL: " + final_url + "\nStellentext: " + page_text[:24000])
    system = ("Du bist ein Karriereberater. Analysiere nur diese eine Stellenanzeige. Berücksichtige Profil und Kriterien "
              "getrennt für drei Scores. Antworte ausschließlich als gültiges JSON-Objekt mit den verlangten Feldern.")
    try:
        result, input_tokens, output_tokens, calls = await llm.complete(body.model, prompt, 1800, system_prompt=system)
        item = result.get("job", result)
        if isinstance(item, list): item = item[0] if item else {}
        if not isinstance(item, dict): raise ValueError("Keine Stellenfelder in der Modellantwort")
        title = str(item.get("title") or "").strip()
        if not title: raise ValueError("Das Modell lieferte keinen Stellentitel")
        def valid_score(key):
            value = item.get(key)
            if value is None: return None
            number = _parse_score(value)
            if not 0 <= number <= 100: raise ValueError(f"{key} außerhalb 0–100")
            return number
        scores = {key: valid_score(key) for key in ("score", "score_profile", "score_criteria")}
        if any(value is None for value in scores.values()): raise ValueError("Das Modell lieferte nicht alle drei Scores")
    except Exception as exc:
        with STATE_LOCK:
            STATE["calls"] += int(getattr(exc, "calls", 0)); STATE["input_tokens"] += int(getattr(exc, "input_tokens", 0)); STATE["output_tokens"] += int(getattr(exc, "output_tokens", 0))
        raise HTTPException(502, f"Stellenanalyse fehlgeschlagen: {exc}")
    cost = (input_tokens * info["input_usd_per_million"] + output_tokens * info["output_usd_per_million"]) / 1_000_000
    with STATE_LOCK:
        STATE["calls"] += calls; STATE["input_tokens"] += input_tokens; STATE["output_tokens"] += output_tokens
        STATE["estimated_usd"] += cost
    db.save_run_totals(time.time(), body.model, calls, 0, input_tokens, output_tokens, cost)
    return {"company": str(item.get("company") or name), "company_url": final_url,
            "title": title, "url": final_url, "location": str(item.get("location") or "")[:300],
            "summary": str(item.get("summary") or "")[:12000], "reason": str(item.get("reason") or "")[:12000],
            "score": scores["score"], "score_profile": scores["score_profile"], "score_criteria": scores["score_criteria"],
            "tags_matched": item.get("tags_matched") if isinstance(item.get("tags_matched"), list) else [],
            "model_used": body.model, "contact_name": "", "note": ""}


@app.post("/api/jobs/manual")
def create_manual_job(body: ManualJobRequest):
    company = body.company.strip()
    company_url = body.company_url.strip()
    if company_url:
        found = next((c for c in db.list_companies() if c["url"].casefold() == company_url.casefold()), None)
        if found:
            company = found["name"]
        elif not _safe_company_url(company_url):
            raise HTTPException(400, "Ungültige oder unsichere Firmen-URL")
    safe_job_url = _manual_job_safe_url(body.url) if body.url else ""
    if safe_job_url and any(str(j.get("url") or "").casefold() == safe_job_url.casefold() for j in db.list_jobs()):
        raise HTTPException(409, "Diese URL ist bereits als Stelle gespeichert")
    job = body.model_dump() if hasattr(body, "model_dump") else body.dict()
    job.update(company=company, company_url=company_url or (urljoin(safe_job_url, "/") if safe_job_url else ""), url=safe_job_url)
    try:
        jid = db.add_manual_job(job)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True, "id": jid}


@app.get("/api/jobs")
def jobs(status: str | None = None, statuses: str | None = None,
        company_q: str | None = None, q: str | None = None, min_score: int | None = None, max_score: int | None = None,
        min_score_profile: int | None = None, max_score_profile: int | None = None,
        min_score_criteria: int | None = None, max_score_criteria: int | None = None):
    raw = statuses if statuses is not None else status
    selected = [s.strip().lower() for s in raw.split(",") if s.strip()] if raw else None
    allowed = {"offen", "gemerkt", "beworben", "uninteressant", "absage", "nicht bewertbar"}
    if selected and any(s not in allowed for s in selected):
        raise HTTPException(400, "Ungültiger Statusfilter")
    for label, low, high in (("score", min_score, max_score), ("score_profile", min_score_profile, max_score_profile), ("score_criteria", min_score_criteria, max_score_criteria)):
        if low is not None and not 0 <= low <= 100: raise HTTPException(400, f"{label}-Minimum muss 0–100 sein")
        if high is not None and not 0 <= high <= 100: raise HTTPException(400, f"{label}-Maximum muss 0–100 sein")
        if low is not None and high is not None and low > high: raise HTTPException(400, f"{label}-Minimum größer als Maximum")
    items=db.list_jobs(list(dict.fromkeys(selected)) if selected else None)
    query = company_q if company_q is not None else q
    if query:
        normalized_query=normalize_search(query)
        items=[j for j in items if normalized_query in normalize_search(j.get("company") or "") or normalized_query in normalize_search(j.get("title") or "")]
    for field, low, high in (("score", min_score, max_score), ("score_profile", min_score_profile, max_score_profile), ("score_criteria", min_score_criteria, max_score_criteria)):
        if low is not None or high is not None:
            items=[j for j in items if (j.get(field) is None and low == 0 and high == 100) or (j.get(field) is not None and (low is None or j[field] >= low) and (high is None or j[field] <= high))]
    return items


def normalize_search(value):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", str(value or "")) if not unicodedata.combining(ch)).casefold().strip()


@app.patch("/api/jobs/{jid}")
@app.put("/api/jobs/{jid}")
def edit_job(jid: str, body: JobEditRequest):
    vals=body.model_dump(exclude_unset=True) if hasattr(body, "model_dump") else body.dict(exclude_unset=True)
    if "title" in vals:
        title = vals["title"].strip() if isinstance(vals["title"], str) else ""
        if not title:
            raise HTTPException(422, "Stellentitel darf nicht leer sein")
        if len(title) > 300:
            raise HTTPException(422, "Stellentitel darf höchstens 300 Zeichen haben")
        vals["title"] = title
    for date_key, db_key in (("applied_date", "applied_at"), ("rejected_date", "rejected_at")):
        if date_key in vals:
            raw=vals.pop(date_key)
            if raw in (None, ""):
                vals[db_key]=None
            else:
                try:
                    from datetime import date, datetime, time as datetime_time
                    vals[db_key]=datetime.combine(date.fromisoformat(raw), datetime_time.min).timestamp()
                except (ValueError, TypeError): raise HTTPException(422, f"{date_key}: Datum muss ein gültiges Datum im Format YYYY-MM-DD sein")
    if "score" in vals: vals["manual_score_override"]=vals["score"] is not None
    if not vals: raise HTTPException(400, "Keine Änderungen angegeben")
    try: updated=db.update_job(jid, vals)
    except ValueError as exc: raise HTTPException(422, str(exc))
    if not updated: raise HTTPException(404, "Stelle nicht gefunden")
    return {"ok": True}


@app.post("/api/jobs/{jid}/status")
def status(jid: str, body: StatusRequest):
    if body.status not in ("offen", "gemerkt", "beworben", "uninteressant", "absage", "nicht bewertbar"):
        raise HTTPException(400, "Ungültiger Status")
    if not db.set_status(jid, body.status):
        raise HTTPException(404, "Stelle nicht gefunden")
    return {"ok": True}


@app.get("/api/export/beworben.xlsx")
def export_beworben():
    jobs = [j for j in db.list_jobs() if j.get("status") in ("beworben", "absage") and j.get("applied_at")]
    companies = {c["url"]: c for c in db.list_companies()}
    wb = Workbook(); ws = wb.active; ws.title = "Bewerbungen"
    headers = ["Firma", "Stellentitel", "Ort", "Ansprechpartner", "Beworben am", "Absage am", "Status", "Tags aktuell", "Score %", "Profil-Score %", "Kriterien-Score %", "Notiz", "Link"]
    ws.append(headers)
    for cell in ws[1]: cell.font = Font(bold=True)
    for job in jobs:
        company = companies.get(job.get("company_url"), {})
        contact = next((job.get(k) for k in ("contact_name", "contact_person", "contact") if job.get(k)), None) or company.get("contact_name", "")
        try: tags = json.loads(job.get("tags_matched") or "[]") if isinstance(job.get("tags_matched"), str) else (job.get("tags_matched") or [])
        except (TypeError, json.JSONDecodeError): tags = []
        ws.append([job.get("company", ""), job.get("title", ""), job.get("location", ""), contact,
                   time.strftime("%d.%m.%Y", time.localtime(job["applied_at"])),
                   time.strftime("%d.%m.%Y", time.localtime(job["rejected_at"])) if job.get("rejected_at") else "",
                   job.get("status", ""), ", ".join(str(t) for t in tags), job.get("score", 0), job.get("note", ""), job.get("url", "")])
    ws.auto_filter.ref = ws.dimensions; ws.freeze_panes = "A2"
    for col in ws.columns:
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(max(len(str(cell.value or "")) for cell in col) + 2, 12), 60)
    output = BytesIO(); wb.save(output); output.seek(0)
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=beworbene_stellen.xlsx"})



@app.get("/api/test-crawl")
async def test_crawl(url: str, browser: bool = True):
    crawler = Crawler(use_browser=browser)
    await crawler.start()
    try:
        text = await crawler.career_text(url)
    finally:
        await crawler.stop()
    return JSONResponse({"chars": len(text or ""), "preview": (text or "")[:3000]})
