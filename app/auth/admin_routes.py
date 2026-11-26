from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from fastapi.routing import APIRoute

from app.auth.access import require_admin, require_admin_all_surface
from app.auth.dependencies import (
    require_human_credential,
    require_own_person_credential,
    require_session_token,
)
from app.auth.super_admin import (
    SUPER_ADMIN_GATES,
    require_audit_log_access,
    require_super_admin,
    require_super_admin_not_agent_token,
    require_transcript_access,
    super_admin_mode,
)

ADMIN_PATH_PREFIX = "/api/admin/"

FIXED_GATES: dict[Callable, str] = {
    require_session_token: "durable_credential",
    require_human_credential: "person_only",
    require_own_person_credential: "person_only",
    require_transcript_access: "super_admin",
    require_audit_log_access: "super_admin",
    require_admin_all_surface: "data_surface",
}

MODE_FIXED_GATES = (require_super_admin, require_super_admin_not_agent_token)

INLINE_PERSON_ONLY = ("_refuse_sandbox(", "person_agent_credential(")

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def dependant_calls(dependant: Any) -> set:
    calls: set = set()
    stack = [dependant]
    while stack:
        d = stack.pop()
        call = getattr(d, "call", None)
        if call is not None:
            calls.add(call)
        stack.extend(getattr(d, "dependencies", None) or [])
    return calls


def matching_routes(app: Any, method: str, path: str) -> list[APIRoute]:
    m = method.upper()
    return [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and m in (route.methods or set()) and route.path_regex.match(path)
    ]


def route_depends_on(app: Any, method: str, path: str, dependency: Any) -> bool:
    return any(dependency in dependant_calls(route.dependant) for route in matching_routes(app, method, path))


def route_requires_session_token(app: Any, method: str, path: str) -> bool:
    return route_depends_on(app, method, path, require_session_token)


def route_requires_admin(app: Any, method: str, path: str) -> bool:
    return any(route_depends_on(app, method, path, gate) for gate in (require_admin, *SUPER_ADMIN_GATES))


@lru_cache(maxsize=None)
def _inline_person_only(fn: Any) -> bool:
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError):
        return False
    return any(token in src for token in INLINE_PERSON_ONLY)


def route_fixed_reason(route: APIRoute) -> str | None:
    calls = dependant_calls(route.dependant)
    for gate, reason in FIXED_GATES.items():
        if gate in calls:
            return reason
    if any(_inline_person_only(call) for call in calls):
        return "person_only"
    return None


def route_is_admin(route: APIRoute) -> bool:
    calls = dependant_calls(route.dependant)
    return (
        route.path.startswith(ADMIN_PATH_PREFIX)
        or require_admin in calls
        or any(g in calls for g in SUPER_ADMIN_GATES)
        or any(g in calls for g in MODE_FIXED_GATES)
    )


def route_is_mode_gated(route: APIRoute) -> bool:
    calls = dependant_calls(route.dependant)
    return any(g in calls for g in MODE_FIXED_GATES)


@dataclass(frozen=True)
class RouteClass:
    kind: Literal["fixed_deny", "admin", "admin_on_refusal", "pass"]
    template: str | None
    category: str | None
    reason: str | None
    needs_body: bool


@lru_cache(maxsize=4096)
def _match(app: Any, method: str, path: str) -> tuple[str | None, str | None, bool, bool]:
    routes = matching_routes(app, method, path)
    if not routes:
        return None, None, False, False
    fixed_reason = next((r for r in (route_fixed_reason(route) for route in routes) if r), None)
    mode_gated = any(route_is_mode_gated(route) for route in routes)
    admin = any(route_is_admin(route) for route in routes)
    return routes[0].path, fixed_reason, mode_gated, admin


def classify(app: Any, method: str, path: str) -> RouteClass:
    from src.chat_admin_categories import ADMIN_ON_REFUSAL, BODY_CLASSIFIERS, FIXED_DENY_ROUTES, ROUTE_CATEGORIES

    method = method.upper()
    template, fixed_reason, mode_gated, admin = _match(app, method, path)
    if template is None:
        return RouteClass("pass", None, None, None, False)
    key = f"{method} {template}"
    if fixed_reason is not None:
        return RouteClass("fixed_deny", template, None, fixed_reason, False)
    if key in FIXED_DENY_ROUTES:
        return RouteClass("fixed_deny", template, None, FIXED_DENY_ROUTES[key], False)
    if mode_gated and super_admin_mode():
        return RouteClass("fixed_deny", template, None, "super_admin", False)
    if key in BODY_CLASSIFIERS:
        return RouteClass("admin", template, None, None, True)
    if admin:
        category = ROUTE_CATEGORIES.get(key)
        if category is not None:
            return RouteClass("admin", template, category, None, False)
        return RouteClass("fixed_deny", template, None, "unclassified", False)
    if key in ADMIN_ON_REFUSAL:
        return RouteClass("admin_on_refusal", template, ADMIN_ON_REFUSAL[key], None, False)
    return RouteClass("pass", template, None, None, False)


def classify_body(rc: RouteClass, body: Any, method: str = "POST") -> RouteClass:
    from src.chat_admin_categories import BODY_CLASSIFIERS

    if not rc.needs_body or rc.template is None:
        return rc
    result = BODY_CLASSIFIERS[f"{method.upper()} {rc.template}"](body)
    if result.startswith("fixed:"):
        return RouteClass("fixed_deny", rc.template, None, result.split(":", 1)[1], False)
    return RouteClass("admin", rc.template, result, None, False)
