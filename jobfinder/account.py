"""Paramètres du compte : clés API, modèles disponibles, export des données."""
import json
import logging
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field

import llm

from . import budget, catalog, importer, keys, keytest, ratelimit, tasks
from .context import current_user_id
from .database import SessionLocal
from .config import get_settings
from .errors import ApiError
from .repo import Repo

router = APIRouter(tags=["account"])


class KeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=400)


def _provider(provider: str):
    if provider not in catalog.KEY_PROVIDERS:
        raise ApiError(404, "unknown_provider", "Unknown provider")
    return provider


@router.get("/api/account/keys")
def list_keys():
    return {"keys": keys.public_view(current_user_id())}


@router.put("/api/account/keys/{provider}")
def put_key(provider: str, body: KeyIn):
    uid = current_user_id()
    _provider(provider)
    with SessionLocal() as db:
        ratelimit.hit(db, "putkey:user", str(uid), 30, 3600)
    try:
        keys.save_key(uid, provider, body.key)
    except keys.KeyError_ as exc:
        raise ApiError(400, str(exc), "Key refused")   # jamais la valeur reçue dans le message
    return {"ok": True, "keys": keys.public_view(uid)}


@router.delete("/api/account/keys/{provider}")
def delete_key(provider: str):
    _provider(provider)
    Repo(current_user_id()).delete_key(provider)
    return {"ok": True, "keys": keys.public_view(current_user_id())}


@router.post("/api/account/keys/{provider}/test")
async def test_key(provider: str):
    uid = current_user_id()
    _provider(provider)
    with SessionLocal() as db:
        ratelimit.hit(db, "testkey:user", str(uid), 20, 3600)
    result = await keytest.test_key(uid, provider)
    if result["code"] != "no_key":
        Repo(uid).set_key_test(provider, result["ok"])
    return result


@router.get("/api/models")
def models():
    """Modèles actifs ; « available » = l'utilisateur a enregistré la clé du fournisseur (ou aucune clé n'est nécessaire)."""
    return {"models": llm.model_availability(), "pricing_note": catalog.pricing_note()}


@router.get("/api/account/usage")
def usage(request: Request):
    """Consommation du mois (estimation) et plafonds, pour l'affichage dans la barre de statut."""
    return budget.month_status(request.state.auth.user_id)


class LanguageIn(BaseModel):
    model_config = {"extra": "forbid"}
    language: str = Field(pattern="^(de|en)$")


@router.put("/api/account/language")
def set_language(body: LanguageIn, request: Request):
    from sqlalchemy import update
    from .models import User
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == request.state.auth.user_id).values(language=body.language))
        db.commit()
    return {"language": body.language}


log = logging.getLogger("jobfinder.account")


@router.post("/api/account/import")
async def import_database(request: Request,
                          mode: str = Query("merge", pattern="^(merge|replace)$"),
                          dry_run: bool = Query(True),
                          with_settings: bool = Query(True),
                          confirm_replace: bool = Query(False)):
    """Importe une ancienne base jobfinder.db (corps = le fichier, brut) DANS LE COMPTE CONNECTÉ, et nulle part ailleurs.

    dry_run=true (défaut) : calcule exactement ce qui serait fait, sans rien écrire. Pour de vrai : dry_run=false ;
    le mode « replace » exige en plus confirm_replace=true. Tout est fait en une transaction : en cas d'erreur, rien n'est modifié.
    Les clés API ne sont jamais importées.
    """
    uid = request.state.auth.user_id
    if mode == "replace" and not dry_run and not confirm_replace:
        raise ApiError(400, "import_confirm_required", "Replacing requires confirmation")
    if tasks.has_active(uid):
        raise ApiError(409, "import_busy", "A task is running or queued")
    with SessionLocal() as db:
        ratelimit.hit(db, "import:dry" if dry_run else "import:real", str(uid), 30 if dry_run else 10, 3600)
    cap = get_settings().max_import_bytes
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "upload.db"
        total = 0
        with open(path, "wb") as f:
            async for chunk in request.stream():
                total += len(chunk)
                if total > cap:
                    raise ApiError(413, "import_too_large", "File too large")
                f.write(chunk)
        if total == 0:
            raise ApiError(400, "import_empty", "Empty file")
        try:
            bundle = await run_in_threadpool(importer.read_sqlite, path)
        except importer.ImportFileError as exc:
            raise ApiError(400, exc.code, "Invalid file")
    try:
        result = await run_in_threadpool(Repo(uid).import_bundle, bundle, mode, with_settings, dry_run)
    except Exception as exc:
        log.error("Import impossible pour le compte #%s (%s) : rien n'a été modifié", uid, type(exc).__name__)
        raise ApiError(500, "import_failed", "Import failed, nothing was changed")
    counts = {t: v["added"] for t, v in result["tables"].items()}
    log.info("Import %s (%s) compte #%s : ajoutés %s", "ESSAI" if dry_run else "RÉEL", mode, uid, counts)
    return {**result, "file_bytes": total}


@router.get("/api/account/export")
def export_data(request: Request):
    """Export RGPD : toutes les données de l'utilisateur (les clés API ne sont jamais exportées, seulement leur masque)."""
    ctx = request.state.auth
    data = {"exported_at": datetime.utcnow().isoformat() + "Z", "account": {"email": ctx.email, "role": ctx.role, "language": ctx.language},
            **Repo(ctx.user_id).export_all()}
    return Response(json.dumps(data, ensure_ascii=False, indent=2, default=str), media_type="application/json",
                    headers={"Content-Disposition": "attachment; filename=jobfinder-export.json"})
