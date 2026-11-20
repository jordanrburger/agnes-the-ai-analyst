from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote

from scripts.dev.directory_mocks import common
from scripts.dev.directory_mocks.common import Response, json_response
from scripts.dev.directory_mocks.world import Person, World

if TYPE_CHECKING:
    from scripts.dev.directory_mocks.state import Mock

SOURCES = (
    "https://learn.microsoft.com/en-us/graph/api/user-delta?view=graph-rest-1.0",
    "https://learn.microsoft.com/en-us/graph/delta-query-users",
    "https://learn.microsoft.com/en-us/graph/throttling",
    "https://learn.microsoft.com/en-us/graph/errors",
    "https://learn.microsoft.com/en-us/graph/delta-query-overview",
)
CHANGE_ATTRIBUTES = {
    "title": ("jobTitle",),
    "status": ("accountEnabled",),
    "email": ("userPrincipalName", "proxyAddresses", "mail"),
    "manager": ("manager",),
    "unit": ("department",),
    "mail": ("mail",),
    "upn": ("userPrincipalName", "proxyAddresses"),
}
DELTA_PATH = "/v1.0/users/delta"
DEFAULT_FIELDS = (
    "id",
    "displayName",
    "givenName",
    "surname",
    "mail",
    "userPrincipalName",
    "jobTitle",
    "officeLocation",
    "mobilePhone",
    "businessPhones",
    "preferredLanguage",
)
SELECT_ONLY_FIELDS = (
    "employeeId",
    "department",
    "accountEnabled",
    "proxyAddresses",
    "otherMails",
    "employeeHireDate",
    "companyName",
)
_TOKEN_RE = re.compile(r"^/(?P<tenant>[^/]+)/oauth2/v2\.0/token$")
_FILTER_RE = re.compile(r"(userPrincipalName|mail)\s+eq\s+'((?:[^']|'')*)'", re.IGNORECASE)
_EXPAND_RE = re.compile(r"^manager(?:\(\$select=([^)]*)\))?$")


def error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> Response:
    inner = {
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        "request-id": common.request_id(),
        "client-request-id": common.request_id(),
    }
    return json_response(status, {"error": {"code": code, "message": message, "innerError": inner}}, headers)


def visible(person: Person) -> bool:
    return person.status not in ("soft_deleted", "hard_deleted")


def render(world: World, person: Person, select: list[str] | None = None) -> dict[str, Any]:
    manager = world.manager_of(person)
    values: dict[str, Any] = {
        "id": person.entra_id,
        "displayName": person.name,
        "givenName": person.first,
        "surname": person.last,
        "mail": person.mail,
        "userPrincipalName": person.email,
        "jobTitle": person.title,
        "officeLocation": None,
        "mobilePhone": None,
        "businessPhones": [],
        "preferredLanguage": None,
        "employeeId": person.employee_id,
        "department": world.unit_of(person).name,
        "accountEnabled": person.status != "disabled",
        "proxyAddresses": [f"SMTP:{person.mail}"]
        + [f"smtp:{alias}" for alias in person.aliases]
        + [f"smtp:{person.alias_email}"],
        "otherMails": [],
        "employeeHireDate": f"{person.hire_date}T00:00:00Z",
        "companyName": world.units["root"].name,
    }
    names = DEFAULT_FIELDS if not select else ("id", *[s for s in select if s in values and s != "id"])
    out = {name: values[name] for name in names}
    if select and "manager" in select:
        out["manager@delta"] = [{"@odata.type": "#microsoft.graph.user", "id": manager.entra_id}] if manager else []
    return out


def render_change(world: World, person: Person, select: list[str], fields: set[str] | None) -> dict[str, Any] | None:
    full = render(world, person, select)
    if fields is None:
        return full
    attributes = {a for f in fields for a in CHANGE_ATTRIBUTES.get(f, ())}
    wanted = {"id"} | {a for a in attributes if a in full or (a == "manager" and "manager@delta" in full)}
    item = {k: v for k, v in full.items() if k in wanted or (k == "manager@delta" and "manager" in attributes)}
    return item if len(item) > 1 else None


def _authorise(mock: Mock, headers: dict[str, str]) -> Response | None:
    flags = mock.flags["entra"]
    token = common.bearer(headers)
    if common.take_counter(flags, "token_expired"):
        mock.tokens["entra"].clear()
        token = None
    if token is None or token not in mock.tokens["entra"]:
        return error(401, "InvalidAuthenticationToken", "Access token has expired or is not yet valid.")
    limit = flags.get("rate_limit")
    if limit and limit["remaining"] > 0:
        limit["remaining"] -= 1
        return error(429, "TooManyRequests", "Too many requests", {"Retry-After": str(limit["retry_after"])})
    if flags.get("bad_permission"):
        return error(403, "Authorization_RequestDenied", "Insufficient privileges to complete the operation.")
    return None


def _token(mock: Mock, body: bytes) -> Response:
    data = common.form(body)
    if data.get("grant_type") != "client_credentials":
        return json_response(
            400,
            {
                "error": "unsupported_grant_type",
                "error_description": "AADSTS70003: The app requested an unsupported grant type.",
                "error_codes": [70003],
            },
        )
    for field in ("client_id", "client_secret", "scope"):
        if not data.get(field):
            return json_response(
                400,
                {
                    "error": "invalid_request",
                    "error_description": f"AADSTS900144: The request body must contain the following parameter: '{field}'.",
                    "error_codes": [900144],
                },
            )
    token = secrets.token_urlsafe(48)
    mock.tokens["entra"].add(token)
    return json_response(
        200, {"token_type": "Bearer", "expires_in": 3599, "ext_expires_in": 3599, "access_token": token}
    )


def _page_response(
    base: str, entries: list[dict], offset: int, size: int, snapshot: int, seq: int, select: str | None
) -> Response:
    chunk = entries[offset : offset + size]
    body: dict[str, Any] = {"@odata.context": f"{base}/v1.0/$metadata#users", "value": chunk}
    if offset + size < len(entries):
        token = common.encode_token({"snap": snapshot, "o": offset + size, "s": seq, "sel": select})
        body["@odata.nextLink"] = f"{base}{DELTA_PATH}?$skiptoken={quote(token)}"
    else:
        token = common.encode_token({"s": seq, "sel": select})
        body["@odata.deltaLink"] = f"{base}{DELTA_PATH}?$deltatoken={quote(token)}"
    return json_response(200, body)


def _changes(world: World, since: int, select: list[str]) -> list[dict]:
    latest: dict[str, tuple[int, str]] = {}
    touched: dict[str, set[str] | None] = {}
    for seq, key, kind in world.changes:
        if seq > since:
            latest[key] = (seq, kind)
            fields = world.change_fields.get(seq)
            if kind != "update" or fields is None or touched.get(key, set()) is None:
                touched[key] = None
            else:
                touched[key] = touched.get(key, set()) | fields
    entries = []
    for key, (_, kind) in sorted(latest.items(), key=lambda item: item[1][0]):
        person = world.people[key]
        if kind == "soft":
            entries.append({"id": person.entra_id, "@removed": {"reason": "changed"}})
        elif kind == "hard":
            entries.append({"id": person.entra_id, "@removed": {"reason": "deleted"}})
        else:
            item = render_change(world, person, select, touched[key])
            if item is not None:
                entries.append(item)
    return entries


def _delta(mock: Mock, query: dict[str, str], base: str) -> Response:
    world = mock.world
    flags = mock.flags["entra"]
    size = common.page_size(None, flags, 500)
    skip = query.get("$skiptoken")
    if skip:
        state = common.decode_token(unquote(skip))
        snapshot = mock.served.get(f"snap:{state.get('snap')}") if state else None
        if state is None or snapshot is None:
            return error(400, "Request_BadRequest", "Invalid skip token.")
        return _page_response(
            base, snapshot, int(state["o"]), size, int(state["snap"]), int(state["s"]), state.get("sel")
        )
    raw = query.get("$deltatoken")
    select_raw = query.get("$select")
    since = 0
    if raw:
        if raw == "latest":
            return _page_response(base, [], 0, size, 0, world.seq, select_raw)
        state = common.decode_token(unquote(raw))
        if state is None or "s" not in state:
            return error(400, "Request_BadRequest", "Invalid delta token.")
        if common.take_counter(flags, "delta_expired"):
            return error(
                410,
                "syncStateNotFound",
                "The sync state generation is not found. Reinitialize sync.",
                {"Location": f"{base}{DELTA_PATH}"},
            )
        since = int(state["s"])
        select_raw = state.get("sel")
    select = common.parse_select(select_raw)
    seq = world.seq
    if raw:
        entries = _changes(world, since, select)
        if flags.pop("replay", None) and mock.served.get("last_batch"):
            entries = list(mock.served["last_batch"]) + entries
        if entries:
            mock.served["last_batch"] = entries
    else:
        entries = [
            render(world, p, select) for p in sorted(world.people.values(), key=lambda p: p.entra_id) if visible(p)
        ]
    number = mock.served.get("snap_counter", 0) + 1
    mock.served["snap_counter"] = number
    mock.served[f"snap:{number}"] = entries
    return _page_response(base, entries, 0, size, number, seq, select_raw)


def _lookup(world: World, ref: str) -> Person | None:
    person = world.find(unquote(ref))
    return person if person is not None and visible(person) else None


def _not_found(ref: str) -> Response:
    return error(
        404,
        "Request_ResourceNotFound",
        f"Resource '{ref}' does not exist or one of its queried reference-property objects are not present.",
    )


def _list(mock: Mock, query: dict[str, str], base: str) -> Response:
    world = mock.world
    people = sorted((p for p in world.people.values() if visible(p)), key=lambda p: p.entra_id)
    clause = query.get("$filter")
    if clause:
        wanted = {m.group(2).replace("''", "'").lower() for m in _FILTER_RE.finditer(clause)}
        people = [p for p in people if p.email.lower() in wanted or p.mail.lower() in wanted]
    select = common.parse_select(query.get("$select"))
    flags = mock.flags["entra"]
    size = common.page_size(query.get("$top"), flags, 999)
    state = common.decode_token(unquote(query["$skiptoken"])) if query.get("$skiptoken") else None
    offset = int(state["o"]) if state else 0
    chunk = people[offset : offset + size]
    body: dict[str, Any] = {
        "@odata.context": f"{base}/v1.0/$metadata#users",
        "value": [render(world, p, select) for p in chunk],
    }
    if offset + size < len(people):
        token = common.encode_token({"o": offset + size})
        extra = f"&$select={quote(query['$select'])}" if query.get("$select") else ""
        body["@odata.nextLink"] = f"{base}/v1.0/users?$skiptoken={quote(token)}{extra}"
    return json_response(200, body)


def _single(mock: Mock, ref: str, query: dict[str, str]) -> Response:
    world = mock.world
    person = _lookup(world, ref)
    if person is None:
        return _not_found(unquote(ref))
    select = common.parse_select(query.get("$select"))
    body = render(world, person, select)
    expand = _EXPAND_RE.match(query.get("$expand", ""))
    if expand:
        manager = world.manager_of(person)
        if manager is None:
            body["manager"] = None
        else:
            inner = common.parse_select(expand.group(1)) or list(DEFAULT_FIELDS)
            card = render(world, manager, inner)
            card["@odata.type"] = "#microsoft.graph.user"
            body["manager"] = card
    return json_response(200, body)


def handle(mock: Mock, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes) -> Response:
    base = headers.get("x-mock-base", "")
    token_route = _TOKEN_RE.match(path)
    if token_route and method == "POST":
        return _token(mock, body)
    denied = _authorise(mock, headers)
    if denied is not None:
        return denied
    if method != "GET":
        return error(405, "Request_BadRequest", "Method not allowed.")
    if path == DELTA_PATH:
        return _delta(mock, query, base)
    if path == "/v1.0/users":
        return _list(mock, query, base)
    parts = path.strip("/").split("/")
    if len(parts) >= 3 and parts[:2] == ["v1.0", "users"]:
        ref = parts[2]
        if len(parts) == 3:
            return _single(mock, ref, query)
        if len(parts) == 4 and parts[3] == "manager":
            person = _lookup(mock.world, ref)
            manager = mock.world.manager_of(person) if person else None
            if person is None or manager is None:
                return _not_found("manager")
            card = render(mock.world, manager)
            card["@odata.type"] = "#microsoft.graph.user"
            return json_response(200, card)
        if len(parts) == 5 and parts[3] == "transitiveMemberOf":
            return json_response(200, {"value": []})
    return error(404, "Request_ResourceNotFound", "Resource not found for the segment.")
