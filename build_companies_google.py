"""Découverte complémentaire Google Places + Routes, appelée par build_companies."""
import asyncio
import os
import httpx
from jobfinder.logsafe import redact, safe_error

SEARCH_RADIUS_M = 30000
QUERIES = [
    "Maschinenbau", "Anlagenbau", "Elektrotechnik", "Automatisierungstechnik",
    "Fahrzeugbau", "Metallverarbeitung", "Kunststofftechnik", "Medizintechnik",
    "Produktion Industrie", "Ingenieurbüro", "Softwareentwicklung",
    "Bauunternehmen", "Energietechnik", "Lebensmittelproduktion",
    "Verpackungstechnik", "Hersteller", "Gewerbepark", "GmbH Technik",
]
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
ROUTES_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
FIELDS = "places.displayName,places.websiteUri,places.location,places.formattedAddress,places.types,nextPageToken"

async def _post_retry(client, url, *, attempts=3, **kwargs):
    last = None
    for attempt in range(attempts):
        try:
            r = await client.post(url, **kwargs)
            if r.status_code not in (408, 425, 429, 500, 502, 503, 504):
                r.raise_for_status(); return r
            last = RuntimeError(f"HTTP {r.status_code}")
        except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError, RuntimeError) as exc:
            last = exc
        if attempt + 1 < attempts: await asyncio.sleep(.5 * 2**attempt)
    raise RuntimeError(f"Google request failed after retries: {redact(str(last))}") from None

async def search_places(client, query, api_key, center, home_location, search_radius_m=SEARCH_RADIUS_M, stop_event=None, progress=None):
    results, token = [], None
    for _ in range(3):
        if stop_event and stop_event.is_set():
            break
        body = {
            "textQuery": f"{query} in der Nähe von {home_location}", "languageCode": "de", "pageSize": 20,
            "locationBias": {"circle": {"center": {"latitude": center[0], "longitude": center[1]}, "radius": search_radius_m}},
        }
        if token:
            body["pageToken"] = token
        try:
            r = await _post_retry(client, PLACES_URL, json=body, headers={"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": FIELDS})
            data = r.json()
        except Exception as exc:
            msg = f"Google Places {query}: {safe_error(exc)}"
            print(msg)
            if progress: progress(msg)
            break
        results.extend(data.get("places", []))
        token = data.get("nextPageToken")
        if not token:
            break
        await asyncio.sleep(1.5)
    return results

async def drive_minutes(client, firms, api_key, center, stop_event=None, progress=None):
    for i in range(0, len(firms), 100):
        if stop_event and stop_event.is_set():
            break
        batch = firms[i:i + 100]
        body = {
            "origins": [{"waypoint": {"location": {"latLng": {"latitude": center[0], "longitude": center[1]}}}}],
            "destinations": [{"waypoint": {"location": {"latLng": {"latitude": f["lat"], "longitude": f["lon"]}}}} for f in batch],
            "travelMode": "DRIVE",
        }
        try:
            r = await _post_retry(client, ROUTES_URL, json=body, headers={
                "X-Goog-Api-Key": api_key, "X-Goog-FieldMask": "originIndex,destinationIndex,duration,condition"})
            items = r.json()
        except Exception as exc:
            msg = f"Google Routes Batch {i//100+1}: {safe_error(exc)}; Teilmenge ausgelassen"
            print(msg)
            if progress: progress(msg)
            continue
        for item in items:
            idx = item.get("destinationIndex")
            if not isinstance(idx, int) or idx < 0 or idx >= len(batch): continue
            f = batch[idx]
            if item.get("condition") == "ROUTE_EXISTS" and "duration" in item:
                f["minutes"] = round(int(item["duration"].rstrip("s")) / 60)

async def discover_google(max_minutes=35, api_key=None, home_location=None, stop_event=None, progress=None, coordinates=None):
    if not api_key:   # la clé est celle de l'utilisateur, fournie par l'appelant (jamais lue dans l'environnement)
        return []
    found = {}
    service_errors = []
    def note(message):
        service_errors.append(message)
        if progress: progress(message)
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=8), follow_redirects=False) as client:
        from build_companies import geocode
        center = await geocode(home_location, client, coordinates, google_key=api_key)
        radius_m = min(50000, max(5000, int(max_minutes * 1000)))
        for query in QUERIES:
            if stop_event and stop_event.is_set():
                break
            for place in await search_places(client, query, api_key, center, home_location, radius_m, stop_event, note):
                url = place.get("websiteUri")
                loc = place.get("location") or {}
                if not url or "latitude" not in loc or "longitude" not in loc:
                    continue
                host = (httpx.URL(url).host or "").lower().removeprefix("www.")
                if not host:
                    continue
                found.setdefault(host, {
                    "name": (place.get("displayName") or {}).get("text", ""),
                    "ort": (place.get("formattedAddress", "").split(",")[-2].strip()
                            if "," in place.get("formattedAddress", "") else ""),
                    "url": url, "lat": round(loc["latitude"], 4), "lon": round(loc["longitude"], 4),
                    "classification_tags": {"google_types": place.get("types", [])},
                })
        firms = list(found.values())
        await drive_minutes(client, firms, api_key, center, stop_event, note)
    routed = [f for f in firms if f.get("minutes") is not None and f["minutes"] <= max_minutes]
    if service_errors and not routed and not (stop_event and stop_event.is_set()):
        raise RuntimeError("Google-Discovery lieferte keine Fahrzeit-Ergebnisse: " + " | ".join(service_errors[-5:]))
    return routed
