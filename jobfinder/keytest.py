"""Test d'une clé API enregistrée (appel minimal et gratuit quand c'est possible)."""
import httpx

from . import catalog, keys
from .logsafe import redact
from .config import get_settings
from urllib.parse import urlparse
import ipaddress

TIMEOUT = httpx.Timeout(15, connect=8)


def _url_ok(url: str) -> bool:
    p = urlparse(url)
    if p.scheme == "https":
        return True
    try:
        loop = ipaddress.ip_address(p.hostname or "").is_loopback
    except ValueError:
        loop = p.hostname == "localhost"
    return get_settings().env == "dev" and loop


def _verdict(status: int):
    if status in (401, 403):
        return {"ok": False, "code": "invalid_key"}
    if status == 429:
        return {"ok": False, "code": "rate_limited_by_provider"}
    if 200 <= status < 300:
        return {"ok": True, "code": "ok"}
    return {"ok": False, "code": "provider_error", "detail": f"HTTP {status}"}


async def test_key(user_id: int, provider: str) -> dict:
    key = keys.get_plain_key(user_id, provider)
    if key is None:
        return {"ok": False, "code": "no_key"}
    info = catalog.PROVIDERS[provider]
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
            if provider == "google_maps":
                url = "https://maps.googleapis.com/maps/api/geocode/json"
                if not _url_ok(url):
                    return {"ok": False, "code": "provider_error"}
                r = await client.get(url, params={"address": "Berlin", "key": key})
                status = (r.json() or {}).get("status") if r.status_code == 200 else None
                if status == "OK" or status == "ZERO_RESULTS":
                    result = {"ok": True, "code": "ok"}
                elif status in ("REQUEST_DENIED", "INVALID_REQUEST"):
                    result = {"ok": False, "code": "invalid_key"}
                else:
                    result = _verdict(r.status_code) if status is None else {"ok": False, "code": "provider_error", "detail": str(status)}
            else:
                url = info.get("models_url")
                if not url:
                    return await _chat_test(client, key, provider)
                if not _url_ok(url):
                    return {"ok": False, "code": "provider_error"}
                headers = ({"x-api-key": key, "anthropic-version": "2023-06-01"} if info["kind"] == "anthropic"
                           else {"Authorization": f"Bearer {key}"})
                result = _verdict((await client.get(url, headers=headers)).status_code)
    except Exception as exc:
        result = {"ok": False, "code": "unreachable", "detail": redact(type(exc).__name__)}
    return result


async def _chat_test(client, key, provider):
    """Fournisseurs sans point d'accès « liste des modèles » connu : 1 mini-requête avec le modèle le moins cher."""
    models = sorted([m for m in catalog.all_models() if m["provider"] == provider],
                    key=lambda m: m["input_usd_per_million"] + m["output_usd_per_million"])
    if not models or not models[0].get("base_url"):
        return {"ok": False, "code": "no_model_to_test"}
    m = models[0]
    url = m["base_url"].rstrip("/") + "/chat/completions"
    if not _url_ok(url):
        return {"ok": False, "code": "provider_error"}
    r = await client.post(url, headers={"Authorization": f"Bearer {key}"},
                          json={"model": m["model"], "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5})
    return _verdict(r.status_code)
