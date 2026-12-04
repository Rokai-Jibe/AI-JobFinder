"""Additive company discovery using OSM/Overpass and optional Google Places/Routes."""
import asyncio, json, os, re, time
from pathlib import Path
from urllib.parse import urlparse
import httpx
from jobfinder.logsafe import redact, safe_error

DEFAULT_MAX_MINUTES = 35
OUTPUT = Path(__file__).with_name("companies.json")
OVERPASS_URLS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter")
LAST_DISCOVERY = {"warnings": [], "osm_ok": False, "google_ok": False}
GEOCODE_CACHE = Path(os.environ.get("GEOCODE_CACHE_FILE") or Path(__file__).with_name("geocode_cache.json"))   # Docker : un volume inscriptible
_NOMINATIM_LAST_REQUEST = 0.0
_GEOCODE_LOCK = asyncio.Lock()

class GeocodeError(RuntimeError):
    def __init__(self, source, message):
        super().__init__(message)
        self.source = source


def _cache_key(location):
    return re.sub(r"\s+", " ", str(location or "").strip()).casefold()


def _read_geocode_cache():
    try:
        data = json.loads(GEOCODE_CACHE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_geocode_cache(cache):
    temp = GEOCODE_CACHE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(GEOCODE_CACHE)


def _nominatim_headers():
    email = os.environ.get("NOMINATIM_EMAIL", "").strip()
    agent = os.environ.get("NOMINATIM_USER_AGENT", "").strip()
    if not agent:
        agent = "JobFinder/1.0" + (f" (contact: {email})" if email else " (self-hosted company discovery)")
    elif email and email.casefold() not in agent.casefold():
        agent += f" (contact: {email})"
    return {"User-Agent": agent, **({"From": email} if email else {})}


def normalized_name(value):
    return re.sub(r"[^\w]+", "", str(value or "").casefold(), flags=re.UNICODE)

def domain(url):
    return (urlparse(str(url or "")).hostname or "").lower().removeprefix("www.")

def merge_unique(*groups):
    merged, names, domains = [], set(), set()
    for group in groups:
        for item in group:
            nk, dk = normalized_name(item.get("name")), domain(item.get("url"))
            if not nk or not dk or nk in names or dk in domains: continue
            names.add(nk); domains.add(dk); merged.append(item)
    return merged

async def _request_retry(client, method, url, *, attempts=3, **kwargs):
    last = None
    for attempt in range(attempts):
        try:
            r = await getattr(client, method)(url, **kwargs)
            if r.status_code not in (408, 425, 429, 500, 502, 503, 504):
                r.raise_for_status(); return r
            last = RuntimeError(f"HTTP {r.status_code} von {url}")
        except (httpx.TimeoutException, httpx.NetworkError, RuntimeError) as exc:
            last = exc
        if attempt + 1 < attempts: await asyncio.sleep(0.5 * (2 ** attempt))
    raise RuntimeError(str(last)) from last

async def geocode(location, client=None, coordinates=None, google_key=None):
    """Resolve/cache a center point. Explicit settings coordinates take precedence."""
    if coordinates is not None:
        try:
            lat, lon = map(float, coordinates)
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return lat, lon
        except (TypeError, ValueError):
            pass
    if not str(location or "").strip():
        raise GeocodeError("Geocoding", "Suchstandort fehlt")
    key_location = _cache_key(location)
    cache = _read_geocode_cache()
    cached = cache.get(key_location)
    if isinstance(cached, dict):
        try:
            lat, lon = float(cached["lat"]), float(cached["lon"])
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return lat, lon
        except (KeyError, TypeError, ValueError):
            pass
    own = client is None
    if own:
        client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10))
    failures = []
    try:
        global _NOMINATIM_LAST_REQUEST
        async with _GEOCODE_LOCK:
            cached = _read_geocode_cache().get(key_location)
            if isinstance(cached, dict):
                try:
                    point = (float(cached["lat"]), float(cached["lon"]))
                    if -90 <= point[0] <= 90 and -180 <= point[1] <= 180:
                        return point
                except (KeyError, TypeError, ValueError):
                    pass
            delay = 1.0 - (time.monotonic() - _NOMINATIM_LAST_REQUEST)
            if delay > 0:
                await asyncio.sleep(delay)
            _NOMINATIM_LAST_REQUEST = time.monotonic()
            try:
                r = await _request_retry(client, "get", "https://nominatim.openstreetmap.org/search",
                                         params={"q": location, "format": "json", "limit": 1},
                                         headers=_nominatim_headers(), attempts=2)
                data = r.json()
                if not data:
                    raise RuntimeError("keine Ergebnisse")
                result = (float(data[0]["lat"]), float(data[0]["lon"]))
                cache[key_location] = {"lat": result[0], "lon": result[1], "source": "nominatim", "updated": time.time()}
                _save_geocode_cache(cache)
                return result
            except Exception as exc:
                failures.append(f"Nominatim: {safe_error(exc)}")
        if google_key:
            try:
                r = await _request_retry(client, "get", "https://maps.googleapis.com/maps/api/geocode/json",
                                         params={"address": location, "key": google_key})
                payload = r.json()
                if payload.get("status") == "OK" and payload.get("results"):
                    point = payload["results"][0]["geometry"]["location"]
                    result = (float(point["lat"]), float(point["lng"]))
                    cache[key_location] = {"lat": result[0], "lon": result[1], "source": "google", "updated": time.time()}
                    _save_geocode_cache(cache)
                    return result
                failures.append(f"Google Geocoding: {payload.get('status', 'keine Ergebnisse')}")
            except Exception as exc:
                failures.append(f"Google Geocoding: {safe_error(exc)}")
        source = "Google Geocoding" if google_key and any(x.startswith("Nominatim:") for x in failures) else "Nominatim"
        raise GeocodeError(source, "; ".join(failures) or "keine Geocoding-Ergebnisse")
    finally:
        if own:
            await client.aclose()

async def discover_osm(max_minutes=DEFAULT_MAX_MINUTES, home_location=None, stop_event=None, coordinates=None, progress=None):
    radius_km = max(5, int(max_minutes * 1.15))
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=15), headers=_nominatim_headers(), follow_redirects=False) as client:
        lat, lon = await geocode(home_location, client, coordinates)
        if stop_event and stop_event.is_set():
            return []
        radius = radius_km * 1000
        query_parts = [
            '[out:json][timeout:75];(nwr["website"]["office"](around:{r},{a},{b});nwr["website"]["craft"](around:{r},{a},{b}););out center tags 750;',
            '[out:json][timeout:75];(nwr["website"]["industrial"](around:{r},{a},{b});nwr["website"]["man_made"="works"](around:{r},{a},{b}););out center tags 750;',
            '[out:json][timeout:75];nwr["contact:website"]["office"](around:{r},{a},{b});out center tags 750;',
        ]
        elements, errors, successful = [], [], 0
        for qi, template in enumerate(query_parts, 1):
            query = template.format(r=radius, a=lat, b=lon)
            data = None
            for endpoint in OVERPASS_URLS:
                for attempt in range(3):
                    if stop_event and stop_event.is_set():
                        return []
                    try:
                        r = await client.post(endpoint, data={"data": query}, timeout=httpx.Timeout(90, connect=15))
                        if r.status_code in (408, 425, 429, 500, 502, 503, 504):
                            raise RuntimeError(f"HTTP {r.status_code}")
                        r.raise_for_status(); data = r.json(); break
                    except Exception as exc:
                        errors.append(f"Query {qi} {endpoint}: {safe_error(exc)}")
                        if attempt < 2:
                            await asyncio.sleep(0.75 * (2 ** attempt))
                if data is not None:
                    break
            if data is not None:
                successful += 1; elements.extend(data.get("elements", []))
        if not successful:
            raise RuntimeError("Alle Overpass-Abfragen/Endpunkte fehlgeschlagen: " + " | ".join(errors))
        LAST_DISCOVERY["osm_ok"] = True
        if successful < len(query_parts) and progress:
            progress(f"Overpass teilweise nicht verfügbar ({successful}/{len(query_parts)} Abfragen erfolgreich); nutze OSM-Teilresultat.")
        firms = []
        for el in elements:
            tags = el.get("tags", {}); url = tags.get("website") or tags.get("contact:website"); name = tags.get("name")
            if not url or not name:
                continue
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            fl = el.get("lat") or el.get("center", {}).get("lat"); fo = el.get("lon") or el.get("center", {}).get("lon")
            if fl is None or fo is None:
                continue
            firms.append({"name": name, "ort": tags.get("addr:city", ""), "url": url, "lat": round(fl, 4), "lon": round(fo, 4),
                          "classification_tags": {k: v for k, v in tags.items() if k in ("shop", "craft", "office", "amenity", "industrial", "type", "cuisine", "hairdresser")}})
        firms = merge_unique(firms); kept = []
        for i in range(0, len(firms), 80):
            if stop_event and stop_event.is_set():
                break
            batch = firms[i:i + 80]; coords = f"{lon},{lat};" + ";".join(f"{f['lon']},{f['lat']}" for f in batch)
            try:
                r = await _request_retry(client, "get", f"https://router.project-osrm.org/table/v1/driving/{coords}", params={"sources": "0", "annotations": "duration"}, attempts=2)
                durations = r.json()["durations"][0][1:]
                for firm, d in zip(batch, durations):
                    if d is not None and d <= max_minutes * 60:
                        firm["minutes"] = round(d / 60); kept.append(firm)
            except Exception as exc:
                msg = f"OSRM-Batch {i // 80 + 1}: {redact(str(exc))}; Teilmenge ausgelassen"
                LAST_DISCOVERY["warnings"].append(msg)
                if progress: progress(msg)
            await asyncio.sleep(0.25)
        return sorted(kept, key=lambda f: f["minutes"])

async def discover_companies(max_minutes=DEFAULT_MAX_MINUTES,home_location=None,stop_event=None,progress=None,coordinates=None,use_osm=True,use_google=True,google_key=None):
    LAST_DISCOVERY.update(warnings=[],osm_ok=False,google_ok=False)
    if not use_osm and not use_google:
        raise ValueError("Mindestens eine Discovery-Quelle muss ausgewählt sein.")
    def report(msg):
        LAST_DISCOVERY["warnings"].append(msg)
        if progress: progress(msg)
    osm=[]; google=[]; errors=[]
    resolved_coordinates = coordinates
    coordinate_error = None
    if use_osm or (use_google and google_key):
        if resolved_coordinates is None:
            try:
                resolved_coordinates = await geocode(home_location, google_key=google_key)
            except GeocodeError as exc:
                coordinate_error = exc
                errors.append(f"{exc.source}-Geocoding fehlgeschlagen: {redact(str(exc))}")
                report(errors[-1])
    if use_osm:
        if resolved_coordinates is None:
            errors.append("OSM/Overpass übersprungen: Standort konnte nicht geocodiert werden.")
            report(errors[-1])
        else:
            try:
                osm=await discover_osm(max_minutes,home_location,stop_event,coordinates=resolved_coordinates,progress=progress)
            except Exception as exc:
                errors.append(f"OSM/Overpass fehlgeschlagen: {safe_error(exc)}"); report(errors[-1])
    else:
        report("OSM deaktiviert")
    if stop_event and stop_event.is_set(): raise asyncio.CancelledError()
    if use_google and google_key and not (stop_event and stop_event.is_set()):
        if resolved_coordinates is None:
            errors.append("Google Places übersprungen: Standort konnte nicht geocodiert werden.")
            report(errors[-1])
        else:
            try:
                from build_companies_google import discover_google
                google=await discover_google(max_minutes,api_key=google_key,home_location=home_location,stop_event=stop_event,progress=progress,coordinates=resolved_coordinates)
                LAST_DISCOVERY["google_ok"]=True
            except Exception as exc:
                errors.append(f"Google Places/Routes fehlgeschlagen: {safe_error(exc)}"); report(errors[-1])
    elif use_google and not google_key:
        report("Google übersprungen: kein Google-Maps-Schlüssel im Konto hinterlegt")
    elif not use_google:
        report("Google deaktiviert")
    if not LAST_DISCOVERY["osm_ok"] and not LAST_DISCOVERY["google_ok"]:
        raise RuntimeError("Keine Discovery-Quelle erfolgreich. " + " | ".join(errors))
    osm_unique = merge_unique(osm)
    combined_unique = merge_unique(osm_unique, google)
    google_new = len(combined_unique) - len(osm_unique)
    if use_osm and LAST_DISCOVERY["osm_ok"]:
        report(f"OSM: {len(osm)} Treffer, {len(osm_unique)} neu")
    if use_google and google_key and LAST_DISCOVERY["google_ok"]:
        report(f"Google: {len(google)} Treffer, {google_new} neu")
    combined=sorted(combined_unique,key=lambda f:f.get("minutes",10**6))
    if errors: report("Teilresultat wird additiv übernommen; vorhandene Firmen bleiben unverändert.")
    return combined

def existing_json(path):
    if not path.exists(): return []
    try:
        data=json.loads(path.read_text(encoding="utf-8")); return data if isinstance(data,list) else []
    except json.JSONDecodeError:
        return [json.loads(m.group()) for m in re.finditer(r"\{[^{}]*\}",path.read_text(encoding="utf-8")) if _valid_json(m.group())]
def _valid_json(value):
    try: json.loads(value); return True
    except json.JSONDecodeError: return False
async def main(max_minutes=DEFAULT_MAX_MINUTES):
    found=await discover_companies(max_minutes); merged=merge_unique(existing_json(OUTPUT),found)
    temp=OUTPUT.with_suffix(OUTPUT.suffix+".tmp"); temp.write_text(json.dumps(merged,ensure_ascii=False,indent=2),encoding="utf-8"); temp.replace(OUTPUT)
    print(f"{len(found)} discovered; {len(merged)} total in {OUTPUT}"); return found
if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(); parser.add_argument("--minutes",type=int,default=DEFAULT_MAX_MINUTES); asyncio.run(main(parser.parse_args().minutes))
