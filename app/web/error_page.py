from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from typing import Any

from app.instance_config import with_brand

log = logging.getLogger(__name__)

ERROR_COPY: dict[int, tuple[str, str, str]] = {
    400: (
        "That link isn’t valid",
        "Part of the address is malformed. Check it, or start again from the Library.",
        "gone",
    ),
    401: ("You need to sign in", "Sign in to continue where you left off.", "locked"),
    403: (
        "You don’t have access to this",
        "It’s limited to a group you’re not in. Your workspace admins can add you — it takes one grant.",
        "locked",
    ),
    404: (
        "This page doesn’t exist",
        "The link may be old, or whatever it pointed to was renamed or deleted.",
        "gone",
    ),
    405: (
        "That isn’t how this page opens",
        "The address is right but the action isn’t. Start from the Library instead.",
        "gone",
    ),
    408: ("That took too long", "The request timed out before it finished. Try again.", "wait"),
    413: (
        "That’s too large to accept",
        "The upload is bigger than this instance allows. Try a smaller file.",
        "gone",
    ),
    422: (
        "{brand} couldn’t read that request",
        "Something in it wasn’t in the expected shape. Check the address, or start again from the Library.",
        "gone",
    ),
    429: (
        "Too many requests in a row",
        "You’ve hit a rate limit. It clears on its own in about a minute — nothing is broken.",
        "wait",
    ),
    500: (
        "Something broke on our side",
        "This one isn’t you. It’s already been logged — quote the reference below if you report it.",
        "broken",
    ),
    502: ("{brand} is briefly unavailable", "A service is restarting. Try again in a minute.", "wait"),
    503: ("{brand} is briefly unavailable", "A service is restarting. Try again in a minute.", "wait"),
    504: ("That took too long", "The request timed out upstream. Try again in a moment.", "wait"),
}
ERROR_COPY_FALLBACK = (
    "Something went wrong",
    "Try again, or quote the reference below if it keeps happening.",
    "broken",
)

RIGHT_REFUSAL_COPY: dict[str, str] = {
    "Admin access required": "Only admins can open this page. Ask one of them if your work needs it.",
    "transcript_access_required": (
        "It needs Transcript access, which only a super admin grants. Ask one of them if your work needs it."
    ),
    "audit_log_access_required": (
        "It needs Audit log access, which only a super admin grants. Ask one of them if your work needs it."
    ),
    "full_data_access_required": (
        "It needs Full data access, which only a super admin grants. Ask one of them if your work needs it."
    ),
    "super_admin_required": "Only a super admin can open or change this.",
}

_ADMIN_PACKAGE_PATH = re.compile(r"^/admin/data-packages/([\w\-]+)$")
_ARTIFACT_PATH = re.compile(r"^/artifacts/(?:sheet/)?([A-Za-z0-9_-]{1,128})/?$")
_NOT_SHARE_IDS = frozenset({"open", "handoff", "sheet"})


def _readable_package(user: dict, package_id: str) -> dict | None:
    from app.api.stack_views import require_readable_package
    from app.auth.dependencies import _get_db
    from src.repositories import data_packages_repo

    package = data_packages_repo().get(package_id)
    if not package or not package.get("slug"):
        return None
    with contextmanager(_get_db)() as conn:
        require_readable_package(user, package, conn)
    return package


def _package_bridge(path: str, user: dict) -> dict[str, str] | None:
    match = _ADMIN_PACKAGE_PATH.match(path)
    if not match:
        return None
    try:
        package = _readable_package(user, match.group(1))
    except Exception:  # noqa: BLE001
        return None
    if not package:
        return None
    return {"href": f"/catalog/p/{package['slug']}", "name": package.get("name") or package["slug"]}


def _request_destination(user: dict | None, slug: str) -> dict:
    from app.services.package_access_requests import OFF, destination, latest_package_request

    mode = destination()
    if mode == OFF:
        return {}
    try:
        request = latest_package_request(user, slug)
    except Exception:  # noqa: BLE001
        request = None
    return {"request_destination": mode, "request": request}


def _reason(path: str, user: dict | None, code: int, detail: str) -> dict | None:
    from app.auth.view_as import active_ticket

    if detail.startswith("not_shared:") and len(detail.split(":", 2)) == 3:
        _, kind, name = detail.split(":", 2)
        reason = {"kind": "not_shared", "object_kind": kind, "name": name}
        if kind == "data package":
            reason.update(_request_destination(user, name))
        return reason
    artifact = _ARTIFACT_PATH.match(path) if code == 404 and detail == "artifact_not_found" else None
    if artifact and user and artifact.group(1) not in _NOT_SHARE_IDS:
        return {"kind": "artifact_unavailable", "share": artifact.group(1)}
    if detail.startswith("package_not_shared:"):
        return {"kind": "not_shared", "object_kind": "data package", "name": detail.split(":", 1)[1]}
    bridge = _package_bridge(path, user) if code == 403 and user else None
    if bridge:
        return {"kind": "bridge", **bridge}
    if "view_as_self" in detail:
        return {"kind": "view_as_self"}
    ticket = active_ticket() if code == 403 else None
    if ticket is not None:
        return {"kind": "view_as", "target_email": ticket.target_email}
    if "admin_elevation_paused" in detail:
        return {"kind": "admin_elevation_paused"}
    return None


def error_page_payload(
    path: str,
    user: dict | None,
    code: int,
    message: Any,
    traceback_str: str | None = None,
) -> dict[str, Any]:
    from app.logging_config import request_id_var
    from app.web.shell_templates import _is_debug

    title, explain, tone = ERROR_COPY.get(code, ERROR_COPY_FALLBACK)
    detail = message if isinstance(message, str) else ""
    if code == 403 and detail in RIGHT_REFUSAL_COPY:
        explain = RIGHT_REFUSAL_COPY[detail]
    return {
        "code": code,
        "title": with_brand(title),
        "explain": with_brand(explain),
        "tone": tone,
        "reason": _reason(path, user, code, detail),
        "request_id": request_id_var.get() or None,
        "debug": (
            {"path": path, "message": detail, "traceback": traceback_str} if traceback_str or _is_debug() else None
        ),
    }
