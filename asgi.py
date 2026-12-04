"""Point d'entrée : uvicorn asgi:app"""
from dotenv import load_dotenv

load_dotenv()   # lit .env s'il existe (variables déjà définies = prioritaires)
from jobfinder.main import create_app  # noqa: E402

from jobfinder.logsafe import setup_logging  # noqa: E402

setup_logging()
app = create_app()
