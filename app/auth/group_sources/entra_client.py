from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, urlparse

import httpx

GRAPH_HOST = "graph.microsoft.com"
GRAPH_BASE = f"https://{GRAPH_HOST}/v1.0"
LOGIN_BASE = "https://login.microsoftonline.com"
SCOPE = f"https://{GRAPH_HOST}/.default"
_MAX_PAGES = 50
_PAGE_SIZE = 999
_USER_FIELDS = "id,userPrincipalName,mail,accountEnabled"
_GROUP_FIELDS = "id,mail,displayName"
_ORG_PROFILE_FIELDS = "id,accountEnabled,displayName,jobTitle,department"
_MANAGER_EXPAND = "manager($select=mail,userPrincipalName)"
_LOGIN_RE = re.compile(r"^[A-Za-z0-9._%+'#-]+@[A-Za-z0-9.-]+$")
_TOKEN_CODES = {
    "7000222": "secret_expired",
    "90002": "tenant_not_found",
    "700016": "client_not_found",
    "7000215": "client_rejected",
}


class GraphUnavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class GraphNotFound(Exception):
    pass


@dataclass(frozen=True)
class EntraUser:
    id: str
    user_principal_name: str
    mail: str
    account_enabled: bool


@dataclass(frozen=True)
class EntraOrgProfile:
    id: str
    account_enabled: bool
    job_title: str
    department: str
    manager_mail: str
    manager_upn: str
    display_name: str = ""


@dataclass(frozen=True)
class EntraGroup:
    id: str
    mail: str
    display_name: str


def _records(body: object, key: str = "value") -> list[dict]:
    if not isinstance(body, dict) or not isinstance(body.get(key), list):
        raise GraphUnavailable("bad_response")
    rows = body[key]
    if not all(isinstance(raw, dict) for raw in rows):
        raise GraphUnavailable("bad_response")
    return rows


def _record(body: object) -> dict:
    if not isinstance(body, dict):
        raise GraphUnavailable("bad_response")
    return body


def _token_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "bad_response"
    if not isinstance(body, dict):
        return "bad_response"
    for code in body.get("error_codes") or []:
        mapped = _TOKEN_CODES.get(str(code))
        if mapped:
            return mapped
    error = str(body.get("error") or "")
    if error in ("invalid_client", "unauthorized_client", "invalid_request", "invalid_grant", "invalid_scope"):
        return "client_rejected"
    return "token_rejected"


class GraphClient:
    def __init__(self, tenant_id: str, client_id: str, client_secret: str, *, http: httpx.Client | None = None) -> None:
        self._tenant_id = tenant_id
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http
        self._owns_http = False
        self._access: str | None = None
        self._expires = 0.0
        self._lock = threading.Lock()

    def _client(self) -> httpx.Client:
        if self._http is None:
            from src.net.ssrf_safe_client import build_client

            self._http = build_client(timeout=10, https_only=True, follow_redirects=False)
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
            raise GraphUnavailable("network") from exc

    @staticmethod
    def _raise_for_transport(response: httpx.Response) -> None:
        if response.status_code == 429:
            raise GraphUnavailable("rate_limited")
        if response.status_code >= 500:
            raise GraphUnavailable("server_error")

    def _token(self) -> str:
        with self._lock:
            if self._access and time.time() < self._expires - 60:
                return self._access
            url = f"{LOGIN_BASE}/{quote(self._tenant_id, safe='')}/oauth2/v2.0/token"
            response = self._send(
                "POST",
                url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "scope": SCOPE,
                },
                headers={"Accept": "application/json"},
            )
            self._raise_for_transport(response)
            if response.status_code != 200:
                raise GraphUnavailable(_token_error(response))
            try:
                body = response.json()
                access = str(body["access_token"])
                expires_in = int(body.get("expires_in") or 3600)
            except (ValueError, KeyError, TypeError) as exc:
                raise GraphUnavailable("bad_response") from exc
            self._access = access
            self._expires = time.time() + expires_in
            return access

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        access = self._token()
        response = self._send(
            "GET",
            url,
            params=params,
            headers={"Accept": "application/json", "Authorization": f"Bearer {access}"},
        )
        self._raise_for_transport(response)
        if response.status_code == 401:
            with self._lock:
                self._access = None
            raise GraphUnavailable("unauthorized")
        if response.status_code == 403:
            raise GraphUnavailable("permission_missing")
        if response.status_code == 404:
            raise GraphNotFound(url)
        if response.status_code != 200:
            raise GraphUnavailable("bad_response")
        return response

    @staticmethod
    def _user(raw: dict) -> EntraUser:
        return EntraUser(
            id=str(raw["id"]),
            user_principal_name=str(raw.get("userPrincipalName") or ""),
            mail=str(raw.get("mail") or ""),
            account_enabled=raw.get("accountEnabled") is not False,
        )

    def get_user(self, object_id: str) -> EntraUser:
        response = self._get(f"{GRAPH_BASE}/users/{quote(object_id, safe='')}", {"$select": _USER_FIELDS})
        try:
            return self._user(_record(response.json()))
        except (ValueError, KeyError, TypeError) as exc:
            raise GraphUnavailable("bad_response") from exc

    def get_org_profile(self, object_id: str) -> EntraOrgProfile:
        response = self._get(
            f"{GRAPH_BASE}/users/{quote(object_id, safe='')}",
            {"$select": _ORG_PROFILE_FIELDS, "$expand": _MANAGER_EXPAND},
        )
        try:
            raw = _record(response.json())
            manager = raw.get("manager")
            manager = manager if isinstance(manager, dict) else {}
            return EntraOrgProfile(
                id=str(raw["id"]),
                account_enabled=raw.get("accountEnabled") is not False,
                job_title=str(raw.get("jobTitle") or ""),
                department=str(raw.get("department") or ""),
                manager_mail=str(manager.get("mail") or ""),
                manager_upn=str(manager.get("userPrincipalName") or ""),
                display_name=str(raw.get("displayName") or ""),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise GraphUnavailable("bad_response") from exc

    def find_by_login(self, login: str) -> list[EntraUser]:
        address = login.strip()
        if not _LOGIN_RE.match(address):
            return []
        literal = address.replace("'", "''")
        response = self._get(
            f"{GRAPH_BASE}/users",
            {
                "$filter": f"userPrincipalName eq '{literal}' or mail eq '{literal}'",
                "$select": _USER_FIELDS,
                "$top": "10",
            },
        )
        try:
            users = [self._user(raw) for raw in _records(response.json())]
        except (ValueError, KeyError, TypeError) as exc:
            raise GraphUnavailable("bad_response") from exc
        wanted = address.lower()
        return [u for u in users if wanted in (u.user_principal_name.lower(), u.mail.lower())]

    def list_groups(self, object_id: str) -> list[EntraGroup]:
        path = f"/v1.0/users/{quote(object_id, safe='')}/transitiveMemberOf/microsoft.graph.group"
        url = f"https://{GRAPH_HOST}{path}"
        params: dict | None = {"$select": _GROUP_FIELDS, "$top": str(_PAGE_SIZE)}
        groups: list[EntraGroup] = []
        for _ in range(_MAX_PAGES):
            response = self._get(url, params)
            try:
                body = _record(response.json())
                for raw in _records(body):
                    odata_type = raw.get("@odata.type")
                    if odata_type is not None and odata_type != "#microsoft.graph.group":
                        continue
                    object_id_value = str(raw.get("id") or "").strip()
                    if object_id_value:
                        groups.append(
                            EntraGroup(
                                id=object_id_value,
                                mail=str(raw.get("mail") or "").strip(),
                                display_name=str(raw.get("displayName") or "").strip(),
                            )
                        )
            except (ValueError, KeyError, TypeError) as exc:
                raise GraphUnavailable("bad_response") from exc
            next_link = body.get("@odata.nextLink")
            if not next_link:
                return groups
            url = str(next_link)
            target = urlparse(url)
            if (
                target.scheme != "https"
                or target.hostname != GRAPH_HOST
                or target.port not in (None, 443)
                or target.path != path
            ):
                raise GraphUnavailable("bad_response")
            params = None
        raise GraphUnavailable("too_many_groups")
