from __future__ import annotations

import re
import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote

from scripts.dev.directory_mocks import common
from scripts.dev.directory_mocks.common import Response, json_response
from scripts.dev.directory_mocks.world import Person, World, iso, parse_time

if TYPE_CHECKING:
    from scripts.dev.directory_mocks.state import Mock

SOURCES = (
    "https://developer.okta.com/docs/api/openapi/okta-management/management/tags/user/other/listusers",
    "https://developer.okta.com/docs/reference/rl-best-practices/",
    "https://developer.okta.com/docs/reference/error-codes/",
    "https://developer.okta.com/docs/guides/implement-oauth-for-okta-serviceapp/main/",
)
PERMISSION_DENIED_CODE = "E0000006"
PERMISSION_DENIED_SUMMARY = "You do not have permission to perform the requested action"
PERMISSION_DENIED_SOURCE = "https://developer.okta.com/docs/reference/error-codes/"
RATE_LIMIT_CODE = "E0000047"
RATE_LIMIT_LIMIT = 600
MAX_LIMIT = 200
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
_CLAUSE_RE = re.compile(r'([\w.]+)\s+(eq|ne|gt|ge|lt|le|sw)\s+"([^"]*)"', re.IGNORECASE)
_STATUS = {
    "active": "ACTIVE",
    "suspended": "SUSPENDED",
    "disabled": "DEPROVISIONED",
    "soft_deleted": "DEPROVISIONED",
}


def error(status: int, code: str, summary: str, headers: dict[str, str] | None = None) -> Response:
    body = {
        "errorCode": code,
        "errorSummary": summary,
        "errorLink": code,
        "errorId": "oae" + secrets.token_hex(10),
        "errorCauses": [],
    }
    return json_response(status, body, headers)


def _status(person: Person) -> str:
    return _STATUS.get(person.status, "ACTIVE")


def render(world: World, person: Person) -> dict[str, Any]:
    manager = world.manager_of(person)
    status = _status(person)
    return {
        "id": person.okta_id,
        "status": status,
        "created": iso(person.created),
        "activated": iso(person.created),
        "statusChanged": iso(person.updated),
        "lastLogin": None,
        "lastUpdated": iso(person.updated),
        "passwordChanged": iso(person.created),
        "type": {"id": "oty1lumenlabs0000001"},
        "profile": {
            "firstName": person.first,
            "lastName": person.last,
            "displayName": person.name,
            "mobilePhone": None,
            "secondEmail": person.aliases[-1] if person.aliases else person.recovery_email,
            "login": person.email,
            "email": person.mail,
            "title": person.title,
            "department": world.unit_of(person).name,
            "division": world.division_of(person),
            "organization": world.units["root"].name,
            "manager": manager.name if manager else None,
            "managerId": manager.okta_id if manager else None,
            "employeeNumber": person.employee_id,
        },
        "credentials": {"provider": {"type": "OKTA", "name": "OKTA"}},
        "_links": {"self": {"href": f"{{base}}/api/v1/users/{person.okta_id}"}},
    }


def _limit_headers(remaining: int) -> dict[str, str]:
    return {
        "X-Rate-Limit-Limit": str(RATE_LIMIT_LIMIT),
        "X-Rate-Limit-Remaining": str(remaining),
        "X-Rate-Limit-Reset": str(int(time.time()) + 60),
    }


def _authorise(mock: Mock, headers: dict[str, str]) -> Response | None:
    flags = mock.flags["okta"]
    token = common.bearer(headers)
    if common.take_counter(flags, "token_expired"):
        mock.tokens["okta"].clear()
        token = None
    if token is None or token not in mock.tokens["okta"]:
        return error(
            401,
            "E0000011",
            "Invalid token provided",
            {
                "WWW-Authenticate": 'Bearer realm="Okta", error="invalid_token", error_description="The access token is invalid."'
            },
        )
    limit = flags.get("rate_limit")
    if limit and limit["remaining"] > 0:
        limit["remaining"] -= 1
        reset = int(time.time()) + limit["retry_after"]
        return error(
            429,
            RATE_LIMIT_CODE,
            "API call exceeded rate limit due to too many requests.",
            {
                "X-Rate-Limit-Limit": str(RATE_LIMIT_LIMIT),
                "X-Rate-Limit-Remaining": "0",
                "X-Rate-Limit-Reset": str(reset),
            },
        )
    if flags.get("bad_permission"):
        return error(403, PERMISSION_DENIED_CODE, PERMISSION_DENIED_SUMMARY)
    return None


def _token(mock: Mock, body: bytes, headers: dict[str, str], base: str) -> Response:
    def rejected(description: str) -> Response:
        return json_response(401, {"error": "invalid_client", "error_description": description})

    data = common.form(body)
    if data.get("grant_type") != "client_credentials":
        return json_response(
            400,
            {
                "error": "unsupported_grant_type",
                "error_description": "The authorization grant type is not supported by the authorization server.",
            },
        )
    if not data.get("scope"):
        return json_response(
            400,
            {
                "error": "invalid_scope",
                "error_description": "The authorization server resource does not have any configured default scopes, 'scope' must be provided.",
            },
        )
    if data.get("client_assertion_type") != ASSERTION_TYPE or not data.get("client_assertion"):
        return rejected(
            "The client_assertion_type and client_assertion are required for private_key_jwt authentication."
        )
    parsed = common.jwt_claims(data["client_assertion"])
    if parsed is None:
        return rejected("The client_assertion token is not a well-formed JWT.")
    header, claims = parsed
    if not header.get("alg", "").startswith("RS") or not header.get("kid"):
        return rejected("The client_assertion header must carry alg RS256 and a kid.")
    if not claims.get("iss") or claims.get("iss") != claims.get("sub"):
        return rejected("The client_assertion iss and sub must both be the client id.")
    if not str(claims.get("aud", "")).endswith("/oauth2/v1/token"):
        return rejected("The client_assertion aud must be the token endpoint.")
    if int(claims.get("exp", 0)) < int(time.time()):
        return rejected("The client_assertion token has expired.")
    token = secrets.token_urlsafe(48)
    mock.tokens["okta"].add(token)
    return json_response(
        200, {"token_type": "Bearer", "expires_in": 3600, "access_token": token, "scope": data["scope"]}
    )


def _matches(world: World, person: Person, clause: tuple[str, str, str]) -> bool:
    field, op, value = clause[0], clause[1].lower(), clause[2]
    rendered = render(world, person)
    if field == "lastUpdated":
        left, right = parse_time(rendered["lastUpdated"]), parse_time(value)
        if left is None or right is None:
            return False
        return {
            "gt": left > right,
            "ge": left >= right,
            "lt": left < right,
            "le": left <= right,
            "eq": left == right,
            "ne": left != right,
        }.get(op, False)
    if field.startswith("profile."):
        actual = rendered["profile"].get(field[len("profile.") :])
    else:
        actual = rendered.get(field)
    if actual is None:
        return False
    actual = str(actual)
    if op == "eq":
        return actual.lower() == value.lower()
    if op == "ne":
        return actual.lower() != value.lower()
    if op == "sw":
        return actual.lower().startswith(value.lower())
    return False


def _link(base: str, query: dict[str, str], after: str | None) -> str:
    params = {key: value for key, value in query.items() if key != "after"}
    if after:
        params["after"] = after
    rendered = "&".join(f"{key}={quote(str(value), safe='')}" for key, value in params.items())
    return f"{base}/api/v1/users?{rendered}"


def _list(mock: Mock, query: dict[str, str], base: str) -> Response:
    world = mock.world
    flags = mock.flags["okta"]
    expression = query.get("search") or query.get("filter")
    people = [p for p in world.people.values() if p.status != "hard_deleted"]
    if expression:
        clauses = _CLAUSE_RE.findall(expression)
        people = [p for p in people if all(_matches(world, p, clause) for clause in clauses)]
        if any(clause[0] == "lastUpdated" for clause in clauses):
            hidden = _late(mock, flags, query)
            people = [p for p in people if p.key not in hidden]
    else:
        people = [p for p in people if _status(p) != "DEPROVISIONED"]
        q = query.get("q")
        if q:
            people = [p for p in people if p.email.startswith(q.lower()) or p.name.lower().startswith(q.lower())]
    people.sort(key=lambda p: p.okta_id)
    after = query.get("after")
    if after:
        people = [p for p in people if p.okta_id > after]
    size = common.page_size(query.get("limit"), flags, MAX_LIMIT, default=MAX_LIMIT)
    chunk = people[:size]
    links = [f'<{_link(base, query, query.get("after"))}>; rel="self"']
    if len(people) > size:
        links.append(f'<{_link(base, query, chunk[-1].okta_id)}>; rel="next"')
    rows = [_with_base(render(world, p), base) for p in chunk]
    return json_response(200, rows, {**_limit_headers(RATE_LIMIT_LIMIT - 1), "Link": ", ".join(links)})


def _late(mock: Mock, flags: dict, query: dict[str, str]) -> set[str]:
    if query.get("after"):
        return flags.get("hidden", set())
    pending = flags.pop("late_after_seq", None)
    if pending is None:
        flags["hidden"] = set()
        return flags["hidden"]
    latest = {}
    for seq, key, _ in mock.world.changes:
        latest[key] = seq
    flags["hidden"] = {key for key, seq in latest.items() if seq > pending}
    return flags["hidden"]


def _with_base(user: dict, base: str) -> dict:
    user["_links"]["self"]["href"] = user["_links"]["self"]["href"].replace("{base}", base)
    return user


def _single(mock: Mock, ref: str, base: str) -> Response:
    person = mock.world.find(unquote(ref))
    if person is None or person.status == "hard_deleted":
        return error(404, "E0000007", f"Not found: Resource not found: {unquote(ref)} (User)")
    return json_response(200, _with_base(render(mock.world, person), base), _limit_headers(RATE_LIMIT_LIMIT - 1))


def handle(mock: Mock, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes) -> Response:
    base = headers.get("x-mock-base", "")
    if method == "POST" and path == "/oauth2/v1/token":
        return _token(mock, body, headers, base)
    denied = _authorise(mock, headers)
    if denied is not None:
        return denied
    if method != "GET":
        return error(405, "E0000022", "The endpoint does not support the provided HTTP method")
    if path == "/api/v1/users":
        return _list(mock, query, base)
    parts = path.strip("/").split("/")
    if len(parts) >= 4 and parts[:3] == ["api", "v1", "users"]:
        if len(parts) == 4:
            return _single(mock, parts[3], base)
        if len(parts) == 5 and parts[4] == "groups":
            return json_response(200, [])
    if path == "/api/v1/groups":
        return json_response(200, [])
    return error(404, "E0000007", f"Not found: Resource not found: {path} (Path)")
