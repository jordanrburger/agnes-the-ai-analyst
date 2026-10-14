#!/usr/bin/env python3
"""Take a Postgres app-state database back to the revision set of a release.

``alembic downgrade -1`` and ``<rev>-1`` are not safe on a revision graph:
with several heads they revert an arbitrary branch, fail with "Ambiguous
walk", or revert more than one revision. This helper reverts exactly one
revision per step, always one that no other applied revision still depends
on, until everything the database has applied is part of the target.

The target is the closure of a release's heads, given either as a git ref
(``--target-ref v1.6.0``: ``migrations/versions`` at that ref is parsed
statically with ``ast``, never imported) or as explicit head ids
(``--target-rev``). A target whose closure names a revision the source does
not define is refused. A database revision the current migrations directory
does not know is refused too, and so is a target revision the database
has not applied (a downgrade cannot install it).

Stop every app process before running it; it does not take a lock.
"""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERSIONS_DIR = "migrations/versions"

Graph = Mapping[str, frozenset[str]]


class DowngradeError(Exception):
    pass


def _as_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value)  # type: ignore[attr-defined]


def parse_revision_source(source: str) -> tuple[str, frozenset[str]] | None:
    values: dict[str, object] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            name, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, node.value
        else:
            continue
        if name in ("revision", "down_revision", "depends_on"):
            values[name] = ast.literal_eval(value)
    if "revision" not in values:
        return None
    deps = set(_as_tuple(values.get("down_revision"))) | set(_as_tuple(values.get("depends_on")))
    return str(values["revision"]), frozenset(deps)


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=REPO_ROOT, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise DowngradeError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def graph_from_git_ref(ref: str) -> Graph:
    if ref.startswith("-"):
        raise DowngradeError(f"invalid git ref {ref!r}")
    paths = _git("ls-tree", "--name-only", f"{ref}:{VERSIONS_DIR}").split()
    graph: dict[str, frozenset[str]] = {}
    for name in paths:
        if not name.endswith(".py") or name == "__init__.py":
            continue
        parsed = parse_revision_source(_git("show", f"{ref}:{VERSIONS_DIR}/{name}"))
        if parsed is not None:
            graph[parsed[0]] = parsed[1]
    if not graph:
        raise DowngradeError(f"no revisions found at {ref}:{VERSIONS_DIR}")
    return graph


def graph_heads(graph: Graph) -> set[str]:
    depended_on = {d for deps in graph.values() for d in deps}
    return set(graph) - depended_on


def closure(graph: Graph, roots: Iterable[str]) -> set[str]:
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        rev = stack.pop()
        if rev in seen:
            continue
        if rev not in graph:
            raise DowngradeError(f"revision {rev!r} is not defined in the revision graph")
        seen.add(rev)
        stack.extend(graph[rev])
    return seen


def next_revert(graph: Graph, applied: set[str], target: set[str]) -> str | None:
    extra = applied - target
    if not extra:
        return None
    removable = sorted(r for r in extra if not any(r in graph[o] for o in applied if o != r))
    if not removable:
        raise DowngradeError("no revertable revision found: dependency cycle among applied revisions")
    return removable[-1]


def plan_steps(graph: Graph, applied: set[str], target: set[str]) -> list[str]:
    steps: list[str] = []
    current = set(applied)
    while (rev := next_revert(graph, current, target)) is not None:
        steps.append(rev)
        current.discard(rev)
    return steps


def require_target_applied(target: set[str], applied: set[str]) -> None:
    missing = sorted(target - applied)
    if missing:
        raise DowngradeError(f"target revisions are not applied in the database, nothing to revert to: {missing}")


def local_graph(script) -> Graph:
    graph: dict[str, frozenset[str]] = {}
    for rev in script.revision_map._revision_map.values():
        if rev is None:
            continue
        graph[rev.revision] = frozenset(_as_tuple(rev.down_revision) + _as_tuple(rev.dependencies))
    return graph


def _alembic_config(url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = url
    cfg.attributes["configure_logger"] = False
    return cfg


def _db_heads(url: str) -> set[str]:
    import sqlalchemy as sa
    from alembic.runtime.migration import MigrationContext

    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            return set(MigrationContext.configure(conn).get_current_heads())
    finally:
        engine.dispose()


def _revert_one(cfg, script, rev_id: str) -> None:
    from alembic.runtime.environment import EnvironmentContext
    from alembic.runtime.migration import MigrationStep

    rev = script.get_revision(rev_id)

    def fn(heads, context):
        return [MigrationStep.downgrade_from_script(script.revision_map, rev)]

    with EnvironmentContext(cfg, script, fn=fn, as_sql=False, starting_rev=None, destination_rev=None):
        script.run_env()


def resolve_target(target_ref: str | None, target_revs: list[str], local: Graph) -> set[str]:
    if bool(target_ref) == bool(target_revs):
        raise DowngradeError("give exactly one of --target-ref or --target-rev")
    if target_ref:
        graph = graph_from_git_ref(target_ref)
        return closure(graph, graph_heads(graph))
    return closure(local, target_revs)


def downgrade(url: str, target_ref: str | None, target_revs: list[str], dry_run: bool) -> list[str]:
    from alembic.script import ScriptDirectory

    cfg = _alembic_config(url)
    script = ScriptDirectory.from_config(cfg)
    graph = local_graph(script)
    target = resolve_target(target_ref, target_revs, graph)

    heads = _db_heads(url)
    unknown = sorted(h for h in heads if h not in graph)
    if unknown:
        raise DowngradeError(f"database holds revisions this migrations directory does not know: {unknown}")
    applied = closure(graph, heads)
    require_target_applied(target, applied)

    steps = plan_steps(graph, applied, target)
    if dry_run:
        return steps
    done: list[str] = []
    for rev_id in steps:
        _revert_one(cfg, script, rev_id)
        done.append(rev_id)
        expected = applied - set(done)
        actual = closure(graph, _db_heads(url))
        if actual != expected:
            raise DowngradeError(f"after reverting {rev_id} the applied set is not what was planned")
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--target-ref", help="git ref whose migrations/versions defines the target, e.g. v1.6.0")
    parser.add_argument("--target-rev", action="append", default=[], help="a head id of the target set (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="print the planned steps and change nothing")
    args = parser.parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("error: set DATABASE_URL", file=sys.stderr)
        return 2
    try:
        steps = downgrade(database_url, args.target_ref, args.target_rev, args.dry_run)
    except DowngradeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    verb = "would revert" if args.dry_run else "reverted"
    for i, rev in enumerate(steps, 1):
        print(f"{i:4d}. {verb} {rev}")
    print(f"{verb} {len(steps)} revision(s)" if steps else "nothing to do: the database is already within the target")
    return 0


if __name__ == "__main__":
    sys.exit(main())
