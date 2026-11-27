from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlparse

logger = logging.getLogger(__name__)

URL = "url"
WEBHOOK = "webhook"
OFF = "off"
SECRET_NAME = "access_requests/webhook_secret"
REASON_MAX_CHARS = 500
NOTE_MAX_CHARS = 500
RECEIVER_ID_MAX_CHARS = 128
STATUS_URL_MAX_CHARS = 500
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (0.5, 1.5)
OPEN_STATUSES = ("pending", "opened")
SHOWN_STATUSES = ("pending", "opened", "declined")
_PLACEHOLDERS = ("package", "package_slug", "package_id", "table", "user_email", "reason")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class RequestRefused(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def destination() -> str:
    from app.instance_config import get_value
    from app.services.restricted_tables import access_requests_enabled
    from src.repositories import RequiresPostgresBackend, package_access_requests_repo

    if not access_requests_enabled():
        return OFF
    try:
        package_access_requests_repo()
    except RequiresPostgresBackend:
        return OFF
    configured = get_value("access_requests", "destination", default=OFF)
    value = configured.strip().lower() if isinstance(configured, str) else OFF
    if value == URL and url_template():
        return URL
    if value == WEBHOOK and webhook_url():
        return WEBHOOK
    return OFF


def url_template() -> str:
    from app.instance_config import get_value

    value = get_value("access_requests", "url_template", default="")
    return value.strip() if isinstance(value, str) else ""


def webhook_url() -> str:
    from app.instance_config import get_value

    value = get_value("access_requests", "webhook_url", default="")
    return value.strip() if isinstance(value, str) else ""


def template_problem(template: str) -> str | None:
    parsed = urlparse(template)
    if parsed.scheme != "https" or not parsed.netloc:
        return "The URL template must be an https address."
    if "{" in parsed.netloc:
        return "The URL template's host must not contain a placeholder."
    names = set(re.findall(r"\{([^{}]*)\}", template))
    unknown = sorted(names - set(_PLACEHOLDERS))
    if unknown:
        return f"Unknown placeholder {{{unknown[0]}}}. Use {', '.join('{' + p + '}' for p in _PLACEHOLDERS)}."
    return None


def build_url(
    template: str, *, package: str, package_slug: str, package_id: str, tables: Iterable[str], email: str, reason: str
) -> str:
    problem = template_problem(template)
    if problem:
        raise RequestRefused(409, "access_request_destination_invalid", problem)
    values = {
        "package": package,
        "package_slug": package_slug,
        "package_id": package_id,
        "table": ",".join(tables),
        "user_email": email,
        "reason": reason,
    }
    return re.sub(r"\{(\w+)\}", lambda m: quote(values[m.group(1)], safe=""), template)


def clean_text(value: Any, limit: int, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RequestRefused(422, f"{field}_invalid", f"{field} must be text.")
    text = _CONTROL.sub(" ", value).strip()
    if len(text) > limit:
        raise RequestRefused(422, f"{field}_too_long", f"{field} must be at most {limit} characters.")
    return text or None


def clean_receiver_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = _CONTROL.sub("", value).strip()
    return text[:RECEIVER_ID_MAX_CHARS] if text else None


def clean_status_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > STATUS_URL_MAX_CHARS or _CONTROL.search(text):
        return None
    try:
        parsed = urlparse(text)
        credentials = parsed.username or parsed.password
        netloc = parsed.netloc
    except ValueError:
        return None
    if parsed.scheme != "https" or not netloc or credentials or "@" in netloc:
        return None
    return text


def parse_answer(body: bytes) -> tuple[str | None, str | None]:
    try:
        data = json.loads(body.decode("utf-8")) if body else None
    except (UnicodeDecodeError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    return clean_receiver_id(data.get("request_id")), clean_status_url(data.get("status_url"))


def restricted_table_ids(table_ids: Iterable[str], user: Any, passthrough: set[str]) -> dict[str, dict]:
    from app.services.restricted_tables import table_access

    found = {}
    for tid in dict.fromkeys(table_ids):
        access = table_access(tid, user, passthrough)
        if access is not None:
            found[tid] = access
    return found


def counts_as_open(row: dict, mode: str) -> bool:
    if row["status"] not in OPEN_STATUSES:
        return False
    return row.get("destination") != URL or mode == URL


def open_requests(package_id: str, user_id: str) -> list[dict]:
    from src.repositories import package_access_requests_repo

    mode = destination()
    return [
        row for row in package_access_requests_repo().list_for_reader(package_id, user_id) if counts_as_open(row, mode)
    ]


def uncovered_tables(rows: list[dict], tables: list[str]) -> list[str]:
    covered = {t for row in rows for t in (row["tables"] or [])}
    return [t for t in tables if t not in covered]


def form_url(row: dict, package: dict, email: str) -> str | None:
    if row.get("destination") != URL or row.get("status") != "opened" or destination() != URL:
        return None
    try:
        return build_url(
            url_template(),
            package=package["name"],
            package_slug=package["slug"],
            package_id=package["id"],
            tables=list(row["tables"] or []),
            email=email,
            reason=row.get("reason") or "",
        )
    except RequestRefused:
        return None


def _audit(user_id: str, action: str, resource: str, params: dict) -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=user_id, action=action, resource=resource, params=params)


def _deliver(request: dict, payload: dict, user_id: str) -> tuple[bool, str | None, str | None]:
    from app.chat.webhook_delivery import post_signed_for_answer
    from src.repositories import system_secrets_repo

    url = webhook_url()
    secret = system_secrets_repo().get(SECRET_NAME)
    if not url or not secret:
        _audit(user_id, "package_access_request.deliver", request["id"], {"attempt": 0, "outcome": "not_configured"})
        return False, None, None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        outcome = "error"
        try:
            status, body = post_signed_for_answer(url, secret, payload)
            outcome = f"http_{status}"
            if 200 <= status < 300:
                receiver_id, status_url = parse_answer(body)
                _audit(
                    user_id, "package_access_request.deliver", request["id"], {"attempt": attempt, "outcome": outcome}
                )
                return True, receiver_id, status_url
        except ValueError:
            outcome = "refused"
        except Exception as exc:
            logger.warning("access request delivery attempt %s failed", attempt, exc_info=True)
            outcome = type(exc).__name__
        _audit(user_id, "package_access_request.deliver", request["id"], {"attempt": attempt, "outcome": outcome})
        if outcome == "refused":
            break
        if attempt < MAX_ATTEMPTS:
            time.sleep(BACKOFF_SECONDS[attempt - 1])
    return False, None, None


def create_request(
    *, user: dict, package: dict, tables: list[str], reason: str | None
) -> tuple[list[dict], bool, str | None]:
    from src.repositories import package_access_requests_repo

    mode = destination()
    if mode == OFF:
        raise RequestRefused(409, "access_requests_off", "Requesting access is not set up on this instance.")
    repo = package_access_requests_repo()
    open_rows = open_requests(package["id"], user["id"])
    email = str(user.get("email") or "")
    if tables:
        covering = [r for r in open_rows if set(r["tables"] or []) & set(tables)]
        missing = uncovered_tables(open_rows, tables)
    else:
        covering = [r for r in open_rows if not (r["tables"] or [])]
        missing = [] if covering else None
    if missing is not None and not missing:
        return covering, False, next((f for f in (form_url(r, package, email) for r in covering) if f), None)
    new_tables = missing or []
    if mode == URL:
        link = build_url(
            url_template(),
            package=package["name"],
            package_slug=package["slug"],
            package_id=package["id"],
            tables=new_tables,
            email=email,
            reason=reason or "",
        )
        row = repo.create(
            package_id=package["id"],
            requested_by=user["id"],
            tables=new_tables,
            reason=reason,
            destination=URL,
            status="opened",
        )
        return [row, *covering], True, link
    row = repo.create(
        package_id=package["id"],
        requested_by=user["id"],
        tables=new_tables,
        reason=reason,
        destination=WEBHOOK,
        status="pending",
    )
    payload = {
        "package_id": package["id"],
        "tables": new_tables,
        "user": email,
        "reason": reason or "",
        "requested_at": datetime.now(timezone.utc).isoformat(),
    }
    delivered, receiver_id, status_url = _deliver(row, payload, user["id"])
    if not delivered:
        repo.update(row["id"], status="failed")
        raise RequestRefused(
            502,
            "access_request_delivery_failed",
            "The request could not be delivered. Try again in a few minutes.",
        )
    row = repo.update(row["id"], receiver_request_id=receiver_id, status_url=status_url) or row
    return [row, *covering], True, None


def decide(*, receiver_request_id: str, decision: str, note: str | None) -> dict:
    from src.repositories import package_access_requests_repo

    repo = package_access_requests_repo()
    row = repo.get_by_receiver_id(receiver_request_id)
    if row is None:
        raise RequestRefused(404, "access_request_not_found", "No access request has that request_id.")
    closed = repo.close(row["id"], status=decision, note=note)
    if closed is None:
        raise RequestRefused(409, "access_request_closed", "That access request is already closed.")
    return closed


def reader_request_states(package: dict, user: dict, access_by_table: dict[str, Any]) -> dict[str, dict]:
    from app.services.restricted_tables import access_requests_enabled
    from src.repositories import package_access_requests_repo

    if not access_requests_enabled():
        return {}
    repo = package_access_requests_repo()
    rows = repo.list_for_reader(package["id"], user["id"])
    mode = destination()
    shown: dict[str, dict] = {}
    for row in rows:
        if row["status"] not in SHOWN_STATUSES:
            continue
        tables = list(row["tables"] or [])
        if not tables or all(t in access_by_table and access_by_table[t] is None for t in tables):
            repo.clear(row["id"])
            continue
        if row["status"] == "opened" and not counts_as_open(row, mode):
            continue
        for tid in tables:
            if tid in access_by_table and tid not in shown:
                shown[tid] = row
    return shown


def latest_package_request(user: Any, slug: str) -> dict | None:
    from src.repositories import data_packages_repo, package_access_requests_repo

    if not isinstance(user, dict) or not user.get("id") or destination() == OFF:
        return None
    package = data_packages_repo().get_by_slug(slug)
    if not package:
        return None
    for row in package_access_requests_repo().list_for_reader(package["id"], user["id"]):
        if (
            not (row["tables"] or [])
            and row["status"] in SHOWN_STATUSES
            and (row["status"] != "opened" or counts_as_open(row, destination()))
        ):
            return public_request(row, form_url(row, package, str(user.get("email") or "")))
    return None


def public_request(row: dict, form: str | None = None) -> dict:
    def stamp(value: Any) -> str | None:
        return value.isoformat() if hasattr(value, "isoformat") else value

    return {
        "id": row["id"],
        "status": row["status"],
        "destination": row["destination"],
        "tables": list(row["tables"] or []),
        "requested_at": stamp(row["requested_at"]),
        "decided_at": stamp(row.get("decided_at")),
        "receiver_request_id": row.get("receiver_request_id"),
        "status_url": clean_status_url(row.get("status_url")),
        "decision_note": row.get("decision_note") if row["status"] == "declined" else None,
        "form_url": form,
    }


def package_card(user: Any, conn: Any, *, package_slug: str, table_ids: list[str]) -> dict:
    from app.services.restricted_tables import (
        _package_url,
        _visible_package_ids,
        access_requests_enabled,
        passthrough_table_ids,
        reader_packages_of_tables,
        table_access,
    )
    from app.services.package_overview import named_package_tables
    from src.repositories import data_packages_repo, table_registry_repo

    if not access_requests_enabled():
        raise RequestRefused(404, "access_requests_off", "Requesting access is not set up on this instance.")
    repo = data_packages_repo()
    slug = package_slug.strip()
    if not slug and table_ids:
        found = reader_packages_of_tables(user, table_ids, conn)
        slug = next((p["slug"] for plist in found.values() for p in plist), "")
    package = repo.get_by_slug(slug) if slug else None
    if not package or package["id"] not in _visible_package_ids(user, conn):
        raise RequestRefused(404, "data_package_not_found", "No data package like that is shared with you.")
    rows = named_package_tables(package["id"])
    full = {r["id"]: table_registry_repo().get(r["id"]) or {} for r in rows}
    passthrough = passthrough_table_ids(f for f in full.values() if f.get("id"))
    wanted = set(table_ids)
    restricted = []
    access_by_table: dict[str, Any] = {}
    for r in rows:
        access = table_access(r["id"], user, passthrough)
        access_by_table[r["id"]] = access
        if access is not None and (not wanted or r["id"] in wanted):
            restricted.append((r, access))
    mode = destination()
    states: dict[str, dict] = {}
    user_id = user.get("id") if isinstance(user, dict) else None
    if user_id and mode != OFF:
        states = reader_request_states(package, user, access_by_table)
    tables = [
        {
            "id": r["id"],
            "name": r.get("display_name") or r["name"],
            "state": access["state"],
            "request": (
                public_request(states[r["id"]], form_url(states[r["id"]], package, str(user.get("email") or "")))
                if r["id"] in states
                else None
            ),
        }
        for r, access in restricted
    ]
    if not tables:
        kind = "nothing_restricted"
    elif mode == OFF or not user_id:
        kind = "link_only"
    elif all(t["request"] and t["request"]["status"] != "declined" for t in tables):
        kind = "requested"
    else:
        kind = "request_access"
    return {
        "kind": kind,
        "destination": mode,
        "package": {"slug": package["slug"], "name": package["name"], "url": _package_url(package["slug"])},
        "tables": tables,
    }
