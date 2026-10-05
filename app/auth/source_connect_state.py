from __future__ import annotations

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.auth.jwt import get_signing_secret

MAX_AGE_SECONDS = 600

_SALT = "source-connect-state"

_REQUIRED_KEYS = ("connection", "user_id", "nonce")


class ConnectStateInvalid(Exception):
    pass


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_signing_secret(), salt=_SALT)


def sign_connect_state(connection: str, user_id: str, nonce: str) -> str:
    return _serializer().dumps({"connection": connection, "user_id": user_id, "nonce": nonce})


def verify_connect_state(state: str) -> dict[str, str]:
    try:
        data = _serializer().loads(state, max_age=MAX_AGE_SECONDS)
    except SignatureExpired as exc:
        raise ConnectStateInvalid("state expired") from exc
    except BadSignature as exc:
        raise ConnectStateInvalid("state signature invalid") from exc
    if not isinstance(data, dict):
        raise ConnectStateInvalid("state payload malformed")
    for key in _REQUIRED_KEYS:
        value = data.get(key)
        if not isinstance(value, str) or not value:
            raise ConnectStateInvalid(f"state missing {key!r}")
    return {key: data[key] for key in _REQUIRED_KEYS}
