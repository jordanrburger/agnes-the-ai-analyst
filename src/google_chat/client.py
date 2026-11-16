from __future__ import annotations

import re
import threading
from typing import Any
from urllib.parse import quote

import httpx

from src.google_chat.secrets import StoredKey

CHAT_SCOPE = "https://www.googleapis.com/auth/chat.bot"
DIRECTORY_SCOPE = "https://www.googleapis.com/auth/admin.directory.user.readonly"
CHAT_BASE = "https://chat.googleapis.com/v1"
DIRECTORY_BASE = "https://admin.googleapis.com/admin/directory/v1"
TIMEOUT_SECONDS = 10.0
SPACE_NAME = re.compile(r"^spaces/[A-Za-z0-9_-]{1,128}$")
DIRECTORY_ID = re.compile(r"^[0-9]{1,64}$")

_lock = threading.Lock()
_credentials: dict[tuple[str, str], Any] = {}


class GoogleChatError(Exception):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


def http_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False)


def _token_request() -> Any:
    from google.auth.transport.requests import Request

    base = Request()

    def call(url: str, method: str = "GET", body: Any = None, headers: Any = None, timeout: Any = None, **kwargs: Any):
        return base(url, method=method, body=body, headers=headers, timeout=TIMEOUT_SECONDS, **kwargs)

    return call


def access_token(key: StoredKey, scope: str) -> str:
    from google.auth import exceptions
    from google.oauth2 import service_account

    with _lock:
        for cached in [k for k in _credentials if k[0] != key.fingerprint]:
            del _credentials[cached]
        credentials = _credentials.get((key.fingerprint, scope))
        if credentials is None:
            try:
                credentials = service_account.Credentials.from_service_account_info(key.info, scopes=[scope])
            except (ValueError, KeyError) as exc:
                raise GoogleChatError("key_invalid", "the stored key cannot sign a token request") from exc
            _credentials[(key.fingerprint, scope)] = credentials
        if not credentials.valid:
            try:
                credentials.refresh(_token_request())
            except exceptions.RefreshError as exc:
                raise GoogleChatError("key_invalid", "Google refused the service account key") from exc
            except exceptions.TransportError as exc:
                raise GoogleChatError("unavailable", "the Google token endpoint could not be reached") from exc
        return str(credentials.token)


def forget_credentials() -> None:
    with _lock:
        _credentials.clear()


def _status_error(response: httpx.Response, forbidden: str) -> GoogleChatError:
    status = response.status_code
    if status == 401:
        return GoogleChatError("key_invalid", f"Google answered {status}")
    if status == 403:
        return GoogleChatError(forbidden, f"Google answered {status}")
    if status == 429:
        return GoogleChatError("rate_limited", f"Google answered {status}")
    if status >= 500:
        return GoogleChatError("unavailable", f"Google answered {status}")
    return GoogleChatError("rejected", f"Google answered {status}")


def _get(url: str, token: str, params: dict[str, str] | None = None) -> httpx.Response:
    try:
        with http_client() as client:
            return client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise GoogleChatError("unavailable", type(exc).__name__) from exc


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError as exc:
        raise GoogleChatError("unavailable", "Google answered with a body that is not JSON") from exc
    if not isinstance(body, dict):
        raise GoogleChatError("unavailable", "Google answered with a body that is not an object")
    return body


def directory_user(token: str, email: str) -> dict[str, Any] | None:
    response = _get(f"{DIRECTORY_BASE}/users/{quote(email, safe='@')}", token)
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise _status_error(response, "directory_forbidden")
    return _json(response)


def find_direct_message(token: str, directory_id: str) -> str | None:
    if not DIRECTORY_ID.match(directory_id):
        raise GoogleChatError("rejected", "the directory id is not numeric")
    response = _get(f"{CHAT_BASE}/spaces:findDirectMessage", token, {"name": f"users/{directory_id}"})
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise _status_error(response, "chat_forbidden")
    name = str(_json(response).get("name") or "")
    if not SPACE_NAME.match(name):
        raise GoogleChatError("rejected", "Google answered with an unexpected space name")
    return name


def create_message(token: str, space: str, text: str, request_id: str) -> bool:
    if not SPACE_NAME.match(space):
        raise GoogleChatError("rejected", "the stored space name is malformed")
    try:
        with http_client() as client:
            response = client.post(
                f"{CHAT_BASE}/{space}/messages",
                params={"requestId": request_id},
                headers={"Authorization": f"Bearer {token}"},
                json={"text": text},
            )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol) as exc:
        raise GoogleChatError("unavailable", type(exc).__name__) from exc
    except httpx.HTTPError as exc:
        raise GoogleChatError("uncertain", type(exc).__name__) from exc
    if response.status_code in (403, 404):
        return False
    if response.status_code != 200:
        raise _status_error(response, "chat_forbidden")
    return True
