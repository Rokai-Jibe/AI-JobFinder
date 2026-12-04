class ApiError(Exception):
    """Erreur renvoyée à l'interface : un code stable (traduit côté navigateur) + un message anglais."""

    def __init__(self, status: int, code: str, detail: str = "", headers: dict | None = None):
        self.status, self.code, self.detail, self.headers = status, code, detail or code, headers or {}
