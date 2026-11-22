"""Provider abstraction for Anthropic and OpenAI-compatible chat completions."""
from abc import ABC, abstractmethod
import json
import os
import re
from pathlib import Path

import httpx

CONFIG_PATH = Path(__file__).with_name("models.json")


def model_catalog():
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))["models"]


def model_info(model_id):
    for model in model_catalog():
        if model["id"] == model_id:
            return model
    raise ValueError(f"Unbekanntes Modell: {model_id}")


def model_availability():
    result = []
    for model in model_catalog():
        env = model.get("api_key_env")
        available = not env or bool(os.environ.get(env))
        result.append({**model, "available": available,
                       "hint": None if available else f"Umgebungsvariable {env} fehlt"})
    return result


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


class Provider(ABC):
    @abstractmethod
    async def complete(self, model, prompt, max_tokens, system_prompt=None):
        """Return (text, input_tokens, output_tokens)."""


class AnthropicProvider(Provider):
    async def complete(self, model, prompt, max_tokens, system_prompt=None):
        try:
            import anthropic
        except ImportError as exc:
            raise RuntimeError("Anthropic SDK fehlt (pip install anthropic)") from exc
        client = anthropic.AsyncAnthropic(api_key=os.environ.get(model.get("api_key_env") or "ANTHROPIC_API_KEY"), timeout=45.0, max_retries=1)
        try:
            kwargs = {"model": model["model"], "max_tokens": max_tokens,
                      "messages": [{"role": "user", "content": prompt}]}
            if system_prompt:
                # Cache stable instructions/profile/search criteria; company page text stays uncached.
                kwargs["system"] = [{"type": "text", "text": system_prompt,
                                     "cache_control": {"type": "ephemeral"}}]
            msg = await client.messages.create(**kwargs)
            text = "\n".join(block.text for block in msg.content if getattr(block, "type", None) == "text")
            usage = getattr(msg, "usage", None)
            return text, int(getattr(usage, "input_tokens", 0) or 0), int(getattr(usage, "output_tokens", 0) or 0)
        finally:
            await client.close()


class OpenAICompatibleProvider(Provider):
    async def complete(self, model, prompt, max_tokens, system_prompt=None):
        env = model.get("api_key_env")
        api_key = os.environ.get(env) if env else None
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        base = (model.get("base_url") or "").rstrip("/")
        if not base:
            raise ValueError(f"base_url für {model['id']} fehlt")
        from urllib.parse import urlparse
        parsed = urlparse(base)
        if api_key and parsed.scheme != "https":
            raise ValueError("API-Key darf nur an HTTPS-Provider gesendet werden")
        async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=8), follow_redirects=False) as client:
            messages = ([{"role": "system", "content": system_prompt}] if system_prompt else [])
            messages.append({"role": "user", "content": prompt})
            response = await client.post(base + "/chat/completions", headers=headers, json={
                "model": model["model"], "messages": messages, "max_tokens": max_tokens,
            })
            response.raise_for_status()
            data = response.json()
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        return str(text or ""), int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0), int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)


def provider_for(model):
    if model["provider"] == "anthropic":
        return AnthropicProvider()
    if model["provider"] == "openai_compatible":
        return OpenAICompatibleProvider()
    raise ValueError(f"Unbekannter Provider-Typ: {model['provider']}")


async def complete(model_id, prompt, max_tokens=4000, system_prompt=None):
    model = model_info(model_id)
    env = model.get("api_key_env")
    if env and not os.environ.get(env):
        raise RuntimeError(f"{env} ist nicht gesetzt")
    provider = provider_for(model)
    last_error = None
    total_input = total_output = 0
    for attempt in range(2):
        response, input_tokens, output_tokens = await provider.complete(model, prompt, max_tokens, system_prompt=system_prompt)
        total_input += input_tokens
        total_output += output_tokens
        try:
            return extract_json(response), total_input, total_output, attempt + 1
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt == 0:
                prompt += "\n\nDeine vorherige Antwort war kein gültiges JSON. Antworte erneut ausschließlich mit einem gültigen JSON-Objekt im geforderten Schema."
    error = ValueError(f"Ungültiges JSON nach Wiederholung: {last_error}")
    # Keep usage for callers that can report failed JSON/repair attempts.
    error.input_tokens = total_input
    error.output_tokens = total_output
    error.calls = attempt + 1
    raise error
