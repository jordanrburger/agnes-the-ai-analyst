"""Structural guards for the artifact invariants in docs/artifacts.md → *Invariants*.

Each binding rule there is enforced here by construction, not by review: a
repository call that could bypass the rule is allowed from exactly one
function, the one that also applies the rule. A new code path (a clone, an
import, a bulk endpoint, an MCP tool) that calls the repository directly fails
this test instead of silently skipping the approved-author gate or
re-attributing someone else's code.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOTS = ("app", "src", "cli", "services", "connectors")
SERVICE = "src/artifacts/service.py"

# repository method -> the only (file, function) allowed to call it
GUARDED: dict[str, tuple[str, str]] = {
    # ART-1: data mode / identity are written only where the viewer-mode
    # approved-author gate and the shared-mode audience check run.
    "set_data_settings": (SERVICE, "ArtifactsService._write_data_settings"),
    # ART-2: a version is created only where its author is the publishing
    # actor, so viewer data waits for THAT person's approval and review.
    "reserve_version": (SERVICE, "ArtifactsService._write_version"),
    "finalize_version": (SERVICE, "ArtifactsService._write_version"),
    "reattribute_author": (SERVICE, "ArtifactsService.reattribute_merged_author"),
    "reattribute_merged_author": ("src/accounts/references.py", "_artifact_authorship"),
    "put_certified_lock": (SERVICE, "ArtifactsService._apply_certified_locks"),
    "delete_certified_locks": (SERVICE, "ArtifactsService._apply_certified_locks"),
}


REPLAY_METHODS = frozenset({"reserve_version", "finalize_version"})


def _is_repository_call(call: ast.Call) -> bool:
    """Whether a guarded call reaches the repository, whatever the receiver is
    named (``self.repo``, ``artifacts_repo()``, an alias like ``pubs``).

    ``reserve_version`` / ``finalize_version`` exist only on the repository.
    ``set_data_settings`` exists on both; the service method is keyword-only
    and always takes ``actor=``, the repository method never does.
    """
    assert isinstance(call.func, ast.Attribute)
    if call.func.attr != "set_data_settings":
        return True
    return not any(keyword.arg == "actor" for keyword in call.keywords)


def _repo_calls(source: str) -> list[tuple[str, str]]:
    """``(method, enclosing function qualname)`` for every guarded call that
    reaches the repository."""
    found: list[tuple[str, str]] = []

    def visit(node: ast.AST, scope: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, [*scope, child.name])
                continue
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in GUARDED
                and _is_repository_call(child)
            ):
                found.append((child.func.attr, ".".join(scope)))
            visit(child, scope)

    visit(ast.parse(source), [])
    return found


def _violations(path: str, source: str) -> list[str]:
    out = []
    for method, where in _repo_calls(source):
        allowed_file, allowed_fn = GUARDED[method]
        replay = path == SERVICE and where == "ArtifactsService._replay_version" and method in REPLAY_METHODS
        if (path, where) != (allowed_file, allowed_fn) and not replay:
            out.append(f"{path}:{where or '<module>'} calls {method}; only {allowed_file}:{allowed_fn} may")
    return out


def _runtime_files() -> list[Path]:
    files: list[Path] = []
    for root in RUNTIME_ROOTS:
        files.extend(p for p in (ROOT / root).rglob("*.py") if "/tests/" not in p.as_posix())
    return files


def test_guarded_repository_calls_come_from_one_place() -> None:
    violations: list[str] = []
    for file in _runtime_files():
        rel = file.relative_to(ROOT).as_posix()
        violations.extend(_violations(rel, file.read_text(encoding="utf-8")))
    assert not violations, (
        "An artifact invariant can be bypassed (docs/artifacts.md → Invariants). "
        "Route the write through ArtifactsService instead:\n" + "\n".join(violations)
    )


def test_every_allowed_site_still_exists() -> None:
    # A rename of the allowed function would otherwise turn the guard into a
    # blanket refusal nobody reads, or be "fixed" by editing GUARDED blindly.
    for method, (path, fn) in GUARDED.items():
        calls = set(_repo_calls((ROOT / path).read_text(encoding="utf-8")))
        assert (method, fn) in calls, f"{fn} no longer calls {method}; update GUARDED and the invariant together"


@pytest.mark.parametrize(
    "snippet",
    [
        # a clone/hand-over path writing data settings directly (the shape a
        # fresh agent produced when asked for an admin clone endpoint)
        "class ArtifactsService:\n    def clone(self):\n        self.repo.set_data_settings('a', data_mode='viewer')\n",
        # an import path creating versions attributed by hand
        "def import_bundle():\n    artifacts_repo().reserve_version(None, 'a', 1, author_user_id='someone')\n",
        # the same writes through an aliased repository
        "def bulk():\n    pubs = artifacts_repo()\n    pubs.set_data_settings('a', data_mode='viewer')\n",
        "def hand_over(conn):\n    ArtifactsService.reattribute_merged_author(conn, 'author', 'admin')\n",
    ],
)
def test_planted_bypass_is_caught(snippet: str) -> None:
    assert _violations(SERVICE, snippet) or _violations("app/api/x.py", snippet)


def test_service_calls_are_not_flagged() -> None:
    snippet = "def route(svc, actor):\n    svc.set_data_settings(actor=actor, artifact_id='a', data_mode='viewer')\n"
    assert _violations("app/api/x.py", snippet) == []


ACTOR_SITES: dict[str, frozenset[tuple[str, str]]] = {
    "set_data_settings": frozenset(
        {
            ("app/api/artifacts.py", "set_data_settings"),
            ("app/api/home_pins.py", "create_pin_from_query"),
        }
    ),
    "create": frozenset(
        {
            ("app/api/artifacts.py", "create_artifact"),
            ("app/api/collaborative_artifact.py", "seat_session_artifact_create"),
            ("app/api/collections.py", "publish_collection_file"),
            ("app/api/chat_session_files.py", "publish_session_file._publish"),
            ("app/api/content_system_examples.py", "_publish"),
            ("app/api/home_pins.py", "create_pin_from_query"),
            ("src/artifacts/composed_publish.py", "ComposedArtifacts.create"),
            ("src/artifacts/working_copies.py", "WorkingCopies._publish_row"),
            ("src/artifacts/sheets/drafts.py", "SheetDrafts.create"),
            ("src/brain_pages/publish.py", "Publisher.create"),
            ("src/workflows/service.py", "create_workflow"),
        }
    ),
}


def _is_service_entry(call: ast.Call) -> bool:
    assert isinstance(call.func, ast.Attribute)
    keywords = {keyword.arg for keyword in call.keywords}
    if "actor" not in keywords:
        return False
    return call.func.attr == "set_data_settings" or "design_system_ref" in keywords


def _service_entry_calls(source: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []

    def visit(node: ast.AST, scope: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, [*scope, child.name])
                continue
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in ACTOR_SITES
                and _is_service_entry(child)
            ):
                found.append((child.func.attr, ".".join(scope)))
            visit(child, scope)

    visit(ast.parse(source), [])
    return found


def _actor_violations(path: str, source: str) -> list[str]:
    return [
        f"{path}:{where or '<module>'} calls ArtifactsService.{method}(actor=...)"
        for method, where in _service_entry_calls(source)
        if (path, where) not in ACTOR_SITES[method]
    ]


def test_actor_bearing_service_entry_points_have_a_fixed_set_of_callers() -> None:
    violations: list[str] = []
    for file in _runtime_files():
        rel = file.relative_to(ROOT).as_posix()
        if rel == SERVICE:
            continue
        violations.extend(_actor_violations(rel, file.read_text(encoding="utf-8")))
    assert not violations, (
        "A new caller passes an actor into ArtifactsService.create / set_data_settings (ART-2, docs/artifacts.md "
        "→ Invariants). A clone, import or hand-over must pass the TARGET owner as actor, never the admin or the "
        "source author: the approved-author check and the version author both read it. Prefer one named service "
        "function for the new flow; if this really is a request-actor caller, add it to ACTOR_SITES:\n"
        + "\n".join(violations)
    )


def test_every_actor_site_still_exists() -> None:
    present: set[tuple[str, str, str]] = set()
    for file in _runtime_files():
        rel = file.relative_to(ROOT).as_posix()
        for method, where in _service_entry_calls(file.read_text(encoding="utf-8")):
            present.add((method, rel, where))
    for method, sites in ACTOR_SITES.items():
        for path, where in sites:
            assert (method, path, where) in present, f"{path}:{where} no longer calls {method}; update ACTOR_SITES"


def test_planted_clone_with_admin_actor_is_caught() -> None:
    snippet = (
        "def clone_artifact(svc, admin, source, target):\n"
        "    svc.set_data_settings(actor=admin, artifact_id=target['id'], data_mode='viewer')\n"
        "    svc.create(actor=admin, title='t', content={}, design_system_ref=None)\n"
    )
    violations = _actor_violations("app/api/artifacts_admin.py", snippet)
    assert any("set_data_settings" in v for v in violations)
    assert any("ArtifactsService.create" in v for v in violations)
