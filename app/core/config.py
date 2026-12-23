"""
Responsabilidad:

definir el constructor del contexto
funciones auxiliares de contexto

"""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ApiKeyRecord:
    key: str = field(repr=False)
    user_id: str
    username: str
    roles: list[str]
    key_name: str


def load_api_keys() -> dict[str, ApiKeyRecord]:
    """Enable only explicitly configured profiles. Never log the credentials."""
    records = {}
    for role in ("admin", "reader"):
        key = os.getenv(f"NUCLEO_{role.upper()}_KEY", "").strip()
        if not key:
            continue
        if key in records:
            raise ValueError("NUCLEO admin and reader keys must differ")
        records[key] = ApiKeyRecord(
            key=key,
            user_id=role,
            username=role,
            roles=[role],
            key_name=f"local_{role}",
        )
    return records


API_KEYS = load_api_keys()


LOCAL_UI_CORS_ORIGINS = [
    "http://127.0.0.1:8765",
    "http://localhost:8765",
    "http://127.0.0.1:8766",
    "http://localhost:8766",
    "http://127.0.0.1:8767",
    "http://localhost:8767",
    "http://127.0.0.1:8080",
    "http://localhost:8080",
]
LOCAL_UI_CORS_METHODS = ["GET", "POST", "OPTIONS"]
LOCAL_UI_CORS_HEADERS = ["Authorization", "Content-Type", "X-Idempotency-Key"]
