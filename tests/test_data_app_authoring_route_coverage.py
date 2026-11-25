"""Every write route on the data-apps router states its authoring posture.

AGN-001 (TEAG-138) was a route that should have been privilege-gated being
gated on authentication instead, and the penetration test's structural note
asks for the check that would have caught it: enumerate the routes and assert
each one's declared authorisation against what it is expected to be.

This is that check, scoped to the router the finding was in. A new mutating
route is refused by default — the author either gates it or names it here with
a reason, and the reason is what a reviewer reads.

Two routes carry the check inside the handler instead of on the signature,
because whether it applies depends on the body. Their reasons say so; a reason
that claims a route "runs no new code" has to be true of every branch in it.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import ClassVar

from fastapi.routing import APIRoute

import app.api.data_apps as data_apps_module
from app.api.data_apps import require_data_app_authoring, router
from app.api.data_apps_code import router as code_router

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

#: Write routes that deliberately do NOT require the authoring capability.
#: Each reason has to say why the route cannot put new code into a container.
NOT_AUTHORING: dict[str, str] = {
    "PUT /api/data-apps/{slug}/labels": (
        "Sets the caller's own private labels in the person-to-app label table; nothing "
        "reaches the app's code, repo or container, and anyone who can view the app may label it."
    ),
    "POST /api/data-apps/{slug}/trash": (
        "Stops the app and marks it trashed; nothing new reaches a container, and the owner or an admin "
        "is checked inside the handler."
    ),
    "POST /api/data-apps/{slug}/restore": (
        "Clears the trash mark and starts nothing: the app comes back stopped, and the owner or an admin "
        "is checked inside the handler."
    ),
    "POST /api/data-apps/purge-trash": (
        "Admin-only scheduler cleanup that deletes apps left in trash; it puts no code into a container."
    ),
    "POST /api/data-apps": (
        "Checked inside the handler instead: a linked app is a catalogue row "
        "with no repo and no container, so only a hosted create is authoring."
    ),
    "PATCH /api/data-apps/{slug}": (
        "Checked inside the handler, on the one branch that needs it: changing "
        "`data_identity` redeploys, and a redeploy re-clones the app's branch. "
        "Description and sharing edits write columns and start nothing."
    ),
    "POST /api/data-apps/{slug}/preview-grant": "Mints a short-lived VIEWER token; owner-or-admin.",
    "POST /api/data-apps/{slug}/stop": "Stops a container. Removing compute, not adding it.",
    "DELETE /api/data-apps/{slug}": "Tears the app down; owner-or-admin.",
    "DELETE /api/data-apps/{slug}/drafts/{draft_slug}": "Tears a draft down; owner-or-admin.",
    "PUT /api/data-apps/{slug}/secrets": (
        "Sets the app's own secrets; owner-or-admin. Changes what the app's code can read, never what code runs."
    ),
    "POST /api/data-apps/runner-events": "Called by the runner sidecar with its shared token, not by a user.",
    "POST /api/data-apps/reap-idle": "Internal idle sweep, runner-token gated.",
    "POST /api/data-apps/rotate-credentials": "Admin/scheduler credential sweep; redeploys an app only while agnes-live equals its recorded deployed_sha, checked just before the clone.",
}


def _dependency_callables(route: APIRoute) -> set:
    found, stack = set(), [route.dependant]
    while stack:
        node = stack.pop()
        if getattr(node, "call", None) is not None:
            found.add(node.call)
        stack.extend(getattr(node, "dependencies", None) or [])
    return found


def _write_routes() -> dict[str, APIRoute]:
    out = {}
    for route in [*router.routes, *code_router.routes]:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted((route.methods or set()) & WRITE_METHODS):
            out[f"{method} {route.path}"] = route
    return out


class TestAuthoringPostureIsDeclared:
    def test_every_write_route_is_gated_or_named(self):
        ungated = [
            name
            for name, route in _write_routes().items()
            if require_data_app_authoring not in _dependency_callables(route) and name not in NOT_AUTHORING
        ]
        assert not ungated, (
            "These data-app write routes neither require the authoring capability nor "
            f"appear in NOT_AUTHORING with a reason: {ungated}. If the route can put new "
            "code into a container, gate it with Depends(require_data_app_authoring); if "
            "it cannot, add it to NOT_AUTHORING saying why."
        )

    def test_the_exemption_list_has_no_stale_entries(self):
        """A route that was renamed or gated must leave the list, or the next
        reader trusts a reason that no longer describes anything."""
        routes = _write_routes()
        stale = [
            name
            for name in NOT_AUTHORING
            if name not in routes or require_data_app_authoring in _dependency_callables(routes[name])
        ]
        assert not stale, f"NOT_AUTHORING names routes that are gone or now gated: {stale}"

    def test_the_code_path_routes_are_actually_gated(self):
        """The three that carry the dependency on the signature, named so a
        silent removal fails here rather than only in a behavioural test
        someone might delete."""
        routes = _write_routes()
        for name in (
            "POST /api/data-apps/{slug}/deploy",
            "POST /api/data-apps/{slug}/git-credential",
            "POST /api/data-apps/{slug}/drafts",
            "POST /api/data-apps/{slug}/code/commit",
            "POST /api/data-apps/{slug}/code/update",
        ):
            assert name in routes, name
            assert require_data_app_authoring in _dependency_callables(routes[name]), name


class TestTheInHandlerGatesExist:
    """`NOT_AUTHORING` excuses `POST /api/data-apps` and `PATCH .../{slug}` by
    saying they check inside the handler. That is a claim about code, and
    nothing was checking it — the entry would have stayed true-looking if the
    call were deleted.
    """

    def _names_in(self, fn_name: str) -> set[str]:
        """Every name the function mentions — not only what it calls.

        The gate is reached as `await run_in_threadpool(_require_..., user)`,
        where it is an argument rather than the callee, so looking only at
        call targets misses it.
        """
        tree = ast.parse(Path(inspect.getfile(data_apps_module)).read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == fn_name:
                return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        raise AssertionError(f"{fn_name} not found")

    def test_create_checks_the_capability_in_the_handler(self):
        assert "_require_data_app_authoring" in self._names_in("create_data_app")

    def test_patch_checks_the_capability_in_the_handler(self):
        assert "_require_data_app_authoring" in self._names_in("patch_data_app")

    def test_create_only_checks_it_for_a_hosted_app(self):
        """The linked branch is the reason the check is in the handler at all:
        a catalogue row has no repo and no container, so gating it would take
        away a governance action that runs nobody's code."""
        source = Path(inspect.getfile(data_apps_module)).read_text()
        assert "if not linked:\n        await run_in_threadpool(_require_data_app_authoring, user)" in source


class TestTheGateNeverRunsOnTheEventLoop:
    """The capability check can do a network fetch — `_maybe_resync_google_groups`
    asks Google for the caller's groups on a miss. The API process is a single
    uvicorn worker, so running that on the event loop stalls every other
    in-flight request until it returns. Every async caller must therefore
    reach it through `run_in_threadpool`.
    """

    #: Callables that can reach the resync. A direct call from an `async def`
    #: is what this test is looking for.
    BLOCKING: ClassVar[frozenset[str]] = frozenset(
        {"_require_data_app_authoring", "_has_data_app_authoring", "_mint_git_credential"}
    )

    def _async_functions(self):
        tree = ast.parse(Path(inspect.getfile(data_apps_module)).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                yield node

    def test_no_async_handler_calls_the_gate_directly(self):
        offenders = []
        for fn in self._async_functions():
            for node in ast.walk(fn):
                # `await run_in_threadpool(f, ...)` passes f as a NAME, not a
                # call, so only a real invocation is flagged.
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in self.BLOCKING:
                    offenders.append(f"{fn.name} calls {node.func.id}()")
        assert not offenders, (
            "These async handlers invoke the authoring gate on the event loop: "
            f"{offenders}. Wrap the call in `await run_in_threadpool(...)` — the "
            "gate can fetch Google groups, and this process is a single worker."
        )
