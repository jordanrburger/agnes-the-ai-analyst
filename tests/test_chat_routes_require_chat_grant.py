from __future__ import annotations

from fastapi.routing import APIRoute

from app.auth.access import require_chat_access

_EXEMPT: dict[str, str] = {}


def _depends_on(dependant, target, seen=None) -> bool:
    if seen is None:
        seen = set()
    for sub in dependant.dependencies:
        if id(sub) in seen:
            continue
        seen.add(id(sub))
        if sub.call is target or _depends_on(sub, target, seen):
            return True
    return False


def test_every_chat_http_route_requires_the_chat_grant(shared_app):
    offenders = sorted(
        f"{','.join(sorted(route.methods))} {route.path}"
        for route in shared_app.routes
        if isinstance(route, APIRoute)
        and route.path.startswith("/api/chat/")
        and route.path not in _EXEMPT
        and not _depends_on(route.dependant, require_chat_access)
    )
    assert not offenders, (
        f"{len(offenders)} /api/chat/* route(s) do not depend on app.auth.access.require_chat_access:\n  "
        + "\n  ".join(offenders)
    )


def test_exemptions_name_live_chat_routes(shared_app):
    live = {route.path for route in shared_app.routes if isinstance(route, APIRoute)}
    assert not set(_EXEMPT) - live
