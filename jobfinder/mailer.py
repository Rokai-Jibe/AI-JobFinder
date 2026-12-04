"""Envoi d'e-mails : console (dev), SMTP (production) ou mémoire (tests)."""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from .config import get_settings

log = logging.getLogger("jobfinder.mail")
OUTBOX: list[dict] = []   # utilisé seulement avec EMAIL_BACKEND=memory

TEXTS = {
    "de": {
        "confirm": ("JobFinder: E-Mail-Adresse bestätigen",
                    "Willkommen bei JobFinder!\n\nBitte bestätige deine E-Mail-Adresse (Link {hours} Stunden gültig, einmal verwendbar):\n{link}\n\nWenn du dich nicht registriert hast, ignoriere diese Nachricht."),
        "reset": ("JobFinder: Passwort zurücksetzen",
                  "Für dein Konto wurde ein neues Passwort angefordert (Link {minutes} Minuten gültig, einmal verwendbar):\n{link}\n\nWenn du das nicht warst, ignoriere diese Nachricht; dein Passwort bleibt unverändert."),
        "exists": ("JobFinder: Registrierung",
                   "Für diese E-Mail-Adresse existiert bereits ein Konto. Wenn du dein Passwort vergessen hast, nutze „Passwort vergessen“:\n{link}\n\nWenn du das nicht warst, ignoriere diese Nachricht."),
    },
    "en": {
        "confirm": ("JobFinder: confirm your email address",
                    "Welcome to JobFinder!\n\nPlease confirm your email address (link valid {hours} hours, single use):\n{link}\n\nIf you did not sign up, ignore this message."),
        "reset": ("JobFinder: reset your password",
                  "A new password was requested for your account (link valid {minutes} minutes, single use):\n{link}\n\nIf this wasn't you, ignore this message; your password is unchanged."),
        "exists": ("JobFinder: sign-up",
                   "An account already exists for this email address. If you forgot your password, use \"Forgot password\":\n{link}\n\nIf this wasn't you, ignore this message."),
    },
}


def send_mail(to: str, kind: str, lang: str, link: str):
    cfg = get_settings()
    lang = lang if lang in TEXTS else "de"
    subject, body = TEXTS[lang][kind]
    body = body.format(link=link, hours=cfg.confirm_ttl_hours, minutes=cfg.reset_ttl_minutes)
    if cfg.email_backend == "disabled":
        log.warning("E-Mail-Versand ist deaktiviert (EMAIL_BACKEND=disabled) : Nachricht '%s' wurde nicht gesendet", kind)   # jamais le lien (secret)
    elif cfg.email_backend == "memory":
        OUTBOX.append({"to": to, "kind": kind, "subject": subject, "body": body, "link": link})
    elif cfg.email_backend == "console":
        # Développement seulement : jamais autorisé en production (voir config).
        print(f"\n=== E-MAIL (console) à {to} ===\nSujet: {subject}\n{body}\n=== fin ===\n", flush=True)
    else:
        _smtp(to, subject, body)


def _smtp(to, subject, body):
    cfg = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg.mail_from, to, subject
    msg.set_content(body)
    try:
        if cfg.smtp_security == "ssl":
            server = smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=20, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=20)
            if cfg.smtp_security == "starttls":
                server.starttls(context=ssl.create_default_context())
        with server:
            if cfg.smtp_user:
                server.login(cfg.smtp_user, cfg.smtp_password)
            server.send_message(msg)
    except Exception as exc:   # ne jamais journaliser le message (il contient un lien secret)
        log.error("Envoi d'e-mail impossible (%s)", type(exc).__name__)
