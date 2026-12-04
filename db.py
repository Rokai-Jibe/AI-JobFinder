"""Accès aux données d'UN utilisateur (celui de la requête en cours).

Ce module garde l'ancienne interface (db.list_jobs(), db.set_status()…) mais ne contient plus de SQL :
tout passe par jobfinder.repo.Repo, filtré par l'utilisateur authentifié (jobfinder.context).
Appelé hors requête authentifiée, il LÈVE une erreur au lieu de lire des données au hasard.
"""
import hashlib
import json
import re
import time
from urllib.parse import urljoin, urlparse

from jobfinder.context import current_user_id
from jobfinder.repo import Repo


def _r():
    return Repo(current_user_id())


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


def job_id(company_url, title):
    host = urlparse(company_url).netloc.lower().removeprefix("www.")
    norm = re.sub(r"\(?\b[mwdx]\s*/\s*[mwdx](\s*/\s*[mwdx])?\b\)?", "", title.lower())
    norm = re.sub(r"\W+", " ", norm).strip()
    return hashlib.sha1(f"{host}|{norm}".encode()).hexdigest()[:16]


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


def list_companies():
    return _r().list_companies()


def categories():
    return _r().categories()


def set_no_careers(url):
    return _r().set_no_careers(url)


def reset_no_careers(url=None):
    return _r().reset_no_careers(url)


def set_company_branche(url, branche, manual=True):
    return _r().set_company_branche(url, branche, manual)


def classify_company(url, branche, force=False):
    return _r().classify_company(url, branche, force)


def add_company(company):
    return _r().add_company(company)


def get_setting(key, default=None):
    return _r().get_setting(key, default)


def set_settings(values):
    return _r().set_settings(values)


def company_state(company_key):
    return _r().company_state(company_key)


def set_company_state(company_key, text_hash, settings_hash, model):
    return _r().set_company_state(company_key, text_hash, settings_hash, model)


def job_exists(company_url, title):
    return _r().job_exists(job_id(company_url, title))


def job_needs_scoring(company_url, title):
    """True pour une offre absente ou jamais évaluée correctement."""
    return _r().job_needs_scoring(job_id(company_url, title))


def upsert_job(j, run_started, model=None):
    jid = job_id(j["company_url"], j.get("title", ""))
    return _r().upsert_job(jid, j, normalize_job_url(j.get("url"), j.get("company_url")), run_started, model)


def list_jobs(statuses=None):
    out = _r().list_jobs(statuses)
    for d in out:
        try:
            d["tags_matched"] = json.loads(d["tags_matched"] or "[]")
        except (TypeError, ValueError):
            d["tags_matched"] = []
        d["url"] = normalize_job_url(d.get("url"), d.get("company_url"))
        d["is_new"] = False
    return out


def add_manual_job(job):
    """Insère une offre saisie à la main (indépendante des mises à jour du crawler)."""
    url = normalize_job_url(job.get("url"), job.get("url")) if job.get("url") else ""
    company_url = str(job.get("company_url") or "").strip()
    title = str(job.get("title") or "").strip()
    if url:
        jid = job_id(company_url, title) if company_url else hashlib.sha1(f"manual|{url.casefold()}|{title.casefold()}".encode()).hexdigest()[:16]
    else:
        jid = job_id(company_url, title) if company_url else hashlib.sha1(f"manual|{job.get('company','').casefold()}|{title.casefold()}".encode()).hexdigest()[:16]
    clash = _r().insert_manual_job(jid, {**job, "title": title}, url, company_url, time.time())
    if clash == "url":
        raise ValueError("Diese URL ist bereits als Stelle gespeichert")
    if clash:
        raise ValueError("Diese Firma und dieser Stellentitel sind bereits gespeichert")
    return jid


def get_job(jid):
    return _r().get_job(jid)


def reassessment_candidates():
    return _r().reassessment_candidates()


def apply_reassessment(jid, result, model, overwrite_manual=False):
    return _r().apply_reassessment(jid, result, model, overwrite_manual)


def update_job(jid, values):
    return _r().update_job(jid, values)


def update_company_size(company_id, estimate, source, note="", size_class=None, only_if_empty=True):
    return _r().update_company_size(company_id, estimate, source, note, size_class or employee_class(estimate), only_if_empty)


def set_status(jid, status):
    return _r().set_status(jid, status)


def set_companies_active(urls, active):
    return _r().set_companies_active(urls, active)


def save_run_totals(started, model, calls, skipped, input_tokens, output_tokens, estimated_usd):
    return _r().save_run_totals(started, model, calls, skipped, input_tokens, output_tokens, estimated_usd)


def cumulative_totals():
    return _r().cumulative_totals()


def update_company(company_id, values):
    return _r().update_company(company_id, values)


def set_complex_career(url, enabled=True):
    return _r().set_complex_career(url, enabled)


def set_company_crawl(url, status, error=""):
    return _r().set_company_crawl(url, status, error)
