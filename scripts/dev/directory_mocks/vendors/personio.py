from __future__ import annotations

import base64
import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from scripts.dev.directory_mocks import common
from scripts.dev.directory_mocks.common import Response
from scripts.dev.directory_mocks.world import Person, World, iso, parse_time

if TYPE_CHECKING:
    from scripts.dev.directory_mocks.state import Mock

SOURCES = (
    "https://developer.personio.de/reference/post_v2-auth-token",
    "https://developer.personio.de/reference/get_v2-persons",
    "https://developer.personio.de/reference/get_v2-persons-person-id-employments",
    "https://developer.personio.de/reference/listorgunits",
    "https://developer.personio.de/reference/authentication",
)
PROBLEM = "application/problem+json"
PERSONS_LIMIT = 50
ORG_UNITS_LIMIT = 100
TOKEN_TTL = 86400
CLOSED_STATUSES = ("disabled", "soft_deleted", "hard_deleted")


def problem(status: int, title: str, detail: str, headers: dict[str, str] | None = None) -> Response:
    body = {
        "personio_trace_id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "errors": [
            {"title": title, "detail": detail, "type": f"https://developer.personio.de/errors/{status}", "_meta": {}}
        ],
    }
    return common.json_response(status, body, headers, content_type=PROBLEM)


def end_date_of(world: World, person: Person) -> str | None:
    if person.hr_end_date:
        return person.hr_end_date
    return world.today() if person.status in CLOSED_STATUSES else None


def employment_status(world: World, person: Person) -> str:
    end_date = end_date_of(world, person)
    if end_date and end_date <= world.today():
        return "INACTIVE"
    if world.hr_future(person):
        return "ONBOARDING"
    if person.leave:
        return "LEAVE"
    return "ACTIVE"


def render_person(world: World, person: Person) -> dict[str, Any]:
    return {
        "id": person.personio_id,
        "first_name": person.first,
        "last_name": person.last,
        "email": person.mail,
        "status": "INACTIVE" if employment_status(world, person) == "INACTIVE" else "ACTIVE",
        "created_at": iso(person.created),
        "updated_at": iso(person.updated),
    }


def render_employment(world: World, person: Person) -> dict[str, Any]:
    manager = world.manager_of(person)
    end_date = end_date_of(world, person)
    supervisor = None
    if manager is not None:
        supervisor = {"id": manager.employment_id if person.supervisor_by_employment else manager.personio_id}
    return {
        "id": person.employment_id,
        "person": {"id": person.personio_id},
        "status": employment_status(world, person),
        "type": "INTERNAL",
        "start_date": person.hire_date,
        "termination_date": end_date,
        "last_working_day": end_date,
        "supervisor": supervisor,
        "position": {"title": person.title},
        "org_units": [{"type": "department", "id": person.unit, "name": world.units[person.unit].name}],
        "updated_at": iso(person.updated),
    }


def render_unit(world: World, unit_id: str, chain: bool) -> dict[str, Any]:
    unit = world.units[unit_id]
    parent = unit.parent if unit.parent and unit.parent != "root" else None
    out: dict[str, Any] = {"id": unit.id, "name": unit.name, "type": "department", "parent_id": parent}
    if chain:
        out["parent_chain"] = [{"id": u.id, "name": u.name} for u in world.unit_path(unit_id)[:-1]]
    return out


def _find_person(world: World, ref: str) -> Person | None:
    for person in world.hr_workers():
        if person.personio_id == ref and person.status != "hard_deleted":
            return person
    return None


def _cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode().rstrip("=")


def _offset(cursor: str | None) -> int:
    if not cursor:
        return 0
    data = common.decode_token(cursor)
    return int(data["o"]) if data and isinstance(data.get("o"), int) else 0


def _paged(rows: list[dict], query: dict[str, str], base: str, path: str, flags: dict, maximum: int) -> Response:
    size = common.page_size(query.get("limit"), flags, maximum, default=maximum)
    start = _offset(query.get("cursor"))
    chunk = rows[start : start + size]
    meta: dict[str, Any] = {"links": {}}
    if start + size < len(rows):
        params = {k: v for k, v in query.items() if k != "cursor"}
        params["cursor"] = _cursor(start + size)
        rendered = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items())
        meta["links"]["next"] = {"href": f"{base}{path}?{rendered}"}
    return common.json_response(200, {"_data": chunk, "_meta": meta})


def _authorise(mock: Mock, headers: dict[str, str]) -> Response | None:
    flags = mock.flags["personio"]
    token = common.bearer(headers)
    if common.take_counter(flags, "token_expired"):
        mock.tokens["personio"].clear()
        token = None
    if token is None or token not in mock.tokens["personio"]:
        return problem(401, "Unauthorized", "The access token is missing, invalid or expired.")
    limit = flags.get("rate_limit")
    if limit and limit["remaining"] > 0:
        limit["remaining"] -= 1
        return problem(429, "Too Many Requests", "Rate limit exceeded. Retry after a short while.")
    if flags.get("bad_permission"):
        return problem(403, "Forbidden", "The client credentials lack the required scope: personio:persons:read.")
    return None


def _token(mock: Mock, body: bytes, headers: dict[str, str]) -> Response:
    data = common.form(body)
    if data.get("grant_type") != "client_credentials":
        return problem(400, "Bad Request", "grant_type must be client_credentials.")
    if not data.get("client_id") or not data.get("client_secret"):
        return problem(401, "Unauthorized", "client_id and client_secret are required.")
    if (
        mock.flags["personio"].get("bad_permission")
        and mock.flags["personio"]["bad_permission"].get("stage") == "token"
    ):
        return problem(401, "Unauthorized", "The client credentials are invalid.")
    token = secrets.token_urlsafe(48)
    mock.tokens["personio"].add(token)
    return common.json_response(
        200,
        {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": TOKEN_TTL,
            "scope": "personio:persons:read personio:org-units:read personio:webhooks:read personio:webhooks:write",
        },
    )


def _persons(mock: Mock, query: dict[str, str], base: str) -> Response:
    world = mock.world
    people = [p for p in world.hr_workers() if p.status != "hard_deleted"]
    if query.get("id"):
        wanted = set(query["id"].split(","))
        people = [p for p in people if p.personio_id in wanted]
    if query.get("email"):
        people = [p for p in people if p.mail.lower() == query["email"].lower()]
    if query.get("status"):
        people = [p for p in people if render_person(world, p)["status"] == query["status"].upper()]
    for name, newer in (("updated_at.gt", True), ("updated_at.lt", False)):
        stamp = parse_time(query[name]) if query.get(name) else None
        if stamp is not None:
            people = [p for p in people if (p.updated > stamp if newer else p.updated < stamp)]
    people.sort(key=lambda p: p.personio_id)
    return _paged(
        [render_person(world, p) for p in people], query, base, "/v2/persons", mock.flags["personio"], PERSONS_LIMIT
    )


def _employments(mock: Mock, person: Person, query: dict[str, str], base: str, single: str | None) -> Response:
    rows = [render_employment(mock.world, person)]
    stamp = parse_time(query["updated_at.gt"]) if query.get("updated_at.gt") else None
    employment_changed = getattr(person, "employment_updated", None) or person.updated
    if stamp is not None and not employment_changed > stamp:
        rows = []
    if single is not None:
        if single != person.employment_id:
            return problem(404, "Not Found", "Employment not found")
        return common.json_response(200, {"_data": rows[0]})
    return _paged(
        rows, query, base, f"/v2/persons/{person.personio_id}/employments", mock.flags["personio"], PERSONS_LIMIT
    )


def _org_units(mock: Mock, query: dict[str, str], base: str) -> Response:
    if mock.flags["personio"].get("org_units_off"):
        return problem(412, "Precondition Failed", "Org units are not enabled for this company.")
    world = mock.world
    kind = query.get("type", "department")
    if kind != "department":
        return _paged([], query, base, "/v2/org-units", mock.flags["personio"], ORG_UNITS_LIMIT)
    chain = query.get("include_parent_chain", "").lower() == "true"
    rows = [render_unit(world, unit_id, chain) for unit_id in sorted(world.units) if unit_id != "root"]
    return _paged(rows, query, base, "/v2/org-units", mock.flags["personio"], ORG_UNITS_LIMIT)


def handle(mock: Mock, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes) -> Response:
    base = headers.get("x-mock-base", "")
    if method == "POST" and path == "/v2/auth/token":
        return _token(mock, body, headers)
    denied = _authorise(mock, headers)
    if denied is not None:
        return denied
    parts = path.strip("/").split("/")
    if parts[:2] == ["v2", "webhooks"]:
        return mock.webhooks.handle(method, parts[2:], query, body)
    if method != "GET":
        return problem(405, "Method Not Allowed", f"{method} is not supported on {path}.")
    if parts == ["v2", "persons"]:
        return _persons(mock, query, base)
    if len(parts) >= 3 and parts[:2] == ["v2", "persons"]:
        person = _find_person(mock.world, parts[2])
        if person is None:
            return problem(404, "Not Found", "Person not found")
        if len(parts) == 3:
            return common.json_response(200, {"_data": render_person(mock.world, person)})
        if len(parts) >= 4 and parts[3] == "employments":
            return _employments(mock, person, query, base, parts[4] if len(parts) > 4 else None)
    if parts == ["v2", "org-units"]:
        return _org_units(mock, query, base)
    return problem(404, "Not Found", f"No route for {path}.")
