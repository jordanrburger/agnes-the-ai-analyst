from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from app.auth.group_sources import okta_config, okta_keys

SCOPE = "okta.users.read"
GROUPS_SCOPE = "okta.groups.read"
_MAX_PAGES = 50
_NEXT_LINK = re.compile(r'<([^>]+)>;\s*rel="next"')
_TOKEN_ERRORS = {
    "invalid_client": "client_rejected",
    "invalid_scope": "scope_not_granted",
    "invalid_dpop_proof": "dpop_rejected",
    "use_dpop_nonce": "dpop_rejected",
}


class OktaUnavailable(Exception):
    def __init__(self, code: str, retry_after: float | None = None, detail: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after
        self.detail = detail


class OktaNotFound(Exception):
    pass


@dataclass(frozen=True)
class OktaUser:
    id: str
    login: str
    status: str


@dataclass(frozen=True)
class OktaProfile:
    id: str
    status: str
    login: str
    email: str
    title: str
    department: str
    manager_id: str
    manager: str
    display_name: str = ""


@dataclass(frozen=True)
class OktaMember:
    id: str
    login: str
    email: str
    status: str


@dataclass(frozen=True)
class OktaGroup:
    id: str
    name: str
    type: str


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _vendor_message(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    code = body.get("errorCode") or body.get("error")
    summary = body.get("errorSummary") or body.get("error_description")
    text = ": ".join(str(part) for part in (code, summary) if part)
    return text[:500] or None


def _retry_after(response: httpx.Response) -> float | None:
    reset = response.headers.get("X-Rate-Limit-Reset")
    if reset is not None:
        try:
            return max(0.0, float(reset) - time.time())
        except ValueError:
            pass
    raw = response.headers.get("Retry-After")
    try:
        return max(0.0, float(raw)) if raw is not None else None
    except ValueError:
        return None


def _error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("error") or "") if isinstance(body, dict) else ""


class OktaClient:
    def __init__(
        self,
        domain: str,
        client_id: str,
        signing_key_pem: str,
        *,
        http: httpx.Client | None = None,
        base_url: str | None = None,
    ) -> None:
        self._domain = domain
        self.set_base_url(base_url)
        self._client_id = client_id
        self._signing_key = signing_key_pem
        self._kid = okta_keys.public_jwk(signing_key_pem)["kid"]
        self._http = http
        self._owns_http = False
        self._dpop_key = ec.generate_private_key(ec.SECP256R1())
        jwk = json.loads(ECAlgorithm.to_jwk(self._dpop_key.public_key()))
        self._dpop_jwk = {"kty": jwk["kty"], "crv": jwk["crv"], "x": jwk["x"], "y": jwk["y"]}
        self._nonce: str | None = None
        self._access: str | None = None
        self._scheme = "Bearer"
        self._expires = 0.0
        self._lock = threading.Lock()
        self._scope = SCOPE

    def set_base_url(self, base_url: str | None) -> None:
        root = (base_url or "").rstrip("/")
        if root:
            parts = urlparse(root)
            self._host = parts.hostname or self._domain
            self._prefix = parts.path.rstrip("/")
            self._base = root
        else:
            self._host = self._domain
            self._prefix = ""
            self._base = f"https://{self._domain}"

    def base_url(self) -> str:
        return self._base

    def set_scope(self, scope: str) -> None:
        with self._lock:
            if scope != self._scope:
                self._scope = scope
                self._access = None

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
            raise OktaUnavailable("network") from exc

    def _proof(self, method: str, url: str, access_token: str | None = None) -> str:
        claims: dict = {"htm": method, "htu": url, "iat": int(time.time()), "jti": uuid.uuid4().hex}
        if self._nonce:
            claims["nonce"] = self._nonce
        if access_token is not None:
            claims["ath"] = _b64(hashlib.sha256(access_token.encode()).digest())
        return jwt.encode(claims, self._dpop_key, algorithm="ES256", headers={"typ": "dpop+jwt", "jwk": self._dpop_jwk})

    def _token(self) -> tuple[str, str]:
        with self._lock:
            if self._access and time.time() < self._expires - 60:
                return self._scheme, self._access
            url = f"{self._base}/oauth2/v1/token"
            response = None
            for _ in range(2):
                now = int(time.time())
                assertion = jwt.encode(
                    {
                        "iss": self._client_id,
                        "sub": self._client_id,
                        "aud": url,
                        "iat": now,
                        "exp": now + 300,
                        "jti": uuid.uuid4().hex,
                    },
                    self._signing_key,
                    algorithm="RS256",
                    headers={"kid": self._kid},
                )
                response = self._send(
                    "POST",
                    url,
                    data={
                        "grant_type": "client_credentials",
                        "scope": self._scope,
                        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                        "client_assertion": assertion,
                    },
                    headers={"Accept": "application/json", "DPoP": self._proof("POST", url)},
                )
                fresh_nonce = response.headers.get("DPoP-Nonce")
                if response.status_code == 400 and _error(response) == "use_dpop_nonce" and fresh_nonce:
                    self._nonce = fresh_nonce
                    continue
                break
            self._raise_for_transport(response)
            if response.status_code != 200:
                raise OktaUnavailable(
                    _TOKEN_ERRORS.get(_error(response), "unauthorized"), detail=_vendor_message(response)
                )
            try:
                body = response.json()
                self._access = str(body["access_token"])
                self._scheme = "DPoP" if str(body.get("token_type", "")).lower() == "dpop" else "Bearer"
                self._expires = time.time() + float(body.get("expires_in", 3600))
            except (ValueError, KeyError, TypeError) as exc:
                raise OktaUnavailable("bad_response") from exc
            return self._scheme, self._access

    @staticmethod
    def _raise_for_transport(response: httpx.Response) -> None:
        if response.status_code == 429:
            raise OktaUnavailable("rate_limited", _retry_after(response), _vendor_message(response))
        if response.status_code >= 500:
            raise OktaUnavailable("server_error", _retry_after(response), _vendor_message(response))

    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        url = f"{self._base}{path}"
        response = None
        for _ in range(2):
            scheme, access = self._token()
            headers = {"Accept": "application/json", "Authorization": f"{scheme} {access}"}
            if scheme == "DPoP":
                headers["DPoP"] = self._proof("GET", url, access)
            response = self._send("GET", url, params=params, headers=headers)
            fresh_nonce = response.headers.get("DPoP-Nonce")
            if response.status_code == 401 and fresh_nonce and fresh_nonce != self._nonce:
                self._nonce = fresh_nonce
                continue
            break
        self._raise_for_transport(response)
        if response.status_code == 401:
            with self._lock:
                self._access = None
            raise OktaUnavailable("unauthorized", detail=_vendor_message(response))
        if response.status_code == 403:
            raise OktaUnavailable("role_missing", detail=_vendor_message(response))
        if response.status_code == 404:
            raise OktaNotFound(path)
        if response.status_code != 200:
            raise OktaUnavailable("bad_response", detail=_vendor_message(response))
        return response

    @staticmethod
    def _user(raw: dict) -> OktaUser:
        return OktaUser(id=str(raw["id"]), login=str(raw["profile"]["login"]), status=str(raw.get("status") or ""))

    def find_by_login(self, login: str) -> list[OktaUser]:
        if not login or '"' in login or "\\" in login:
            return []
        response = self._get("/api/v1/users", {"search": f'profile.login eq "{login}"', "limit": "10"})
        try:
            users = [self._user(raw) for raw in response.json()]
        except (ValueError, KeyError, TypeError) as exc:
            raise OktaUnavailable("bad_response") from exc
        return [u for u in users if u.login.lower() == login.lower()]

    def can_see_users(self) -> bool:
        response = self._get("/api/v1/users", {"limit": "1"})
        try:
            users = response.json()
        except ValueError as exc:
            raise OktaUnavailable("bad_response") from exc
        if not isinstance(users, list):
            raise OktaUnavailable("bad_response")
        return bool(users)

    def get_user(self, user_id: str) -> OktaUser:
        response = self._get(f"/api/v1/users/{quote(user_id, safe='')}")
        try:
            return self._user(response.json())
        except (ValueError, KeyError, TypeError) as exc:
            raise OktaUnavailable("bad_response") from exc

    def get_raw_user(self, user_id: str) -> dict:
        response = self._get(f"/api/v1/users/{quote(user_id, safe='')}")
        try:
            raw = response.json()
        except ValueError as exc:
            raise OktaUnavailable("bad_response") from exc
        if not isinstance(raw, dict):
            raise OktaUnavailable("bad_response")
        return raw

    def get_profile(self, user_id: str) -> OktaProfile:
        response = self._get(f"/api/v1/users/{quote(user_id, safe='')}")
        try:
            raw = response.json()
            profile = raw.get("profile")
            profile = profile if isinstance(profile, dict) else {}

            def text(key: str) -> str:
                value = profile.get(key)
                return value if isinstance(value, str) else ""

            return OktaProfile(
                id=str(raw["id"]),
                status=str(raw.get("status") or ""),
                login=text("login"),
                email=text("email"),
                title=text("title"),
                department=text("department"),
                manager_id=text("managerId"),
                manager=text("manager"),
                display_name=text("displayName") or " ".join(p for p in (text("firstName"), text("lastName")) if p),
            )
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise OktaUnavailable("bad_response") from exc

    def _paged(self, path: str, parse, overflow: str, extra: dict | None = None) -> list:
        base = {"limit": "200", **(extra or {})}
        params = dict(base)
        items: list = []
        for _ in range(_MAX_PAGES):
            response = self._get(path, params)
            try:
                items.extend(parse(raw) for raw in response.json())
            except (ValueError, KeyError, TypeError) as exc:
                raise OktaUnavailable("bad_response") from exc
            match = _NEXT_LINK.search(response.headers.get("Link", ""))
            if not match:
                return items
            target = urlparse(match.group(1))
            after = parse_qs(target.query).get("after", [""])[0]
            if not self._same_endpoint(target, path) or not after:
                raise OktaUnavailable("bad_response")
            params = {**base, "after": after}
        raise OktaUnavailable(overflow)

    def _same_endpoint(self, target, path: str) -> bool:
        return (
            target.scheme == "https"
            and target.hostname == self._host
            and target.port in (None, 443)
            and target.path == f"{self._prefix}{path}"
        )

    def users_page(self, params: dict) -> tuple[list[dict], dict | None]:
        response = self._get("/api/v1/users", params)
        try:
            rows = response.json()
        except ValueError as exc:
            raise OktaUnavailable("bad_response") from exc
        if not isinstance(rows, list) or not all(isinstance(raw, dict) for raw in rows):
            raise OktaUnavailable("bad_response")
        match = _NEXT_LINK.search(response.headers.get("Link", ""))
        if not match:
            return rows, None
        target = urlparse(match.group(1))
        query = parse_qs(target.query)
        if not self._same_endpoint(target, "/api/v1/users") or not query.get("after", [""])[0]:
            raise OktaUnavailable("bad_response")
        return rows, {key: values[0] for key, values in query.items() if values}

    def list_groups(self, user_id: str) -> list[OktaGroup]:
        return self._paged(
            f"/api/v1/users/{quote(user_id, safe='')}/groups",
            lambda raw: OktaGroup(id=str(raw["id"]), name=str(raw["profile"]["name"]), type=str(raw.get("type") or "")),
            "too_many_groups",
        )

    def list_group_members(self, group_id: str) -> list[OktaMember]:
        return self._paged(
            f"/api/v1/groups/{quote(group_id, safe='')}/users",
            lambda raw: OktaMember(
                id=str(raw["id"]),
                login=str(raw["profile"]["login"]).lower(),
                email=str(raw["profile"].get("email") or "").lower(),
                status=str(raw.get("status") or ""),
            ),
            "too_many_members",
        )

    def list_groups_by_prefix(self, prefix: str) -> list[OktaGroup]:
        if not prefix or okta_config.prefix_error(prefix):
            raise OktaUnavailable("bad_prefix")
        extra = {"search": f'profile.name sw "{prefix}"'}
        groups = self._paged(
            "/api/v1/groups",
            lambda raw: OktaGroup(id=str(raw["id"]), name=str(raw["profile"]["name"]), type=str(raw.get("type") or "")),
            "too_many_groups",
            extra,
        )
        return [g for g in groups if g.type != "BUILT_IN" and g.name.lower().startswith(prefix.lower())]

    def get_group_name(self, group_id: str) -> str:
        response = self._get(f"/api/v1/groups/{quote(group_id, safe='')}")
        try:
            return str(response.json()["profile"]["name"])
        except (ValueError, KeyError, TypeError) as exc:
            raise OktaUnavailable("bad_response") from exc
