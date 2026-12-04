#!/usr/bin/env python
"""Administration commands: python manage.py <command>   (with Docker: ./jf help)"""
import argparse
import getpass
import json
import sys
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()

from sqlalchemy import select  # noqa: E402

from jobfinder import security  # noqa: E402
from jobfinder.auth import now, purge_expired  # noqa: E402
from jobfinder.config import get_settings  # noqa: E402
from jobfinder.logsafe import setup_logging  # noqa: E402
from jobfinder.database import SessionLocal  # noqa: E402
from jobfinder.models import Invitation, User  # noqa: E402


def _check_email(email):
    if security.email_problem(email):
        sys.exit(f"Address rejected: '{email}' cannot be used to sign in "
                 "(use a form like name@example.com; '.local', '.test', 'localhost' or no dot after the @ are refused).")


def create_admin(args):
    email = args.email.strip().lower()
    _check_email(email)                      # BEFORE asking for the password
    password = args.password or getpass.getpass("Password (10 characters minimum): ")
    if not args.password and getpass.getpass("Repeat the password: ") != password:
        sys.exit("The two passwords differ.")
    problem = security.password_problem(password, email)
    if problem:
        sys.exit(f"Password rejected ({problem}).")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user:
            user.role, user.is_active = "admin", True
            user.email_confirmed_at = user.email_confirmed_at or now()
            user.password_hash = security.hash_password(password)
            print(f"Existing account promoted to administrator: {email}")
        else:
            db.add(User(email=email, password_hash=security.hash_password(password), role="admin", email_confirmed_at=now()))
            print(f"Administrator created: {email}")
        db.commit()


def _password_from(args):
    password = args.password or getpass.getpass("Password (10 characters minimum): ")
    if not args.password and getpass.getpass("Repeat the password: ") != password:
        sys.exit("The two passwords differ.")
    return password


def create_user(args):
    """Create an already-confirmed ordinary account (no email needed: for a home server with closed sign-up)."""
    email = args.email.strip().lower()
    _check_email(email)
    password = _password_from(args)
    problem = security.password_problem(password, email)
    if problem:
        sys.exit(f"Password rejected ({problem}).")
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == email)):
            sys.exit("This account already exists (to change its password: set-password).")
        db.add(User(email=email, password_hash=security.hash_password(password), role="user", email_confirmed_at=now()))
        db.commit()
    print(f"Account created: {email}")


def set_password(args):
    """New password (useful without email: 'forgot password' cannot send anything). Ends all of the account's sessions."""
    from sqlalchemy import delete
    from jobfinder.models import UserSession
    email = args.email.strip().lower()
    password = _password_from(args)
    problem = security.password_problem(password, email)
    if problem:
        sys.exit(f"Password rejected ({problem}).")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if not user:
            sys.exit("User not found.")
        user.password_hash = security.hash_password(password)
        user.failed_logins, user.locked_until = 0, None
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))
        db.commit()
    print("Password changed, account unlocked, all sessions ended.")


def create_invite(args):
    code = security.new_token()[:24]
    with SessionLocal() as db:
        db.add(Invitation(code_hash=security.hash_token(code), note=args.note[:200],
                          expires_at=now() + timedelta(days=args.days)))
        db.commit()
    print(f"Invitation code (shown once, valid {args.days} days): {code}")


def list_users(args):
    with SessionLocal() as db:
        for u in db.scalars(select(User).order_by(User.id)):
            state = "active" if u.is_active else "DISABLED"
            conf = "confirmed" if u.email_confirmed_at else "unconfirmed"
            print(f"{u.id:>4}  {u.email:<35} {u.role:<6} {state:<9} {conf:<12} logins={u.login_count}")


def unlock_user(args):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == args.email.strip().lower()))
        if not u:
            sys.exit("User not found.")
        u.failed_logins, u.locked_until = 0, None
        db.commit()
        print("Account unlocked.")


def import_sqlite(args):
    """Import an old jobfinder.db (SQLite) into the given account. The source file is never modified.

    Default: COMPLETES the account (adds what is missing, changes nothing that exists). --replace: deletes its data first.
    --dry-run: shows what would be done without writing anything. Same code as the import on the "My account" page.
    """
    from pathlib import Path

    from jobfinder import importer
    from jobfinder.repo import Repo
    path = Path(args.file).expanduser().resolve()
    if not path.is_file():
        sys.exit(f"File not found: {path}")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == args.user.strip().lower()))
    if not user:
        sys.exit("User not found (create the account first).")
    try:
        bundle = importer.read_sqlite(path)
    except importer.ImportFileError as exc:
        sys.exit(f"File rejected ({exc.code}): not a readable JobFinder database.")
    mode = "replace" if getattr(args, "replace", False) else "merge"
    dry = bool(getattr(args, "dry_run", False))
    result = Repo(user.id).import_bundle(bundle, mode=mode, dry_run=dry)
    head = "DRY RUN (nothing was written)" if dry else "Import finished"
    print(f"{head} - account {user.email}, mode {'REPLACE' if mode == 'replace' else 'merge'}:")
    labels = {"companies": "companies", "jobs": "jobs", "company_state": "analysis states", "run_totals": "cost history"}
    for t, label in labels.items():
        r = result["tables"][t]
        extra = f", deleted before: {result['deleted'][t]}" if mode == "replace" else ""
        print(f"  {label}: {r['added']} added, {r['existing']} already present, {r['invalid']} skipped (in file: {r['in_file']}){extra}")
    print(f"  settings taken over: {', '.join(result['settings_applied']) or 'none'}")
    print("API keys are NOT imported: enter them in the account settings.")


def generate_key(args):
    from jobfinder import crypto
    print(crypto.generate_key())
    print("Copy this value into APP_ENCRYPTION_KEY (the server's env file). Do not lose it: without it, stored API keys are unreadable.", file=sys.stderr)


def rotate_encryption_key(args):
    from jobfinder import keys
    print("Rotation in progress...")
    r = keys.rotate_all()
    print(f"Keys re-encrypted: {r['rotated']}; still on the old key: {r['remaining_on_old_key']}")
    if r["remaining_on_old_key"] == 0:
        print("OK: you can now remove APP_ENCRYPTION_KEY_OLD from the configuration.")


def set_limit(args):
    from jobfinder import budget
    if args.value is None:
        for k, label in budget.KEYS.items():
            print(f"{label}: {budget.limits()[k]}  ({k})")
        return
    budget.set_limit(args.key, args.value)
    print("Limit updated (applied within 30 seconds).")


def keys_status(args):
    from jobfinder import keys
    print(keys.status_all() or "No API key stored.")


def list_models(args):
    from jobfinder import catalog
    for m in catalog.all_models(include_inactive=True):
        flag = "active  " if m["active"] else "inactive"
        print(f"{flag} {m['id']:<26} {m['provider']:<11} {m['model']:<28} in={m['input_usd_per_million']:<7} out={m['output_usd_per_million']}")


def set_model(args):
    from jobfinder import catalog
    cur = catalog.get_model(args.id, include_inactive=True)
    values = {"id": args.id, "label": cur["label"], "provider": cur["provider"], "model": cur["model"]}
    if args.active is not None:
        values["active"] = args.active == "on"
    if args.input_price is not None:
        values["input_usd_per_million"] = args.input_price
    if args.output_price is not None:
        values["output_usd_per_million"] = args.output_price
    if args.label:
        values["label"] = args.label
    if args.base_url is not None:
        values["base_url"] = args.base_url or None
    catalog.upsert_model(values)
    print("Model updated.")


def main():
    setup_logging()
    get_settings()
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create-admin", help="Create (or promote) an administrator")
    a.add_argument("--email", required=True)
    a.add_argument("--password", help="not recommended: visible in the terminal history")
    a.set_defaults(fn=create_admin)
    i = sub.add_parser("create-invite", help="Generate an invitation code")
    i.add_argument("--days", type=int, default=get_settings().invite_ttl_days)
    i.add_argument("--note", default="")
    i.set_defaults(fn=create_invite)
    cu = sub.add_parser("create-user", help="Create an already-confirmed ordinary account (no email)")
    cu.add_argument("--email", required=True)
    cu.add_argument("--password", help="(otherwise asked on the keyboard)")
    cu.set_defaults(fn=create_user)
    sp = sub.add_parser("set-password", help="Change an account's password")
    sp.add_argument("--email", required=True)
    sp.add_argument("--password", help="(otherwise asked on the keyboard)")
    sp.set_defaults(fn=set_password)
    sub.add_parser("list-users", help="List accounts").set_defaults(fn=list_users)
    u = sub.add_parser("unlock-user", help="Unlock a locked account")
    u.add_argument("--email", required=True)
    u.set_defaults(fn=unlock_user)
    imp = sub.add_parser("import-sqlite", help="Import an old jobfinder.db into an account")
    imp.add_argument("file")
    imp.add_argument("--user", required=True, help="email of the target account")
    imp.add_argument("--replace", action="store_true", help="REPLACE the account's data (default: merge)")
    imp.add_argument("--dry-run", action="store_true", help="show what would be done, write nothing")
    imp.set_defaults(fn=import_sqlite)
    sub.add_parser("generate-key", help="Generate a master key APP_ENCRYPTION_KEY").set_defaults(fn=generate_key)
    sub.add_parser("rotate-encryption-key", help="Re-encrypt all API keys with the current master key").set_defaults(fn=rotate_encryption_key)
    sub.add_parser("keys-status", help="How many keys use the current / an old master key").set_defaults(fn=keys_status)
    sl = sub.add_parser("set-limit", help="Show / change the cost limits (per run, per user and month)")
    sl.add_argument("key", nargs="?", choices=["max_run_cost_usd", "max_user_month_cost_usd"])
    sl.add_argument("value", nargs="?", type=float)
    sl.set_defaults(fn=set_limit)
    sub.add_parser("list-models", help="List the model catalog").set_defaults(fn=list_models)
    sm = sub.add_parser("set-model", help="Change a model (price, active/inactive...)")
    sm.add_argument("--id", required=True)
    sm.add_argument("--active", choices=["on", "off"])
    sm.add_argument("--input-price", type=float, help="USD per million tokens (input)")
    sm.add_argument("--output-price", type=float, help="USD per million tokens (output)")
    sm.add_argument("--label")
    sm.add_argument("--base-url")
    sm.set_defaults(fn=set_model)
    sub.add_parser("purge", help="Clean up expired sessions/tokens").set_defaults(fn=lambda a: purge_expired())
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
