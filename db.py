import hashlib
import json
import re
import sqlite3
import time
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin, urlparse

DB = str(Path(__file__).with_name("jobfinder.db"))
DB_LOCK = threading.RLock()


@contextmanager
def conn():
    """Serialize SQLite access process-wide; commit/rollback and always close safely."""
    with DB_LOCK:
        c = sqlite3.connect(DB, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()


def normalize_name(value):
    return re.sub(r"[^\w]+", "", str(value or "").casefold(), flags=re.UNICODE)


def company_domain(url):
    return (urlparse(str(url or "")).hostname or "").lower().removeprefix("www.")


def normalize_job_url(value, fallback_url):
    """Return a safe absolute HTTP(S) job URL; use company career URL as fallback."""
    raw = str(value or "").strip()
    base = str(fallback_url or "").strip()
    if raw:
        try:
            parsed = urlparse(raw)
            candidate = raw if parsed.scheme else urljoin(base, raw)
            resolved = urlparse(candidate)
            if resolved.scheme.lower() in ("http", "https") and resolved.netloc:
                return candidate
        except (TypeError, ValueError):
            pass
    try:
        parsed_base = urlparse(base)
        if parsed_base.scheme.lower() in ("http", "https") and parsed_base.netloc:
            return base
    except (TypeError, ValueError):
        pass
    return ""


def _recover_json_objects(text):
    """Recover complete JSON object entries from a damaged array, respecting nested values and strings."""
    rows, start, depth = [], None, 0
    in_string = escaped = False
    for i, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = i
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    item = json.loads(text[start:i + 1])
                    if isinstance(item, dict):
                        rows.append(item)
                except json.JSONDecodeError:
                    pass
                start = None
    return rows


def _company_rows(path):
    if not path or not Path(path).exists():
        return []
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return _recover_json_objects(text)


def init(seed_companies=None, default_settings=None):
    """Initialize additively; seed defaults only for keys not already in settings."""
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, company TEXT, company_url TEXT, title TEXT, url TEXT,
            location TEXT, summary TEXT, score INTEGER, reason TEXT, tags_matched TEXT,
            minutes INTEGER, first_seen REAL, last_seen REAL, status TEXT DEFAULT 'offen');
        CREATE TABLE IF NOT EXISTS ai_cache(key TEXT PRIMARY KEY, result TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS companies(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, url TEXT NOT NULL,
            ort TEXT DEFAULT '', minutes INTEGER, lat REAL, lon REAL, created REAL NOT NULL,
            branche TEXT DEFAULT NULL, branche_manual INTEGER NOT NULL DEFAULT 0, classification_tags TEXT DEFAULT '{}',
            no_careers INTEGER NOT NULL DEFAULT 0, no_careers_at REAL DEFAULT NULL,
            employees_estimate INTEGER DEFAULT NULL, employees_source TEXT DEFAULT '', employees_note TEXT DEFAULT '', employees_class TEXT DEFAULT '',
            career_url TEXT DEFAULT '', tags TEXT DEFAULT '[]', active INTEGER NOT NULL DEFAULT 1,
            favorite INTEGER NOT NULL DEFAULT 0, notes TEXT DEFAULT '', contact_name TEXT DEFAULT '',
            contact_email TEXT DEFAULT '', source TEXT DEFAULT 'manuell', last_crawled REAL DEFAULT NULL,
            last_status TEXT DEFAULT '', last_error TEXT DEFAULT '', complex_career INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS idx_companies_url ON companies(url);
        CREATE TABLE IF NOT EXISTS company_state(
            company_key TEXT PRIMARY KEY, text_hash TEXT NOT NULL, settings_hash TEXT NOT NULL,
            analyzed_at REAL NOT NULL, model TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS run_totals(
            id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL NOT NULL, model TEXT NOT NULL,
            calls INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            estimated_usd REAL NOT NULL DEFAULT 0);
        """)
        company_cols = {row[1] for row in c.execute("PRAGMA table_info(companies)")}
        for column, declaration in (("branche", "TEXT DEFAULT NULL"),
                                   ("branche_manual", "INTEGER NOT NULL DEFAULT 0"),
                                   ("classification_tags", "TEXT DEFAULT '{}'"),
                                   ("no_careers", "INTEGER NOT NULL DEFAULT 0"),
                                   ("no_careers_at", "REAL DEFAULT NULL"),
                                   ("career_url", "TEXT DEFAULT ''"), ("tags", "TEXT DEFAULT '[]'"),
                                   ("active", "INTEGER NOT NULL DEFAULT 1"), ("favorite", "INTEGER NOT NULL DEFAULT 0"),
                                   ("notes", "TEXT DEFAULT ''"), ("contact_name", "TEXT DEFAULT ''"),
                                   ("contact_email", "TEXT DEFAULT ''"), ("source", "TEXT DEFAULT 'manuell'"),
                                   ("last_crawled", "REAL DEFAULT NULL"), ("last_status", "TEXT DEFAULT ''"),
                                   ("last_error", "TEXT DEFAULT ''"), ("complex_career", "INTEGER NOT NULL DEFAULT 0"),
                                   ("employees_estimate", "INTEGER DEFAULT NULL"), ("employees_source", "TEXT DEFAULT ''"),
                                   ("employees_note", "TEXT DEFAULT ''"), ("employees_class", "TEXT DEFAULT ''")):
            if column not in company_cols:
                c.execute(f"ALTER TABLE companies ADD COLUMN {column} {declaration}")
        job_cols = {row[1] for row in c.execute("PRAGMA table_info(jobs)")}
        for column, declaration in (("score_profile", "INTEGER DEFAULT NULL"), ("score_criteria", "INTEGER DEFAULT NULL"),
                                    ("model_used", "TEXT"), ("applied_at", "REAL DEFAULT NULL"),
                                    ("rejected_at", "REAL DEFAULT NULL"), ("note", "TEXT DEFAULT ''"),
                                    ("manual_score_override", "INTEGER NOT NULL DEFAULT 0"),
                                    ("manual_score_profile_override", "INTEGER NOT NULL DEFAULT 0"),
                                    ("manual_score_criteria_override", "INTEGER NOT NULL DEFAULT 0"),
                                    ("is_manual", "INTEGER NOT NULL DEFAULT 0"), ("contact_name", "TEXT DEFAULT ''"),
                                    ("title_manual", "TEXT DEFAULT NULL"), ("manual_summary_override", "INTEGER NOT NULL DEFAULT 0"), ("manual_reason_override", "INTEGER NOT NULL DEFAULT 0")):
            if column not in job_cols:
                c.execute(f"ALTER TABLE jobs ADD COLUMN {column} {declaration}")
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('home_location',?)",
                  (json.dumps("Stadt, Land", ensure_ascii=False),))
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('max_minutes','35')")
        for key, value in (default_settings or {}).items():
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)",
                      (key, json.dumps(value, ensure_ascii=False)))
    for company in _company_rows(seed_companies):
        if isinstance(company, dict) and company.get("name") and company.get("url"):
            add_company(company)


def list_companies():
    with conn() as c:
        rows = c.execute("SELECT c.*, (SELECT COUNT(*) FROM jobs j WHERE j.company_url=c.url) AS jobs_count FROM companies c ORDER BY c.name COLLATE NOCASE").fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["classification_tags"] = json.loads(item.get("classification_tags") or "{}")
        except (TypeError, json.JSONDecodeError):
            item["classification_tags"] = {}
        try: item["tags"] = json.loads(item.get("tags") or "[]")
        except (TypeError, json.JSONDecodeError): item["tags"] = []
        item["complex_career"] = bool(item.get("complex_career"))
        if item.get("no_careers") and "keine Karriereseite" not in item["tags"]:
            item["tags"].append("keine Karriereseite")
        out.append(item)
    return out



def categories():
    with conn() as c:
        try:
            rows = c.execute("SELECT DISTINCT branche FROM companies WHERE branche IS NOT NULL AND trim(branche)<>'' ORDER BY branche COLLATE NOCASE").fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise
    return [row[0] for row in rows]


def set_no_careers(url):
    with conn() as c:
        return c.execute("UPDATE companies SET no_careers=1,no_careers_at=? WHERE url=?", (time.time(), url)).rowcount > 0


def reset_no_careers(url=None):
    with conn() as c:
        if url is None:
            cur = c.execute("UPDATE companies SET no_careers=0,no_careers_at=NULL WHERE no_careers<>0")
        else:
            cur = c.execute("UPDATE companies SET no_careers=0,no_careers_at=NULL WHERE url=?", (url,))
        return cur.rowcount


def set_company_branche(url, branche, manual=True):
    with conn() as c:
        cur = c.execute("UPDATE companies SET branche=?,branche_manual=? WHERE url=?",
                        (branche, int(bool(manual)), url))
        return cur.rowcount > 0


def classify_company(url, branche, force=False):
    with conn() as c:
        if force:
            cur = c.execute("UPDATE companies SET branche=? WHERE url=? AND branche_manual=0", (branche, url))
        else:
            cur = c.execute("UPDATE companies SET branche=? WHERE url=? AND branche_manual=0 AND branche IS NULL", (branche, url))
        return cur.rowcount > 0


def add_company(company):
    name, url = str(company.get("name", "")).strip(), str(company.get("url", "")).strip()
    if not name or not url:
        raise ValueError("Name und URL sind erforderlich")
    nkey, domain = normalize_name(name), company_domain(url)
    with conn() as c:
        rows = c.execute("SELECT name,url FROM companies").fetchall()
        for row in rows:
            if normalize_name(row["name"]) == nkey or (domain and company_domain(row["url"]) == domain):
                return False
        source = company.get("source") or ("Google" if (company.get("classification_tags") or {}).get("google_types") else "OSM")
        c.execute("INSERT INTO companies(name,url,ort,minutes,lat,lon,created,classification_tags,career_url,source) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (name, url, str(company.get("ort") or "").strip(), company.get("minutes"),
                   company.get("lat"), company.get("lon"), time.time(),
                   json.dumps(company.get("classification_tags") or company.get("tags") or {}, ensure_ascii=False),
                   str(company.get("career_url") or ""), source))
    return True


def get_setting(key, default=None):
    with conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, json.JSONDecodeError):
        return row["value"]


def set_settings(values):
    with conn() as c:
        for key, value in values.items():
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, json.dumps(value, ensure_ascii=False)))


def company_state(company_key):
    with conn() as c:
        row = c.execute("SELECT * FROM company_state WHERE company_key=?", (company_key,)).fetchone()
    return dict(row) if row else None


def set_company_state(company_key, text_hash, settings_hash, model):
    with conn() as c:
        c.execute("""INSERT INTO company_state(company_key,text_hash,settings_hash,analyzed_at,model)
                     VALUES(?,?,?,?,?) ON CONFLICT(company_key) DO UPDATE SET
                     text_hash=excluded.text_hash,settings_hash=excluded.settings_hash,
                     analyzed_at=excluded.analyzed_at,model=excluded.model""",
                  (company_key, text_hash, settings_hash, time.time(), model))


def job_id(company_url, title):
    host = urlparse(company_url).netloc.lower().removeprefix("www.")
    norm = re.sub(r"\(?\b[mwdx]\s*/\s*[mwdx](\s*/\s*[mwdx])?\b\)?", "", title.lower())
    norm = re.sub(r"\W+", " ", norm).strip()
    return hashlib.sha1(f"{host}|{norm}".encode()).hexdigest()[:16]


def job_exists(company_url, title):
    """Fast stable identity check before requesting an LLM score for a listing."""
    jid = job_id(company_url, title)
    with conn() as c:
        return c.execute("SELECT 1 FROM jobs WHERE id=?", (jid,)).fetchone() is not None


def job_needs_scoring(company_url, title):
    """True for absent jobs and existing records that never received a usable assessment."""
    jid = job_id(company_url, title)
    with conn() as c:
        row = c.execute("SELECT score,reason FROM jobs WHERE id=?", (jid,)).fetchone()
    if row is None:
        return True
    reason = str(row["reason"] or "").strip().casefold()
    # An explicit terminal diagnostic is retained for review rather than retried on every crawl.
    if row["score"] is None and reason.startswith("nicht bewertbar:"):
        return False
    return row["score"] is None or not reason or any(token in reason for token in
            ("noch prüfen", "noch pruefen", "unbewertet", "nicht bewertet", "ausstehend"))


def upsert_job(j, run_started, model=None):
    jid, now = job_id(j["company_url"], j.get("title", "")), time.time()
    company_url = j.get("company_url")
    job_url = normalize_job_url(j.get("url"), company_url)
    raw_score = j.get("score")
    score = None if raw_score is None else int(raw_score)
    profile_score = None if j.get("score_profile") is None else int(j["score_profile"])
    criteria_score = None if j.get("score_criteria") is None else int(j["score_criteria"])
    vals = (j.get("company"), company_url, j.get("title"), job_url,
            j.get("location"), j.get("summary"), score, j.get("reason"),
            json.dumps(j.get("tags_matched") or [], ensure_ascii=False), j.get("minutes"), model,
            profile_score, criteria_score)
    assessment_status = j.get("assessment_status")
    with conn() as c:
        row = c.execute("SELECT first_seen,status,manual_score_override,manual_score_profile_override,manual_score_criteria_override,is_manual,title,title_manual FROM jobs WHERE id=?", (jid,)).fetchone()
        if row and row["is_manual"]:
            return {**j, "title": row["title"], "url": job_url, "id": jid, "first_seen": row["first_seen"], "is_new": False,
                    "status": row["status"], "model_used": model, "is_manual": True}
        if row:
            cols = "company=?,company_url=?,title=COALESCE(NULLIF(title_manual,''),?),url=?,location=?,tags_matched=?,minutes=?,model_used=?"
            params = [vals[0], vals[1], vals[2], vals[3], vals[4], vals[8], vals[9], vals[10]]
            if not row["manual_score_override"]:
                cols += ",summary=?,score=?,reason=?"; params.extend((vals[5], vals[6], vals[7]))
            if not row["manual_score_profile_override"]:
                cols += ",score_profile=?"; params.append(vals[11])
            if not row["manual_score_criteria_override"]:
                cols += ",score_criteria=?"; params.append(vals[12])
            cols += ",last_seen=?"; params.append(now)
            if assessment_status == "nicht bewertbar" and not row["manual_score_override"]:
                cols += ",status=?"; params.append(assessment_status)
            params.append(jid)
            c.execute(f"UPDATE jobs SET {cols} WHERE id=?", params)
            first, status = row["first_seen"], row["status"]
        else:
            status = assessment_status if assessment_status == "nicht bewertbar" else "offen"
            c.execute("""INSERT INTO jobs(id,company,company_url,title,url,location,summary,score,reason,
                         tags_matched,minutes,first_seen,last_seen,status,model_used,score_profile,score_criteria)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (jid, *vals[:10], now, now, status, vals[10], vals[11], vals[12]))
            first = now
    return {**j, "title": (row["title_manual"] or row["title"]) if row else j.get("title", ""), "url": job_url, "id": jid, "first_seen": first, "is_new": first >= run_started, "status": status,
            "model_used": model}


def list_jobs(statuses=None):
    with conn() as c:
        if statuses:
            marks = ",".join("?" for _ in statuses)
            rows = c.execute(f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY score DESC", tuple(statuses)).fetchall()
        else:
            rows = c.execute("SELECT * FROM jobs ORDER BY score DESC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["tags_matched"] = json.loads(d["tags_matched"] or "[]")
        # Repair legacy relative/empty URLs only in the returned object; SQLite stays untouched.
        d["url"] = normalize_job_url(d.get("url"), d.get("company_url"))
        d["is_new"] = False
        out.append(d)
    return out



def add_manual_job(job):
    """Insert a manually supplied job without coupling its lifecycle to crawler upserts."""
    url = normalize_job_url(job.get("url"), job.get("url")) if job.get("url") else ""
    company_url = str(job.get("company_url") or "").strip()
    title = str(job.get("title") or "").strip()
    if url:
        with conn() as c:
            existing = c.execute("SELECT id FROM jobs WHERE lower(url)=lower(?) AND url!=''", (url,)).fetchone()
            if existing:
                raise ValueError("Diese URL ist bereits als Stelle gespeichert")
            jid = job_id(company_url, title) if company_url else hashlib.sha1(f"manual|{url.casefold()}|{title.casefold()}".encode()).hexdigest()[:16]
            if c.execute("SELECT 1 FROM jobs WHERE id=?", (jid,)).fetchone():
                raise ValueError("Diese Firma und dieser Stellentitel sind bereits gespeichert")
            now = time.time()
            c.execute("""INSERT INTO jobs(id,company,company_url,title,url,location,summary,score,reason,tags_matched,
                         first_seen,last_seen,status,model_used,score_profile,score_criteria,note,is_manual,contact_name)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (jid, job["company"], company_url, title, url, job.get("location") or "", job.get("summary") or "",
                       job.get("score"), job.get("reason") or "", json.dumps(job.get("tags_matched") or [], ensure_ascii=False),
                       now, now, "offen", job.get("model_used") or "manuell", job.get("score_profile"),
                       job.get("score_criteria"), job.get("note") or "", 1, job.get("contact_name") or ""))
            return jid
    jid = job_id(company_url, title) if company_url else hashlib.sha1(f"manual|{job.get('company','').casefold()}|{title.casefold()}".encode()).hexdigest()[:16]
    now = time.time()
    with conn() as c:
        if c.execute("SELECT 1 FROM jobs WHERE id=?", (jid,)).fetchone():
            raise ValueError("Diese Firma und dieser Stellentitel sind bereits gespeichert")
        c.execute("""INSERT INTO jobs(id,company,company_url,title,url,location,summary,score,reason,tags_matched,
                     first_seen,last_seen,status,model_used,score_profile,score_criteria,note,is_manual,contact_name)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (jid, job["company"], company_url, title, "", job.get("location") or "", job.get("summary") or "",
                   job.get("score"), job.get("reason") or "", json.dumps(job.get("tags_matched") or [], ensure_ascii=False),
                   now, now, "offen", job.get("model_used") or "manuell", job.get("score_profile"),
                   job.get("score_criteria"), job.get("note") or "", 1, job.get("contact_name") or ""))
    return jid


def get_job(jid):
    with conn() as c:
        row = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not row:
        return None
    item = dict(row)
    try: item["tags_matched"] = json.loads(item.get("tags_matched") or "[]")
    except (TypeError, json.JSONDecodeError): item["tags_matched"] = []
    return item


def reassessment_candidates():
    with conn() as c:
        rows = c.execute("SELECT * FROM jobs WHERE score_profile IS NULL OR score_criteria IS NULL ORDER BY company COLLATE NOCASE,title COLLATE NOCASE").fetchall()
    return [dict(row) for row in rows]


def apply_reassessment(jid, result, model, overwrite_manual=False):
    """Write an AI assessment and report exactly which values changed/were writable."""
    with conn() as c:
        row = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row:
            return None
        row = dict(row)
        assignments, params, changed, written = ["model_used=?"], [model], [], []
        for field, flag in (("score", "manual_score_override"), ("score_profile", "manual_score_profile_override"),
                            ("score_criteria", "manual_score_criteria_override"),
                            ("summary", "manual_summary_override"), ("reason", "manual_reason_override")):
            if field not in result:
                continue
            protected = bool(row.get(flag)) or bool(row.get("is_manual"))
            if not overwrite_manual and protected:
                continue
            assignments.append(f"{field}=?")
            params.append(result[field])
            written.append(field)
            if row.get(field) != result[field]:
                changed.append(field)
        params.append(jid)
        cur = c.execute(f"UPDATE jobs SET {', '.join(assignments)} WHERE id=?", params)
        if cur.rowcount != 1:
            return None
        return {"changed_fields": changed, "written_fields": written}


def update_job(jid, values):
    allowed = {"score", "score_profile", "score_criteria", "summary", "reason", "applied_at", "rejected_at", "note", "title"}
    fields = [k for k in values if k in allowed]
    if "title" in fields:
        title = str(values["title"] or "").strip()
        if not title:
            raise ValueError("Stellentitel darf nicht leer sein")
        if len(title) > 300:
            raise ValueError("Stellentitel darf höchstens 300 Zeichen haben")
        values = {**values, "title": title}
    for field in ("score", "score_profile", "score_criteria"):
        if field in fields and values[field] is not None:
            if isinstance(values[field], bool) or not 0 <= int(values[field]) <= 100:
                raise ValueError(f"{field} muss zwischen 0 und 100 liegen")
    if not fields and "manual_score_override" not in values:
        return False
    assignments = [f"{k}=?" for k in fields if k != "title"]
    params = [values[k] for k in fields if k != "title"]
    if "title" in fields:
        assignments.extend(("title=?", "title_manual=?"))
        params.extend((values["title"], values["title"]))
    for field, flag in (("score", "manual_score_override"), ("score_profile", "manual_score_profile_override"), ("score_criteria", "manual_score_criteria_override"), ("summary", "manual_summary_override"), ("reason", "manual_reason_override")):
        if field in fields:
            assignments.append(f"{flag}=?")
            params.append(int(values.get(flag, values[field] is not None)))
        elif flag in values:
            assignments.append(f"{flag}=?")
            params.append(int(bool(values[flag])))
    params.append(jid)
    with conn() as c:
        cur = c.execute(f"UPDATE jobs SET {', '.join(assignments)} WHERE id=?", params)
        return cur.rowcount > 0


def employee_class(value):
    if value is None: return "unknown"
    if value < 50: return "lt50"
    if value <= 100: return "50-100"
    if value <= 200: return "100-200"
    if value <= 500: return "200-500"
    return "gt500"


def filter_companies_by_size(rows, classes=None, min_employees=None, max_employees=None):
    selected = set(classes or [])
    if not selected and min_employees is None and max_employees is None: return list(rows)
    result=[]
    for item in rows:
        value=item.get("employees_estimate")
        cls=employee_class(value)
        if selected and cls not in selected: continue
        if min_employees is not None and (value is None or value < min_employees): continue
        if max_employees is not None and (value is None or value > max_employees): continue
        result.append(item)
    return result


def update_company_size(company_id, estimate, source, note="", size_class=None, only_if_empty=True):
    with conn() as c:
        guard=" AND employees_estimate IS NULL AND COALESCE(employees_source,'')!='Manuell'" if only_if_empty else " AND COALESCE(employees_source,'')!='Manuell'"
        cur=c.execute("UPDATE companies SET employees_estimate=?,employees_source=?,employees_note=?,employees_class=? WHERE id=?"+guard,
                      (estimate, source or "", note or "", size_class or employee_class(estimate), company_id))
        return cur.rowcount > 0


def set_status(jid, status):
    """Change application state without losing existing application dates."""
    now = time.time()
    with conn() as c:
        if status == "beworben":
            cur = c.execute("UPDATE jobs SET status=?, applied_at=COALESCE(applied_at,?), rejected_at=NULL WHERE id=?",
                            (status, now, jid))
        elif status == "absage":
            cur = c.execute("UPDATE jobs SET status=?, rejected_at=COALESCE(rejected_at,?) WHERE id=?",
                            (status, now, jid))
        else:
            cur = c.execute("UPDATE jobs SET status=? WHERE id=?", (status, jid))
        return cur.rowcount > 0


def set_companies_active(urls, active):
    urls = list(dict.fromkeys(urls or []))
    if not urls:
        return 0
    total = 0
    with conn() as c:
        for offset in range(0, len(urls), 500):
            batch = urls[offset:offset + 500]
            marks = ",".join("?" for _ in batch)
            cur = c.execute(f"UPDATE companies SET active=? WHERE url IN ({marks})", (int(bool(active)), *batch))
            total += cur.rowcount
    return total


def save_run_totals(started, model, calls, skipped, input_tokens, output_tokens, estimated_usd):
    with conn() as c:
        c.execute("INSERT INTO run_totals(started,model,calls,skipped,input_tokens,output_tokens,estimated_usd) VALUES(?,?,?,?,?,?,?)",
                  (started, model, calls, skipped, input_tokens, output_tokens, estimated_usd))


def cumulative_totals():
    with conn() as c:
        row = c.execute("""SELECT COALESCE(SUM(calls),0) calls,COALESCE(SUM(skipped),0) skipped,
                         COALESCE(SUM(input_tokens),0) input_tokens,COALESCE(SUM(output_tokens),0) output_tokens,
                         COALESCE(SUM(estimated_usd),0) estimated_usd FROM run_totals""").fetchone()
    return dict(row)


def update_company(company_id, values):
    fields = ("name", "url", "career_url", "branche", "ort", "active", "favorite", "notes", "contact_name", "contact_email", "no_careers", "complex_career", "tags", "employees_estimate", "employees_source", "employees_note", "employees_class")
    data = {k: values.get(k) for k in fields}
    data["tags"] = list(data["tags"] or [])
    if data["no_careers"] and "keine Karriereseite" not in data["tags"]: data["tags"].append("keine Karriereseite")
    if not data["no_careers"]: data["tags"] = [t for t in data["tags"] if t.casefold() != "keine karriereseite"]
    with conn() as c:
        cur = c.execute("""UPDATE companies SET name=?,url=?,career_url=?,branche=?,branche_manual=?,ort=?,
            active=?,favorite=?,notes=?,contact_name=?,contact_email=?,no_careers=?,complex_career=?,tags=?,
            employees_estimate=?,employees_source=?,employees_note=?,employees_class=? WHERE id=?""",
            (data["name"], data["url"], data["career_url"], data["branche"], int(bool(data["branche"])), data["ort"],
             int(bool(data["active"])), int(bool(data["favorite"])), data["notes"], data["contact_name"],
             data["contact_email"], int(bool(data["no_careers"])), int(bool(data["complex_career"])), json.dumps(data["tags"], ensure_ascii=False),
             data["employees_estimate"], data["employees_source"], data["employees_note"], data["employees_class"], company_id))
        return cur.rowcount > 0


def set_complex_career(url, enabled=True):
    with conn() as c:
        return c.execute("UPDATE companies SET complex_career=? WHERE url=?", (int(bool(enabled)), url)).rowcount > 0


def set_company_crawl(url, status, error=""):
    with conn() as c:
        c.execute("UPDATE companies SET last_crawled=?,last_status=?,last_error=? WHERE url=?",
                  (time.time(), str(status or ""), str(error or ""), url))
