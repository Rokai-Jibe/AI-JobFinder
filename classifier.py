"""Two-stage German industry classification for stored companies."""
import json
import re
from urllib.parse import urlparse

import db
import llm

BASE_CATEGORIES = ["Maschinenbau", "Elektrotechnik", "Bauplanung/Architektur", "Handwerk",
                  "Handel/Verkauf", "Dienstleistung", "Gastronomie", "Friseur/Körperpflege",
                  "IT/Software", "Logistik", "Sonstiges"]


def category_list():
    return list(dict.fromkeys(BASE_CATEGORIES + db.categories()))


CATEGORIES = category_list()

RULES = [
    ("Friseur/Körperpflege", r"friseur|barber|kosmetik|beauty|nagelstudio|fußpflege|fusspflege|hairstyl|hairdresser"),
    ("Gastronomie", r"restaurant|cafe|café|bäckerei|baeckerei|metzgerei|gasthaus|hotel|catering|gaststätte|pizzeria"),
    ("IT/Software", r"software|informatik|it[- ]?service|digital|webentwicklung|computer|systemhaus|programmier"),
    ("Bauplanung/Architektur", r"architekt|bauplanung|ingenieurbüro bau|ingenieurbuero bau|statik|planungsgesellschaft"),
    ("Elektrotechnik", r"elektro|elektronik|automation|automatisierung|schaltschrank|energietechnik"),
    ("Maschinenbau", r"maschinenbau|anlagenbau|werkzeugbau|sondermaschinen|maschinenfabrik|mechanik"),
    ("Handwerk", r"handwerk|schreinerei|tischlerei|malerbetrieb|sanitär|sanitaer|dachdecker|zimmerer|elektroinstallation"),
    ("Logistik", r"logistik|spedition|transport|fracht|lagerhaltung|kurier"),
    ("Handel/Verkauf", r"handel|verkauf|fachmarkt|einzelhandel|großhandel|grosshandel|shop|markt"),
]


def rule_classify(company):
    tags = company.get("classification_tags") or company.get("tags") or {}
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except (ValueError, TypeError):
            tags = {}
    searchable = " ".join([str(company.get("name") or ""), json.dumps(tags, ensure_ascii=False)]).casefold()
    tag_values = " ".join(f"{k}={v}" for k, v in tags.items()).casefold() if isinstance(tags, dict) else searchable
    combined = searchable + " " + tag_values
    # Strong OSM classification hints take precedence over generic name words.
    if re.search(r"hairdresser|beauty|shop=(hairdresser|beauty)", combined):
        return "Friseur/Körperpflege"
    if re.search(r"amenity=(restaurant|cafe|fast_food|bar)|shop=(bakery|butcher)", combined):
        return "Gastronomie"
    if re.search(r"office=architect|architect", combined):
        return "Bauplanung/Architektur"
    if re.search(r"craft=(electrician|electronics|plumber|carpenter|metal_construction|roofer|painter|hvac)", combined):
        return "Handwerk"
    if re.search(r"shop=", combined):
        return "Handel/Verkauf"
    if re.search(r"office=(it|software|telecommunication)", combined):
        return "IT/Software"
    if re.search(r"industrial=(machinery|engineering)|craft=machinery", combined):
        return "Maschinenbau"
    for category, pattern in RULES:
        if re.search(pattern, searchable, re.I):
            return category
    return None


def _domain(url):
    return (urlparse(str(url or "")).hostname or "").lower().removeprefix("www.")


def _parse_items(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("items", "companies", "classifications", "results"):
            if isinstance(value.get(key), list):
                return value[key]
    return []


def _valid_category(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r"\s+", " ", value).strip()
    if not value or len(value) > 48 or any(ord(ch) < 32 for ch in value):
        return None
    if value.casefold() == "sonstiges":
        return "Sonstiges"
    # Prefer canonical existing spelling, while permitting concise new industries.
    for known in category_list():
        if value.casefold() == known.casefold():
            return known
    return value


def _record(company):
    tags = company.get("classification_tags") or {}
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except (ValueError, TypeError):
            tags = {}
    address = " ".join(str(company.get(k) or "") for k in ("ort", "address", "street", "city")).strip()
    return {"name": company.get("name", ""), "type_tags": tags, "address": address,
            "domain": _domain(company.get("url")), "website_domain": _domain(company.get("url"))}


def _prompt(batch):
    categories = category_list()
    records = [_record(c) for c in batch]
    return ("Ordne jeder Firma eine kurze, treffende Branchen-Kategorie zu. Bestehende Kategorien bevorzugen, "
            "aber bei Bedarf neue Kategorien vorschlagen (z. B. Kfz/Autohaus, Bau/Immobilien, Medizin/Gesundheit, "
            "Landwirtschaft, Bildung/Soziales, Finanzen/Versicherung, Energie, Kunststoff/Metall-Produktion). "
            "Sonstiges nur als allerletzte Option und nur wenn selbst mit Name, Typ, Tags, Adresse und Domain keine "
            "sinnvolle Branche ableitbar ist. Antworte für JEDEN Eintrag mit id (0-basierter Index) und branche als "
            "JSON-Array. Keine Websites aufrufen. Bestehende Kategorien: " + ", ".join(categories) +
            "\nFIRMEN:\n" + json.dumps(records, ensure_ascii=False))


async def classify_companies(model, force=False, stop_event=None, state=None, llm_call=None, batch_size=35):
    """Rules first, then LLM for unresolved companies and stored non-manual Sonstiges."""
    state = state if state is not None else {}
    llm_call = llm_call or llm.complete
    companies = db.list_companies()
    eligible = [c for c in companies if not c.get("branche_manual") and
                (force or not c.get("branche") or c.get("branche") == "Sonstiges")]
    state.update(total=len(eligible), done=0, current="", log=[])
    rule_count = llm_count = 0
    unresolved = []
    for company in eligible:
        if stop_event and stop_event.is_set():
            break
        # Existing Sonstiges is deliberately re-evaluated on every normal run.
        if not force and company.get("branche") == "Sonstiges":
            unresolved.append(company)
            continue
        category = rule_classify(company)
        if category and category != "Sonstiges":
            if db.classify_company(company["url"], category, force=force):
                rule_count += 1
                state["done"] += 1
                state.setdefault("log", []).append(f"✓ {company['name']}: {category} (Regel)")
        else:
            unresolved.append(company)
    state["rule_count"] = rule_count
    state["llm_count"] = 0
    state["other_count"] = sum(1 for c in companies if c.get("branche") == "Sonstiges")
    if unresolved:
        model_info = llm.model_info(model)

        async def call_batch(batch):
            result, input_tokens, output_tokens, calls = await llm_call(model, _prompt(batch), 2500)
            state["calls"] = state.get("calls", 0) + calls
            state["input_tokens"] = state.get("input_tokens", 0) + input_tokens
            state["output_tokens"] = state.get("output_tokens", 0) + output_tokens
            state["estimated_usd"] = state.get("estimated_usd", 0.0) + (
                input_tokens * model_info["input_usd_per_million"] + output_tokens * model_info["output_usd_per_million"]
            ) / 1_000_000
            items = _parse_items(result)
            mapped = {}
            for item in items:
                if not isinstance(item, dict):
                    continue
                try:
                    idx = int(item.get("id", item.get("index")))
                except (TypeError, ValueError):
                    continue
                category = _valid_category(item.get("branche") or item.get("category"))
                if 0 <= idx < len(batch) and category:
                    mapped[idx] = category
            return mapped

        async def process_batch(batch, label):
            nonlocal llm_count
            if stop_event and stop_event.is_set():
                return
            state["current"] = label
            try:
                mapped = await call_batch(batch)
            except Exception as exc:
                mapped = {}
                state.setdefault("log", []).append(f"✗ {label}: {type(exc).__name__}: {exc}")
            missing = [idx for idx in range(len(batch)) if idx not in mapped]
            # Retry omitted/invalid answers once in smaller groups.
            retry_size = max(1, min(10, batch_size // 4))
            for start in range(0, len(missing), retry_size):
                if stop_event and stop_event.is_set():
                    break
                indices = missing[start:start + retry_size]
                subset = [batch[i] for i in indices]
                try:
                    retried = await call_batch(subset)
                    for local_idx, category in retried.items():
                        mapped[indices[local_idx]] = category
                except Exception as exc:
                    state.setdefault("log", []).append(f"✗ Retry {label}: {type(exc).__name__}: {exc}")
            for idx, company in enumerate(batch):
                if stop_event and stop_event.is_set():
                    break
                category = mapped.get(idx, "Sonstiges")
                db.classify_company(company["url"], category, force=True)
                llm_count += 1
                state["done"] += 1
                state.setdefault("log", []).append(f"✓ {company['name']}: {category} (KI)")

        for offset in range(0, len(unresolved), batch_size):
            if stop_event and stop_event.is_set():
                break
            batch = unresolved[offset:offset + batch_size]
            await process_batch(batch, f"Klassifiziere {offset + 1}–{offset + len(batch)} von {len(unresolved)}")
    current_companies = db.list_companies()
    other_count = sum(1 for c in current_companies if c.get("branche") == "Sonstiges")
    state["rule_count"] = rule_count
    state["llm_count"] = llm_count
    state["other_count"] = other_count
    state.setdefault("log", []).append(f"Bilanz: {rule_count} per Regel, {llm_count} per KI, {other_count} Sonstiges.")
    state["current"] = ""
    return {"classified": state.get("done", 0), "total": state.get("total", 0),
            "rules": rule_count, "llm": llm_count, "other": other_count}
