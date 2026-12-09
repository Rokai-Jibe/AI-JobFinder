"""Appels aux fournisseurs d'IA avec la clé de L'UTILISATEUR COURANT (jamais une clé du serveur).

 - Le catalogue des modèles vient de la base (géré par l'admin) : jobfinder/catalog.py.
 - La clé est déchiffrée ici, au moment de l'appel, en mémoire, pour l'utilisateur du contexte courant.
 - Aucune lecture de variable d'environnement pour les clés.
 - Toute erreur d'un SDK est convertie en LLMError au texte masqué : une clé ne peut pas remonter dans un message.
"""
from abc import ABC, abstractmethod
import ipaddress
import json
import re
from urllib.parse import urlparse

import httpx

from jobfinder import budget, catalog, keys
from jobfinder.config import get_settings
from jobfinder.context import current_user_id
from jobfinder.logsafe import redact


class LLMError(Exception):
    """Erreur de fournisseur, déjà nettoyée (sans clé)."""


class ModelUnavailable(ValueError):
    """Modèle inconnu/désactivé ou clé du fournisseur absente pour cet utilisateur."""


def model_catalog():
    return catalog.all_models()


def model_info(model_id):
    try:
        return catalog.get_model(model_id)
    except ValueError as exc:
        raise ModelUnavailable(str(exc)) from None


def _needs_key(model):
    return catalog.PROVIDERS[model["provider"]]["needs_key"]


def model_availability():
    """Modèles actifs + disponibilité pour l'utilisateur courant (clé du fournisseur enregistrée)."""
    have = keys.configured_providers(current_user_id())
    result = []
    for m in catalog.all_models():
        ok = (not _needs_key(m)) or m["provider"] in have
        label = catalog.PROVIDERS[m["provider"]]["label"]
        result.append({k: m[k] for k in ("id", "label", "provider", "input_usd_per_million", "output_usd_per_million")}
                      | {"available": ok, "hint": None if ok else f"API-Schlüssel für {label} fehlt (Konto → API-Schlüssel)"})
    return result


def ensure_model_usable(model_id):
    """Lève ModelUnavailable (→ HTTP 400) si l'utilisateur ne peut pas utiliser ce modèle. Renvoie les infos du modèle."""
    model = model_info(model_id)
    if _needs_key(model) and model["provider"] not in keys.configured_providers(current_user_id()):
        label = catalog.PROVIDERS[model["provider"]]["label"]
        raise ModelUnavailable(f"Modell nicht verfügbar: Dein API-Schlüssel für {label} fehlt (Konto → API-Schlüssel).")
    return model


def extract_json(text):
    """Extract one JSON object from a reply, optionally wrapped in a code fence."""
    text = str(text or "").strip()
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```\s*$", "", text)
    decoder = json.JSONDecoder()
    for i, char in enumerate(text):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(text[i:])
                if isinstance(value, dict):
                    return value
                if isinstance(value, list):
                    return {"items": value}
            except json.JSONDecodeError:
                continue
    raise ValueError("LLM-Antwort enthält kein gültiges JSON-Objekt")


def _check_base_url(model):
    """L'adresse du fournisseur est fixée par l'admin ; elle doit être en https (sauf Ollama interne, et boucle locale en dev)."""
    base = (model.get("base_url") or "").rstrip("/")
    if not base:
        return base
    parsed = urlparse(base)
    if catalog.PROVIDERS[model["provider"]]["needs_key"]:
        loopback = False
        try:
            loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
        except ValueError:
            loopback = (parsed.hostname == "localhost")
        if parsed.scheme != "https" and not (get_settings().env == "dev" and loopback):
            raise LLMError("Fournisseur refusé : une clé API ne peut être envoyée qu'en HTTPS")
    return base


def _wrap(exc):
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    detail = redact(f"{type(exc).__name__}: {exc}")[:300]
    return LLMError(f"{'HTTP ' + str(status) + ' – ' if status else ''}{detail}")


class Provider(ABC):
    @abstractmethod
    async def complete(self, model, api_key, prompt, max_tokens, system_prompt=None):
        """Return (text, input_tokens, output_tokens)."""


class AnthropicProvider(Provider):
    async def complete(self, model, api_key, prompt, max_tokens, system_prompt=None):
        try:
            import anthropic
        except ImportError as exc:
            raise RuntimeError("Anthropic SDK fehlt (pip install anthropic)") from exc
        base = _check_base_url(model) or None
        client = anthropic.AsyncAnthropic(api_key=api_key, base_url=base, timeout=45.0, max_retries=1)
        try:
            kwargs = {"model": model["model"], "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
            if system_prompt:
                kwargs["system"] = [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}]
            msg = await client.messages.create(**kwargs)
            text = "\n".join(block.text for block in msg.content if getattr(block, "type", None) == "text")
            usage = getattr(msg, "usage", None)
            return text, int(getattr(usage, "input_tokens", 0) or 0), int(getattr(usage, "output_tokens", 0) or 0)
        except Exception as exc:
            raise _wrap(exc) from None   # "from None" : la cause d'origine (qui pourrait contenir la clé) n'est pas conservée
        finally:
            await client.close()


class OpenAICompatibleProvider(Provider):
    token_param = "max_tokens"

    async def complete(self, model, api_key, prompt, max_tokens, system_prompt=None):
        base = _check_base_url(model)
        if not base:
            raise LLMError(f"base_url für {model['id']} fehlt")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [{"role": "user", "content": prompt}]
        cfg = catalog.PROVIDERS.get(model["provider"], {})
        # « Reasoning » models spend part of max_tokens on thinking: leave headroom (only a ceiling; billing follows actual usage).
        max_tokens = min(int(max_tokens * cfg.get("headroom", 1)), 16000)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(cfg.get("timeout", 45), connect=8), follow_redirects=False) as client:
                response = await client.post(base + "/chat/completions", headers=headers,
                                             json={"model": model["model"], "messages": messages, self.token_param: max_tokens})
                response.raise_for_status()
                data = response.json()
            choice = data["choices"][0]
            text = choice["message"]["content"]
            if not text and choice.get("finish_reason") == "length":
                raise LLMError("Antwort leer und abgeschnitten (Token-Limit erreicht): ein Reasoning-Modell hat sein Ausgabebudget zum Nachdenken verbraucht")
            usage = data.get("usage") or {}
            return (str(text or ""), int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
                    int(usage.get("completion_tokens") or usage.get("output_tokens") or 0))
        except Exception as exc:
            raise _wrap(exc) from None


class OpenAIProvider(OpenAICompatibleProvider):
    # Les modèles OpenAI récents refusent « max_tokens » et demandent « max_completion_tokens ».
    token_param = "max_completion_tokens"


def provider_for(model):
    kind = catalog.PROVIDERS[model["provider"]]["kind"]
    return {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "openai_compat": OpenAICompatibleProvider}[kind]()


def user_key_for(model):
    """Clé de l'utilisateur courant pour ce fournisseur (déchiffrée maintenant, en mémoire seulement)."""
    if not _needs_key(model):
        return None
    key = keys.get_plain_key(current_user_id(), model["provider"])
    if key is None:
        label = catalog.PROVIDERS[model["provider"]]["label"]
        raise ModelUnavailable(f"Modell nicht verfügbar: Dein API-Schlüssel für {label} fehlt (Konto → API-Schlüssel).")
    return key


def _call_cost(model, input_tokens, output_tokens):
    return (input_tokens * model["input_usd_per_million"] + output_tokens * model["output_usd_per_million"]) / 1_000_000


async def complete(model_id, prompt, max_tokens=4000, system_prompt=None):
    model = model_info(model_id)
    limit = get_settings().max_prompt_chars
    if len(prompt or "") + len(system_prompt or "") > limit:
        raise LLMError(f"Anfrage zu groß für die KI ({len(prompt or '') + len(system_prompt or '')} > {limit} Zeichen)")
    max_tokens = max(1, min(int(max_tokens), 16000))
    provider = provider_for(model)
    api_key = user_key_for(model)
    last_error = None
    total_input = total_output = 0
    for attempt in range(2):
        budget.check_before_call()          # plafonds par lancement / par mois : AVANT chaque appel payant
        response, input_tokens, output_tokens = await provider.complete(model, api_key, prompt, max_tokens, system_prompt=system_prompt)
        total_input += input_tokens
        total_output += output_tokens
        budget.record_cost(_call_cost(model, input_tokens, output_tokens))
        try:
            return extract_json(response), total_input, total_output, attempt + 1
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt == 0:
                prompt += "\n\nDeine vorherige Antwort war kein gültiges JSON. Antworte erneut ausschließlich mit einem gültigen JSON-Objekt im geforderten Schema."
    error = ValueError(f"Ungültiges JSON nach Wiederholung: {last_error}")
    error.input_tokens = total_input
    error.output_tokens = total_output
    error.calls = attempt + 1
    raise error
