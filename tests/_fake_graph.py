from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx

TENANT_ID = "11111111-2222-3333-4444-555555555555"
CLIENT_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


@dataclass
class FakeGraph:
    tenant_id: str = TENANT_ID
    client_id: str = CLIENT_ID
    client_secret: str = "s3cr3t-value"
    permissions_granted: bool = True
    page_size: int = 999
    fail_with: int | None = None
    token_error: dict | None = None
    malformed_groups: bool = False
    refuse_expand: bool = False
    users: dict[str, dict] = field(default_factory=dict)
    groups: dict[str, list[dict]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    tokens: set[str] = field(default_factory=set)
    queries: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    def add_user(self, object_id: str, upn: str, *, mail: str | None = None, enabled: bool = True) -> None:
        self.users[object_id] = {
            "id": object_id,
            "userPrincipalName": upn,
            "mail": upn if mail is None else mail,
            "accountEnabled": enabled,
        }

    def set_groups(self, object_id: str, groups: list[tuple[str, str, str]]) -> None:
        self.groups[object_id] = [
            {"@odata.type": "#microsoft.graph.group", "id": gid, "mail": mail, "displayName": name}
            for gid, mail, name in groups
        ]

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.host}{request.url.path}")
        if request.url.scheme != "https":
            return httpx.Response(599, json={"error": "plain_http"})
        if self.fail_with is not None:
            return httpx.Response(self.fail_with, json={"error": {"code": "ServiceUnavailable"}})
        if request.url.host == "login.microsoftonline.com":
            return self._token(request)
        if request.url.host != "graph.microsoft.com":
            return httpx.Response(599, json={"error": "wrong_host"})
        return self._api(request)

    def _token(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != f"/{self.tenant_id}/oauth2/v2.0/token":
            return httpx.Response(400, json={"error": "invalid_request", "error_codes": [90002]})
        form = parse_qs(request.content.decode())
        if self.token_error is not None:
            return httpx.Response(401, json=self.token_error)
        if form.get("client_id") != [self.client_id] or form.get("client_secret") != [self.client_secret]:
            return httpx.Response(401, json={"error": "invalid_client", "error_codes": [7000215]})
        if form.get("grant_type") != ["client_credentials"] or form.get("scope") != [
            "https://graph.microsoft.com/.default"
        ]:
            return httpx.Response(400, json={"error": "invalid_request"})
        token = secrets.token_urlsafe(16)
        self.tokens.add(token)
        return httpx.Response(200, json={"access_token": token, "token_type": "Bearer", "expires_in": 3600})

    def _api(self, request: httpx.Request) -> httpx.Response:
        self.queries.append((request.url.path, dict(request.url.params)))
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or auth.removeprefix("Bearer ") not in self.tokens:
            return httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken"}})
        if not self.permissions_granted or (self.refuse_expand and "$expand" in request.url.params):
            return httpx.Response(403, json={"error": {"code": "Authorization_RequestDenied"}})
        parts = request.url.path.removeprefix("/v1.0/").split("/")
        if parts == ["users"]:
            return self._find_users(request)
        if len(parts) == 2 and parts[0] == "users":
            user = self.users.get(parts[1])
            return (
                httpx.Response(200, json=user)
                if user
                else httpx.Response(404, json={"error": {"code": "Request_ResourceNotFound"}})
            )
        if len(parts) == 4 and parts[0] == "users" and parts[2:] == ["transitiveMemberOf", "microsoft.graph.group"]:
            if parts[1] not in self.users:
                return httpx.Response(404, json={"error": {"code": "Request_ResourceNotFound"}})
            return self._groups_page(request, parts[1])
        return httpx.Response(404, json={"error": {"code": "unknown_path"}})

    def _find_users(self, request: httpx.Request) -> httpx.Response:
        flt = request.url.params.get("$filter", "")
        wanted = flt.split("'")[1].replace("''", "'").lower() if "'" in flt else ""
        hits = [
            u
            for u in self.users.values()
            if wanted and wanted in (u["userPrincipalName"].lower(), (u.get("mail") or "").lower())
        ]
        return httpx.Response(200, json={"value": hits})

    def _groups_page(self, request: httpx.Request, object_id: str) -> httpx.Response:
        if self.malformed_groups:
            return httpx.Response(200, json={"value": [None]})
        rows = self.groups.get(object_id, [])
        skip = int(request.url.params.get("$skiptoken", "0") or 0)
        page = rows[skip : skip + self.page_size]
        body: dict = {"value": page}
        if skip + self.page_size < len(rows):
            body["@odata.nextLink"] = (
                f"https://graph.microsoft.com/v1.0/users/{object_id}/transitiveMemberOf/microsoft.graph.group"
                f"?$skiptoken={skip + self.page_size}"
            )
        return httpx.Response(200, json=body)
