from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx
import jwt
from jwt.algorithms import ECAlgorithm, RSAAlgorithm


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _ec_thumbprint(jwk: dict) -> str:
    members = {"crv": jwk["crv"], "kty": jwk["kty"], "x": jwk["x"], "y": jwk["y"]}
    return _b64(hashlib.sha256(json.dumps(members, separators=(",", ":"), sort_keys=True).encode()).digest())


@dataclass
class FakeOkta:
    domain: str = "acme.okta.com"
    client_id: str = "0oaCLIENT"
    public_jwk: dict | None = None
    granted_scopes: set[str] = field(default_factory=lambda: {"okta.users.read", "okta.groups.read"})
    has_admin_role: bool = True
    sees_users: bool = True
    dpop_required: bool = True
    page_size: int = 200
    rate_limited: bool = False
    fail_with: int | None = None
    nonce: str = "nonce-1"
    users: dict[str, dict] = field(default_factory=dict)
    groups: dict[str, list[dict]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    tokens: dict[str, str | None] = field(default_factory=dict)
    token_scopes: dict[str, set[str]] = field(default_factory=dict)
    group_names: dict[str, str] = field(default_factory=dict)
    group_members: dict[str, list[str]] = field(default_factory=dict)
    forbidden_groups: set[str] = field(default_factory=set)
    failing_groups: set[str] = field(default_factory=set)
    hide_group_names: bool = False
    forbid_listing: bool = False
    forbid_user_listing: bool = False

    def add_user(self, okta_id: str, login: str, status: str = "ACTIVE") -> None:
        self.users[okta_id] = {"id": okta_id, "status": status, "profile": {"login": login, "email": login}}

    def set_groups(self, okta_id: str, groups: list[tuple[str, str, str]]) -> None:
        self.groups[okta_id] = [{"id": gid, "type": gtype, "profile": {"name": name}} for gid, name, gtype in groups]

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        if request.url.host != self.domain or request.url.scheme != "https":
            return httpx.Response(599, json={"error": "wrong_host"})
        if self.fail_with is not None:
            return httpx.Response(self.fail_with, json={"errorCode": "E0000009"})
        if self.rate_limited:
            return httpx.Response(429, json={"errorCode": "E0000047"})
        if request.url.path == "/oauth2/v1/token":
            return self._token(request)
        return self._api(request)

    def _proof(self, proof: str, method: str, url: str, access_token: str | None) -> str | httpx.Response:
        try:
            header = jwt.get_unverified_header(proof)
            key = ECAlgorithm.from_jwk(json.dumps(header["jwk"]))
            claims = jwt.decode(proof, key, algorithms=["ES256"])
        except (jwt.PyJWTError, KeyError, ValueError, TypeError):
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        well_formed = (
            header.get("typ") == "dpop+jwt"
            and claims.get("htm") == method
            and claims.get("htu") == url
            and abs(time.time() - claims.get("iat", 0)) < 300
            and bool(claims.get("jti"))
        )
        if not well_formed:
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        if claims.get("nonce") != self.nonce:
            return httpx.Response(400, json={"error": "use_dpop_nonce"}, headers={"DPoP-Nonce": self.nonce})
        if access_token is not None and claims.get("ath") != _b64(hashlib.sha256(access_token.encode()).digest()):
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        return _ec_thumbprint(header["jwk"])

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        token_url = f"https://{self.domain}/oauth2/v1/token"
        if "client_assertion" in str(request.url) or form.get("grant_type") != "client_credentials":
            return httpx.Response(400, json={"error": "invalid_request"})
        if form.get("client_assertion_type") != "urn:ietf:params:oauth:client-assertion-type:jwt-bearer":
            return httpx.Response(400, json={"error": "invalid_request"})
        try:
            key = RSAAlgorithm.from_jwk(json.dumps(self.public_jwk))
            claims = jwt.decode(form["client_assertion"], key, algorithms=["RS256"], audience=token_url)
        except (jwt.PyJWTError, KeyError, ValueError, TypeError):
            return httpx.Response(401, json={"error": "invalid_client"})
        lifetime = claims.get("exp", 0) - claims.get("iat", 0)
        if claims.get("iss") != self.client_id or claims.get("sub") != self.client_id or not 0 < lifetime <= 3600:
            return httpx.Response(401, json={"error": "invalid_client"})
        requested = set(form.get("scope", "").split())
        if not requested or not requested <= self.granted_scopes:
            return httpx.Response(400, json={"error": "invalid_scope"})
        proof = request.headers.get("DPoP")
        if self.dpop_required and not proof:
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        jkt = None
        if proof:
            checked = self._proof(proof, "POST", token_url, None)
            if isinstance(checked, httpx.Response):
                return checked
            jkt = checked
        token = uuid.uuid4().hex
        self.tokens[token] = jkt
        self.token_scopes[token] = requested
        return httpx.Response(
            200,
            json={"access_token": token, "token_type": "DPoP" if jkt else "Bearer", "expires_in": 3600},
        )

    def _api(self, request: httpx.Request) -> httpx.Response:
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if token not in self.tokens:
            return httpx.Response(401, json={"errorCode": "E0000011"})
        jkt = self.tokens[token]
        if jkt is None and scheme != "Bearer":
            return httpx.Response(401, json={"errorCode": "E0000011"})
        if jkt is not None:
            url = str(request.url.copy_with(query=None))
            checked = self._proof(request.headers.get("DPoP", ""), request.method, url, token)
            if isinstance(checked, httpx.Response):
                return httpx.Response(401, json=checked.json(), headers=dict(checked.headers))
            if scheme != "DPoP" or checked != jkt:
                return httpx.Response(401, json={"errorCode": "E0000011"})
        path = request.url.path
        parts = path.strip("/").split("/")
        if parts[:3] == ["api", "v1", "groups"]:
            return self._groups_api(request, token, parts)
        if not self.has_admin_role:
            return httpx.Response(403, json={"errorCode": "E0000006"})
        if path == "/api/v1/users":
            if self.forbid_user_listing:
                return httpx.Response(403, json={"errorCode": "E0000006"})
            if not self.sees_users:
                return httpx.Response(200, json=[])
            params = request.url.params
            expression = params.get("search") or params.get("filter") or ""
            if not expression:
                limit = int(params.get("limit", "200"))
                return httpx.Response(200, json=list(self.users.values())[:limit])
            if params.get("search", "").startswith('lastUpdated gt "'):
                return httpx.Response(200, json=list(self.users.values()))
            prefix, suffix = 'profile.login eq "', '"'
            if not (expression.startswith(prefix) and expression.endswith(suffix)):
                return httpx.Response(400, json={"errorCode": "E0000031"})
            login = expression[len(prefix) : -len(suffix)]
            if params.get("search"):
                return httpx.Response(
                    200, json=[u for u in self.users.values() if u["profile"]["login"].lower() == login.lower()]
                )
            return httpx.Response(200, json=[u for u in self.users.values() if u["profile"]["login"] == login])
        if not self.sees_users:
            return httpx.Response(404, json={"errorCode": "E0000007"})
        if len(parts) == 5 and parts[:3] == ["api", "v1", "users"] and parts[4] == "groups":
            if parts[3] not in self.users:
                return httpx.Response(404, json={"errorCode": "E0000007"})
            every = self.groups.get(parts[3], [])
            start = int(request.url.params.get("after", "0"))
            page = every[start : start + self.page_size]
            headers = {}
            if start + self.page_size < len(every):
                next_url = f"https://{self.domain}{path}?after={start + self.page_size}&limit={self.page_size}"
                headers["Link"] = f'<{next_url}>; rel="next"'
            return httpx.Response(200, json=page, headers=headers)
        if len(parts) == 4 and parts[:3] == ["api", "v1", "users"]:
            user = self.users.get(parts[3])
            return httpx.Response(200, json=user) if user else httpx.Response(404, json={"errorCode": "E0000007"})
        return httpx.Response(404, json={"errorCode": "E0000007"})

    def _groups_api(self, request: httpx.Request, token: str, parts: list[str]) -> httpx.Response:
        forbidden = httpx.Response(403, json={"errorCode": "E0000006"})
        if not self.has_admin_role or "okta.groups.read" not in self.token_scopes.get(token, set()):
            return forbidden
        if len(parts) not in (3, 4, 5):
            return forbidden
        if len(parts) == 3:
            return self._list_groups(request, forbidden)
        group_id = parts[3]
        if group_id in self.forbidden_groups:
            return forbidden
        if group_id in self.failing_groups:
            return httpx.Response(503, json={"errorCode": "E0000009"})
        if group_id not in self.group_names:
            return httpx.Response(404, json={"errorCode": "E0000007"})
        if len(parts) == 4:
            if self.hide_group_names:
                return forbidden
            return httpx.Response(200, json={"id": group_id, "profile": {"name": self.group_names[group_id]}})
        every = [self.users[uid] for uid in self.group_members.get(group_id, [])]
        start = int(request.url.params.get("after", "0"))
        page = every[start : start + self.page_size]
        headers = {}
        if start + self.page_size < len(every):
            next_url = f"https://{self.domain}{request.url.path}?after={start + self.page_size}&limit={self.page_size}"
            headers["Link"] = f'<{next_url}>; rel="next"'
        return httpx.Response(200, json=page, headers=headers)

    def _list_groups(self, request: httpx.Request, forbidden: httpx.Response) -> httpx.Response:
        if self.forbid_listing:
            return forbidden
        expression = request.url.params.get("search", "")
        prefix = expression.removeprefix('profile.name sw "').removesuffix('"') if expression else ""
        every = [
            {"id": gid, "type": "OKTA_GROUP", "profile": {"name": name}}
            for gid, name in self.group_names.items()
            if name.startswith(prefix)
        ]
        start = int(request.url.params.get("after", "0"))
        page = every[start : start + self.page_size]
        headers = {}
        if start + self.page_size < len(every):
            query = f"after={start + self.page_size}&limit={self.page_size}"
            if expression:
                query += "&search=" + httpx.QueryParams({"s": expression}).get("s", "").replace(" ", "%20")
            headers["Link"] = f'<https://{self.domain}{request.url.path}?{query}>; rel="next"'
        return httpx.Response(200, json=page, headers=headers)
