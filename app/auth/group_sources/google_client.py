from __future__ import annotations

import re
import threading
import time
from contextvars import ContextVar
from typing import Any
from urllib.parse import quote

import httpx
import jwt

from app.instance_config import get_instance_brand_short

SCOPE = "https://www.googleapis.com/auth/admin.directory.user.readonly"
API_HOST = "https://admin.googleapis.com"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERS_PATH = "/admin/directory/v1/users"
RATE_REASONS = frozenset({"userRateLimitExceeded", "quotaExceeded", "rateLimitExceeded", "dailyLimitExceeded"})
HTTP_TIMEOUT = 20
SIGNING_ROLE = "Service Account Token Creator"
_IAM_SIGNING = re.compile(r"IAM sign(Blob|Jwt) API")
_IAM_REFUSED = re.compile(r'PERMISSION_DENIED|"code":\s*403')
_IAM_MESSAGE = re.compile(r'"message":\s*"((?:[^"\\]|\\.)*)"')
_refresh_timeout: ContextVar[float | None] = ContextVar("google_refresh_timeout", default=None)


class GoogleUnavailable(Exception):
    def __init__(self, code: str, retry_after: float | None = None, detail: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after
        self.detail = detail


class GoogleNotFound(Exception):
    pass


class BoundedRequest:
    def __init__(self) -> None:
        from google.auth.transport.requests import Request

        self._request = Request()

    def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **kwargs):
        limit = _refresh_timeout.get()
        if limit is not None:
            timeout = limit if timeout is None else min(timeout, limit)
        if timeout is not None:
            kwargs["timeout"] = timeout
        return self._request(url, method=method, body=body, headers=headers, **kwargs)


def _signing_detail(service_account: str | None, text: str) -> str:
    account = service_account or f"{get_instance_brand_short()} runs as"
    detail = (
        f"The service account {account} needs the {SIGNING_ROLE} role on itself to sign its own tokens. "
        "Grant it in Google Cloud console → IAM → Service accounts → the account → Permissions."
    )
    said = _IAM_MESSAGE.search(text)
    if said:
        detail += " Google said: " + said.group(1).replace("\\'", "'").replace("\\n", " ")[:250]
    return detail


def keyless_failure(exc: Exception, service_account: str | None) -> GoogleUnavailable:
    from google.auth.exceptions import RefreshError

    text = " ".join(str(a) for a in exc.args)
    if _IAM_SIGNING.search(text) and _IAM_REFUSED.search(text):
        return GoogleUnavailable("signing_not_granted", detail=_signing_detail(service_account, text))
    if isinstance(exc, RefreshError):
        code = "scope_not_granted" if "unauthorized_client" in text.lower() else "token_rejected"
        return GoogleUnavailable(code, detail=text[:500] or None)
    return GoogleUnavailable("network", detail=text[:500] or None)


def _reason(response: httpx.Response) -> tuple[str | None, str | None]:
    try:
        body = response.json()
    except ValueError:
        return None, None
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        errors = error.get("errors")
        reason = (
            errors[0].get("reason") if isinstance(errors, list) and errors and isinstance(errors[0], dict) else None
        )
        message = error.get("message")
        text = ": ".join(str(part) for part in (reason, message) if part)
        return (str(reason) if reason else None), (text[:500] or None)
    if isinstance(error, str):
        description = body.get("error_description")
        return error, (": ".join(str(p) for p in (error, description) if p)[:500])
    return None, None


class GoogleDirectoryClient:
    def __init__(
        self,
        subject: str,
        key: dict[str, Any] | None,
        *,
        http: httpx.Client | None = None,
        base_url: str | None = None,
        scope: str = SCOPE,
        credentials: Any | None = None,
    ) -> None:
        self._subject = subject
        self._key = key
        self._credentials: Any = credentials
        self._http = http
        self._owns_http = False
        root = (base_url or "").rstrip("/")
        self._api = root or API_HOST
        self._token_url = f"{root}/token" if root else str((key or {}).get("token_uri") or TOKEN_URL)
        self._scope = scope
        self._access: str | None = None
        self._expires = 0.0
        self._lock = threading.Lock()

    def _client(self) -> httpx.Client:
        if self._http is None:
            from src.net.ssrf_safe_client import build_client

            self._http = build_client(timeout=HTTP_TIMEOUT, https_only=True, follow_redirects=False)
            self._owns_http = True
        return self._http

    def close(self) -> None:
        if self._owns_http and self._http is not None:
            self._http.close()
            self._http = None
            self._owns_http = False

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            return self._client().request(method, url, **kwargs)
        except Exception as exc:
            raise GoogleUnavailable("network") from exc

    def _keyless_token(self, timeout: float | None) -> str:
        from google.auth.exceptions import RefreshError, TransportError

        with self._lock:
            if not self._credentials.valid:
                bound = _refresh_timeout.set(timeout if timeout is not None else HTTP_TIMEOUT)
                try:
                    self._credentials.refresh(BoundedRequest())
                except (RefreshError, TransportError) as exc:
                    account = getattr(self._credentials, "service_account_email", None)
                    raise keyless_failure(exc, account) from exc
                finally:
                    _refresh_timeout.reset(bound)
            return str(self._credentials.token)

    def _token(self, timeout: float | None = None) -> str:
        if self._key is None:
            return self._keyless_token(timeout)
        key = self._key
        with self._lock:
            if self._access and time.time() < self._expires - 60:
                return self._access
            now = int(time.time())
            assertion = jwt.encode(
                {
                    "iss": key["client_email"],
                    "sub": self._subject,
                    "scope": self._scope,
                    "aud": self._token_url,
                    "iat": now,
                    "exp": now + 3000,
                },
                key["private_key"],
                algorithm="RS256",
            )
            response = self._send(
                "POST",
                self._token_url,
                data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
                **({"timeout": timeout} if timeout is not None else {}),
            )
            if response.status_code >= 500:
                raise GoogleUnavailable("server_error", detail=_reason(response)[1])
            if response.status_code != 200:
                reason, detail = _reason(response)
                code = "scope_not_granted" if reason == "unauthorized_client" else "token_rejected"
                raise GoogleUnavailable(code, detail=detail)
            try:
                body = response.json()
                self._access = str(body["access_token"])
                self._expires = time.time() + float(body.get("expires_in", 3600))
            except (ValueError, KeyError, TypeError) as exc:
                raise GoogleUnavailable("bad_response") from exc
            return self._access

    def _get(self, path: str, params: dict | None = None, timeout: float | None = None) -> httpx.Response:
        access = self._token(timeout)
        response = self._send(
            "GET",
            f"{self._api}{path}",
            params=params,
            headers={"Accept": "application/json", "Authorization": f"Bearer {access}"},
            **({"timeout": timeout} if timeout is not None else {}),
        )
        status = response.status_code
        if status == 200:
            return response
        reason, detail = _reason(response)
        if status == 429 or (status == 403 and reason in RATE_REASONS):
            retry = response.headers.get("Retry-After")
            try:
                advised = float(retry) if retry is not None else None
            except ValueError:
                advised = None
            raise GoogleUnavailable("rate_limited", advised, detail)
        if status == 401:
            with self._lock:
                self._access = None
                if self._credentials is not None:
                    self._credentials.token = None
            raise GoogleUnavailable("unauthorized", detail=detail)
        if status == 403:
            raise GoogleUnavailable("forbidden", detail=detail)
        if status == 404:
            raise GoogleNotFound(path)
        if status == 400 and reason in ("invalid", "invalidInput", "badRequest") and params and "pageToken" in params:
            raise GoogleUnavailable("page_token_expired", detail=detail)
        if status >= 500:
            raise GoogleUnavailable("server_error", detail=detail)
        raise GoogleUnavailable("bad_response", detail=detail)

    def users_page(self, params: dict) -> tuple[list[dict], str | None]:
        response = self._get(USERS_PATH, params)
        try:
            body = response.json()
            users = body.get("users") or []
        except (ValueError, AttributeError) as exc:
            raise GoogleUnavailable("bad_response") from exc
        if not isinstance(users, list) or not all(isinstance(u, dict) for u in users):
            raise GoogleUnavailable("bad_response")
        token = body.get("nextPageToken")
        return users, (str(token) if token else None)

    def get_user(self, user_key: str, projection: str = "full", timeout: float | None = None) -> dict:
        response = self._get(f"{USERS_PATH}/{quote(user_key, safe='')}", {"projection": projection}, timeout)
        try:
            body = response.json()
        except ValueError as exc:
            raise GoogleUnavailable("bad_response") from exc
        if not isinstance(body, dict):
            raise GoogleUnavailable("bad_response")
        return body

    def download(self, url: str, max_bytes: int = 512_000, timeout: float = 5.0) -> tuple[bytes, str]:
        try:
            with self._client().stream("GET", url, timeout=timeout) as response:
                status = response.status_code
                if status == 429:
                    raise GoogleUnavailable("rate_limited")
                if status >= 500:
                    raise GoogleUnavailable("server_error")
                if status != 200:
                    raise GoogleNotFound(url)
                declared = response.headers.get("Content-Length", "")
                if declared.isdigit() and int(declared) > max_bytes:
                    return b"", ""
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return b"", ""
                return bytes(body), response.headers.get("Content-Type", "")
        except httpx.HTTPError as exc:
            raise GoogleUnavailable("network") from exc
