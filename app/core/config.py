"""
Responsabilidad:

definir el constructor del contexto
funciones auxiliares de contexto

"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ApiKeyRecord:
    key: str
    user_id: str
    username: str
    roles: list[str]
    key_name: str


API_KEYS = {
    "<REDACTED_PROFILE_1>": ApiKeyRecord(
        key="<REDACTED_PROFILE_1>",
        user_id="jose",
        username="jose",
        roles=["admin"],
        key_name="local_jose_dev",
    ),
    "<REDACTED_PROFILE_2>": ApiKeyRecord(
        key="<REDACTED_PROFILE_2>",
        user_id="readonly",
        username="readonly",
        roles=["reader"],
        key_name="local_readonly_dev",
    ),
}