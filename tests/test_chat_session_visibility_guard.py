from __future__ import annotations

import ast
import importlib
import inspect
import textwrap
import types
from pathlib import Path

from fastapi.routing import APIRoute, APIWebSocketRoute

from src.source_access import session_audience

ROOT = Path(__file__).resolve().parents[1]
SESSION_PARAMS = ("{chat_id}", "{session_id}")
CHECKS = (session_audience.hidden_under_view_as, session_audience.hidden_ids_under_view_as)

EXEMPT: dict[str, str] = {
    "/admin/chat/{chat_id}/debug": (
        "admin-only debug view behind require_admin; is_user_admin is False for the subject of a View-as, so the "
        "route refuses a View-as request before it reads the session"
    ),
    "/admin/chat/{chat_id}/tail": (
        "admin-only live tail behind require_admin and a ticket minted by /admin/chat/{chat_id}/tail-ticket, "
        "which View-as cannot reach"
    ),
}
NOT_A_CHAT_SESSION = ("/api/v1/collaborative-sessions/",)


def _own_function(obj: object) -> types.FunctionType | None:
    if isinstance(obj, (staticmethod, classmethod)):
        obj = obj.__func__
    if not callable(obj) or isinstance(obj, type):
        return None
    obj = inspect.unwrap(obj)
    code = getattr(obj, "__code__", None)
    if code is None:
        return None
    path = Path(code.co_filename)
    if ROOT not in path.parents or ".venv" in path.parts:
        return None
    return obj


def _imported_inside(tree: ast.AST) -> dict[str, object]:
    found: dict[str, object] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module or node.level:
            continue
        module = importlib.import_module(node.module)
        for alias in node.names:
            value = getattr(module, alias.name, None)
            if value is None:
                value = importlib.import_module(f"{node.module}.{alias.name}")
            found[alias.asname or alias.name] = value
    return found


def _resolve(node: ast.expr, scope: dict[str, object], local: dict[str, object]) -> object:
    if isinstance(node, ast.Name):
        return local.get(node.id, scope.get(node.id))
    if isinstance(node, ast.Attribute):
        base = _resolve(node.value, scope, local)
        if base is None:
            return None
        if isinstance(base, types.ModuleType):
            return getattr(base, node.attr, None)
        try:
            return inspect.getattr_static(base, node.attr)
        except AttributeError:
            return None
    return None


class _Reach:
    def __init__(self) -> None:
        self.known: dict[types.CodeType, bool] = {}

    def __call__(self, obj: object) -> bool:
        if any(obj is check for check in CHECKS):
            return True
        fn = _own_function(obj)
        if fn is None:
            return False
        if fn.__code__ in self.known:
            return self.known[fn.__code__]
        self.known[fn.__code__] = False
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
        local = _imported_inside(tree)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
                target = _resolve(node, fn.__globals__, local)
                if target is not None and not isinstance(target, types.ModuleType) and self(target):
                    self.known[fn.__code__] = True
                    return True
        return False


def _calls(dependant) -> list[object]:
    found = [dependant.call]
    for sub in dependant.dependencies:
        found.extend(_calls(sub))
    return found


def _reads_a_chat_session(route: object) -> bool:
    if isinstance(route, APIWebSocketRoute):
        reads = True
    elif isinstance(route, APIRoute):
        reads = "GET" in route.methods
    else:
        return False
    return reads and any(p in route.path for p in SESSION_PARAMS) and not route.path.startswith(NOT_A_CHAT_SESSION)


def test_every_read_of_a_chat_session_by_id_checks_session_visibility(shared_app):
    reach = _Reach()
    routes = [route for route in shared_app.routes if _reads_a_chat_session(route)]
    missing = sorted(
        route.path
        for route in routes
        if route.path not in EXEMPT and not any(call is not None and reach(call) for call in _calls(route.dependant))
    )
    stale = sorted(set(EXEMPT) - {route.path for route in routes})
    assert routes
    assert missing == [], (
        "these routes read a chat session by id without session_audience.hidden_under_view_as: under View-as "
        f"they serve a session list_messages hides. Answer 404 when it is True, as list_messages does: {missing}"
    )
    assert stale == []


def _checked(chat_id: str, user: dict) -> bool:
    return session_audience.hidden_under_view_as(chat_id, user)


def _with_check(chat_id: str, user: dict) -> str:
    if _checked(chat_id, user):
        return ""
    return chat_id


def _with_lazy_check(chat_id: str, user: dict) -> str:
    from src.source_access.session_audience import hidden_under_view_as

    return "" if hidden_under_view_as(chat_id, user) else chat_id


def _without_check(chat_id: str, user: dict) -> str:
    return chat_id.strip()


def test_the_guard_follows_helpers_and_flags_a_handler_without_the_check():
    reach = _Reach()
    assert reach(_with_check)
    assert reach(_with_lazy_check)
    assert not reach(_without_check)
