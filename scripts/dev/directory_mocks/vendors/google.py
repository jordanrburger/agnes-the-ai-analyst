from __future__ import annotations

import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from scripts.dev.directory_mocks import common
from scripts.dev.directory_mocks.common import Response, json_response
from scripts.dev.directory_mocks.world import GOOGLE_CUSTOMER_ID, Person, World, iso

if TYPE_CHECKING:
    from scripts.dev.directory_mocks.state import Mock

SOURCES = (
    "https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/list",
    "https://developers.google.com/workspace/admin/directory/v1/limits",
    "https://developers.google.com/workspace/admin/directory/v1/guides/troubleshoot-error-codes",
    "https://developers.google.com/workspace/admin/directory/v1/guides/authorizing",
)
PERMISSION_DENIED_REASON = "forbidden"
PERMISSION_DENIED_MESSAGE = "Not Authorized to access this resource/api"
PERMISSION_DENIED_SOURCE = "https://developers.google.com/workspace/admin/directory/v1/guides/troubleshoot-error-codes"
INVALID_PAGE_TOKEN_REASON = "invalid"
PAGE_TOKEN_TTL_SECONDS = 3 * 24 * 3600
MAX_RESULTS = 500
JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"
DIRECTORY_SCOPE_PREFIX = "https://www.googleapis.com/auth/admin.directory."
_RATE_VARIANTS = {
    "default": (403, "usageLimits", "userRateLimitExceeded", "User Rate Limit Exceeded"),
    "quota": (403, "usageLimits", "quotaExceeded", "Quota exceeded"),
    "429": (429, "global", "rateLimitExceeded", "Rate Limit Exceeded"),
}


def error(
    status: int, reason: str, message: str, domain: str = "global", headers: dict[str, str] | None = None
) -> Response:
    body = {
        "error": {
            "code": status,
            "message": message,
            "errors": [{"message": message, "domain": domain, "reason": reason}],
        }
    }
    return json_response(status, body, headers)


def render(world: World, person: Person, flags: dict) -> dict[str, Any]:
    manager = world.manager_of(person)
    organization = {
        "title": person.title,
        "primary": True,
        "type": "work",
        "department": world.unit_of(person).name,
        "costCenter": world.division_of(person),
    }
    user: dict[str, Any] = {
        "kind": "admin#directory#user",
        "id": person.google_id,
        "etag": f'"{person.google_id[:8]}-{int(person.updated.timestamp() * 1000)}"',
        "primaryEmail": person.email,
        "name": {"givenName": person.first, "familyName": person.last, "fullName": person.name},
        "isAdmin": False,
        "suspended": person.status in ("disabled",),
        "archived": person.status == "soft_deleted",
        "orgUnitPath": world.org_unit_path(person),
        "organizations": [organization],
        "externalIds": [{"type": "organization", "value": person.employee_id}],
        "aliases": list(person.aliases) + ([person.mail_override] if person.mail_override else []),
        "nonEditableAliases": [person.alias_email],
        "customerId": GOOGLE_CUSTOMER_ID,
        "creationTime": iso(person.created),
        "lastLoginTime": "1970-01-01T00:00:00.000Z",
    }
    if person.status == "disabled":
        user["suspensionReason"] = "ADMIN"
    if person.status == "hard_deleted" and person.deleted_at is not None:
        user["deletionTime"] = iso(person.deleted_at)
    if manager is not None:
        value = manager.alias_email if flags.get("manager_by_alias") else manager.email
        user["relations"] = [{"type": "manager", "value": value}]
    return user


def _authorise(mock: Mock, headers: dict[str, str]) -> Response | None:
    flags = mock.flags["google"]
    token = common.bearer(headers)
    if common.take_counter(flags, "token_expired"):
        mock.tokens["google"].clear()
        token = None
    if token is None or token not in mock.tokens["google"]:
        return error(
            401,
            "authError",
            "Invalid Credentials",
            headers={"WWW-Authenticate": 'Bearer realm="https://accounts.google.com/"'},
        )
    limit = flags.get("rate_limit")
    if limit and limit["remaining"] > 0:
        limit["remaining"] -= 1
        status, domain, reason, message = _RATE_VARIANTS.get(limit["variant"], _RATE_VARIANTS["default"])
        return error(status, reason, message, domain)
    bad = flags.get("bad_permission")
    if bad:
        return error(403, PERMISSION_DENIED_REASON, PERMISSION_DENIED_MESSAGE)
    return None


def _token(mock: Mock, body: bytes) -> Response:
    data = common.form(body)
    flags = mock.flags["google"]
    if data.get("grant_type") != JWT_BEARER:
        return json_response(
            400,
            {
                "error": "unsupported_grant_type",
                "error_description": "Invalid grant_type: " + data.get("grant_type", ""),
            },
        )
    parsed = common.jwt_claims(data.get("assertion", ""))
    if parsed is None:
        return json_response(
            400,
            {
                "error": "invalid_grant",
                "error_description": "Invalid JWT: Token must be a short-lived token (60 minutes) and in a reasonable timeframe.",
            },
        )
    _, claims = parsed
    scope = str(claims.get("scope", ""))
    if not claims.get("iss") or not claims.get("sub") or not scope.startswith(DIRECTORY_SCOPE_PREFIX):
        return json_response(
            400,
            {
                "error": "invalid_grant",
                "error_description": "Invalid JWT: iss, sub and an admin.directory scope are required.",
            },
        )
    bad = flags.get("bad_permission")
    if bad and bad.get("stage") == "token":
        return json_response(
            400,
            {
                "error": "unauthorized_client",
                "error_description": "Client is unauthorized to retrieve access tokens using this method, or client not authorized for any of the scopes requested.",
            },
        )
    token = secrets.token_urlsafe(48)
    mock.tokens["google"].add(token)
    return json_response(200, {"access_token": token, "expires_in": 3599, "token_type": "Bearer"})


def _not_found() -> Response:
    return error(404, "notFound", "Resource Not Found: userKey")


def _list(mock: Mock, query: dict[str, str]) -> Response:
    world = mock.world
    flags = mock.flags["google"]
    if not query.get("customer") and not query.get("domain"):
        return error(400, "badRequest", "Bad Request")
    show_deleted = query.get("showDeleted", "").lower() == "true"
    if show_deleted:
        people = [p for p in world.people.values() if p.status == "hard_deleted"]
    else:
        people = [p for p in world.people.values() if p.status != "hard_deleted"]
    people.sort(key=lambda p: p.email)
    offset = 0
    token = query.get("pageToken")
    if token:
        state = common.decode_token(token)
        expired = common.take_counter(flags, "delta_expired")
        if state is None or expired or time.time() - float(state.get("t", 0)) > PAGE_TOKEN_TTL_SECONDS:
            return error(400, INVALID_PAGE_TOKEN_REASON, "Invalid Input: pageToken")
        offset = int(state["o"])
    size = common.page_size(query.get("maxResults"), flags, MAX_RESULTS)
    chunk = people[offset : offset + size]
    body: dict[str, Any] = {
        "kind": "admin#directory#users",
        "etag": f'"users-{world.seq}"',
        "users": [render(world, p, flags) for p in chunk],
    }
    if offset + size < len(people):
        body["nextPageToken"] = common.encode_token({"o": offset + size, "t": time.time()})
    return json_response(200, body)


def _single(mock: Mock, key: str, query: dict[str, str]) -> Response:
    person = mock.world.find(unquote(key))
    if person is None or person.status == "hard_deleted":
        return _not_found()
    user = render(mock.world, person, mock.flags["google"])
    return json_response(200, common.apply_fields_mask(user, query.get("fields")))


def handle(mock: Mock, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes) -> Response:
    if method == "POST" and path in ("/token", "/o/oauth2/token"):
        return _token(mock, body)
    denied = _authorise(mock, headers)
    if denied is not None:
        return denied
    if method != "GET":
        return error(405, "badRequest", "Method not allowed")
    if path == "/admin/directory/v1/users":
        return _list(mock, query)
    prefix = "/admin/directory/v1/users/"
    if path.startswith(prefix) and "/" not in path[len(prefix) :]:
        return _single(mock, path[len(prefix) :], query)
    if path == "/admin/directory/v1/groups":
        return json_response(200, {"kind": "admin#directory#groups", "groups": []})
    return error(404, "notFound", "Not Found")
