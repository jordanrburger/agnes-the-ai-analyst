#!/usr/bin/env python3
"""Deterministic verifier for the ``CONTRIBUTING.md`` sync-map rows CI does not guard.

Why this exists
---------------
The sync-map lists surfaces that must change together. Most rows already have a
mechanical guard in ``tests/`` — those are NOT reimplemented here:

===========================================  =========================================
sync-map row                                 existing guard
===========================================  =========================================
repo method parity (``X.py`` ↔ ``X_pg.py``)  ``tests/db_pg/test_repo_method_parity.py``
factory dispatch entry                       ``tests/test_repository_registry.py``
raw ``get_system_db()`` / direct repo ctor   ``tests/test_backend_split_guard.py``
Alembic ↔ ``src/db.py`` migration ladder     ``tests/test_db_schema_version.py``
``/api/*`` route has *some* auth             ``tests/test_route_auth_guard.py``
REST × CLI × MCP coverage                    ``tests/test_documentation_api_triple_surface.py``
MCP foundation-tool registration             ``tests/test_mcp_tool_parity.py``
===========================================  =========================================

What is left are the rows marked "CI guard? NO". They are enforced today by an
LLM reviewer at the end of the work — expensive, non-deterministic and merely
advisory. Every check below is mechanically decidable from the diff, so it
belongs in the edit loop instead:

* ``ResourceType`` member without a ``ResourceTypeSpec`` in ``RESOURCE_TYPES``
* user-visible change without a ``changelog.d/`` CHANGELOG fragment
* a NEW boolean scope flag in a CLI command (command-UX standard)
* the OpenAPI snapshot refreshed without regenerating the SPA's API types
* ``query_mode='remote'`` in a connector without a ``_remote_attach`` row
* a deleted or renamed ``migrations/shipped/<revision_id>`` marker (append-only)
* an Alembic revision already on the base that gains a new parent
* (WARN) a changed API contract whose path ``tests/remote/`` mentions, without touching ``tests/remote/``
* (WARN) a new entity-scoped endpoint carrying authn but no authz dependency
* (WARN) a LIKE or ILIKE pattern from a bound value without an ESCAPE clause
* (WARN) an added test assertion that compares user-visible prose (REVIEW.md section 7)

Usage::

    scripts/verify_syncmap.py                  # vs merge-base with origin/main
    scripts/verify_syncmap.py --base HEAD      # only uncommitted work
    scripts/verify_syncmap.py --json

Exit codes: ``0`` clean (WARN findings still print), ``1`` at least one BLOCKING
finding, ``2`` the verifier itself could not run (not a git repo, bad base ref).

Stdlib only, on purpose — it runs before/independently of the venv.
"""

from __future__ import annotations

import os
import argparse
import ast
import io
import json
import re
import subprocess
import sys
import tarfile
import tokenize
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from scripts.syncmap_read_guards import SP_MODELS_PATH, check_read_guards
except ImportError:
    from syncmap_read_guards import SP_MODELS_PATH, check_read_guards

try:
    from scripts.dev.desktop_parity import LEDGER_PATH as DESKTOP_PARITY_LEDGER
    from scripts.dev.desktop_parity import ledger_problems
except ImportError:
    from dev.desktop_parity import LEDGER_PATH as DESKTOP_PARITY_LEDGER
    from dev.desktop_parity import ledger_problems

try:
    from scripts import css_unused
except ImportError:
    import css_unused  # type: ignore[no-redef,import-not-found]

BLOCKING = "BLOCKING"
WARN = "WARN"

REPO_ROOT = Path(__file__).resolve().parents[1]

RESOURCE_TYPES_PATH = "app/resource_types.py"
CHANGELOG_PATH = "CHANGELOG.md"
FRAGMENTS_DIR = "changelog.d"
PROTOTYPE_BRANCH_PREFIX = "proto/"

# The SPA's API types are GENERATED from the OpenAPI snapshot by
# `pnpm --dir web gen:api`, and CI's web job asserts the committed copy is
# current. Nothing else pairs them, so a backend PR that refreshes the
# snapshot alone lands on `main` already drifted — and the failure then
# surfaces on the next unrelated PR, in the merge queue, where the merged
# tree is built for the first time (#2863 → #2789).
OPENAPI_SNAPSHOT_PATH = "tests/snapshots/openapi.json"
SPA_API_TYPES_PATH = "web/src/api/schema.d.ts"
PRODUCT_EVENT_SCHEMA_PATH = "src/product_events/schema.py"

# Trees whose change is user-visible for CHANGELOG purposes. `tests/`, `docs/`,
# `scripts/`, `.claude/` and any Markdown are deliberately outside.
_VISIBLE_PREFIXES = (
    "app/",
    "cli/",
    "src/",
    "connectors/",
    "services/",
    "config/",
    "migrations/",
)

# Boolean scope flags. `--remote` / `--local` are FROZEN aliases on the commands
# that already carry them; a new command must use `--scope auto|local|server`.
_BANNED_SCOPE_FLAGS = {"--remote", "--local", "--server", "--server-side", "--local-only"}

# The third marker is a reviewed-and-confirmed comment for endpoints whose
# authorization deliberately lives in the repository layer (e.g. the facts
# read surface, spec §5: the resource is not nameable in the route template,
# so every read method filters by the caller inside the repo). Writing the
# marker IS the durable confirmation the WARN otherwise asks for on every PR.
#
# `require_session_principal` is an entity-authorizing dependency in its own
# right, not merely authentication: it resolves `{session_id}` to its session
# and owning agent, denies anyone who is neither the agent's owner, the
# session's own creator, nor an agent PAT bound to that exact agent (as a 404,
# never a 403), and re-checks the caller's CHAT grant via `can_access` on every
# call. `require_resource_access` cannot express that rule — the entity here is
# a chat session whose reachability depends on the agent behind it — so listing
# the dependency is the accurate confirmation rather than an exemption
# (Devin review round 4 on #2489).
_AUTHZ_MARKERS = (
    "require_admin",
    "require_super_admin",
    "require_transcript_access",
    "require_audit_log_access",
    "require_resource_access",
    "require_session_principal",
    "require_semantic_model_reader",
    "authz: repository-enforced",
)

_ROUTE_DECORATOR_RE = re.compile(r"@\w+\.(get|post|put|patch|delete)\s*\(")
_VERSION_RE = re.compile(r'^version\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)


@dataclass(frozen=True)
class Finding:
    """One sync-map violation.

    ``file:line`` is where the change landed; ``mirror`` is where the matching
    update is missing — the two-citation shape the review team already uses.
    """

    file: str
    line: int
    severity: str
    rule: str
    message: str
    mirror: str

    def render(self) -> str:
        return f"{self.file}:{self.line}: [{self.severity}] {self.rule}\n    {self.message}\n    mirror: {self.mirror}"

    def annotation(self) -> str:
        level = "error" if self.severity == BLOCKING else "warning"
        title = _annotation_escape(self.rule).replace(":", "%3A").replace(",", "%2C")
        body = _annotation_escape(f"{self.message}\nmirror: {self.mirror}")
        return f"::{level} file={self.file},line={self.line},title={title}::{body}"


def _annotation_escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


# ---------------------------------------------------------------------------
# diff plumbing
# ---------------------------------------------------------------------------


def parse_added_lines(diff_text: str) -> dict[str, list[tuple[int, str]]]:
    """Map ``path -> [(new_line_number, added_text), …]`` from a unified diff.

    Only ``+`` lines are returned, keyed by their line number in the NEW file so
    findings point at something the reader can open. Deleted files (``+++
    /dev/null``) never become keys.
    """
    added: dict[str, list[tuple[int, str]]] = {}
    path: str | None = None
    lineno = 0

    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            path = None if target == "/dev/null" else target.removeprefix("b/")
            continue
        if raw.startswith("@@"):
            # @@ -a,b +c,d @@
            match = re.search(r"\+(\d+)", raw)
            lineno = int(match.group(1)) if match else 0
            continue
        if path is None:
            continue
        if raw.startswith("+"):
            added.setdefault(path, []).append((lineno, raw[1:]))
            lineno += 1
        elif raw.startswith("-"):
            continue
        elif raw.startswith(" "):
            lineno += 1

    return added


# ---------------------------------------------------------------------------
# check: OpenAPI snapshot ↔ generated SPA API types
# ---------------------------------------------------------------------------


# `openapi-typescript` turns the whole document into declarations — today
# `paths`, `components`, `webhooks`, `$defs` and the `operations` derived from
# them, and whatever a later version of the spec adds. Only this handful of
# top-level keys provably yields no output, so they are the exception list and
# everything else counts as schema: a key nobody has considered yet then errs
# towards asking for a regeneration, which costs one command that may turn out
# empty, rather than waving through drift that lands on `main`.
NON_TYPE_BEARING_SNAPSHOT_KEYS = frozenset({"info", "servers", "tags", "externalDocs", "security"})

NON_TYPE_BEARING_BOUND_KEYWORDS = {
    "integer": frozenset({"minimum", "maximum"}),
    "number": frozenset({"minimum", "maximum"}),
    "string": frozenset({"minLength", "maxLength"}),
}

NON_TYPE_BEARING_TEXT_KEYWORDS = frozenset({"description", "summary", "title"})

VERBATIM_VALUE_KEYWORDS = frozenset({"mapping", "default", "example", "examples", "const", "enum"})

NAME_MAP_KEYWORDS = frozenset(
    {
        "properties",
        "patternProperties",
        "$defs",
        "definitions",
        "dependentSchemas",
        "schemas",
        "paths",
        "responses",
        "content",
        "headers",
        "parameters",
        "requestBodies",
        "securitySchemes",
        "callbacks",
        "links",
        "webhooks",
    }
)


def _without_bounds(node: object, *, names: bool = False) -> object:
    if isinstance(node, list):
        return [_without_bounds(item) for item in node]
    if not isinstance(node, dict):
        return node
    if names:
        return {key: _without_bounds(value) for key, value in node.items()}
    node_type = node.get("type")
    bounds = NON_TYPE_BEARING_BOUND_KEYWORDS.get(node_type, frozenset()) if isinstance(node_type, str) else frozenset()
    kept: dict[str, object] = {}
    for key, value in node.items():
        if key in bounds or (key in NON_TYPE_BEARING_TEXT_KEYWORDS and isinstance(value, str)):
            continue
        if key == "additionalProperties" and value is False and node_type == "object":
            continue
        if key in VERBATIM_VALUE_KEYWORDS:
            kept[key] = value
        else:
            kept[key] = _without_bounds(value, names=key in NAME_MAP_KEYWORDS and isinstance(value, dict))
    return kept


def _type_bearing(snapshot: str) -> object | None:
    """The part of an OpenAPI snapshot the type generator turns into output.

    `None` means "could not tell" — unparseable, or not an object — which the
    caller treats as a reason to demand regeneration rather than to excuse it.
    """
    try:
        document = json.loads(snapshot)
        if not isinstance(document, dict):
            return None
        return _without_bounds(
            {key: value for key, value in document.items() if key not in NON_TYPE_BEARING_SNAPSHOT_KEYS}
        )
    except (ValueError, RecursionError):
        return None


def check_openapi_spa_types(changed_paths: list[str], snapshot_before: str, snapshot_after: str) -> list[Finding]:
    """Refreshing the OpenAPI snapshot must regenerate the SPA's API types.

    Diff-scoped by necessity: the two files can only be compared exactly by
    running the generator, which needs node, and this verifier is stdlib-only
    and runs before the venv. Pairing them in the diff is the decidable half,
    and it is the half that fails in practice — the drift has always come from
    a snapshot refreshed on its own, never from types regenerated against
    nothing. The one exception is read out of the snapshot itself: when the
    refresh moved only keys the generator emits nothing for, regeneration has
    nothing to write and the pair is not required to move together.
    """
    if OPENAPI_SNAPSHOT_PATH not in changed_paths:
        return []
    if SPA_API_TYPES_PATH in changed_paths:
        return []
    before, after = _type_bearing(snapshot_before), _type_bearing(snapshot_after)
    if before is not None and before == after:
        return []
    return [
        Finding(
            file=OPENAPI_SNAPSHOT_PATH,
            line=1,
            severity=BLOCKING,
            rule="OpenAPI snapshot refreshed → regenerate the SPA's API types",
            message=(
                f"{OPENAPI_SNAPSHOT_PATH} changed but {SPA_API_TYPES_PATH}, which is generated "
                f"from it, did not. Run `make update-openapi-snapshot` (it regenerates both) or "
                f"`pnpm --dir web gen:api`, and commit the result. Left undone, CI's web job fails "
                f"on the merge-queue build of some later PR rather than on this one."
            ),
            mirror=SPA_API_TYPES_PATH,
        )
    ]


REMOTE_SUITE_DIR = "tests/remote/"
REMOTE_SUITE_LISTED_OPERATIONS = 10
_OPENAPI_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
_PATH_END_RE = re.compile(r"[?#\s]")


def remote_suite_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    for path in sorted((REPO_ROOT / REMOTE_SUITE_DIR).rglob("*.py")):
        try:
            sources[str(path.relative_to(REPO_ROOT))] = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
    return sources


def _formatted_part(part: ast.expr, constants: dict[str, str]) -> str:
    if isinstance(part, ast.Constant) and isinstance(part.value, str):
        return part.value
    if (
        isinstance(part, ast.FormattedValue)
        and isinstance(part.value, ast.Name)
        and part.value.id in constants
        and part.format_spec is None
    ):
        return constants[part.value.id]
    return "{}"


def _string_paths(source: str) -> set[str]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return set()
    constants = {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    formatted_parts = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(_formatted_part(part, constants) for part in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in formatted_parts:
            text = node.value
        else:
            continue
        if text.startswith("{}/"):
            text = text[2:]
        if text.startswith("/") and not text.startswith("//"):
            found.add(_PATH_END_RE.split(text, maxsplit=1)[0])
    return found


def _segments(path: str) -> list[str]:
    return path.rstrip("/").split("/")


def _segment_pattern(segment: str) -> re.Pattern[str]:
    return re.compile(".+".join(re.escape(part) for part in re.split(r"\{[^}]*\}", segment)))


def _static_matches(template: list[str], candidate: list[str]) -> int | None:
    if len(template) != len(candidate):
        return None
    static = 0
    for expected, actual in zip(template, candidate):
        if "{" in expected:
            if not _segment_pattern(expected).fullmatch(actual):
                return None
            continue
        if expected != actual:
            return None
        static += 1
    return static


def remote_suite_mentions(sources: dict[str, str], templates: set[str]) -> dict[str, list[str]]:
    """The files of the suite that mention each route template, by its best match.

    A concrete path (a fixed id) matches a template's parameter segment; when a
    static route and a parameterized one both match, the static one wins.
    """
    shapes = {template: _segments(template) for template in templates}
    mentions: dict[str, set[str]] = {}
    for file, text in sources.items():
        for path in _string_paths(text):
            candidate = _segments(path)
            if len(candidate) < 2:
                continue
            scored = [
                (score, template)
                for template, shape in shapes.items()
                if (score := _static_matches(shape, candidate)) is not None
            ]
            if not scored:
                continue
            best = max(score for score, _ in scored)
            for score, template in scored:
                if score == best:
                    mentions.setdefault(template, set()).add(file)
    return {template: sorted(files) for template, files in mentions.items()}


def _without_text(node: object, *, names: bool = False) -> object:
    if isinstance(node, list):
        return [_without_text(item) for item in node]
    if not isinstance(node, dict):
        return node
    if names:
        return {key: _without_text(value) for key, value in node.items()}
    return {
        key: value
        if key in VERBATIM_VALUE_KEYWORDS
        else _without_text(value, names=key in NAME_MAP_KEYWORDS and isinstance(value, dict))
        for key, value in node.items()
        if not (key in NON_TYPE_BEARING_TEXT_KEYWORDS and isinstance(value, str))
    }


def _resolve_ref(document: dict, ref: str) -> object:
    node: object = document
    for raw in ref.removeprefix("#/").split("/"):
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


def _refs_in(node: object) -> set[str]:
    found: set[str] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            ref = current.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/"):
                found.add(ref)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return found


def _operation_contracts(snapshot: str) -> dict[tuple[str, str], str] | None:
    try:
        document = json.loads(snapshot)
        if not isinstance(document, dict) or not isinstance(document.get("paths"), dict):
            return None
        contracts: dict[tuple[str, str], str] = {}
        for path, item in document["paths"].items():
            if not isinstance(item, dict):
                continue
            for method, operation in item.items():
                if method not in _OPENAPI_METHODS:
                    continue
                contract = {"path_parameters": item.get("parameters"), "operation": operation}
                resolved: dict[str, object] = {}
                pending = _refs_in(contract)
                while pending:
                    ref = pending.pop()
                    resolved[ref] = _resolve_ref(document, ref)
                    pending |= _refs_in(resolved[ref]) - resolved.keys()
                contracts[(method, path)] = json.dumps(_without_text({**contract, "refs": resolved}), sort_keys=True)
        return contracts
    except (ValueError, RecursionError):
        return None


def check_remote_suite_contracts(
    changed_paths: list[str],
    snapshot_before: str,
    snapshot_after: str,
    remote_sources: Callable[[], dict[str, str]],
) -> list[Finding]:
    """An API operation whose contract changed, mentioned by ``tests/remote/``.

    The release regression runs ``tests/remote/`` against a deployed build every
    day, so a contract change that leaves the suite behind surfaces there as a
    false regression. The refreshed OpenAPI snapshot names every operation whose
    parameters, request or response schema (through its ``$ref``s) changed or
    that was removed; a path string in the suite names what it may call. WARN,
    not BLOCKING: a mention is not always a request with that method, a
    compatible change leaves the tests valid, and a change to behaviour behind
    an unchanged contract (a permission, a default) is not seen.
    """
    if OPENAPI_SNAPSHOT_PATH not in changed_paths:
        return []
    if any(path.startswith(REMOTE_SUITE_DIR) for path in changed_paths):
        return []
    before, after = _operation_contracts(snapshot_before), _operation_contracts(snapshot_after)
    if before is None or after is None:
        return []
    changed = sorted((key for key in before if after.get(key) != before[key]), key=lambda key: (key[1], key[0]))
    if not changed:
        return []
    sources = remote_sources()
    before_mentions = remote_suite_mentions(sources, {path for _, path in before})
    after_mentions = remote_suite_mentions(sources, {path for _, path in after})
    hits = [
        (method, path, files)
        for method, path in changed
        if (files := sorted(set(before_mentions.get(path, [])) | set(after_mentions.get(path, []))))
    ]
    if not hits:
        return []
    listed = [f"{method.upper()} {path} ({', '.join(files)})" for method, path, files in hits]
    more = len(listed) - REMOTE_SUITE_LISTED_OPERATIONS
    summary = "; ".join(listed[:REMOTE_SUITE_LISTED_OPERATIONS]) + (f"; and {more} more" if more > 0 else "")
    return [
        Finding(
            file=OPENAPI_SNAPSHOT_PATH,
            line=1,
            severity=WARN,
            rule="API contract the release regression may call → update tests/remote/ in the same PR",
            message=(
                f"The contract of operations whose path tests/remote/ mentions changed, and no file "
                f"under tests/remote/ did: {summary}. Check that those tests still assert the intended "
                f"behaviour and update them in this PR; if they still hold, or only mention the path, "
                f"nothing to do."
            ),
            mirror=REMOTE_SUITE_DIR,
        )
    ]


# ---------------------------------------------------------------------------
# check: ResourceType ↔ ResourceTypeSpec
# ---------------------------------------------------------------------------


def check_resource_type_registry(source: str) -> list[Finding]:
    """Every ``ResourceType`` member must be a key in ``RESOURCE_TYPES``.

    Full sweep rather than diff-scoped: the module is small, the invariant is
    absolute, and a missing spec is a latent 500 on ``/admin/access`` whenever
    the type is granted.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    members: dict[str, int] = {}
    registered: set[str] = set()
    registry_line = 0

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "ResourceType":
            for stmt in node.body:
                # `NAME = "value"` only — skip docstrings, methods, annotations.
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                    target = stmt.targets[0]
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        members[target.id] = stmt.lineno

        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = {t.id for t in targets if isinstance(t, ast.Name)}
            if "RESOURCE_TYPES" not in names or not isinstance(node.value, ast.Dict):
                continue
            registry_line = node.lineno
            for key in node.value.keys:
                if (
                    isinstance(key, ast.Attribute)
                    and isinstance(key.value, ast.Name)
                    and key.value.id == "ResourceType"
                ):
                    registered.add(key.attr)

    return [
        Finding(
            file=RESOURCE_TYPES_PATH,
            line=line,
            severity=BLOCKING,
            rule="New ResourceType enum value → ResourceTypeSpec in RESOURCE_TYPES",
            message=(
                f"ResourceType.{name} is not registered — /admin/access cannot "
                f"project it and grants for it are unreachable."
            ),
            mirror=f"{RESOURCE_TYPES_PATH}:{registry_line} (RESOURCE_TYPES)",
        )
        for name, line in sorted(members.items(), key=lambda kv: kv[1])
        if name not in registered
    ]


# ---------------------------------------------------------------------------
# check: CHANGELOG [Unreleased] bullet
# ---------------------------------------------------------------------------


def unreleased_bullets(changelog: str) -> list[str]:
    """Normalised bullet lines under ``## [Unreleased]``.

    Normalisation (collapse whitespace after the marker) means re-indenting or
    rewrapping an existing bullet does not read as a new one.
    """
    bullets: list[str] = []
    inside = False

    for raw in changelog.splitlines():
        stripped = raw.strip()
        if stripped.startswith("## "):
            inside = stripped.startswith("## [Unreleased]")
            continue
        if not inside or not stripped:
            continue
        if stripped[0] not in "-*":
            continue
        text = stripped[1:].strip()
        if not text or set(stripped) <= {"-", "*", " "}:
            continue  # a `---` rule, not a bullet
        bullets.append("- " + " ".join(text.split()))

    return bullets


def _is_user_visible(path: str) -> bool:
    if path.endswith(".md"):
        return False
    if path.startswith("tests/"):
        return False
    return path.startswith(_VISIBLE_PREFIXES)


def _is_changelog_fragment(path: str) -> bool:
    """A per-PR CHANGELOG fragment (``changelog.d/<slug>.md``, README excluded)."""
    return path.startswith(FRAGMENTS_DIR + "/") and path.endswith(".md") and path != f"{FRAGMENTS_DIR}/README.md"


def fragment_bullets(text: str) -> list[str]:
    """Normalised bullets of one ``changelog.d/`` fragment.

    Same contract as ``scripts/release_cut.py::parse_fragment``: a bullet is
    ``- `` or ``* `` at column 0 — ``-not a bullet`` is prose, and counting it
    here would report a local pass for a fragment CI's format guard rejects.
    Normalisation matches :func:`unreleased_bullets`, so re-wrapping or
    re-indenting an existing bullet is not a new one.
    """
    bullets: list[str] = []
    for raw in text.splitlines():
        if not raw.startswith(("- ", "* ")):
            continue
        body = raw[2:].strip()
        if body:
            bullets.append("- " + " ".join(body.split()))
    return bullets


def has_new_fragment(added_fragments: dict[str, str]) -> bool:
    """Does the PR add at least one fragment file that carries a bullet?

    Only a file NEW in the PR counts. Appending to a fragment that already
    exists at the base is exactly the shared-file edit that recreated the
    ``CHANGELOG.md`` conflict on every merge — two PRs growing one fragment
    collide the same way — so ``changelog.d/README.md``'s "one file per PR"
    is enforced here, not merely documented. A deleted or re-wrapped fragment
    is not in ``added_fragments`` at all.
    """
    return any(fragment_bullets(text) for text in added_fragments.values())


def check_changelog(
    *,
    base_changelog: str,
    head_changelog: str,
    changed_paths: list[str],
    version_bumped: bool,
    added_fragments: dict[str, str] | None = None,
) -> list[Finding]:
    """A user-visible change must add a ``changelog.d/<slug>.md`` fragment.

    ``added_fragments`` maps each fragment path that is NEW in the PR (absent
    at the base) to its working-tree text; the check passes only when one of
    them carries a bullet — see :func:`has_new_fragment`. A modified or
    deleted fragment, or a fragment path in ``changed_paths``, is not enough.

    A new bullet written directly under ``## [Unreleased]`` still satisfies
    this local check (it is the pre-#2295 shape and this guard should not be
    the one to explain the migration); ``tests/test_changelog_integrity.py``
    rejects it in CI with the exact fix.

    Skipped on a release-cut (version bump), where ``[Unreleased]`` legitimately
    empties out as its content moves under the new version heading.
    """
    if version_bumped:
        return []
    if not any(_is_user_visible(p) for p in changed_paths):
        return []
    if has_new_fragment(added_fragments or {}):
        return []

    before = unreleased_bullets(base_changelog)
    after = unreleased_bullets(head_changelog)
    if [b for b in after if b not in before]:
        return []

    touched = sorted(p for p in changed_paths if _is_user_visible(p))
    return [
        Finding(
            file=CHANGELOG_PATH,
            line=1,
            severity=BLOCKING,
            rule="User-visible behavior change → `changelog.d/<slug>.md` fragment",
            message=(
                f"{len(touched)} user-visible file(s) changed (e.g. {touched[0]}) "
                f"but no NEW CHANGELOG fragment was added. Create {FRAGMENTS_DIR}/<slug>.md with a "
                f"'### Added|Changed|Fixed|Removed|Internal' heading and a bullet "
                f"(see {FRAGMENTS_DIR}/README.md) — same PR, no follow-ups; appending to "
                f"another PR's fragment does not count."
            ),
            mirror=f"{FRAGMENTS_DIR}/<slug>.md",
        )
    ]


# ---------------------------------------------------------------------------
# check: command-UX — no NEW boolean scope flag
# ---------------------------------------------------------------------------


def check_scope_flags(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    """A new read/find command must express scope as ``--scope``, not a boolean.

    AST-based rather than line-based: this repo overwhelmingly wraps
    ``typer.Option`` across several lines (``cli/commands/search.py:27``,
    ``cli/commands/snapshot.py:199``), so the ``bool`` annotation and the flag
    literal sit on *different* physical lines. Matching both on one line let the
    dominant style walk straight through a BLOCKING check.

    Diff-scoped by the parameter's line span, so the frozen aliases already in
    the tree are not re-reported when an unrelated line in the file changes.
    """
    findings: list[Finding] = []

    for path, lines in added.items():
        if not path.startswith("cli/commands/") or not path.endswith(".py"):
            continue
        source = sources.get(path)
        if not source:
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue

        added_linenos = {lineno for lineno, _ in lines}

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for arg, default in _params_with_defaults(node):
                if not _mentions_bool(arg.annotation):
                    continue
                banned = sorted(_option_flag_literals(default) & _BANNED_SCOPE_FLAGS)
                if not banned:
                    continue
                span = range(arg.lineno, (getattr(default, "end_lineno", None) or arg.lineno) + 1)
                if not (set(span) & added_linenos):
                    continue
                flag = banned[0]
                findings.append(
                    Finding(
                        file=path,
                        line=arg.lineno,
                        severity=BLOCKING,
                        rule="New CLI read/find command → command-UX standard",
                        message=(
                            f"`{flag}` is a boolean scope flag. The standard is a "
                            f"single `--scope auto|local|server` with default "
                            f"auto/everywhere and a labeled result origin; "
                            f"`--remote`/`--local` are frozen aliases on existing "
                            f"commands only."
                        ),
                        mirror=(".claude/skills/agnes-conventions/references/command-ux.md"),
                    )
                )

    return findings


def _params_with_defaults(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[ast.arg, ast.expr]]:
    """Pair each parameter that has a default with that default expression.

    Positional defaults align to the TAIL of the argument list; keyword-only
    defaults align one-to-one and may be ``None`` (no default).
    """
    pairs: list[tuple[ast.arg, ast.expr]] = []

    positional = node.args.posonlyargs + node.args.args
    defaults = node.args.defaults
    if defaults:
        for arg, default in zip(positional[-len(defaults) :], defaults):
            pairs.append((arg, default))

    for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
        if default is not None:
            pairs.append((arg, default))

    return pairs


def _mentions_bool(annotation: ast.expr | None) -> bool:
    """True for ``bool``, ``bool | None``, ``Optional[bool]`` — anything whose
    annotation subtree names ``bool``."""
    if annotation is None:
        return False
    return any(isinstance(sub, ast.Name) and sub.id == "bool" for sub in ast.walk(annotation))


def _option_flag_literals(default: ast.expr) -> set[str]:
    """Flag strings passed to a ``typer.Option(...)`` / ``Option(...)`` call."""
    if not isinstance(default, ast.Call):
        return set()
    func = default.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if name not in ("Option", "Argument"):
        return set()
    return {
        arg.value
        for arg in default.args
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("--")
    }


def _literal_attr_keys(schema_source: str) -> frozenset[str] | None:
    tree = _parse(schema_source)
    if tree is None:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            name, value = node.target.id, node.value
        else:
            continue
        if name != "ATTR_KEYS":
            continue
        if isinstance(value, ast.Call) and _call_name(value) == "frozenset" and len(value.args) == 1:
            value = value.args[0]
        if isinstance(value, (ast.Set, ast.List, ast.Tuple)) and all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) for e in value.elts
        ):
            return frozenset(e.value for e in value.elts)
        return None
    return None


def check_product_event_attrs(
    added: dict[str, list[tuple[int, str]]], sources: dict[str, str], schema_source: str
) -> list[Finding]:
    findings: list[Finding] = []
    allowed: frozenset[str] | None = None
    allowed_loaded = False

    for path, lines in added.items():
        if not path.endswith(".py") or path.startswith("tests/"):
            continue
        tree = _parse(sources.get(path))
        if tree is None:
            continue
        added_linenos = {lineno for lineno, _ in lines}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _call_name(node) != "record":
                continue
            for keyword in node.keywords:
                if keyword.arg != "attrs" or not isinstance(keyword.value, ast.Dict):
                    continue
                for key in keyword.value.keys:
                    if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                        continue
                    if key.lineno not in added_linenos:
                        continue
                    if not allowed_loaded:
                        allowed, allowed_loaded = _literal_attr_keys(schema_source), True
                    if allowed is None:
                        findings.append(
                            Finding(
                                file=path,
                                line=key.lineno,
                                severity=BLOCKING,
                                rule="Product events → closed attrs vocabulary",
                                message=(
                                    f"`{PRODUCT_EVENT_SCHEMA_PATH}` no longer defines `ATTR_KEYS` as a literal "
                                    f"set of string constants, so the keys of this `record(...)` call cannot be checked."
                                ),
                                mirror=PRODUCT_EVENT_SCHEMA_PATH,
                            )
                        )
                    elif key.value not in allowed:
                        findings.append(
                            Finding(
                                file=path,
                                line=key.lineno,
                                severity=BLOCKING,
                                rule="Product events → closed attrs vocabulary",
                                message=(
                                    f"`attrs` key `{key.value}` is not in `ATTR_KEYS`. Product-event attributes are a "
                                    f"closed list so no free text can leave the instance; add the key to `ATTR_KEYS` "
                                    f"and to the event's `EventSpec` in the same change, or drop it."
                                ),
                                mirror=PRODUCT_EVENT_SCHEMA_PATH,
                            )
                        )

    return findings


# ---------------------------------------------------------------------------
# check: query_mode='remote' ⇒ _remote_attach
# ---------------------------------------------------------------------------


def check_remote_attach(added: dict[str, list[tuple[int, str]]], *, repo_root: Path = REPO_ROOT) -> list[Finding]:
    """A connector gaining a ``remote`` table must publish ``_remote_attach``.

    Without that row the orchestrator cannot re-ATTACH the external DuckDB
    extension at query time, so every view over the source fails to resolve.
    """
    findings: list[Finding] = []
    seen: set[str] = set()

    for path, lines in added.items():
        parts = path.split("/")
        if len(parts) < 3 or parts[0] != "connectors":
            continue
        connector = parts[1]
        if connector in seen:
            continue

        hit = next(
            (
                (lineno, text)
                for lineno, text in lines
                if "query_mode" in text and ("'remote'" in text or '"remote"' in text)
            ),
            None,
        )
        if hit is None:
            continue

        connector_dir = repo_root / "connectors" / connector
        if _dir_mentions(connector_dir, "_remote_attach"):
            continue

        seen.add(connector)
        lineno, _ = hit
        findings.append(
            Finding(
                file=path,
                line=lineno,
                severity=BLOCKING,
                rule="`query_mode='remote'` table → `_remote_attach` row in extract.duckdb",
                message=(
                    f"connectors/{connector}/ declares a remote table but nothing "
                    f"in the connector mentions `_remote_attach` (alias, extension, "
                    f"url, token_env). The orchestrator cannot re-ATTACH the source "
                    f"at query time, so its views will not resolve."
                ),
                mirror=f"connectors/{connector}/ (extract_init or extractor)",
            )
        )

    return findings


def _dir_mentions(directory: Path, needle: str) -> bool:
    if not directory.is_dir():
        return False
    for candidate in directory.rglob("*"):
        if not candidate.is_file() or candidate.suffix in {".pyc", ".parquet", ".duckdb"}:
            continue
        try:
            if needle in candidate.read_text(encoding="utf-8", errors="ignore"):
                return True
        except OSError:
            continue
    return False


# ---------------------------------------------------------------------------
# check (WARN): entity-scoped endpoint carrying authn but no authz
# ---------------------------------------------------------------------------


def check_entity_scoped_authz(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    """Complements ``tests/test_route_auth_guard.py``.

    That guard proves a route has *some* auth dependency; it cannot judge
    whether an entity-scoped route authorizes the specific entity. WARN, not
    BLOCKING — authorizing inside the handler body is a legitimate shape, and
    only a human/reviewer can tell "checked elsewhere" from "not checked".
    """
    findings: list[Finding] = []

    for path, lines in added.items():
        if not path.startswith("app/api/") or not path.endswith(".py"):
            continue
        source = sources.get(path)
        if not source:
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue

        added_linenos = {lineno for lineno, _ in lines}

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if decorator.lineno not in added_linenos:
                    continue
                route = _route_path(decorator)
                if route is None or "{" not in route:
                    continue
                decorators = "".join(ast.get_source_segment(source, d) or "" for d in node.decorator_list)
                segment = decorators + (ast.get_source_segment(source, node) or "")
                if any(marker in segment for marker in _AUTHZ_MARKERS):
                    continue
                findings.append(
                    Finding(
                        file=path,
                        line=decorator.lineno,
                        severity=WARN,
                        rule="New entity-scoped endpoint → require_admin / require_resource_access",
                        message=(
                            f"`{route}` is entity-scoped but `{node.name}` carries no "
                            f"require_admin / require_resource_access. If the entity is "
                            f"authorized elsewhere this is fine — confirm it."
                        ),
                        mirror="app/auth/access.py",
                    )
                )

    return findings


def _call_name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _local_helpers(route: ast.AsyncFunctionDef) -> dict[str, ast.FunctionDef]:
    return {n.name: n for n in ast.walk(route) if isinstance(n, ast.FunctionDef)}


def _repo_calls_on_loop(
    node: ast.AST, helpers: dict[str, ast.FunctionDef], entered: frozenset[str] = frozenset()
) -> list[ast.Call]:
    found: list[ast.Call] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(child, ast.Call):
            name = _call_name(child)
            if name.endswith("_repo"):
                found.append(child)
            elif isinstance(child.func, ast.Name) and name in helpers and name not in entered:
                found.extend(_repo_calls_on_loop(helpers[name], helpers, entered | {name}))
        found.extend(_repo_calls_on_loop(child, helpers, entered))
    return found


def _new_route_repo_calls(node: ast.AsyncFunctionDef, added_linenos: set[int]) -> list[ast.Call]:
    if not any(_route_path(d) is not None for d in node.decorator_list):
        return []
    if not {node.lineno, *(d.lineno for d in node.decorator_list)} & added_linenos:
        return []
    return _repo_calls_on_loop(node, _local_helpers(node))


def check_async_route_blocking_repo(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if not path.startswith("app/") or not path.endswith(".py"):
            continue
        tree = _parse(sources.get(path))
        if tree is None:
            continue
        added_linenos = {lineno for lineno, _ in lines}
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            calls = _new_route_repo_calls(node, added_linenos)
            if not calls:
                continue
            findings.append(
                Finding(
                    file=path,
                    line=node.lineno,
                    severity=BLOCKING,
                    rule="New async route → no blocking repository call on the event loop",
                    message=(
                        f"`async def {node.name}` calls `{_call_name(calls[0])}()` on the event loop, which "
                        f"stalls every other request in the process. Declare the route with `def` (FastAPI "
                        f"runs it in the threadpool), or move the repository work into "
                        f"`await run_in_threadpool(...)`."
                    ),
                    mirror="starlette.concurrency.run_in_threadpool",
                )
            )
    return findings


_LOOP_SCAN_PREFIXES = ("app/", "src/", "services/", "connectors/")
_BLOCKING_NAMES = frozenset({"open", "get_system_db", "urlopen"})
_BLOCKING_ATTRS = frozenset(
    {
        "read_text",
        "read_bytes",
        "write_text",
        "write_bytes",
        "iterdir",
        "rglob",
        "unlink",
        "mkdir",
        "stat",
        "execute",
        "executemany",
        "fetchall",
        "fetchone",
        "fetchdf",
        "fetch_arrow_table",
        "commit",
        "acquire",
    }
)
_AWAITABLE_CONSUMERS = frozenset({"wait_for", "gather", "shield"})
_BLOCKING_MODULES = frozenset({"requests", "shutil", "subprocess"})
_BLOCKING_MODULE_CALLS = frozenset(
    {
        ("time", "sleep"),
        ("duckdb", "connect"),
        ("zipfile", "ZipFile"),
        ("os", "walk"),
        ("os", "listdir"),
        ("os", "scandir"),
        ("os", "remove"),
        ("os", "unlink"),
        ("os", "rename"),
        ("os", "replace"),
        ("os", "makedirs"),
        ("os", "stat"),
        ("httpx", "get"),
        ("httpx", "post"),
        ("httpx", "put"),
        ("httpx", "patch"),
        ("httpx", "delete"),
        ("httpx", "request"),
        ("httpx", "stream"),
        ("httpx", "Client"),
    }
)


def _blocking_call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id if func.id.endswith("_repo") or func.id in _BLOCKING_NAMES else None
    if not isinstance(func, ast.Attribute):
        return None
    if func.attr.endswith("_repo"):
        return func.attr
    if isinstance(func.value, ast.Name):
        module = func.value.id
        if module in _BLOCKING_MODULES or (module, func.attr) in _BLOCKING_MODULE_CALLS:
            return f"{module}.{func.attr}"
    if func.attr == "acquire" and _non_blocking_acquire(call):
        return None
    if func.attr in _BLOCKING_ATTRS:
        return f".{func.attr}"
    return None


def _non_blocking_acquire(call: ast.Call) -> bool:
    flags = [*call.args[:1], *(k.value for k in call.keywords if k.arg == "blocking")]
    return any(isinstance(f, ast.Constant) and f.value is False for f in flags)


def _calls_left_on_loop(node: ast.AST) -> list[ast.Call]:
    awaited: set[int] = set()
    found: list[ast.Call] = []

    def visit(parent: ast.AST) -> None:
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(child, ast.Await) and isinstance(child.value, ast.Call):
                awaited.add(id(child.value))
                if _call_name(child.value) in _AWAITABLE_CONSUMERS:
                    awaited.update(id(arg) for arg in child.value.args if _is_acquire(arg))
            if isinstance(child, ast.AsyncWith):
                awaited.update(id(item.context_expr) for item in child.items if _is_acquire(item.context_expr))
            if isinstance(child, ast.Call) and id(child) not in awaited:
                found.append(child)
            visit(child)

    visit(node)
    return found


def _is_acquire(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and _call_name(node) == "acquire"


def _blocking_via(
    defs: dict[str, ast.FunctionDef], name: str, memo: dict[str, str | None], entered: frozenset[str] = frozenset()
) -> str | None:
    if name in memo:
        return memo[name]
    memo[name] = None
    for call in _calls_left_on_loop(defs[name]):
        direct = _blocking_call_name(call)
        callee = call.func.id if isinstance(call.func, ast.Name) else None
        if direct is None and callee in defs and callee not in entered | {name}:
            inner = _blocking_via(defs, callee, memo, entered | {name})
            direct = f"{callee}() -> {inner}" if inner else None
        if direct:
            memo[name] = direct
            break
    return memo[name]


def check_async_blocking_on_added_lines(
    added: dict[str, list[tuple[int, str]]], sources: dict[str, str]
) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if not path.startswith(_LOOP_SCAN_PREFIXES) or not path.endswith(".py") or "/tests/" in path:
            continue
        tree = _parse(sources.get(path))
        if tree is None:
            continue
        added_linenos = {lineno for lineno, _ in lines}
        module_defs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            if _first_added_line(node.lineno, node.end_lineno, added_linenos) is None:
                continue
            if path.startswith("app/") and _new_route_repo_calls(node, added_linenos):
                continue
            defs = {**module_defs, **_local_helpers(node)}
            memo: dict[str, str | None] = {}
            reported: set[tuple[int, str]] = set()
            for call in _calls_left_on_loop(node):
                callee_end = call.func.end_lineno or call.lineno
                line = (
                    callee_end
                    if callee_end in added_linenos
                    else _first_added_line(call.lineno, callee_end, added_linenos)
                )
                if line is None:
                    continue
                name = _blocking_call_name(call)
                if name is None and isinstance(call.func, ast.Name) and call.func.id in defs:
                    via = _blocking_via(defs, call.func.id, memo)
                    name = f"{call.func.id}() -> {via}" if via else None
                if name is None or (line, name) in reported:
                    continue
                reported.add((line, name))
                findings.append(
                    Finding(
                        file=path,
                        line=line,
                        severity=WARN,
                        rule="Added line → no blocking call on the event loop",
                        message=(
                            f"`async def {node.name}` calls `{name}` on the event loop without `await` or a "
                            f"thread hop; a synchronous wait there stalls every other request in the process. "
                            f"Move it into `await asyncio.to_thread(...)` / `run_in_threadpool(...)` (the factory "
                            f"call included), or make the function a plain `def`."
                        ),
                        mirror="docs/event-loop.md#how-to-offload",
                    )
                )
    return findings


def _route_path(decorator: ast.expr) -> str | None:
    if not isinstance(decorator, ast.Call):
        return None
    func = decorator.func
    if not isinstance(func, ast.Attribute) or func.attr not in {
        "get",
        "post",
        "put",
        "patch",
        "delete",
    }:
        return None
    if not decorator.args:
        return None
    first = decorator.args[0]
    return first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None


_PYTHON_DIRECTIVE_RE = re.compile(
    r"^#(?:!|\s*(?:noqa|type:\s*ignore|pragma\b|nosec|fmt:|isort:|pyright:|mypy:|pylint:|-\*-\s*coding))"
)
_DIRECTIVE_RE = re.compile(
    r"^\s*#!|^#cloud-config\b|eslint-(?:disable|enable)|@ts-expect-error|@ts-ignore|prettier-ignore|biome-ignore|"
    r"shellcheck\s|#\s*syntax=|yaml-language-server:|tflint-ignore|SPDX-License-Identifier|^\s*///\s*<reference"
)
_HASH = re.compile(r"^\s*#")
_SLASH = re.compile(r"^\s*(?://|/\*|\{/\*)")
_WHOLE_LINE_COMMENT_BY_SUFFIX = {
    ".ts": _SLASH,
    ".tsx": _SLASH,
    ".js": _SLASH,
    ".jsx": _SLASH,
    ".mjs": _SLASH,
    ".cjs": _SLASH,
    ".css": re.compile(r"^\s*/\*"),
    ".scss": re.compile(r"^\s*(?://|/\*)"),
    ".sh": _HASH,
    ".bash": _HASH,
    ".yml": _HASH,
    ".yaml": _HASH,
    ".toml": _HASH,
    ".py": _HASH,
    ".tf": re.compile(r"^\s*(?:#|//|/\*)"),
    ".sql": re.compile(r"^\s*--"),
    ".html": re.compile(r"^\s*(?:<!--|\{#)"),
    ".j2": re.compile(r"^\s*(?:<!--|\{#)"),
    ".jinja": re.compile(r"^\s*(?:<!--|\{#)"),
}
_COMMENT_SCAN_SKIPPED = ("/vendor/", ".min.", "web/src/api/schema.d.ts", "web/src/api/chatFrames.d.ts")

_CLOUD_EXEMPT_PREFIXES = ("connectors/", "tests/", "infra/", "scripts/")
_CLOUD_SEAM_FILES = frozenset({"src/object_store.py"})
_CLOUD_IMPORT_RE = re.compile(
    r"^\s*(?:import|from)\s+(google\.cloud|google\.auth|google\.api_core|googleapiclient|"
    r"boto3|botocore|aioboto3|aiobotocore|azure)\b"
)
_CLOUD_ENDPOINT_RE = re.compile(r"metadata\.google\.internal|169\.254\.169\.254")
_CLOUD_PACKAGE_RE = re.compile(
    r"[\"'](google-cloud-[\w-]+|google-api-python-client|google-auth|boto3|botocore|aioboto3|aiobotocore|azure-[\w-]+)"
)

TIER_ZERO_ENV = frozenset(
    {
        "DATA_DIR",
        "STATE_DIR",
        "CONFIG_DIR",
        "DATABASE_URL",
        "AGNES_VAULT_KEY",
        "AGNES_OAUTH_ENC_KEY",
        "AGNES_ROLE",
        "AGNES_WORKER_LANES",
        "AGNES_COORDINATION_BACKEND",
        "AGNES_REDIS_URL",
        "JWT_SECRET_KEY",
        "SESSION_SECRET",
        "AGNES_BOOTSTRAP_TOKEN",
    }
)
ENV_TEMPLATE_PATH = "config/.env.template"
_ENV_READ_PREFIXES = ("app/", "src/", "services/", "connectors/")
_ENV_CALL_RE = re.compile(r"\bos\.(?:environ\.get|getenv|environ\.setdefault)\(\s*([^,)]*)")
_ENV_SUBSCRIPT_RE = re.compile(r"\bos\.environ\[\s*([^\]]*)\](?!\s*=[^=])")
_ENV_LITERAL_RE = re.compile(r"""^["']([A-Za-z_][A-Za-z0-9_]*)["']$""")
_ENV_TEMPLATE_ENTRY_RE = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]*)=")


def _python_comment_lines(source: str) -> dict[int, str] | None:
    try:
        return {
            token.start[0]: token.string
            for token in tokenize.generate_tokens(io.StringIO(source).readline)
            if token.type == tokenize.COMMENT
        }
    except (tokenize.TokenError, SyntaxError):
        return None


def _comment_pattern(path: str) -> re.Pattern[str] | None:
    name = path.rsplit("/", 1)[-1]
    if name.startswith("Dockerfile"):
        return _HASH
    suffix = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    return _WHOLE_LINE_COMMENT_BY_SUFFIX.get(suffix)


def _added_comment_lines(path: str, lines: list[tuple[int, str]], source: str | None) -> list[int]:
    if path.endswith(".py") and source is not None:
        comments = _python_comment_lines(source)
        if comments is not None:
            return [n for n, _ in lines if n in comments and not _PYTHON_DIRECTIVE_RE.match(comments[n])]
    pattern = _comment_pattern(path)
    if pattern is None:
        return []
    return [n for n, text in lines if pattern.match(text) and not _DIRECTIVE_RE.search(text)]


def check_code_comments(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if any(marker in path for marker in _COMMENT_SCAN_SKIPPED):
            continue
        hits = _added_comment_lines(path, lines, sources.get(path))
        if not hits:
            continue
        shown = ", ".join(str(n) for n in hits[:15]) + (", …" if len(hits) > 15 else "")
        noun = "line" if len(hits) == 1 else "lines"
        findings.append(
            Finding(
                file=path,
                line=hits[0],
                severity=WARN,
                rule="Added code carries no comments",
                message=(
                    f"{len(hits)} added comment {noun} ({shown}). Make the code say it through names and "
                    f"structure and put the why in the PR description. Runtime docstrings and tool "
                    f"directives (`# noqa`, `# type: ignore[...]`) are not comments."
                ),
                mirror="CONTRIBUTING.md#no-comments-in-code",
            )
        )
    return findings


_RAW_HEADING_RE = re.compile(r"<h[12](?![\w-])|['\"]h[12]['\"]")
_RAW_HEADING_ROOTS = ("web/src/routes/", "web/src/features/")


def check_raw_page_headings(added: dict[str, list[tuple[int, str]]]) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if not path.startswith(_RAW_HEADING_ROOTS) or not path.endswith(".tsx"):
            continue
        if path.endswith((".test.tsx", ".stories.tsx")):
            continue
        hits = [n for n, text in lines if _RAW_HEADING_RE.search(text)]
        if not hits:
            continue
        shown = ", ".join(str(n) for n in hits[:15]) + (", …" if len(hits) > 15 else "")
        findings.append(
            Finding(
                file=path,
                line=hits[0],
                severity=WARN,
                rule="Page and record titles come from the shared heading patterns",
                message=(
                    f"Added raw h1/h2 on line(s) {shown}. Use PageHeader, ListPaneHeader, ActorHeader or "
                    f"RecordTitle for a title and SectionTitle or IndexSection for a section under it: they "
                    f"pick the level from the layout and take their look from a class."
                ),
                mirror="web/src/patterns/README.md#headings",
            )
        )
    return findings


_PINNED_COPY_TEST_PATH_RE = re.compile(
    r"^(tests/.*\.py|connectors/.*/tests/.*\.py|.*\.test\.tsx?|.*\.spec\.tsx?|web/e2e/.*|.*\.stories\.tsx"
    r"|clients/ios/Tests/.*\.swift)$"
)
_STRING_LITERAL_RE = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`""")
_PROSE_SQL_RE = re.compile(r"\b(SELECT|FROM|WHERE|INSERT|UPDATE|DELETE|CREATE)\b")
_PROSE_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")
_PROSE_WORD_STRIP = ".,!?:;()\"'"
_PROSE_FINAL_PUNCTUATION = (".", "!", "?", ":")
_PROSE_MIN_WORDS = 3
_PROSE_MIN_WORDS_PUNCTUATED = 2
_PY_ASSERT_MARKERS = ("match=", "assertIn", "assertEqual", ".assert_")
_TS_ASSERT_RE = re.compile(
    r"getByText|findByText|queryByText|getAllByText|findAllByText|queryAllByText|toHaveTextContent|toContain"
    r"|toBe\(|toEqual|toStrictEqual|toMatch|getByLabelText|getByPlaceholderText|toHaveAccessibleName|getByTitle"
)
_TS_ROLE_NAME_RE = re.compile(r"(getByRole|findByRole|queryByRole|getAllByRole).*name:")
_SWIFT_ASSERT_MARKER = "XCTAssert"
_PINNED_COPY_SHOWN = 15


def _is_prose(text: str) -> bool:
    if text.startswith(("http://", "https://")) or _PROSE_SQL_RE.search(text):
        return False
    words = [t for t in text.split() if _PROSE_WORD_RE.fullmatch(t.strip(_PROSE_WORD_STRIP))]
    if len(words) >= _PROSE_MIN_WORDS:
        return True
    return len(words) >= _PROSE_MIN_WORDS_PUNCTUATED and text.rstrip().endswith(_PROSE_FINAL_PUNCTUATION)


def _has_prose_literal(line: str) -> bool:
    return any(_is_prose(m.group(0)[1:-1]) for m in _STRING_LITERAL_RE.finditer(line))


def _bracket_balance(line: str) -> int:
    return sum(line.count(c) for c in "([{") - sum(line.count(c) for c in ")]}")


def _python_assertion_starts(lines: list[tuple[int, str]]) -> dict[int, int]:
    starts: dict[int, int] = {}
    open_start: int | None = None
    depth = 0
    for lineno, line in lines:
        stripped = line.strip()
        opens_assert = stripped.startswith("assert")
        if opens_assert:
            open_start, depth = lineno, 0
        if open_start is not None:
            depth += _bracket_balance(line)
            starts[lineno] = open_start
        elif any(marker in line for marker in _PY_ASSERT_MARKERS):
            starts[lineno] = lineno
        if open_start is not None and depth <= 0 and (opens_assert or stripped):
            open_start = None
    return starts


def _pinned_copy_assertions(path: str, lines: list[tuple[int, str]], source: str | None) -> list[int]:
    added = {n for n, _ in lines}
    text = dict(lines)
    if path.endswith(".py"):
        scanned = list(enumerate(source.splitlines(), start=1)) if source is not None else lines
        starts = _python_assertion_starts(scanned)
        text = dict(scanned)
    elif path.endswith(".swift"):
        starts = {n: n for n, line in lines if _SWIFT_ASSERT_MARKER in line}
    else:
        starts = {n: n for n, line in lines if _TS_ASSERT_RE.search(line) or _TS_ROLE_NAME_RE.search(line)}
    hits: dict[int, int] = {}
    for n in sorted(added):
        if n in starts and _has_prose_literal(text.get(n, "")):
            hits.setdefault(starts[n], n)
    return sorted(hits.values())


def check_pinned_copy(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if not _PINNED_COPY_TEST_PATH_RE.match(path):
            continue
        hits = _pinned_copy_assertions(path, lines, sources.get(path))
        if not hits:
            continue
        shown = ", ".join(str(n) for n in hits[:_PINNED_COPY_SHOWN]) + (", …" if len(hits) > _PINNED_COPY_SHOWN else "")
        subject = "1 added assertion compares" if len(hits) == 1 else f"{len(hits)} added assertions compare"
        findings.append(
            Finding(
                file=path,
                line=hits[0],
                severity=WARN,
                rule="Tests do not pin user-visible copy",
                message=(
                    f"{subject} prose text (line(s) {shown}). A rewording with no behaviour "
                    f"change would fail the test: assert the state, status, id or key instead, or locate the "
                    f"element by test id. Advisory; review flags it under REVIEW.md section 7."
                ),
                mirror="REVIEW.md#7-tests-are-the-exception-not-the-default",
            )
        )
    return findings


_CLOUD_MODULE_PREFIXES = (
    "google.cloud",
    "google.auth",
    "google.api_core",
    "googleapiclient",
    "boto3",
    "botocore",
    "aioboto3",
    "aiobotocore",
    "azure",
)


def _parse(source: str | None) -> ast.Module | None:
    if source is None:
        return None
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def _first_added_line(start: int, end: int | None, added_linenos: set[int]) -> int | None:
    return next((n for n in range(start, (end or start) + 1) if n in added_linenos), None)


def _first_added_in(spans: list[tuple[int, int | None]], added_linenos: set[int]) -> int | None:
    hits = [n for start, end in spans if (n := _first_added_line(start, end, added_linenos)) is not None]
    return min(hits) if hits else None


def _cloud_module(name: str) -> bool:
    return any(name == prefix or name.startswith(prefix + ".") for prefix in _CLOUD_MODULE_PREFIXES)


def _cloud_signals_of(node: ast.AST) -> list[tuple[str, list[tuple[int, int | None]]]]:
    if isinstance(node, ast.Import):
        return [(alias.name, [(alias.lineno, alias.end_lineno)]) for alias in node.names if _cloud_module(alias.name)]
    if isinstance(node, ast.ImportFrom) and node.module and not node.level:
        if _cloud_module(node.module):
            return [(node.module, [(node.lineno, node.lineno)])]
        return [
            (f"{node.module}.{alias.name}", [(node.lineno, node.lineno), (alias.lineno, alias.end_lineno)])
            for alias in node.names
            if _cloud_module(f"{node.module}.{alias.name}")
        ]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        endpoint = _CLOUD_ENDPOINT_RE.search(node.value)
        return [(endpoint.group(0), [(node.lineno, node.end_lineno)])] if endpoint else []
    return []


def _python_cloud_signals(lines: list[tuple[int, str]], source: str | None) -> list[tuple[int, str]]:
    tree = _parse(source)
    if tree is None:
        return [
            (n, m.group(1) if m.lastindex else m.group(0))
            for n, text in lines
            if (m := _CLOUD_IMPORT_RE.match(text) or _CLOUD_ENDPOINT_RE.search(text))
        ]
    added_linenos = {n for n, _ in lines}
    signals: dict[int, str] = {}
    for node in ast.walk(tree):
        for signal, spans in _cloud_signals_of(node):
            lineno = _first_added_in(spans, added_linenos)
            if lineno is not None:
                signals.setdefault(lineno, signal)
    return sorted(signals.items())


def check_cloud_provider_dependencies(
    added: dict[str, list[tuple[int, str]]], sources: dict[str, str] | None = None
) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if path == "pyproject.toml":
            signals = [(n, m.group(1)) for n, text in lines if (m := _CLOUD_PACKAGE_RE.search(text))]
        elif path.endswith(".py") and not path.startswith(_CLOUD_EXEMPT_PREFIXES) and path not in _CLOUD_SEAM_FILES:
            signals = _python_cloud_signals(lines, (sources or {}).get(path))
        else:
            continue
        for lineno, signal in signals:
            findings.append(
                Finding(
                    file=path,
                    line=lineno,
                    severity=WARN,
                    rule="New cloud-provider dependency needs approval and an on-prem outcome",
                    message=(
                        f"`{signal}` ties this code to one cloud provider. It needs explicit approval, and the "
                        f"PR description must say how on-prem gets the feature: the same code path through a "
                        f"portable seam, an alternative behind the same interface, or deliberately unavailable "
                        f"on-prem with a clean failure. A data-source connector belongs under connectors/."
                    ),
                    mirror="PR description + CONTRIBUTING.md#cloud-agnostic-by-default--on-prem-parity",
                )
            )
    return findings


MARKITDOWN_IMPORT_HELPER = "src/ingest/markitdown_import.py"
_DOTENV_LOADING_MODULES = frozenset({"markitdown", "magika"})
_DYNAMIC_IMPORTERS = {"import_module", "__import__", "importorskip"}
_DYNAMIC_IMPORT_NAME_KEYWORDS = {"name", "modname"}


def _dotenv_loading_module(name: str) -> bool:
    return name.split(".")[0] in _DOTENV_LOADING_MODULES


def _dotenv_loading_imports_of(node: ast.AST) -> list[tuple[str, int, int | None]]:
    if isinstance(node, ast.Import):
        return [(a.name, a.lineno, a.end_lineno) for a in node.names if _dotenv_loading_module(a.name)]
    if isinstance(node, ast.ImportFrom) and node.module and not node.level and _dotenv_loading_module(node.module):
        return [(node.module, node.lineno, node.end_lineno)]
    if not isinstance(node, ast.Call) or _call_name(node) not in _DYNAMIC_IMPORTERS:
        return []
    named = (kw.value for kw in node.keywords if kw.arg in _DYNAMIC_IMPORT_NAME_KEYWORDS)
    target = node.args[0] if node.args else next(named, None)
    if isinstance(target, ast.Constant) and isinstance(target.value, str) and _dotenv_loading_module(target.value):
        return [(target.value, node.lineno, node.end_lineno)]
    return []


def check_markitdown_imports(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if not path.endswith(".py") or path == MARKITDOWN_IMPORT_HELPER:
            continue
        source = sources.get(path) or ""
        if not any(module in source for module in _DOTENV_LOADING_MODULES):
            continue
        tree = _parse(source)
        if tree is None:
            continue
        added_linenos = {n for n, _ in lines}
        for node in ast.walk(tree):
            for module, start, end in _dotenv_loading_imports_of(node):
                lineno = _first_added_line(start, end, added_linenos)
                if lineno is None:
                    continue
                findings.append(
                    Finding(
                        file=path,
                        line=lineno,
                        severity=BLOCKING,
                        rule="markitdown is imported only through import_markitdown()",
                        message=(
                            f"`{module}` is imported directly. magika, a markitdown dependency, loads the nearest "
                            f"`.env` into `os.environ` at import, so every import goes through "
                            f"`src.ingest.markitdown_import.import_markitdown()`, which switches dotenv loading off "
                            f"for the import only."
                        ),
                        mirror=MARKITDOWN_IMPORT_HELPER,
                    )
                )
    return findings


LATEST_MODELS_PATH = "connectors/llm/factory.py"
LATEST_MODELS_NAME = "CURRENT_CLAUDE_MODELS"
_MODEL_ID_PREFIXES = (*_ENV_READ_PREFIXES, "cli/")
_MODEL_ID_EXEMPT = frozenset({"src/llm_pricing.py", "src/llm_context_windows.py", "connectors/llm/routing.py"})
_CLAUDE_MODEL_ID_RE = re.compile(r"claude-(?:opus|sonnet|haiku|fable|mythos|\d)[0-9a-z@._-]*")


def latest_models(source: str) -> tuple[str, ...]:
    tree = _parse(source)
    if tree is None:
        return ()
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == LATEST_MODELS_NAME
            and isinstance(node.value, ast.Tuple)
        ):
            return tuple(
                el.value for el in node.value.elts if isinstance(el, ast.Constant) and isinstance(el.value, str)
            )
    return ()


def check_stale_model_ids(added: dict[str, list[tuple[int, str]]], latest: tuple[str, ...]) -> list[Finding]:
    if not latest:
        return []
    findings: list[Finding] = []
    for path, lines in added.items():
        if not path.endswith(".py") or not path.startswith(_MODEL_ID_PREFIXES) or path in _MODEL_ID_EXEMPT:
            continue
        for lineno, text in lines:
            for match in _CLAUDE_MODEL_ID_RE.finditer(text):
                model_id = match.group(0)
                if model_id.startswith(latest):
                    continue
                findings.append(
                    Finding(
                        file=path,
                        line=lineno,
                        severity=BLOCKING,
                        rule="Claude model ids in code are the latest models",
                        message=(
                            f"`{model_id}` is not one of the latest models ({', '.join(latest)}). Everything runs on "
                            f"the latest models; a default or an example names one of them."
                        ),
                        mirror=LATEST_MODELS_PATH,
                    )
                )
    return findings


_LIKE_PREFIXES = ("src/", "app/", "services/", "connectors/", "cli/")
_SQL_LIKE_RE = re.compile(r"(?<![:\w(])i?like\b(?!\s+(?:any|all)\b)", re.IGNORECASE)
_SQL_STOP_WORD_RE = re.compile(
    r"(?<![:\w(])(?:i?like|and|or|then|when|else|end|where|order|group|limit|offset|having|union|returning"
    r"|from|join|on|as|select|set|values|into)\b",
    re.IGNORECASE,
)
_SPHINX_ROLE_RE = re.compile(r"(?::\w+)+:`[^`]*`")
_SQL_MASKED_RE = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|/\*.*?\*/", re.DOTALL)
_SQL_EMPTY_ESCAPE_RE = re.compile(r"(?<![:\w(])ESCAPE\s+''(?!')", re.IGNORECASE)
_SQL_NAMED_BIND_RE = re.compile(r"(?<![\w:]):(?:[A-Za-z_]\w*|\{)|%s|%\(\w+\)s")
_SQL_LEADING_POSITIONAL_RE = re.compile(r"^\s+(?:\w*\(\s*)*\?|\?\s*\|\||\|\|\s*\?")
_SQL_CONTEXT_RE = re.compile(r"\b(?:select|where|from|join|update|delete)\b", re.IGNORECASE)
_SQL_ESCAPE_RE = re.compile(r"(?<![:\w(])ESCAPE\b", re.IGNORECASE)
_PY_STRING_RE = re.compile(r"^[A-Za-z]*(\"\"\"|'''|\"|')(?P<body>.*)\1$", re.DOTALL)
_ORM_LIKE_METHODS = frozenset({"like", "ilike"})
_JOINING_TOKENS = frozenset({"NL", "COMMENT"})
LIKE_RULE_DOC = (
    ".claude/skills/agnes-conventions/references/security.md#17-a-like-pattern-from-a-value-escapes-its-wildcards"
)


def _blank_except_newlines(match: re.Match) -> str:
    return "".join("\n" if char == "\n" else " " for char in match.group())


def _string_value(token: str) -> str:
    match = _PY_STRING_RE.match(token)
    body = match.group("body") if match else token
    prefix = token[: match.start(1)].lower() if match else ""
    if "r" in prefix or "b" in prefix:
        return body
    try:
        value = ast.literal_eval(token)
    except (ValueError, SyntaxError):
        return body
    return value if isinstance(value, str) else body


def _string_expressions(source: str) -> list[list[tuple[int, str, bool]]]:
    expressions: list[list[tuple[int, str, bool]]] = []
    current: list[tuple[int, str, bool]] = []
    fstring_starts: list[tuple[int, int]] = []
    lines = source.splitlines(keepends=True)
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            name = tokenize.tok_name[token.type]
            if fstring_starts and name != "FSTRING_START" and name != "FSTRING_END":
                continue
            if name == "STRING":
                single_line = token.start[0] == token.end[0]
                value = _string_value(token.string) if single_line else _PY_STRING_RE.sub(r"\g<body>", token.string)
                current.append((token.start[0], value, single_line))
            elif name == "FSTRING_START":
                fstring_starts.append(token.end)
            elif name == "FSTRING_END":
                start = fstring_starts.pop()
                if fstring_starts:
                    continue
                (start_row, start_col), (end_row, end_col) = start, token.start
                if start_row == end_row:
                    body = lines[start_row - 1][start_col:end_col]
                else:
                    body = lines[start_row - 1][start_col:] + "".join(lines[start_row : end_row - 1])
                    body += lines[end_row - 1][:end_col]
                current.append((start_row, body, start_row == end_row))
            elif name not in _JOINING_TOKENS and current:
                expressions.append(current)
                current = []
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return []
    if current:
        expressions.append(current)
    return expressions


def _expression_text(parts: list[tuple[int, str, bool]]) -> tuple[str, list[int]]:
    text = ""
    line_of: list[int] = []
    for start, body, single_line in parts:
        row = start
        for char in body:
            text += char
            line_of.append(row)
            if char == "\n" and not single_line:
                row += 1
    return text, line_of


def _operand_end(rest: str) -> int:
    depth = 0
    for index, char in enumerate(rest):
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return index
            depth -= 1
        elif char == "," and depth == 0:
            return index
        elif depth == 0 and _SQL_STOP_WORD_RE.match(rest, index):
            return index
    return len(rest)


def _sql_like_spans(text: str) -> list[tuple[int, int]]:
    masked = _SPHINX_ROLE_RE.sub(_blank_except_newlines, text)
    empty_escapes = [found.start() for found in _SQL_EMPTY_ESCAPE_RE.finditer(masked)]
    masked = _SQL_MASKED_RE.sub(_blank_except_newlines, masked)
    positional_context = _SQL_CONTEXT_RE.search(masked) is not None
    spans: list[tuple[int, int]] = []
    for match in _SQL_LIKE_RE.finditer(masked):
        rest = masked[match.end() :]
        operand = rest[: _operand_end(rest)]
        bound = _SQL_NAMED_BIND_RE.search(operand) or (
            "?" in operand
            if match.group().isupper() or positional_context
            else _SQL_LEADING_POSITIONAL_RE.search(operand)
        )
        operand_end = match.end() + len(text[match.end() : match.end() + len(operand)].rstrip())
        escaped = _SQL_ESCAPE_RE.search(operand) and not any(
            match.end() <= start < operand_end for start in empty_escapes
        )
        if bound and not escaped:
            spans.append((match.start(), operand_end))
    return spans


def _sql_like_lines(source: str, added_linenos: set[int]) -> set[int]:
    hits: set[int] = set()
    for parts in _string_expressions(source):
        text, line_of = _expression_text(parts)
        for start, end in _sql_like_spans(text):
            rows = sorted({line_of[index] for index in range(start, max(start + 1, end)) if index < len(line_of)})
            added = [row for row in rows if row in added_linenos]
            if added:
                hits.add(added[0])
    return hits


def _call_argument(node: ast.Call, position: int, keyword: str) -> ast.expr | None:
    for item in node.keywords:
        if item.arg == keyword:
            return item.value
    return node.args[position] if len(node.args) > position else None


def _orm_like_spans(tree: ast.Module) -> list[tuple[int, int | None]]:
    spans: list[tuple[int, int | None]] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _ORM_LIKE_METHODS
        ):
            continue
        pattern = _call_argument(node, 0, "other")
        if pattern is None or (isinstance(pattern, ast.Constant) and isinstance(pattern.value, (str, bytes))):
            continue
        escape = _call_argument(node, 1, "escape")
        if escape is not None and not (isinstance(escape, ast.Constant) and escape.value in (None, "")):
            continue
        spans.append((node.lineno, node.end_lineno))
    return spans


def _source_for(lines: list[tuple[int, str]], source: str | None) -> str:
    if source:
        return source
    numbered = dict(lines)
    return "\n".join(numbered.get(n, "") for n in range(1, max(numbered, default=0) + 1)) + "\n"


def check_like_escape(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if not path.endswith(".py") or not path.startswith(_LIKE_PREFIXES) or "/tests/" in path:
            continue
        source = _source_for(lines, sources.get(path))
        added_linenos = {n for n, _ in lines}
        hits = _sql_like_lines(source, added_linenos)
        tree = _parse(source)
        if tree is not None:
            hits |= {n for start, end in _orm_like_spans(tree) if (n := _first_added_line(start, end, added_linenos))}
        for lineno in sorted(hits):
            findings.append(
                Finding(
                    file=path,
                    line=lineno,
                    severity=WARN,
                    rule="a LIKE pattern built from a value escapes its wildcards",
                    message=(
                        "A LIKE or ILIKE whose pattern comes from a bound value has no ESCAPE, so a `%` or `_` "
                        "in the value may match anything (an admin filter for `query_local` also matched "
                        "`query.local`). For a case-sensitive prefix use `starts_with(column, prefix)`; otherwise "
                        "escape `\\`, `%` and `_` in the literal value and add `ESCAPE '\\'` (`escape=\"\\\\\"` in "
                        "SQLAlchemy). A pattern a person types on purpose keeps its wildcards and still gets the "
                        "ESCAPE clause."
                    ),
                    mirror=LIKE_RULE_DOC,
                )
            )
    return findings


CLI_PACKAGE_PREFIX = "cli/"
TYPER_CHOICE_EXAMPLE = "cli/commands/data_apps.py"


def _standalone_click(name: str) -> bool:
    return name == "click" or name.startswith("click.")


def _standalone_click_imports_of(node: ast.AST) -> list[tuple[str, int, int | None]]:
    if isinstance(node, ast.Import):
        return [(a.name, node.lineno, node.end_lineno) for a in node.names if _standalone_click(a.name)]
    if isinstance(node, ast.ImportFrom) and node.module and not node.level and _standalone_click(node.module):
        return [(node.module, node.lineno, node.end_lineno)]
    return []


def check_cli_click_imports(added: dict[str, list[tuple[int, str]]], sources: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if not path.startswith(CLI_PACKAGE_PREFIX) or not path.endswith(".py"):
            continue
        source = sources.get(path) or ""
        if "click" not in source:
            continue
        tree = _parse(source)
        if tree is None:
            continue
        added_linenos = {n for n, _ in lines}
        for node in ast.walk(tree):
            for module, start, end in _standalone_click_imports_of(node):
                lineno = _first_added_line(start, end, added_linenos)
                if lineno is None:
                    continue
                findings.append(
                    Finding(
                        file=path,
                        line=lineno,
                        severity=BLOCKING,
                        rule="the CLI uses Typer's API, never the standalone click package",
                        message=(
                            f"`{module}` is the standalone click package. Typer 0.26 and later vendors its own "
                            f"click, and a CLI installed from the wheel gets the newest Typer, so click's classes "
                            f"and exceptions are not the ones Typer uses: a `click.Choice` renders as `<function>` "
                            f"and its error escapes as an internal CLI error, and `except click.exceptions.Exit` "
                            f"never matches. Use Typer's own API instead: `typer.Exit`, `typer.Abort`, "
                            f"`typer.BadParameter`, `typer.prompt`, and a StrEnum or Enum annotation for an option "
                            f"with fixed values."
                        ),
                        mirror=TYPER_CHOICE_EXAMPLE,
                    )
                )
    return findings


@dataclass(frozen=True)
class _OsBindings:
    os: frozenset[str]
    getenv: frozenset[str]
    environ: frozenset[str]


def _os_bindings(tree: ast.Module) -> _OsBindings:
    os_names, getenv_names, environ_names = {"os"}, set(), set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            os_names.update(alias.asname or alias.name for alias in node.names if alias.name == "os")
        elif isinstance(node, ast.ImportFrom) and node.module == "os" and not node.level:
            for alias in node.names:
                if alias.name == "getenv":
                    getenv_names.add(alias.asname or alias.name)
                elif alias.name == "environ":
                    environ_names.add(alias.asname or alias.name)
    return _OsBindings(frozenset(os_names), frozenset(getenv_names), frozenset(environ_names))


def _is_environ(node: ast.AST, bindings: _OsBindings) -> bool:
    if isinstance(node, ast.Name):
        return node.id in bindings.environ
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id in bindings.os
    )


def _env_read_signal(node: ast.AST, bindings: _OsBindings) -> tuple[ast.expr, ast.expr | None] | None:
    if isinstance(node, ast.Call):
        func = node.func
        is_read = (
            (
                isinstance(func, ast.Attribute)
                and func.attr in {"get", "setdefault"}
                and _is_environ(func.value, bindings)
            )
            or (
                isinstance(func, ast.Attribute)
                and func.attr == "getenv"
                and isinstance(func.value, ast.Name)
                and func.value.id in bindings.os
            )
            or (isinstance(func, ast.Name) and func.id in bindings.getenv)
        )
        if not is_read:
            return None
        keyword = next((kw.value for kw in node.keywords if kw.arg == "key"), None)
        return func, node.args[0] if node.args else keyword
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and _is_environ(node.value, bindings):
        return node.value, node.slice
    if (
        isinstance(node, ast.AugAssign)
        and isinstance(node.target, ast.Subscript)
        and _is_environ(node.target.value, bindings)
    ):
        return node.target.value, node.target.slice
    return None


def _python_env_reads(tree: ast.Module) -> list[tuple[list[tuple[int, int | None]], str | None]]:
    bindings = _os_bindings(tree)
    reads: list[tuple[list[tuple[int, int | None]], str | None]] = []
    for node in ast.walk(tree):
        signal = _env_read_signal(node, bindings)
        if signal is None:
            continue
        operation, argument = signal
        spans = [(operation.lineno, operation.end_lineno)]
        if argument is not None:
            spans.append((argument.lineno, argument.end_lineno))
        name = argument.value if isinstance(argument, ast.Constant) and isinstance(argument.value, str) else None
        reads.append((spans, name))
    return reads


def env_names_read(path: str, content: str) -> set[str]:
    if path == ENV_TEMPLATE_PATH:
        return {m.group(1) for line in content.splitlines() if (m := _ENV_TEMPLATE_ENTRY_RE.match(line))}
    tree = _parse(content) if path.endswith(".py") else None
    if tree is None:
        return set()
    return {name for _, name in _python_env_reads(tree) if name is not None}


def _env_read_names(text: str) -> list[str | None]:
    names: list[str | None] = []
    for match in [*_ENV_CALL_RE.finditer(text), *_ENV_SUBSCRIPT_RE.finditer(text)]:
        literal = _ENV_LITERAL_RE.match(match.group(1).strip())
        names.append(literal.group(1) if literal else None)
    return names


def _added_env_reads(lines: list[tuple[int, str]], source: str | None) -> list[tuple[int, str | None]]:
    tree = _parse(source)
    if tree is None:
        return [(n, name) for n, text in lines for name in _env_read_names(text)]
    added_linenos = {n for n, _ in lines}
    reads: list[tuple[int, str | None]] = []
    for spans, name in _python_env_reads(tree):
        lineno = _first_added_in(spans, added_linenos)
        if lineno is not None:
            reads.append((lineno, name))
    return sorted(reads, key=lambda read: read[0])


def _env_finding(path: str, lineno: int, name: str | None) -> Finding:
    subject = f"`{name}`" if name else "an environment variable with a computed name"
    return Finding(
        file=path,
        line=lineno,
        severity=WARN,
        rule="New setting or secret → instance.yaml overlay or vault, not an environment variable",
        message=(
            f"This adds {subject} as a configuration source. A setting is an `instance.yaml` key read with "
            f"`get_value(...)` on every call and editable in /admin/server-config; a secret is a vault row "
            f"read with `system_secrets_repo().get(...)`. Only tier-0 bootstrap values stay in the "
            f"environment, and the PR description says why."
        ),
        mirror="app/instance_config.py get_value / docs/CONFIGURATION.md#adding-a-configuration-value-or-secret",
    )


def check_new_env_reads(
    added: dict[str, list[tuple[int, str]]],
    is_existing: Callable[[str], bool],
    sources: dict[str, str] | None = None,
) -> list[Finding]:
    findings: list[Finding] = []
    for path, lines in added.items():
        if path == ENV_TEMPLATE_PATH:
            for lineno, text in lines:
                entry = _ENV_TEMPLATE_ENTRY_RE.match(text)
                if entry and entry.group(1) not in TIER_ZERO_ENV and not is_existing(entry.group(1)):
                    findings.append(_env_finding(path, lineno, entry.group(1)))
            continue
        if not path.endswith(".py") or not path.startswith(_ENV_READ_PREFIXES):
            continue
        for lineno, name in _added_env_reads(lines, (sources or {}).get(path)):
            if name is not None and (name in TIER_ZERO_ENV or is_existing(name)):
                continue
            findings.append(_env_finding(path, lineno, name))
    return findings


# ---------------------------------------------------------------------------
# git glue
# ---------------------------------------------------------------------------


SHIPPED_MARKER_PREFIX = "migrations/shipped/"
SHIPPED_MARKER_README = "README"
RENUMBERED_REPAIR_PREFIX = "migrations/renumbered/"
MIGRATION_VERSIONS_PREFIX = "migrations/versions/"


def _revision_parents(source: str) -> tuple[str | None, frozenset[str], int]:
    revision: str | None = None
    parents: frozenset[str] = frozenset()
    line = 1
    tree = _parse(source)
    for node in tree.body if tree else []:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        target = node.targets[0] if isinstance(node, ast.Assign) else node.target
        name = getattr(target, "id", None)
        if name not in {"revision", "down_revision"}:
            continue
        value = ast.literal_eval(node.value)
        if name == "revision":
            revision = value
        else:
            parents = frozenset((value,) if isinstance(value, str) else value or ())
            line = node.lineno
    return revision, parents, line


def check_migration_reparented(base_sources: list[str], changed: dict[str, str]) -> list[Finding]:
    graph = {revision: parents for revision, parents, _ in map(_revision_parents, base_sources) if revision}
    findings: list[Finding] = []
    for path, source in changed.items():
        revision, parents, line = _revision_parents(source)
        if revision not in graph:
            continue
        reachable: set[str] = set()
        queue = list(graph[revision])
        while queue:
            parent = queue.pop()
            if parent not in reachable:
                reachable.add(parent)
                queue.extend(graph.get(parent, ()))
        added = sorted(parents - reachable)
        if added:
            findings.append(
                Finding(
                    file=path,
                    line=line,
                    severity=BLOCKING,
                    rule="migration-reparented",
                    message=(
                        f"revision {revision!r} is already on the base branch and gains parent(s) {added}. A database "
                        "that ran it counts them as applied and skips them without an error. Keep down_revision."
                    ),
                    mirror="docs/migrations.md -> A revision on more than one branch",
                )
            )
    return findings


def _reparented_inputs(name_status: str, base: str) -> tuple[list[str], dict[str, str]]:
    changed: dict[str, str] = {}
    for line in name_status.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0][:1] not in {"M", "R"}:
            continue
        old, new = parts[1], parts[-1]
        if not new.startswith(MIGRATION_VERSIONS_PREFIX) or not new.endswith(".py"):
            continue
        source = _read_or_empty(REPO_ROOT / new)
        if _revision_parents(source)[1] != _revision_parents(_git_or_empty("show", f"{base}:{old}"))[1]:
            changed[new] = source
    if not changed:
        return [], {}
    archive = subprocess.run(
        ["git", "archive", base, MIGRATION_VERSIONS_PREFIX], cwd=REPO_ROOT, capture_output=True, check=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        sources = [tar.extractfile(m).read().decode("utf-8") for m in tar if m.isfile() and m.name.endswith(".py")]
    return sources, changed


def _migration_parent_findings(base: str) -> list[Finding]:
    return check_migration_reparented(*_reparented_inputs(_git("diff", "--name-status", "-M", base), base))


def check_shipped_markers(name_status: str) -> list[Finding]:
    findings: list[Finding] = []
    for line in name_status.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0][:1] not in {"D", "R"}:
            continue
        old = parts[1]
        if old.startswith(RENUMBERED_REPAIR_PREFIX) and old.endswith(".json"):
            findings.append(
                Finding(
                    file=old,
                    line=1,
                    severity=BLOCKING,
                    rule="renumbered-revision-repair-append-only",
                    message=(
                        f"boot repair {old!r} was {'deleted' if parts[0] == 'D' else 'renamed'}. A database may "
                        "still be stamped at its key; repairs are only ever added or updated (issue #2086)."
                    ),
                    mirror="docs/migrations.md",
                )
            )
            continue
        name = old[len(SHIPPED_MARKER_PREFIX) :]
        if not old.startswith(SHIPPED_MARKER_PREFIX) or "/" in name or name == SHIPPED_MARKER_README:
            continue
        verb = "deleted" if parts[0] == "D" else "renamed"
        findings.append(
            Finding(
                file=old,
                line=1,
                severity=BLOCKING,
                rule="shipped-revision-marker-append-only",
                message=(
                    f"shipped revision marker {name!r} was {verb}. A shipped Alembic revision id is a promise "
                    "that some database may be stamped with it; markers are only ever added (issue #2086)."
                ),
                mirror="docs/migrations.md",
            )
        )
    return findings


LABELS_PATH = ".github/backlog/labels.yml"
_PREFIX_LINE = re.compile(r"^\s*- prefix:\s*(?P<prefix>.*?)\s*$")
_PREDATES_LINE = re.compile(r"^\s*predates_pattern:\s*(?P<value>.*)$")
_PATTERN_LINE = re.compile(r"^\s*(?:name_pattern|label_description_pattern):")


@dataclass
class _PrefixEntry:
    has_pattern: bool = False
    exemptions: dict[str, str] | None = None
    exemptions_line: int = 0


def _unquote(value: str) -> str | None:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value and not any(ch in value for ch in "\"'#{}[],"):
        return value
    return None


def _label_prefix_entries(text: str) -> tuple[dict[str, _PrefixEntry], list[int]]:
    entries: dict[str, _PrefixEntry] = {}
    unreadable: list[int] = []
    current: _PrefixEntry | None = None
    in_prefixes = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line and not line[0].isspace() and not line.startswith("#"):
            in_prefixes = line.rstrip() == "prefixes:"
            current = None
            continue
        if not in_prefixes:
            continue
        prefix_match = _PREFIX_LINE.match(line)
        if prefix_match:
            prefix = _unquote(prefix_match.group("prefix"))
            if prefix is None:
                unreadable.append(lineno)
                current = None
                continue
            current = entries.setdefault(prefix, _PrefixEntry())
            continue
        if _PATTERN_LINE.match(line) and current is not None:
            current.has_pattern = True
            continue
        predates_match = _PREDATES_LINE.match(line)
        if not predates_match:
            continue
        try:
            value = json.loads(predates_match.group("value"))
        except json.JSONDecodeError:
            value = None
        readable = isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())
        if current is None or not readable:
            unreadable.append(lineno)
            continue
        current.exemptions = value
        current.exemptions_line = lineno
    return entries, unreadable


def _exemption_finding(lineno: int, message: str) -> Finding:
    return Finding(
        file=LABELS_PATH,
        line=lineno,
        severity=BLOCKING,
        rule="label-pattern-exemptions-only-shrink",
        message=message,
        mirror=LABELS_PATH,
    )


def check_label_exemptions(base_text: str, head_text: str) -> list[Finding]:
    if not head_text:
        return []
    head, unreadable = _label_prefix_entries(head_text)
    base, _ = _label_prefix_entries(base_text)
    findings = [
        _exemption_finding(
            lineno,
            "a prefix or predates_pattern line this check cannot read; keep '- prefix: \"<prefix>\"' and "
            "predates_pattern as a one-line JSON mapping of label name to description digest under its prefix.",
        )
        for lineno in unreadable
    ]
    for prefix, entry in head.items():
        if not entry.exemptions:
            continue
        before = base.get(prefix, _PrefixEntry())
        if before.exemptions is None and not before.has_pattern:
            continue
        allowed = before.exemptions or {}
        grown = sorted(name for name, digest in entry.exemptions.items() if allowed.get(name) != digest)
        if grown:
            findings.append(
                _exemption_finding(
                    entry.exemptions_line,
                    f"{prefix}* exemptions added or changed: {grown}. Exemptions are set only in the change that "
                    "introduces the prefix's patterns; afterwards an exempt label keeps its description and the "
                    "list only shrinks.",
                )
            )
    return findings


def check_desktop_parity_ledger(changed_paths: list[str], *, repo_root: Path = REPO_ROOT) -> list[Finding]:
    problems = ledger_problems(repo_root)
    if problems is None:
        return []
    invalid, dangling = problems
    edited = DESKTOP_PARITY_LEDGER in changed_paths
    mirror = "python3 scripts/dev/desktop_parity.py validate"
    findings = [Finding(DESKTOP_PARITY_LEDGER, 1, BLOCKING, "desktop-parity-ledger", m, mirror) for m in invalid]
    severity = BLOCKING if edited else WARN
    findings += [
        Finding(
            DESKTOP_PARITY_LEDGER,
            1,
            severity,
            "desktop-parity-ledger",
            m if edited else f"{m} (not blocking: this change does not edit the ledger, the next parity review does)",
            mirror,
        )
        for m in dangling
    ]
    return findings


def check_css_unused() -> list[Finding]:
    added, gone = css_unused.compare(css_unused.census(), css_unused.read_snapshot())
    snapshot = str(css_unused.SNAPSHOT_PATH.relative_to(REPO_ROOT))
    fix = "python3 scripts/css_unused.py --write"
    return [
        *(
            Finding(
                snapshot,
                1,
                BLOCKING,
                "css-unused",
                f"{entry} is defined in app/web/static but nothing uses it: delete its rules, or keep its consumer",
                fix,
            )
            for entry in added
        ),
        *(
            Finding(snapshot, 1, BLOCKING, "css-unused", f"{entry} is no longer unused: drop it from the snapshot", fix)
            for entry in gone
        ),
    ]


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def on_prototype_branch() -> bool:
    names = (os.environ.get("GITHUB_HEAD_REF", ""), _git_or_empty("rev-parse", "--abbrev-ref", "HEAD").strip())
    return any(name.startswith(PROTOTYPE_BRANCH_PREFIX) for name in names)


def _git_or_empty(*args: str) -> str:
    try:
        return _git(*args)
    except subprocess.CalledProcessError:
        return ""


def _read_or_empty(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _resolve_base(explicit: str | None) -> str:
    if explicit:
        _git("rev-parse", "--verify", explicit)  # raises → exit 2 upstream
        return explicit
    merge_base = _git_or_empty("merge-base", "origin/main", "HEAD").strip()
    return merge_base or "HEAD"


def _untracked_files() -> list[str]:
    out = _git_or_empty("ls-files", "--others", "--exclude-standard")
    return [line for line in out.splitlines() if line.strip()]


def _added_from_untracked(paths: list[str]) -> dict[str, list[tuple[int, str]]]:
    """An untracked file is 100% added lines — the diff never mentions it."""
    added: dict[str, list[tuple[int, str]]] = {}
    for path in paths:
        candidate = REPO_ROOT / path
        scanned = candidate.suffix in {".py", ".md", *_WHOLE_LINE_COMMENT_BY_SUFFIX}
        if not candidate.is_file() or not (scanned or _PINNED_COPY_TEST_PATH_RE.match(path)):
            continue
        try:
            text = candidate.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        added[path] = list(enumerate(text.splitlines(), start=1))
    return added


def _version_bumped(base: str) -> bool:
    before = _VERSION_RE.search(_git_or_empty("show", f"{base}:pyproject.toml"))
    head_file = REPO_ROOT / "pyproject.toml"
    after = _VERSION_RE.search(head_file.read_text(encoding="utf-8")) if head_file.is_file() else None
    if before is None or after is None:
        return False
    return before.group(1) != after.group(1)


def _env_name_exists_at(base: str) -> Callable[[str], bool]:
    cache: dict[str, bool] = {}

    def exists(name: str) -> bool:
        if name not in cache:
            hits = _git_or_empty(
                "grep",
                "-l",
                "-w",
                "-F",
                "-e",
                name,
                base,
                "--",
                "app",
                "src",
                "services",
                "connectors",
                "cli",
                "config",
            )
            paths = [line.split(":", 1)[1] for line in hits.splitlines() if ":" in line]
            cache[name] = any(name in env_names_read(path, _git_or_empty("show", f"{base}:{path}")) for path in paths)
        return cache[name]

    return exists


def check_sharepoint_read_guards(
    added: dict[str, list[tuple[int, str]]],
    sources: dict[str, str],
    numstat: str,
    sp_models_source: str | None,
) -> list[Finding]:
    return [
        Finding(path, line, BLOCKING, rule, message, mirror)
        for path, line, rule, message, mirror in check_read_guards(added, sources, numstat, sp_models_source)
    ]


def collect_findings(base: str, *, agent_rules_only: bool = False) -> list[Finding]:
    """Run every check against the working tree as of ``base``."""
    changed = [p for p in _git_or_empty("diff", "--name-only", base).splitlines() if p.strip()]
    untracked = _untracked_files()
    changed_paths = sorted(set(changed) | set(untracked))

    added = parse_added_lines(_git_or_empty("diff", "-U0", base))
    added.update(_added_from_untracked(untracked))

    sources: dict[str, str] = {}
    for path in added:
        candidate = REPO_ROOT / path
        if candidate.is_file() and candidate.suffix == ".py":
            sources[path] = candidate.read_text(encoding="utf-8", errors="ignore")

    order = {BLOCKING: 0, WARN: 1}
    agent_rule_findings = [
        *check_code_comments(added, sources),
        *check_raw_page_headings(added),
        *check_pinned_copy(added, sources),
        *check_cloud_provider_dependencies(added, sources),
        *check_new_env_reads(added, _env_name_exists_at(base), sources),
        *check_async_route_blocking_repo(added, sources),
        *check_async_blocking_on_added_lines(added, sources),
        *check_markitdown_imports(added, sources),
        *check_stale_model_ids(added, latest_models(_read_or_empty(REPO_ROOT / LATEST_MODELS_PATH))),
        *check_cli_click_imports(added, sources),
        *check_like_escape(added, sources),
    ]
    if agent_rules_only:
        return sorted(agent_rule_findings, key=lambda f: (order[f.severity], f.file, f.line))

    resource_types_file = REPO_ROOT / RESOURCE_TYPES_PATH
    changelog_file = REPO_ROOT / CHANGELOG_PATH
    added_paths = set(_git_or_empty("diff", "--name-only", "--diff-filter=A", base).splitlines()) | set(untracked)
    added_fragments = {
        p: (REPO_ROOT / p).read_text(encoding="utf-8", errors="ignore")
        for p in sorted(added_paths)
        if _is_changelog_fragment(p) and (REPO_ROOT / p).is_file()
    }

    findings: list[Finding] = []
    if resource_types_file.is_file():
        findings += check_resource_type_registry(resource_types_file.read_text(encoding="utf-8"))
    if changelog_file.is_file() and not on_prototype_branch():
        findings += check_changelog(
            base_changelog=_git_or_empty("show", f"{base}:{CHANGELOG_PATH}"),
            head_changelog=changelog_file.read_text(encoding="utf-8"),
            changed_paths=changed_paths,
            added_fragments=added_fragments,
            version_bumped=_version_bumped(base),
        )
    snapshot_pair = (
        (_git_or_empty("show", f"{base}:{OPENAPI_SNAPSHOT_PATH}"), _read_or_empty(REPO_ROOT / OPENAPI_SNAPSHOT_PATH))
        if OPENAPI_SNAPSHOT_PATH in changed_paths
        else ("", "")
    )
    findings += check_openapi_spa_types(changed_paths, *snapshot_pair)
    findings += check_remote_suite_contracts(changed_paths, *snapshot_pair, remote_suite_sources)
    name_status = _git_or_empty("diff", "--name-status", "-M", base)
    findings += check_shipped_markers(name_status)
    findings += _migration_parent_findings(base)
    findings += check_desktop_parity_ledger(changed_paths)
    findings += check_css_unused()
    findings += check_label_exemptions(
        _git_or_empty("show", f"{base}:{LABELS_PATH}"),
        _read_or_empty(REPO_ROOT / LABELS_PATH),
    )
    findings += check_scope_flags(added, sources)
    findings += check_product_event_attrs(added, sources, _read_or_empty(REPO_ROOT / PRODUCT_EVENT_SCHEMA_PATH))
    findings += check_remote_attach(added)
    findings += check_entity_scoped_authz(added, sources)
    findings += check_sharepoint_read_guards(
        added,
        sources,
        _git_or_empty("diff", "--numstat", base),
        _read_or_empty(REPO_ROOT / SP_MODELS_PATH),
    )
    findings += agent_rule_findings

    return sorted(findings, key=lambda f: (order[f.severity], f.file, f.line))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the CONTRIBUTING.md sync-map rows CI does not guard.")
    parser.add_argument(
        "--base",
        default=None,
        help="Base ref (default: merge-base with origin/main). `--base HEAD` checks only uncommitted work.",
    )
    parser.add_argument("--json", action="store_true", help="Machine-readable output.")
    parser.add_argument(
        "--agent-rules",
        action="store_true",
        help="Run only the agent-rule checks: added comments, cloud-provider dependencies, new environment reads.",
    )
    parser.add_argument(
        "--annotations", action="store_true", help="Print findings as GitHub Actions workflow annotations."
    )
    parser.add_argument(
        "--migration-parents",
        action="store_true",
        help="Run only migration-reparented: a revision on the base must not gain a parent.",
    )
    args = parser.parse_args(argv)

    try:
        base = _resolve_base(args.base)
        findings = (
            _migration_parent_findings(base)
            if args.migration_parents
            else collect_findings(base, agent_rules_only=args.agent_rules)
        )
    except subprocess.CalledProcessError as exc:
        print(f"verify-syncmap: git failed: {exc.stderr or exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"verify-syncmap: {exc}", file=sys.stderr)
        return 2

    blocking = [f for f in findings if f.severity == BLOCKING]

    if args.json:
        print(json.dumps({"base": base, "findings": [asdict(f) for f in findings]}, indent=2))
        return 1 if blocking else 0

    if not findings:
        print(f"verify-syncmap: clean (base {base})")
        return 0

    for finding in findings:
        if args.annotations:
            print(finding.annotation())
        else:
            print(finding.render())
            print()

    warns = len(findings) - len(blocking)
    print(f"verify-syncmap: {len(blocking)} blocking, {warns} warning (base {base})")
    return 1 if blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())
