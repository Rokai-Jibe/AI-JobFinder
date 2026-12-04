"""Couche d'accès centralisée aux données métier.

RÈGLE : tout accès aux tables métier (entreprises, offres, réglages, coûts…) passe par `Repo(user_id)`.
 - Chaque requête est filtrée par user_id ici, dans UN seul endroit (jamais dans les routes).
 - En plus, PostgreSQL applique la sécurité par ligne (RLS) : même un oubli ici ne fuiterait rien.
Un test automatique interdit d'importer les modèles métier ailleurs (tests/test_isolation.py).
"""
import json
import math
import re
import time
from urllib.parse import urlparse

from sqlalchemy import Float, Integer, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .database import user_session
from .logsafe import redact
from .models import Company, CompanyState, Job, ProviderKey, RunTotal, Task, UserSetting

ALLOWED_SETTINGS = {"home_location", "max_minutes", "home_lat", "home_lon", "profile", "criteria"}
DEFAULT_SETTINGS = {"home_location": "Stadt, Land", "max_minutes": 35, "profile": "", "criteria": ""}


def normalize_name(value):
    return re.sub(r"[^\w]+", "", str(value or "").casefold(), flags=re.UNICODE)


def company_domain(url):
    return (urlparse(str(url or "")).hostname or "").lower().removeprefix("www.")


def _row(obj, skip=("user_id", "pk")):
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns if c.name not in skip}


def _job_dict(job):
    d = _row(job)
    d["id"] = d.pop("job_key")
    return d


TEXT_CAP = 100_000


def _run_sig(started, model, calls, tokens_in, tokens_out, usd):
    return (round(float(started or 0), 3), str(model), int(calls or 0), int(tokens_in or 0), int(tokens_out or 0), round(float(usd or 0), 6))


def _clean_row(model, raw: dict) -> dict:
    """Ne garde que les colonnes connues, convertit chaque valeur au type de la colonne ; une valeur inconvertible est ignorée."""
    out = {}
    for col in model.__table__.columns:
        if col.name in ("user_id", "pk", "id") or col.name not in raw:
            continue
        value = raw[col.name]
        if value is None or isinstance(value, (bytes, bytearray)):
            continue
        try:
            if isinstance(col.type, Integer):
                value = int(float(value))
            elif isinstance(col.type, Float):
                value = float(value)
                if not math.isfinite(value):
                    continue
            else:
                value = str(value).replace("\x00", "")[:TEXT_CAP]
        except (TypeError, ValueError, OverflowError):
            continue
        out[col.name] = value
    return out


def _clean_setting(key, value):
    if key not in ALLOWED_SETTINGS:
        return None
    try:
        if key in ("profile", "criteria", "home_location"):
            cap = {"profile": 8000, "criteria": 4000, "home_location": 300}[key]
            value = str(value).replace("\x00", "").strip()[:cap]
            return value or None
        number = float(value)
        if not math.isfinite(number):
            return None
        if key == "max_minutes":
            return int(number) if 1 <= number <= 240 else None
        if key == "home_lat":
            return number if -90 <= number <= 90 else None
        return number if -180 <= number <= 180 else None     # home_lon
    except (TypeError, ValueError):
        return None


class Repo:
    def __init__(self, user_id: int):
        if user_id is None:
            raise PermissionError("Repo sans utilisateur")
        self.uid = int(user_id)

    def _s(self):
        return user_session(self.uid)

    # ---------------- réglages ----------------
    def get_setting(self, key, default=None):
        with self._s() as s:
            row = s.get(UserSetting, (self.uid, key))
        if row is not None:
            return row.value
        return DEFAULT_SETTINGS.get(key) if default is None else default

    def set_settings(self, values: dict):
        bad = set(values) - ALLOWED_SETTINGS
        if bad:
            raise ValueError("Réglage inconnu : " + ", ".join(sorted(bad)))
        with self._s() as s:
            for key, value in values.items():
                stmt = pg_insert(UserSetting).values(user_id=self.uid, key=key, value=value)
                s.execute(stmt.on_conflict_do_update(index_elements=["user_id", "key"], set_={"value": stmt.excluded.value}))
            s.commit()

    # ---------------- entreprises ----------------
    def list_companies(self):
        with self._s() as s:
            counts = dict(s.execute(select(Job.company_url, func.count()).where(Job.user_id == self.uid).group_by(Job.company_url)).all())
            rows = s.scalars(select(Company).where(Company.user_id == self.uid).order_by(func.lower(Company.name), Company.id)).all()
            out = []
            for c in rows:
                item = _row(c)
                item["jobs_count"] = counts.get(c.url, 0)
                try:
                    item["classification_tags"] = json.loads(item.get("classification_tags") or "{}")
                except (TypeError, json.JSONDecodeError):
                    item["classification_tags"] = {}
                try:
                    item["tags"] = json.loads(item.get("tags") or "[]")
                except (TypeError, json.JSONDecodeError):
                    item["tags"] = []
                item["complex_career"] = bool(item.get("complex_career"))
                if item.get("no_careers") and "keine Karriereseite" not in item["tags"]:
                    item["tags"].append("keine Karriereseite")
                out.append(item)
        return out

    def categories(self):
        with self._s() as s:
            rows = s.scalars(select(Company.branche).where(Company.user_id == self.uid, Company.branche.is_not(None),
                                                           func.trim(Company.branche) != "").distinct()).all()
        return sorted(rows, key=str.casefold)

    def _update_companies(self, where, **values):
        with self._s() as s:
            res = s.execute(update(Company).where(Company.user_id == self.uid, *where).values(**values))
            s.commit()
            return res.rowcount

    def set_no_careers(self, url):
        return self._update_companies([Company.url == url], no_careers=1, no_careers_at=time.time()) > 0

    def reset_no_careers(self, url=None):
        where = [Company.no_careers != 0] if url is None else [Company.url == url]
        return self._update_companies(where, no_careers=0, no_careers_at=None)

    def set_company_branche(self, url, branche, manual=True):
        return self._update_companies([Company.url == url], branche=branche, branche_manual=int(bool(manual))) > 0

    def classify_company(self, url, branche, force=False):
        where = [Company.url == url, Company.branche_manual == 0]
        if not force:
            where.append(Company.branche.is_(None))
        return self._update_companies(where, branche=branche) > 0

    def add_company(self, company):
        name, url = str(company.get("name", "")).strip(), str(company.get("url", "")).strip()
        if not name or not url:
            raise ValueError("Name und URL sind erforderlich")
        nkey, domain = normalize_name(name), company_domain(url)
        with self._s() as s:
            for n, u in s.execute(select(Company.name, Company.url).where(Company.user_id == self.uid)).all():
                if normalize_name(n) == nkey or (domain and company_domain(u) == domain):
                    return False
            source = company.get("source") or ("Google" if (company.get("classification_tags") or {}).get("google_types") else "OSM")
            s.add(Company(user_id=self.uid, name=name, url=url, ort=str(company.get("ort") or "").strip(),
                          minutes=company.get("minutes"), lat=company.get("lat"), lon=company.get("lon"), created=time.time(),
                          classification_tags=json.dumps(company.get("classification_tags") or company.get("tags") or {}, ensure_ascii=False),
                          career_url=str(company.get("career_url") or ""), source=source))
            s.commit()
        return True

    def set_companies_active(self, urls, active):
        urls = list(dict.fromkeys(urls or []))
        total = 0
        for i in range(0, len(urls), 500):
            total += self._update_companies([Company.url.in_(urls[i:i + 500])], active=int(bool(active)))
        return total

    def update_company(self, company_id, values):
        fields = ("name", "url", "career_url", "branche", "ort", "active", "favorite", "notes", "contact_name", "contact_email",
                  "no_careers", "complex_career", "tags", "employees_estimate", "employees_source", "employees_note", "employees_class")
        data = {k: values.get(k) for k in fields}
        data["tags"] = list(data["tags"] or [])
        if data["no_careers"] and "keine Karriereseite" not in data["tags"]:
            data["tags"].append("keine Karriereseite")
        if not data["no_careers"]:
            data["tags"] = [t for t in data["tags"] if t.casefold() != "keine karriereseite"]
        new = dict(name=data["name"], url=data["url"], career_url=data["career_url"], branche=data["branche"],
                   branche_manual=int(bool(data["branche"])), ort=data["ort"], active=int(bool(data["active"])),
                   favorite=int(bool(data["favorite"])), notes=data["notes"], contact_name=data["contact_name"],
                   contact_email=data["contact_email"], no_careers=int(bool(data["no_careers"])),
                   complex_career=int(bool(data["complex_career"])), tags=json.dumps(data["tags"], ensure_ascii=False),
                   employees_estimate=data["employees_estimate"], employees_source=data["employees_source"],
                   employees_note=data["employees_note"], employees_class=data["employees_class"])
        return self._update_companies([Company.id == company_id], **new) > 0

    def update_company_size(self, company_id, estimate, source, note="", size_class="", only_if_empty=True):
        where = [Company.id == company_id, func.coalesce(Company.employees_source, "") != "Manuell"]
        if only_if_empty:
            where.append(Company.employees_estimate.is_(None))
        return self._update_companies(where, employees_estimate=estimate, employees_source=source or "",
                                      employees_note=note or "", employees_class=size_class or "") > 0

    def set_complex_career(self, url, enabled=True):
        return self._update_companies([Company.url == url], complex_career=int(bool(enabled))) > 0

    def set_company_crawl(self, url, status, error=""):
        self._update_companies([Company.url == url], last_crawled=time.time(), last_status=redact(str(status or "")), last_error=redact(str(error or "")))

    # ---------------- état d'analyse ----------------
    def company_state(self, company_key):
        with self._s() as s:
            row = s.get(CompanyState, (self.uid, company_key))
            return _row(row) if row else None

    def set_company_state(self, company_key, text_hash, settings_hash, model):
        with self._s() as s:
            stmt = pg_insert(CompanyState).values(user_id=self.uid, company_key=company_key, text_hash=text_hash,
                                                  settings_hash=settings_hash, analyzed_at=time.time(), model=model)
            s.execute(stmt.on_conflict_do_update(index_elements=["user_id", "company_key"], set_={
                "text_hash": stmt.excluded.text_hash, "settings_hash": stmt.excluded.settings_hash,
                "analyzed_at": stmt.excluded.analyzed_at, "model": stmt.excluded.model}))
            s.commit()

    # ---------------- offres ----------------
    def _job(self, s, jid):
        return s.scalar(select(Job).where(Job.user_id == self.uid, Job.job_key == jid))

    def get_job(self, jid):
        with self._s() as s:
            job = self._job(s, jid)
            d = _job_dict(job) if job else None
        if d is None:
            return None
        try:
            d["tags_matched"] = json.loads(d.get("tags_matched") or "[]")
        except (TypeError, json.JSONDecodeError):
            d["tags_matched"] = []
        return d

    def job_exists(self, jid):
        with self._s() as s:
            return self._job(s, jid) is not None

    def job_needs_scoring(self, jid):
        with self._s() as s:
            job = self._job(s, jid)
            exists = job is not None
            score, reason = (job.score, job.reason) if job else (None, None)
        if not exists:
            return True
        reason = str(reason or "").strip().casefold()
        if score is None and reason.startswith("nicht bewertbar:"):
            return False
        return score is None or not reason or any(t in reason for t in ("noch prüfen", "noch pruefen", "unbewertet", "nicht bewertet", "ausstehend"))

    def upsert_job(self, jid, j, job_url, run_started, model=None):
        now = time.time()
        raw = j.get("score")
        score = None if raw is None else int(raw)
        ps = None if j.get("score_profile") is None else int(j["score_profile"])
        cs = None if j.get("score_criteria") is None else int(j["score_criteria"])
        status_in = j.get("assessment_status")
        tags = json.dumps(j.get("tags_matched") or [], ensure_ascii=False)
        with self._s() as s:
            row = self._job(s, jid)
            if row and row.is_manual:
                return {**j, "title": row.title, "url": job_url, "id": jid, "first_seen": row.first_seen, "is_new": False,
                        "status": row.status, "model_used": model, "is_manual": True}
            if row:
                row.company, row.company_url = j.get("company"), j.get("company_url")
                row.title = row.title_manual or j.get("title")
                row.url, row.location, row.tags_matched, row.minutes, row.model_used = job_url, j.get("location"), tags, j.get("minutes"), model
                if not row.manual_score_override:
                    row.summary, row.score, row.reason = j.get("summary"), score, j.get("reason")
                if not row.manual_score_profile_override:
                    row.score_profile = ps
                if not row.manual_score_criteria_override:
                    row.score_criteria = cs
                row.last_seen = now
                if status_in == "nicht bewertbar" and not row.manual_score_override:
                    row.status = status_in
                first, status, title = row.first_seen, row.status, row.title
            else:
                status = status_in if status_in == "nicht bewertbar" else "offen"
                s.add(Job(user_id=self.uid, job_key=jid, company=j.get("company"), company_url=j.get("company_url"), title=j.get("title"),
                          url=job_url, location=j.get("location"), summary=j.get("summary"), score=score, reason=j.get("reason"),
                          tags_matched=tags, minutes=j.get("minutes"), first_seen=now, last_seen=now, status=status,
                          model_used=model, score_profile=ps, score_criteria=cs))
                first, title = now, j.get("title", "")
            s.commit()
        return {**j, "title": title, "url": job_url, "id": jid, "first_seen": first, "is_new": first >= run_started,
                "status": status, "model_used": model}

    def list_jobs(self, statuses=None):
        with self._s() as s:
            q = select(Job).where(Job.user_id == self.uid)
            if statuses:
                q = q.where(Job.status.in_(list(statuses)))
            rows = s.scalars(q.order_by(Job.score.desc().nulls_last(), Job.pk)).all()
            return [_job_dict(r) for r in rows]

    def insert_manual_job(self, jid, job, url, company_url, now):
        """Renvoie 'url' ou 'key' si doublon, sinon None."""
        with self._s() as s:
            if url and s.scalar(select(Job.pk).where(Job.user_id == self.uid, func.lower(Job.url) == url.lower(), Job.url != "")):
                return "url"
            if self._job(s, jid):
                return "key"
            s.add(Job(user_id=self.uid, job_key=jid, company=job["company"], company_url=company_url, title=job["title"], url=url,
                      location=job.get("location") or "", summary=job.get("summary") or "", score=job.get("score"),
                      reason=job.get("reason") or "", tags_matched=json.dumps(job.get("tags_matched") or [], ensure_ascii=False),
                      first_seen=now, last_seen=now, status="offen", model_used=job.get("model_used") or "manuell",
                      score_profile=job.get("score_profile"), score_criteria=job.get("score_criteria"),
                      note=job.get("note") or "", is_manual=1, contact_name=job.get("contact_name") or ""))
            s.commit()
        return None

    def reassessment_candidates(self):
        with self._s() as s:
            rows = s.scalars(select(Job).where(Job.user_id == self.uid, (Job.score_profile.is_(None)) | (Job.score_criteria.is_(None)))
                             .order_by(func.lower(Job.company), func.lower(Job.title))).all()
            return [_job_dict(r) for r in rows]

    def apply_reassessment(self, jid, result, model, overwrite_manual=False):
        with self._s() as s:
            job = self._job(s, jid)
            if not job:
                return None
            job.model_used = model
            changed, written = [], []
            for field, flag in (("score", "manual_score_override"), ("score_profile", "manual_score_profile_override"),
                                ("score_criteria", "manual_score_criteria_override"),
                                ("summary", "manual_summary_override"), ("reason", "manual_reason_override")):
                if field not in result:
                    continue
                if not overwrite_manual and (getattr(job, flag) or job.is_manual):
                    continue
                written.append(field)
                if getattr(job, field) != result[field]:
                    changed.append(field)
                setattr(job, field, result[field])
            s.commit()
        return {"changed_fields": changed, "written_fields": written}

    def update_job(self, jid, values):
        allowed = {"score", "score_profile", "score_criteria", "summary", "reason", "applied_at", "rejected_at", "note", "title"}
        fields = [k for k in values if k in allowed]
        if "title" in fields:
            title = str(values["title"] or "").strip()
            if not title:
                raise ValueError("Stellentitel darf nicht leer sein")
            if len(title) > 300:
                raise ValueError("Stellentitel darf höchstens 300 Zeichen haben")
            values = {**values, "title": title}
        for f in ("score", "score_profile", "score_criteria"):
            if f in fields and values[f] is not None:
                if isinstance(values[f], bool) or not 0 <= int(values[f]) <= 100:
                    raise ValueError(f"{f} muss zwischen 0 und 100 liegen")
        if not fields and "manual_score_override" not in values:
            return False
        with self._s() as s:
            job = self._job(s, jid)
            if not job:
                return False
            for k in fields:
                if k == "title":
                    job.title = job.title_manual = values["title"]
                else:
                    setattr(job, k, values[k])
            for field, flag in (("score", "manual_score_override"), ("score_profile", "manual_score_profile_override"),
                                ("score_criteria", "manual_score_criteria_override"), ("summary", "manual_summary_override"),
                                ("reason", "manual_reason_override")):
                if field in fields:
                    setattr(job, flag, int(values.get(flag, values[field] is not None)))
                elif flag in values:
                    setattr(job, flag, int(bool(values[flag])))
            s.commit()
        return True

    def set_status(self, jid, status):
        now = time.time()
        with self._s() as s:
            job = self._job(s, jid)
            if not job:
                return False
            job.status = status
            if status == "beworben":
                job.applied_at, job.rejected_at = job.applied_at or now, None
            elif status == "absage":
                job.rejected_at = job.rejected_at or now
            s.commit()
        return True

    # ---------------- coûts ----------------
    def save_run_totals(self, started, model, calls, skipped, input_tokens, output_tokens, estimated_usd):
        with self._s() as s:
            s.add(RunTotal(user_id=self.uid, started=started, model=model, calls=calls, skipped=skipped,
                           input_tokens=input_tokens, output_tokens=output_tokens, estimated_usd=estimated_usd))
            s.commit()

    def cost_since(self, epoch_seconds: float) -> float:
        """Coût déjà enregistré par CET utilisateur depuis `epoch_seconds` (les lancements en cours ne sont enregistrés qu'à leur fin)."""
        with self._s() as s:
            return float(s.scalar(select(func.coalesce(func.sum(RunTotal.estimated_usd), 0.0))
                                  .where(RunTotal.user_id == self.uid, RunTotal.started >= epoch_seconds)) or 0.0)

    def cumulative_totals(self):
        with self._s() as s:
            row = s.execute(select(func.coalesce(func.sum(RunTotal.calls), 0), func.coalesce(func.sum(RunTotal.skipped), 0),
                                   func.coalesce(func.sum(RunTotal.input_tokens), 0), func.coalesce(func.sum(RunTotal.output_tokens), 0),
                                   func.coalesce(func.sum(RunTotal.estimated_usd), 0.0)).where(RunTotal.user_id == self.uid)).one()
        return {"calls": int(row[0]), "skipped": int(row[1]), "input_tokens": int(row[2]), "output_tokens": int(row[3]),
                "estimated_usd": float(row[4])}

    # ---------------- import (manage.py import-sqlite) ----------------
    def import_rows(self, table: str, rows: list[dict]) -> int:
        """Insère des lignes déjà au format des tables (ignore les doublons). Réservé à l'import."""
        model = {"companies": Company, "jobs": Job, "company_state": CompanyState, "run_totals": RunTotal}[table]
        cols = ({c.name for c in model.__table__.columns} - {"user_id", "pk", "id"}) | ({"job_key"} if table == "jobs" else set())
        done = 0
        with self._s() as s:
            for r in rows:
                data = {k: v for k, v in r.items() if k in cols and not (v is None and not model.__table__.columns[k].nullable)}
                s.execute(pg_insert(model).values(user_id=self.uid, **data).on_conflict_do_nothing())
                done += 1
            s.commit()
        return done

    # ---------------- import d'une ancienne base (voir jobfinder/importer.py) ----------------
    def import_bundle(self, bundle: dict, mode: str = "merge", with_settings: bool = True, dry_run: bool = False) -> dict:
        """Importe en UNE transaction (tout ou rien). dry_run : mêmes calculs, puis annulation : le compte n'est pas modifié.

        merge   : ajoute ce qui manque ; ne modifie ni ne remplace JAMAIS une donnée existante (statuts, notes, scores…).
        replace : supprime d'abord les entreprises, offres, états d'analyse et coûts de CE compte, puis importe.
        """
        if mode not in ("merge", "replace"):
            raise ValueError("mode")
        models = {"companies": Company, "jobs": Job, "company_state": CompanyState, "run_totals": RunTotal}
        report = {t: {"in_file": len(bundle.get(t) or []), "added": 0, "existing": 0, "invalid": 0} for t in models}
        deleted, applied = {}, []
        s = self._s()
        try:
            if mode == "replace":
                for t, m in models.items():
                    deleted[t] = s.execute(delete(m).where(m.user_id == self.uid)).rowcount
            # ce qui existe DÉJÀ avant l'import (figé : on ne compare pas les lignes du fichier entre elles)
            urls, names, domains, job_keys, state_keys, run_sigs = set(), set(), set(), set(), set(), set()
            for n, u in s.execute(select(Company.name, Company.url).where(Company.user_id == self.uid)).all():
                urls.add(u), names.add(normalize_name(n))
                if company_domain(u):
                    domains.add(company_domain(u))
            job_keys.update(s.scalars(select(Job.job_key).where(Job.user_id == self.uid)).all())
            state_keys.update(s.scalars(select(CompanyState.company_key).where(CompanyState.user_id == self.uid)).all())
            for r in s.execute(select(RunTotal.started, RunTotal.model, RunTotal.calls, RunTotal.input_tokens, RunTotal.output_tokens,
                                      RunTotal.estimated_usd).where(RunTotal.user_id == self.uid)).all():
                run_sigs.add(_run_sig(*r))

            def insert(table, values):
                """Une ligne, isolée (repli quand un lot échoue) : 'added', 'existing' ou 'invalid' – jamais d'exception."""
                try:
                    with s.begin_nested():
                        stmt = pg_insert(models[table]).values(user_id=self.uid, **values).on_conflict_do_nothing()
                        res = s.execute(stmt.returning(models[table].user_id))      # RETURNING : une ligne seulement si elle a vraiment été insérée
                        inserted = res.first() is not None
                    return "added" if inserted else "existing"
                except Exception:
                    return "invalid"

            pending = {t: [] for t in models}

            def flush(table):
                """Insère par lots (rapide). Si un lot échoue, ses lignes sont retentées une par une pour isoler les invalides."""
                groups = {}
                for v in pending[table]:
                    groups.setdefault(tuple(sorted(v)), []).append(v)
                for rows in groups.values():
                    try:
                        with s.begin_nested():
                            for i in range(0, len(rows), 500):
                                s.execute(pg_insert(models[table]).on_conflict_do_nothing(), [{"user_id": self.uid, **v} for v in rows[i:i + 500]])
                        report[table]["added"] += len(rows)
                    except Exception:
                        for v in rows:
                            report[table][insert(table, v)] += 1

            seen_urls = set()
            for raw in bundle.get("companies") or []:
                row = _clean_row(Company, raw)
                name, url = str(row.get("name") or "").strip()[:200], str(row.get("url") or "").strip()[:2048]
                if not name or not url.lower().startswith(("http://", "https://")) or url in seen_urls:
                    report["companies"]["invalid" if not (url in seen_urls) else "existing"] += 1
                    continue
                if url in urls or normalize_name(name) in names or (company_domain(url) and company_domain(url) in domains):
                    report["companies"]["existing"] += 1
                    continue
                seen_urls.add(url)
                row.update(name=name, url=url)
                if not str(row.get("career_url") or "").lower().startswith(("http://", "https://")):
                    row["career_url"] = ""
                row.setdefault("created", time.time())
                if row["created"] is None:
                    row["created"] = time.time()
                pending["companies"].append(row)
            flush("companies")
            seen_keys = set()
            for raw in bundle.get("jobs") or []:
                row = _clean_row(Job, raw)
                key = str(raw.get("job_key") or "").strip()[:64]
                if not key:
                    report["jobs"]["invalid"] += 1
                    continue
                if key in job_keys or key in seen_keys:
                    report["jobs"]["existing"] += 1
                    continue
                seen_keys.add(key)
                row["job_key"] = key
                for f in ("url", "company_url"):
                    if row.get(f) and not str(row[f]).lower().startswith(("http://", "https://")):
                        row[f] = None
                pending["jobs"].append(row)
            flush("jobs")
            seen_states = set()
            for raw in bundle.get("company_state") or []:
                row = _clean_row(CompanyState, raw)
                key = str(row.get("company_key") or "").strip()
                if not key:
                    report["company_state"]["invalid"] += 1
                elif key in state_keys or key in seen_states:
                    report["company_state"]["existing"] += 1
                else:
                    seen_states.add(key)
                    pending["company_state"].append(row)
            flush("company_state")
            for raw in bundle.get("run_totals") or []:
                row = _clean_row(RunTotal, raw)
                if row.get("started") is None or not row.get("model"):
                    report["run_totals"]["invalid"] += 1
                elif _run_sig(row.get("started"), row.get("model"), row.get("calls"), row.get("input_tokens"), row.get("output_tokens"),
                              row.get("estimated_usd")) in run_sigs:
                    report["run_totals"]["existing"] += 1
                else:
                    pending["run_totals"].append(row)
            flush("run_totals")
            if with_settings:
                for key, value in (bundle.get("settings") or {}).items():
                    value = _clean_setting(key, value)
                    if value is None:
                        continue
                    current = s.get(UserSetting, (self.uid, key))
                    empty = current is None or current.value in (None, "") or current.value == DEFAULT_SETTINGS.get(key)
                    if mode == "replace" or empty:
                        stmt = pg_insert(UserSetting).values(user_id=self.uid, key=key, value=value)
                        s.execute(stmt.on_conflict_do_update(index_elements=["user_id", "key"], set_={"value": stmt.excluded.value}))
                        applied.append(key)
            s.rollback() if dry_run else s.commit()
        except BaseException:
            s.rollback()
            raise
        finally:
            s.close()
        return {"mode": mode, "dry_run": dry_run, "tables": report, "deleted": deleted, "settings_applied": sorted(applied)}

    # ---------------- clés API (toujours chiffrées ; voir jobfinder/keys.py) ----------------
    def list_keys(self):
        """Métadonnées seulement : jamais le texte chiffré, encore moins la clé."""
        with self._s() as s:
            return [{"provider": k.provider, "prefix": k.prefix, "last4": k.last4, "updated_at": k.updated_at,
                     "last_tested_at": k.last_tested_at, "last_test_ok": k.last_test_ok}
                    for k in s.scalars(select(ProviderKey).where(ProviderKey.user_id == self.uid).order_by(ProviderKey.provider))]

    def get_cipher(self, provider):
        with self._s() as s:
            row = s.get(ProviderKey, (self.uid, provider))
            return row.ciphertext if row else None

    def put_key(self, provider, ciphertext, prefix, last4, fingerprint):
        with self._s() as s:
            stmt = pg_insert(ProviderKey).values(user_id=self.uid, provider=provider, ciphertext=ciphertext, prefix=prefix, last4=last4,
                                                 key_fingerprint=fingerprint, updated_at=func.now(), last_tested_at=None, last_test_ok=None)
            s.execute(stmt.on_conflict_do_update(index_elements=["user_id", "provider"], set_={
                "ciphertext": stmt.excluded.ciphertext, "prefix": stmt.excluded.prefix, "last4": stmt.excluded.last4,
                "key_fingerprint": stmt.excluded.key_fingerprint, "updated_at": func.now(), "last_tested_at": None, "last_test_ok": None}))
            s.commit()

    def delete_key(self, provider):
        with self._s() as s:
            row = s.get(ProviderKey, (self.uid, provider))
            if row:
                s.delete(row)
                s.commit()
            return row is not None

    def key_fingerprints(self):
        with self._s() as s:
            return {k.provider: k.key_fingerprint for k in s.scalars(select(ProviderKey).where(ProviderKey.user_id == self.uid))}

    def rotate_keys(self, reencrypt, new_fingerprint):
        """Re-chiffre toutes les clés de cet utilisateur avec la clé maître courante. Renvoie le nombre de lignes modifiées."""
        n = 0
        with self._s() as s:
            for k in s.scalars(select(ProviderKey).where(ProviderKey.user_id == self.uid, ProviderKey.key_fingerprint != new_fingerprint)):
                k.ciphertext, k.key_fingerprint = reencrypt(k.ciphertext), new_fingerprint
                n += 1
            s.commit()
        return n

    def set_key_test(self, provider, ok):
        with self._s() as s:
            row = s.get(ProviderKey, (self.uid, provider))
            if row:
                row.last_tested_at, row.last_test_ok = func.now(), bool(ok)
                s.commit()

    # ---------------- tâches de fond (voir jobfinder/tasks.py) ----------------
    def enqueue_task(self, kind, params):
        """Une seule tâche active (en attente ou en cours) par utilisateur : garanti par un index unique en base."""
        with self._s() as s:
            task = Task(user_id=self.uid, kind=kind, params=params, state={}, reassess={}, log=[])
            s.add(task)
            try:
                s.commit()
            except IntegrityError:
                s.rollback()
                return None
            return task.id

    def _task_dict(self, t, with_position=False):
        d = {c.name: getattr(t, c.name) for c in t.__table__.columns if c.name != "user_id"}
        return d

    def active_task(self):
        with self._s() as s:
            t = s.scalar(select(Task).where(Task.user_id == self.uid, Task.status.in_(("queued", "running"))))
            return self._task_dict(t) if t else None

    def latest_task(self):
        with self._s() as s:
            t = s.scalar(select(Task).where(Task.user_id == self.uid).order_by(Task.id.desc()).limit(1))
            return self._task_dict(t) if t else None

    def get_task(self, task_id):
        with self._s() as s:
            t = s.scalar(select(Task).where(Task.user_id == self.uid, Task.id == task_id))
            return self._task_dict(t) if t else None

    def queue_position(self, task_id):
        with self._s() as s:   # fonction SQL qui ne répond que pour les tâches de CET utilisateur
            return s.execute(text("SELECT task_queue_position(:i)"), {"i": task_id}).scalar()

    def request_stop(self):
        """File d'attente : annulation immédiate. En cours : arrêt demandé (la tâche s'arrête proprement)."""
        with self._s() as s:
            t = s.scalar(select(Task).where(Task.user_id == self.uid, Task.status.in_(("queued", "running"))))
            if t is None:
                return None
            if t.status == "queued":
                t.status, t.finished_at, t.stop_requested = "stopped", func.now(), True
                t.log = [*t.log, "Abgebrochen, bevor die Aufgabe gestartet wurde."]
            else:
                t.stop_requested = True
            status = t.status
            s.commit()
            return status

    def task_flush(self, task_id, state, reassess, log):
        """Écrit progression + journal + battement de cœur ; renvoie True si l'utilisateur a demandé l'arrêt."""
        with self._s() as s:
            t = s.scalar(select(Task).where(Task.user_id == self.uid, Task.id == task_id))
            if t is None or t.status != "running":
                return True
            t.state, t.reassess, t.log, t.heartbeat_at = state, reassess, list(log)[-200:], func.now()
            stop = t.stop_requested
            s.commit()
            return stop

    def task_finish(self, task_id, status, error=None):
        with self._s() as s:
            t = s.scalar(select(Task).where(Task.user_id == self.uid, Task.id == task_id))
            if t is not None and t.status in ("queued", "running"):
                t.status, t.finished_at, t.error = status, func.now(), (redact(error)[:500] if error else None)
                s.commit()

    # ---------------- RGPD ----------------
    def export_all(self):
        """Toutes les données de l'utilisateur (hors clés API), pour l'export JSON."""
        with self._s() as s:
            return {
                "settings": {r.key: r.value for r in s.scalars(select(UserSetting).where(UserSetting.user_id == self.uid))},
                "companies": [_row(r) for r in s.scalars(select(Company).where(Company.user_id == self.uid).order_by(Company.id))],
                "jobs": [_job_dict(r) for r in s.scalars(select(Job).where(Job.user_id == self.uid).order_by(Job.pk))],
                "run_totals": [_row(r) for r in s.scalars(select(RunTotal).where(RunTotal.user_id == self.uid).order_by(RunTotal.id))],
                "api_keys_configured": [{"provider": k["provider"], "hint": f'{k["prefix"]}…{k["last4"]}'} for k in self.list_keys()],
            }

    def count_rows(self):
        with self._s() as s:
            return {name: s.scalar(select(func.count()).select_from(m).where(m.user_id == self.uid))
                    for name, m in (("companies", Company), ("jobs", Job), ("company_state", CompanyState),
                                    ("run_totals", RunTotal), ("user_settings", UserSetting), ("provider_keys", ProviderKey))}
