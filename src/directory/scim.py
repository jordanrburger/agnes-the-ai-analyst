from __future__ import annotations

import re
import time
import uuid
from datetime import UTC, datetime
from collections.abc import Callable
from typing import Any

from src.directory.sources.hr import HrRow

USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
ENTERPRISE_SCHEMA = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
CONFIG_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"
SCHEMA_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Schema"
RESOURCE_TYPE_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:ResourceType"
MEDIA_TYPE = "application/scim+json"
SCOPE_PREFIX = "directory-scim:"
MAX_COUNT = 200
DEFAULT_RATE_LIMIT = 600
TEXT_MAX = 400
ENTERPRISE_LOWER = ENTERPRISE_SCHEMA.lower()
ENTERPRISE_FIELDS = ("employeenumber", "department", "division", "organization", "manager", "costcenter")


class ScimError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str | None = None, retry_after: int | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.scim_type = scim_type
        self.retry_after = retry_after


def error_body(error: ScimError) -> dict[str, Any]:
    body: dict[str, Any] = {"schemas": [ERROR_SCHEMA], "status": str(error.status), "detail": error.detail}
    if error.scim_type:
        body["scimType"] = error.scim_type
    return body


def _text(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ScimError(400, f"{name} must be a string.", "invalidValue")
    cleaned = value.strip()
    if len(cleaned) > TEXT_MAX:
        raise ScimError(400, f"{name} is longer than {TEXT_MAX} characters.", "invalidValue")
    return cleaned or None


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    raise ScimError(400, "active must be true or false.", "invalidValue")


def _manager(value: Any) -> dict[str, Any] | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return {"value": _text(value, "manager")}
    if isinstance(value, dict):
        held = _text(value.get("value"), "manager.value")
        if held is None:
            return None
        out: dict[str, Any] = {"value": held}
        if isinstance(value.get("displayName"), str):
            out["displayName"] = value["displayName"][:TEXT_MAX]
        return out
    raise ScimError(400, "manager must be an object with a value, or the manager's id.", "invalidValue")


def _emails(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ScimError(400, "emails must be a list.", "invalidValue")
    out = []
    for item in value[:10]:
        if isinstance(item, str):
            item = {"value": item}
        if not isinstance(item, dict):
            raise ScimError(400, "emails must hold objects with a value.", "invalidValue")
        address = _text(item.get("value"), "emails.value")
        if address:
            out.append(
                {
                    "value": address,
                    "type": _text(item.get("type"), "emails.type") or "work",
                    "primary": item.get("primary") is True or str(item.get("primary")).lower() == "true",
                }
            )
    return out


def _name(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ScimError(400, "name must be an object.", "invalidValue")
    return {k: _text(value.get(k), f"name.{k}") for k in ("givenName", "familyName", "formatted") if value.get(k)}


def _enterprise(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ScimError(400, "The enterprise extension must be an object.", "invalidValue")
    lowered = {str(k).lower(): v for k, v in value.items()}
    out: dict[str, Any] = {}
    for field in ("employeeNumber", "department", "division", "organization", "costCenter"):
        if lowered.get(field.lower()) not in (None, ""):
            out[field] = _text(
                str(lowered[field.lower()]) if not isinstance(lowered[field.lower()], str) else lowered[field.lower()],
                field,
            )
    if "manager" in lowered:
        manager = _manager(lowered["manager"])
        out["manager"] = manager
    return out


def normalise(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ScimError(400, "The body must be a JSON object.", "invalidSyntax")
    lowered = {str(k).lower(): v for k, v in body.items()}
    raw: dict[str, Any] = {}
    user_name = _text(lowered.get("username"), "userName")
    if not user_name:
        raise ScimError(400, "userName is required.", "invalidValue")
    raw["userName"] = user_name
    if lowered.get("externalid") is not None:
        raw["externalId"] = _text(str(lowered["externalid"]), "externalId")
    raw["active"] = _flag(lowered["active"]) if "active" in lowered else True
    raw["displayName"] = _text(lowered.get("displayname"), "displayName")
    raw["title"] = _text(lowered.get("title"), "title")
    raw["name"] = _name(lowered.get("name"))
    raw["emails"] = _emails(lowered.get("emails"))
    enterprise = _enterprise(lowered.get(ENTERPRISE_LOWER))
    for field in ENTERPRISE_FIELDS:
        if field in lowered and field not in {k.lower() for k in enterprise}:
            enterprise.update(_enterprise({field: lowered[field]}))
    raw["enterprise"] = enterprise
    return raw


_PATH_RE = re.compile(r"^(?P<attr>[^\[\]]+?)(?:\[(?P<filter>[^\]]*)\])?(?:\.(?P<sub>[A-Za-z]+))?$")


def _split_path(path: str) -> tuple[str, str | None, str | None]:
    text = path.strip()
    if len(text) > 200:
        raise ScimError(400, "The path is too long.", "invalidPath")
    prefix = ""
    if text.lower().startswith(ENTERPRISE_LOWER + ":"):
        prefix = "enterprise."
        text = text[len(ENTERPRISE_LOWER) + 1 :]
    elif text.lower().startswith(USER_SCHEMA.lower() + ":"):
        text = text[len(USER_SCHEMA) + 1 :]
    match = _PATH_RE.match(text)
    if match is None or text.count("[") != text.count("]"):
        raise ScimError(400, f"The path {path!r} is not valid.", "invalidPath")
    return (
        prefix + match.group("attr").strip().lower(),
        match.group("filter"),
        (match.group("sub") or "").lower() or None,
    )


def _set_attribute(raw: dict[str, Any], path: str, value: Any, *, remove: bool, add: bool = False) -> None:
    attr, selector, sub = _split_path(path)
    if attr.startswith("enterprise."):
        field = attr[len("enterprise.") :]
    elif attr in ENTERPRISE_FIELDS:
        field = attr
    else:
        field = None
    if field is not None:
        if field == "manager" and sub == "value" and not remove:
            value = {"value": value}
        elif field == "manager" and sub == "value":
            raw["enterprise"].pop("manager", None)
            return
        elif field == "manager" and sub:
            return
        names = {"employeenumber": "employeeNumber", "costcenter": "costCenter"}
        key = names.get(field, field)
        if field not in ENTERPRISE_FIELDS:
            return
        if remove or value in (None, ""):
            raw["enterprise"].pop(key, None)
        else:
            raw["enterprise"].update(_enterprise({key: value}))
        return
    if attr == "username":
        if remove:
            raise ScimError(400, "userName cannot be removed.", "mutability")
        raw["userName"] = _text(value, "userName")
    elif attr == "externalid":
        raw["externalId"] = None if remove else _text(str(value), "externalId")
    elif attr == "active":
        raw["active"] = False if remove else _flag(value)
    elif attr in ("displayname", "title"):
        raw["displayName" if attr == "displayname" else "title"] = None if remove else _text(value, attr)
    elif attr == "name":
        if sub:
            name_key = {"givenname": "givenName", "familyname": "familyName", "formatted": "formatted"}.get(sub)
            if name_key:
                if remove or not value:
                    raw["name"].pop(name_key, None)
                else:
                    raw["name"][name_key] = _text(value, f"name.{sub}")
        else:
            raw["name"] = {} if remove else _name(value)
    elif attr == "emails":
        _set_emails(raw, selector, sub, value, remove=remove, add=add)


_EMAIL_SELECTOR = re.compile(r'^\s*(?P<key>type|value)\s+eq\s+"(?P<wanted>[^"]*)"\s*$', re.IGNORECASE)


def _email_matcher(selector: str | None, sub: str | None, path_text: str) -> Callable[[dict[str, Any]], bool] | None:
    if selector is None:
        return (lambda e: e["type"].lower() == "work") if sub == "value" else None
    found = _EMAIL_SELECTOR.match(selector)
    if found is None:
        raise ScimError(400, f"The filter in {path_text!r} is not supported; use type eq or value eq.", "invalidPath")
    key, wanted = found.group("key").lower(), found.group("wanted").lower()
    return lambda e: str(e[key]).strip().lower() == wanted


def _set_emails(
    raw: dict[str, Any], selector: str | None, sub: str | None, value: Any, *, remove: bool, add: bool = False
) -> None:
    matches = _email_matcher(selector, sub, f"emails[{selector}]")
    entries = raw["emails"]
    if matches is None:
        if remove:
            raw["emails"] = []
        elif add:
            held = {e["value"].lower() for e in entries}
            fresh = [
                e for e in _emails(value if isinstance(value, list) else [value]) if e["value"].lower() not in held
            ]
            if any(e["primary"] for e in fresh):
                for e in entries:
                    e["primary"] = False
            raw["emails"] = entries + fresh
        else:
            raw["emails"] = _emails(value if isinstance(value, list) else [value])
        return
    if remove:
        raw["emails"] = [e for e in entries if not matches(e)]
        return
    if sub:
        if sub not in ("value", "type", "primary"):
            raise ScimError(400, f"emails.{sub} cannot be set.", "invalidPath")
        hit = [e for e in entries if matches(e)]
        if sub == "primary":
            makes_primary = _flag(value)
            if makes_primary and hit:
                for e in entries:
                    e["primary"] = False
                hit[0]["primary"] = True
            elif not makes_primary:
                for e in hit:
                    e["primary"] = False
        elif sub == "type":
            for e in hit:
                e["type"] = _text(value, "emails.type") or "work"
        elif hit:
            address = _text(value, "emails.value")
            if address is None:
                raw["emails"] = [e for e in entries if not matches(e)]
            else:
                for e in hit:
                    e["value"] = address
        else:
            address = _text(value, "emails.value")
            chosen = _EMAIL_SELECTOR.match(selector) if selector else None
            kind = chosen.group("wanted").lower() if chosen and chosen.group("key").lower() == "type" else "work"
            if address:
                entries.append({"value": address, "type": kind, "primary": kind == "work"})
        return
    incoming = _emails(value if isinstance(value, list) else [value])
    kept = [e for e in entries if not matches(e)]
    if any(e["primary"] for e in incoming):
        for e in kept:
            e["primary"] = False
    raw["emails"] = kept + incoming


def apply_patch(raw: dict[str, Any], body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or not isinstance(body.get("Operations"), list) or not body["Operations"]:
        raise ScimError(400, "A PATCH body needs an Operations list.", "invalidSyntax")
    held = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in raw.items()}
    held["enterprise"] = dict(raw.get("enterprise") or {})
    held["name"] = dict(raw.get("name") or {})
    for operation in body["Operations"]:
        if not isinstance(operation, dict):
            raise ScimError(400, "Each operation must be an object.", "invalidSyntax")
        op = str(operation.get("op", "")).lower()
        if op not in ("add", "replace", "remove"):
            raise ScimError(400, f"The operation {operation.get('op')!r} is not supported.", "invalidSyntax")
        path = operation.get("path")
        value = operation.get("value")
        if path:
            if op == "remove" and value is None:
                _set_attribute(held, str(path), None, remove=True)
            else:
                _set_attribute(held, str(path), value, remove=False, add=op == "add")
            continue
        if not isinstance(value, dict):
            raise ScimError(400, "An operation without a path needs an object value.", "noTarget")
        for key, item in value.items():
            if key.lower() == ENTERPRISE_LOWER and isinstance(item, dict):
                for inner, inner_value in item.items():
                    _set_attribute(held, f"{ENTERPRISE_SCHEMA}:{inner}", inner_value, remove=False)
            else:
                _set_attribute(held, str(key), item, remove=False, add=op == "add")
    return held


FILTER_MAX = 500
_CLAUSE = re.compile(r'[ \t]*(?P<attr>[A-Za-z]+)[ \t]+eq[ \t]+"(?P<value>(?:[^"\\]|\\.)*)"[ \t]*', re.IGNORECASE)
_AND = re.compile(r"and[ \t]+", re.IGNORECASE)


def _unsupported(expression: str) -> ScimError:
    return ScimError(
        400, f"The filter {expression[:100]!r} is not supported; use userName eq or externalId eq.", "invalidFilter"
    )


def parse_filter(expression: str | None) -> dict[str, str]:
    if not expression:
        return {}
    if len(expression) > FILTER_MAX:
        raise ScimError(400, f"The filter is longer than {FILTER_MAX} characters.", "invalidFilter")
    text = expression.strip()
    clauses: dict[str, str] = {}
    position = 0
    while True:
        match = _CLAUSE.match(text, position)
        if match is None:
            raise _unsupported(expression)
        attr = match.group("attr").lower()
        if attr not in ("username", "externalid", "id"):
            raise ScimError(400, f"Filtering on {match.group('attr')!r} is not supported.", "invalidFilter")
        clauses[attr] = match.group("value").replace('\\"', '"').replace("\\\\", "\\")
        position = match.end()
        if position >= len(text):
            return clauses
        joined = _AND.match(text, position)
        if joined is None:
            raise _unsupported(expression)
        position = joined.end()


def primary_email(raw: dict[str, Any]) -> str | None:
    emails = raw.get("emails") or []
    for kind in (lambda e: e["primary"], lambda e: e["type"].lower() == "work", lambda e: True):
        for item in emails:
            if kind(item):
                return item["value"].strip().lower()
    user_name = raw.get("userName") or ""
    return user_name.strip().lower() if "@" in user_name else None


def display_name(raw: dict[str, Any]) -> str | None:
    if raw.get("displayName"):
        return raw["displayName"]
    name = raw.get("name") or {}
    return name.get("formatted") or " ".join(p for p in (name.get("givenName"), name.get("familyName")) if p) or None


def to_row(scim_id: str, raw: dict[str, Any]) -> HrRow:
    enterprise = raw.get("enterprise") or {}
    manager = (enterprise.get("manager") or {}).get("value")
    present = {"name", "manager_email"}
    if raw.get("title"):
        present.add("title")
    department = enterprise.get("department")
    if department:
        present.add("unit")
    external = {"scim_id": scim_id}
    if enterprise.get("employeeNumber"):
        external["employee_id"] = enterprise["employeeNumber"]
    return HrRow(
        key=scim_id,
        email=primary_email(raw),
        name=display_name(raw),
        title=raw.get("title"),
        unit_path=(department,) if department else None,
        manager_ids={"scim_id": manager} if manager else {},
        employee_id=enterprise.get("employeeNumber"),
        status="active" if raw.get("active", True) else "terminated",
        end_date=None if raw.get("active", True) else datetime.now(UTC).date(),
        external_ids=external,
        present=frozenset(present),
    )


def resource(row: dict[str, Any], base: str) -> dict[str, Any]:
    raw = row["raw"]
    enterprise = raw.get("enterprise") or {}
    out: dict[str, Any] = {
        "schemas": [USER_SCHEMA, *([ENTERPRISE_SCHEMA] if enterprise else [])],
        "id": str(row["scim_id"]),
        "userName": raw["userName"],
        "active": bool(raw.get("active", True)),
    }
    if raw.get("externalId"):
        out["externalId"] = raw["externalId"]
    if raw.get("displayName"):
        out["displayName"] = raw["displayName"]
    if raw.get("name"):
        out["name"] = raw["name"]
    if raw.get("title"):
        out["title"] = raw["title"]
    if raw.get("emails"):
        out["emails"] = raw["emails"]
    if enterprise:
        ext = dict(enterprise)
        manager = ext.get("manager")
        if manager:
            ext["manager"] = {**manager, "$ref": f"{base}/Users/{manager['value']}"}
        else:
            ext.pop("manager", None)
        out[ENTERPRISE_SCHEMA] = ext
    out["meta"] = {
        "resourceType": "User",
        "created": row["created_at"].isoformat(),
        "lastModified": row["updated_at"].isoformat(),
        "location": f"{base}/Users/{row['scim_id']}",
        "version": f'W/"{row["meta_version"]}"',
    }
    return out


def list_response(resources: list[dict[str, Any]], total: int, start: int) -> dict[str, Any]:
    return {
        "schemas": [LIST_SCHEMA],
        "totalResults": int(total),
        "startIndex": int(start),
        "itemsPerPage": len(resources),
        "Resources": resources,
    }


def paging(start_index: str | None, count: str | None) -> tuple[int, int]:
    try:
        start = max(int(start_index), 1) if start_index else 1
        size = int(count) if count else 100
    except ValueError as exc:
        raise ScimError(400, "startIndex and count must be whole numbers.", "invalidValue") from exc
    return start, max(0, min(size, MAX_COUNT))


def _attribute(name: str, kind: str = "string", **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "type": kind,
        "multiValued": False,
        "required": False,
        "caseExact": False,
        "mutability": "readWrite",
        "returned": "default",
        "uniqueness": "none",
        **extra,
    }


def service_provider_config(base: str) -> dict[str, Any]:
    return {
        "schemas": [CONFIG_SCHEMA],
        "documentationUri": "https://www.rfc-editor.org/rfc/rfc7644",
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_COUNT},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "Bearer token",
                "description": "A bearer token issued for this source in Admin > Directory.",
                "specUri": "https://www.rfc-editor.org/rfc/rfc6750",
                "primary": True,
            }
        ],
        "meta": {"resourceType": "ServiceProviderConfig", "location": f"{base}/ServiceProviderConfig"},
    }


def schemas(base: str) -> list[dict[str, Any]]:
    user = {
        "schemas": [SCHEMA_SCHEMA],
        "id": USER_SCHEMA,
        "name": "User",
        "description": "A person provisioned into the Agnes directory.",
        "attributes": [
            _attribute("userName", required=True, uniqueness="server"),
            _attribute("externalId", caseExact=True),
            _attribute("displayName"),
            _attribute("title"),
            _attribute("active", "boolean"),
            _attribute(
                "name",
                "complex",
                subAttributes=[_attribute("givenName"), _attribute("familyName"), _attribute("formatted")],
            ),
            _attribute(
                "emails",
                "complex",
                multiValued=True,
                subAttributes=[_attribute("value"), _attribute("type"), _attribute("primary", "boolean")],
            ),
        ],
        "meta": {"resourceType": "Schema", "location": f"{base}/Schemas/{USER_SCHEMA}"},
    }
    enterprise = {
        "schemas": [SCHEMA_SCHEMA],
        "id": ENTERPRISE_SCHEMA,
        "name": "EnterpriseUser",
        "description": "Employee number, department and manager.",
        "attributes": [
            _attribute("employeeNumber"),
            _attribute("department"),
            _attribute("division"),
            _attribute("organization"),
            _attribute(
                "manager",
                "complex",
                subAttributes=[_attribute("value"), _attribute("$ref", "reference"), _attribute("displayName")],
            ),
        ],
        "meta": {"resourceType": "Schema", "location": f"{base}/Schemas/{ENTERPRISE_SCHEMA}"},
    }
    return [user, enterprise]


def resource_types(base: str) -> list[dict[str, Any]]:
    return [
        {
            "schemas": [RESOURCE_TYPE_SCHEMA],
            "id": "User",
            "name": "User",
            "endpoint": "/Users",
            "description": "A person",
            "schema": USER_SCHEMA,
            "schemaExtensions": [{"schema": ENTERPRISE_SCHEMA, "required": False}],
            "meta": {"resourceType": "ResourceType", "location": f"{base}/ResourceTypes/User"},
        }
    ]


PRE_AUTH_LIMIT = 600


def charge(bucket: str, limit: int, now: float | None = None) -> None:
    from app.coordination import coordination

    moment = now if now is not None else time.time()
    window = int(moment // 60)
    used = coordination().incr(f"directory-scim-rate:{bucket}:{window}", ttl_s=120)
    if used > limit:
        raise ScimError(429, "Too many requests; slow down.", None, retry_after=max(int(60 - moment % 60), 1))


def reset_limits() -> None:
    from app.coordination import reset_coordination_for_tests

    reset_coordination_for_tests()


def new_id() -> str:
    return str(uuid.uuid4())
