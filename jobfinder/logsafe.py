"""Masquage des clés API : dans les journaux, les messages d'erreur, les réponses et les traces.

Deux protections complémentaires :
 1. des motifs connus (sk-ant-…, AIza…, Bearer …, ?key=…) ;
 2. les valeurs EXACTES des clés déchiffrées par ce processus (enregistrées avec register_secret()).
"""
import logging
import re
import threading

PLACEHOLDER = "[clé masquée]"
_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{6,}"),                 # Anthropic
    re.compile(r"sk-or-[A-Za-z0-9_\-]{6,}"),                  # OpenRouter
    re.compile(r"sk-proj-[A-Za-z0-9_\-]{6,}"),                # OpenAI (projets)
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),                  # OpenAI / DeepSeek / DashScope (format sk-…)
    re.compile(r"AIza[A-Za-z0-9_\-]{20,}"),                   # Google (Gemini, Maps)
    re.compile(r"\bgsk_[A-Za-z0-9]{16,}"),                    # Groq
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]{12,}"),   # en-têtes Authorization
    re.compile(r"(?i)((?:x-api-key|x-goog-api-key|api[-_]?key|apikey|key|token|access_token|authorization)[\"']?\s*[:=]\s*[\"']?)([A-Za-z0-9._\-~+/=]{12,})"),
]
_secrets: set[str] = set()
_lock = threading.Lock()


def register_secret(value: str | None):
    """À appeler dès qu'une clé est déchiffrée : sa valeur exacte sera masquée partout."""
    if value and len(value) >= 8:
        with _lock:
            _secrets.add(value)


def redact(text) -> str:
    s = text if isinstance(text, str) else str(text)
    with _lock:
        known = sorted(_secrets, key=len, reverse=True)
    for secret in known:
        if secret in s:
            s = s.replace(secret, PLACEHOLDER)
    for pat in _PATTERNS:
        if pat.groups == 0:
            s = pat.sub(PLACEHOLDER, s)
        elif pat.groups == 1:
            s = pat.sub(lambda m: m.group(1) + PLACEHOLDER, s)
        else:
            s = pat.sub(lambda m: m.group(1) + PLACEHOLDER, s)
    return s


def safe_error(exc: BaseException, limit: int = 300) -> str:
    """Texte d'erreur sûr à journaliser, stocker ou afficher (à utiliser à la place de str(exc))."""
    return redact(f"{type(exc).__name__}: {exc}")[:limit]


class RedactingFormatter(logging.Formatter):
    """Masque le message final ET la trace d'exception."""

    def format(self, record):
        return redact(super().format(record))


class RedactingFilter(logging.Filter):
    def filter(self, record):
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:
            pass
        return True


def setup_logging(level=logging.INFO, json_format=False):
    """Installe le masquage sur tous les gestionnaires de journaux (y compris uvicorn)."""
    fmt = RedactingFormatter('{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}'
                             if json_format else "%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore", "anthropic", "openai"):
        lg = logging.getLogger(name)
        lg.addFilter(RedactingFilter())
        for h in lg.handlers:
            h.setFormatter(fmt)
            h.addFilter(RedactingFilter())
    # httpx journalise les URL complètes au niveau INFO : on le réduit pour ne jamais exposer ?key=…
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
