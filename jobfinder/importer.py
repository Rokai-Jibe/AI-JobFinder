"""Lecture SÉCURISÉE d'une ancienne base jobfinder.db (SQLite) fournie par l'utilisateur.

Le fichier n'est jamais fait confiance : on vérifie l'en-tête, on l'ouvre en lecture seule (immutable), on n'exécute que des
SELECT fixes (aucune requête construite à partir du fichier), on plafonne le nombre de lignes et la durée, et on ne renvoie que
des données brutes. L'écriture (validation, nettoyage, transaction) est faite par Repo.import_bundle().
"""
import json
import sqlite3
import time
from pathlib import Path

MAGIC = b"SQLite format 3\x00"
TABLES = ("companies", "jobs", "company_state", "run_totals")
MAX_ROWS = {"companies": 20_000, "jobs": 200_000, "company_state": 50_000, "run_totals": 100_000}
MAX_SECONDS = 60


class ImportFileError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def read_sqlite(path) -> dict:
    """Renvoie {"companies": [...], "jobs": [...], "company_state": [...], "run_totals": [...], "settings": {...}}."""
    path = Path(path)
    with open(path, "rb") as f:
        if f.read(16) != MAGIC:
            raise ImportFileError("import_invalid_file")
    deadline = time.monotonic() + MAX_SECONDS
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error:
        raise ImportFileError("import_invalid_file") from None
    conn.row_factory = sqlite3.Row
    conn.text_factory = lambda b: b.decode("utf-8", errors="replace")
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 100_000)
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not names & {"companies", "jobs"}:
            raise ImportFileError("import_empty")
        bundle = {"settings": {}}
        for table in TABLES:
            rows = []
            if table in names:
                n = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]     # nom de table : constante du programme
                if n > MAX_ROWS[table]:
                    raise ImportFileError("import_too_many_rows")
                for r in conn.execute(f"SELECT * FROM {table}"):
                    row = dict(r)
                    ident = row.pop("id", None)
                    if table == "jobs":
                        row["job_key"] = None if ident is None else str(ident)
                    rows.append(row)
            bundle[table] = rows
        if "settings" in names:
            for r in conn.execute("SELECT key, value FROM settings"):
                try:
                    bundle["settings"][str(r["key"])] = json.loads(r["value"])
                except (TypeError, ValueError):
                    bundle["settings"][str(r["key"])] = r["value"]
    except ImportFileError:
        raise
    except sqlite3.Error:
        raise ImportFileError("import_invalid_file") from None     # fichier corrompu / pas une base JobFinder / délai dépassé
    finally:
        conn.close()
    return bundle
