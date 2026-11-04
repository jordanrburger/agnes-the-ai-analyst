"""Put this branch's Alembic revisions back on top of the base branch's head.

Run it after merging the base branch when migrations/HEAD conflicts, and after
`alembic revision` to record a new revision. A revision the base branch already
has is never touched. Every other revision is re-parented onto the base head
and renumbered after the base's highest number, together with its
migrations/shipped/ marker, the references to it in files this branch changed,
and migrations/HEAD; the result must have a single head.

An old id whose adding commit is on any remote branch may have been applied by
that branch's dev image, so it gets a repair in migrations/renumbered/<old id>.json
that the app applies at boot, and an existing repair that stamped a renumbered
id is moved to the new one.

With --merge it merges the base branch first, and refuses before touching the
tree when that merge would conflict anywhere but migrations/HEAD; the
migration-renumber workflow runs it that way on open pull requests.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

VERSIONS_DIR = "migrations/versions"
SHIPPED_DIR = "migrations/shipped"
HEAD_FILE = "migrations/HEAD"
REPAIRS_DIR = "migrations/renumbered"
NUMBER_PREFIX = re.compile(r"^(\d+)_")
OWN_REVISION_ID = re.compile(r"^\d+_[A-Za-z0-9_]+$")
IDENTITY_NAMES = frozenset({"revision", "down_revision", "branch_labels", "depends_on"})


class RenumberError(Exception):
    pass


@dataclass(frozen=True)
class Revision:
    revision: str
    parents: tuple[str, ...]
    path: str
    fingerprint: str = ""


@dataclass(frozen=True)
class Move:
    old: Revision
    new_id: str
    new_parent: str


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RenumberError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _assigned_values(source: str) -> dict[str, ast.expr]:
    values: dict[str, ast.expr] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            values[node.target.id] = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id] = node.value
    return values


def parse_revision(source: str, path: str) -> Revision | None:
    values = _assigned_values(source)
    if "revision" not in values:
        return None
    down = ast.literal_eval(values["down_revision"]) if "down_revision" in values else None
    parents = () if down is None else (down,) if isinstance(down, str) else tuple(down)
    return Revision(
        revision=ast.literal_eval(values["revision"]), parents=parents, path=path, fingerprint=_fingerprint(source)
    )


def _is_identity(node: ast.stmt) -> bool:
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
        return True
    target = (
        node.target if isinstance(node, ast.AnnAssign) else node.targets[0] if isinstance(node, ast.Assign) else None
    )
    return isinstance(target, ast.Name) and target.id in IDENTITY_NAMES


def _fingerprint(source: str) -> str:
    body = [node for node in ast.parse(source).body if not _is_identity(node)]
    return ast.dump(ast.Module(body=body, type_ignores=[]))


def _is_revision_file(path: str) -> bool:
    return path.endswith(".py") and not path.endswith("/__init__.py")


def base_revisions(repo: Path, base: str) -> dict[str, Revision]:
    names = _git(repo, "ls-tree", "--name-only", f"{base}:{VERSIONS_DIR}").split()
    paths = [f"{VERSIONS_DIR}/{name}" for name in names if _is_revision_file(f"{VERSIONS_DIR}/{name}")]
    batch = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        input="".join(f"{base}:{path}\n" for path in paths).encode(),
        capture_output=True,
        check=True,
    ).stdout
    revisions: dict[str, Revision] = {}
    offset = 0
    for path in paths:
        header_end = batch.index(b"\n", offset)
        size = int(batch[offset:header_end].split()[2])
        source = batch[header_end + 1 : header_end + 1 + size].decode("utf-8")
        offset = header_end + 2 + size
        if parsed := parse_revision(source, path):
            revisions[parsed.revision] = parsed
    return revisions


def working_revisions(repo: Path) -> dict[str, Revision]:
    revisions: dict[str, Revision] = {}
    for file in sorted((repo / VERSIONS_DIR).glob("*.py")):
        path = file.relative_to(repo).as_posix()
        if _is_revision_file(path) and (parsed := parse_revision(file.read_text(encoding="utf-8"), path)):
            revisions[parsed.revision] = parsed
    return revisions


def single_head(revisions: dict[str, Revision], where: str) -> str:
    referenced = {parent for rev in revisions.values() for parent in rev.parents}
    heads = sorted(set(revisions) - referenced)
    if len(heads) != 1:
        raise RenumberError(f"expected one head on {where}, found {heads}")
    return heads[0]


def _number(revision_id: str) -> int:
    match = NUMBER_PREFIX.match(revision_id)
    return int(match.group(1)) if match else 0


def own_chain(base: dict[str, Revision], working: dict[str, Revision]) -> list[Revision]:
    own = {rid: rev for rid, rev in working.items() if rid not in base}
    malformed = sorted(rid for rid in own if not OWN_REVISION_ID.match(rid))
    if malformed:
        raise RenumberError(f"revision ids must look like 0123_name: {malformed}")
    roots = [rev for rev in own.values() if not any(parent in own for parent in rev.parents)]
    chain = roots[:1] if len(roots) == 1 else []
    while chain and len(chain) < len(own):
        children = [rev for rev in own.values() if chain[-1].revision in rev.parents]
        if len(children) != 1:
            break
        chain.append(children[0])
    if len(chain) != len(own) or any(len(rev.parents) != 1 for rev in chain):
        raise RenumberError(
            f"this branch's own revisions {sorted(own)} are not one linear chain; reconcile them by hand"
        )
    return chain


def plan(
    base: dict[str, Revision], working: dict[str, Revision], reserved: frozenset[str] = frozenset()
) -> tuple[str, list[Move]]:
    base_head = single_head(base, "the base branch")
    number = max(_number(rid) for rid in base) + 1
    moves: list[Move] = []
    parent = base_head
    chain = own_chain(base, working)
    old_ids = {rev.revision for rev in chain}
    for rev in chain:
        slug = NUMBER_PREFIX.sub("", rev.revision)
        new_id = f"{number:04d}_{slug}"
        while (new_id == rev.revision and rev.parents != (parent,)) or (
            new_id != rev.revision and (new_id in old_ids or new_id in base or new_id in reserved)
        ):
            number += 1
            new_id = f"{number:04d}_{slug}"
        moves.append(Move(old=rev, new_id=new_id, new_parent=parent))
        parent = new_id
        number += 1
    return base_head, moves


def _ancestors(revisions: dict[str, Revision], start: str) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        rid = stack.pop()
        if rid in seen:
            continue
        if rid not in revisions:
            raise RenumberError(f"{rid} is not a revision of the base branch")
        seen.add(rid)
        stack.extend(revisions[rid].parents)
    return seen


def skipped_base_revisions(
    base: dict[str, Revision], applied_head: str, base_head: str, applied: dict[str, Revision] | None = None
) -> list[str]:
    remaining = _ancestors(base, base_head) - _ancestors(base if applied is None else applied, applied_head)
    ordered: list[str] = []
    while remaining:
        ready = sorted(rid for rid in remaining if not set(base[rid].parents) & remaining)
        ordered += ready
        remaining -= set(ready)
    return ordered


def _own_remote_refs(repo: Path) -> list[str]:
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    refs = _git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes").split()
    own = {ref for ref in refs if ref.endswith(f"/{branch}")}
    upstream = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--symbolic-full-name", "@{upstream}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if upstream.startswith("refs/remotes/"):
        own.add(upstream)
    return sorted(own)


def _carries(repo: Path, ref: str, path: str) -> bool:
    return (
        subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{ref}:{path}"], capture_output=True, check=False
        ).returncode
        == 0
    )


def _remote_refs_carrying(repo: Path, move: Move, own_refs: list[str]) -> list[str]:
    refs = [ref for ref in own_refs if _carries(repo, ref, f"{SHIPPED_DIR}/{move.old.revision}")]
    log = _git(
        repo,
        "log",
        "--no-renames",
        "--diff-merges=first-parent",
        "--diff-filter=A",
        "--format=%H",
        "-1",
        "HEAD",
        "--",
        move.old.path,
    ).split()
    if log:
        refs += _git(repo, "for-each-ref", "--contains", log[0], "--format=%(refname)", "refs/remotes").split()
    return refs


def pushed_repairs(
    repo: Path, base: dict[str, Revision], base_head: str, moves: list[Move]
) -> tuple[dict[str, list[str]], list[str]]:
    own_refs = _own_remote_refs(repo)
    local = {move.old.revision: move.old for move in moves}
    remote_trees: dict[str, dict[str, Revision]] = {}
    repairs: dict[str, list[str]] = {}
    warnings: list[str] = []
    for move in moves:
        old = move.old.revision
        if old == move.new_id:
            continue
        refs = _remote_refs_carrying(repo, move, own_refs)
        if not refs:
            continue
        remote = remote_trees.setdefault(refs[0], base_revisions(repo, refs[0]))
        lineage: list[str] = []
        rid: str | None = old
        while rid is not None and rid not in base:
            lineage.append(rid)
            rid = remote[rid].parents[0] if rid in remote and remote[rid].parents else None
        if rid is None:
            warnings.append(f"{old} on {refs[0]} does not descend from the base branch, so no boot repair is written")
            continue
        changed = [r for r in lineage if r not in local or remote[r].fingerprint != local[r].fingerprint]
        if changed:
            warnings.append(
                f"{old} as pushed to {refs[0]} differs from this branch in {', '.join(changed)}, so no boot repair "
                "is written; a dev database that applied it will refuse to boot and needs a reset"
            )
            continue
        repairs[old] = skipped_base_revisions(base, old, base_head, remote)
    return repairs, warnings


def _replace_down_revision(source: str, new_parent: str) -> str:
    value = _assigned_values(source)["down_revision"]
    lines = source.splitlines(keepends=True)
    start = sum(map(len, lines[: value.lineno - 1])) + value.col_offset
    end = sum(map(len, lines[: (value.end_lineno or value.lineno) - 1])) + (value.end_col_offset or 0)
    rewritten = source[:start] + json.dumps(new_parent) + source[end:]
    return re.sub(r"^(Revises:[ \t]*).*$", lambda m: m.group(1) + new_parent, rewritten, count=1, flags=re.MULTILINE)


def _changed_text_files(repo: Path, base: str) -> list[str]:
    paths = _git(repo, "diff", "--name-only", base).split("\n")
    paths += _git(repo, "ls-files", "--others", "--exclude-standard").split("\n")
    excluded = (SHIPPED_DIR, REPAIRS_DIR)
    return sorted({p for p in paths if p and (repo / p).is_file() and not p.startswith(excluded)})


def _rename_references(repo: Path, base: str, renames: dict[str, str]) -> list[str]:
    pattern = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, renames)) + r")(?!\w)")
    touched = []
    for path in _changed_text_files(repo, base):
        try:
            text = (repo / path).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        updated = pattern.sub(lambda m: renames[m.group(1)], text)
        if updated != text:
            (repo / path).write_text(updated, encoding="utf-8")
            touched.append(path)
    return touched


def _renamed_path(move: Move) -> str:
    old_prefix = f"{_number(move.old.revision):04d}_"
    stem = Path(move.old.path).stem
    if not stem.startswith(old_prefix):
        return move.old.path
    return f"{VERSIONS_DIR}/{move.new_id[: len(old_prefix)]}{stem[len(old_prefix) :]}.py"


def _write_repair(repo: Path, key: str, apply_ids: list[str], stamp: str) -> str:
    path = f"{REPAIRS_DIR}/{key}.json"
    (repo / REPAIRS_DIR).mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(json.dumps({"apply": apply_ids, "stamp": stamp}, indent=2) + "\n", encoding="utf-8")
    return path


def write_repairs(repo: Path, moves: list[Move], skipped: list[str], pushed: dict[str, list[str]]) -> list[str]:
    renames = {m.old.revision: m.new_id for m in moves if m.old.revision != m.new_id}
    touched = []
    for path in sorted((repo / REPAIRS_DIR).glob("*.json")):
        repair = json.loads(path.read_text(encoding="utf-8"))
        if repair["stamp"] in renames:
            apply_ids = list(dict.fromkeys([*repair["apply"], *skipped]))
            touched.append(_write_repair(repo, path.stem, apply_ids, renames[repair["stamp"]]))
    for move in moves:
        if move.old.revision in renames and move.old.revision in pushed:
            touched.append(_write_repair(repo, move.old.revision, pushed[move.old.revision], move.new_id))
    return touched


def apply(repo: Path, base: str, moves: list[Move], skipped: list[str], pushed: dict[str, list[str]]) -> list[str]:
    renames = {m.old.revision: m.new_id for m in moves if m.old.revision != m.new_id}
    touched = write_repairs(repo, moves, skipped, pushed)
    for move in moves:
        if move.old.parents[0] not in renames and move.old.parents != (move.new_parent,):
            file = repo / move.old.path
            file.write_text(_replace_down_revision(file.read_text(encoding="utf-8"), move.new_parent), "utf-8")
            touched.append(move.old.path)
    if renames:
        touched += _rename_references(repo, base, renames)
    path_moves = [(move.old.path, _renamed_path(move)) for move in moves if _renamed_path(move) != move.old.path]
    for old_path, _ in path_moves:
        (repo / old_path).rename(repo / f"{old_path}.renumbering")
    for old_path, new_path in path_moves:
        (repo / f"{old_path}.renumbering").rename(repo / new_path)
        touched += [old_path, new_path]
    new_ids = {move.new_id for move in moves}
    for old_id in set(renames) - new_ids:
        (repo / SHIPPED_DIR / old_id).unlink(missing_ok=True)
        touched.append(f"{SHIPPED_DIR}/{old_id}")
    for new_id in new_ids:
        (repo / SHIPPED_DIR / new_id).touch()
        touched.append(f"{SHIPPED_DIR}/{new_id}")
    (repo / HEAD_FILE).write_text(moves[-1].new_id + "\n", encoding="utf-8")
    touched.append(HEAD_FILE)
    _git(repo, "add", "-A", "--", *sorted(set(touched)))
    return sorted(set(touched))


def _cycle(revisions: dict[str, Revision]) -> list[str]:
    done: set[str] = set()
    for start in sorted(revisions):
        path: list[str] = []
        on_path: set[str] = set()
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            rid, index = stack.pop()
            if index == 0:
                if rid in on_path:
                    return [*path[path.index(rid) :], rid]
                if rid in done or rid not in revisions:
                    continue
                path.append(rid)
                on_path.add(rid)
            parents = revisions[rid].parents
            if index < len(parents):
                stack.append((rid, index + 1))
                stack.append((parents[index], 0))
            else:
                path.pop()
                on_path.discard(rid)
                done.add(rid)
    return []


def verify(repo: Path, base: dict[str, Revision]) -> str:
    working = working_revisions(repo)
    missing = sorted(set(base) - set(working))
    if missing:
        raise RenumberError(f"revisions of the base branch disappeared: {missing}")
    unknown_parents = sorted({parent for rev in working.values() for parent in rev.parents} - set(working))
    if unknown_parents:
        raise RenumberError(f"revisions name parents this tree lacks: {unknown_parents}")
    head = single_head(working, "this tree")
    cycle = _cycle(working)
    if cycle:
        raise RenumberError(f"revisions form a cycle: {cycle}")
    unreachable = sorted(set(working) - _ancestors(working, head))
    if unreachable:
        raise RenumberError(f"revisions not reachable from the head {head!r}: {unreachable}")
    recorded = (repo / HEAD_FILE).read_text(encoding="utf-8").strip()
    if recorded != head:
        raise RenumberError(f"{HEAD_FILE} says {recorded!r} but the chain's head is {head!r}")
    unmarked = sorted(rid for rid in working if not (repo / SHIPPED_DIR / rid).exists())
    if unmarked:
        raise RenumberError(f"revisions without a {SHIPPED_DIR}/ marker: {unmarked}")
    for path in sorted((repo / REPAIRS_DIR).glob("*.json")):
        repair = json.loads(path.read_text(encoding="utf-8"))
        unknown = [rid for rid in (*repair["apply"], repair["stamp"]) if rid not in working]
        if path.stem in working or unknown:
            raise RenumberError(f"{path.name} keys a live revision or names unknown ones: {unknown}")
    return head


@dataclass(frozen=True)
class Renumbered:
    base_head: str
    moves: list[Move]
    repairs: dict[str, list[str]]
    warnings: list[str]
    staged: list[str]


def merge_conflicts(repo: Path, ours: str, theirs: str) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise RenumberError(f"git merge-tree {ours} {theirs} failed: {result.stderr.strip()}")
    return sorted(set(result.stdout.splitlines()[1:]))


def conflicts_beyond_renumber(repo: Path, ours: str, theirs: str) -> list[str]:
    return [path for path in merge_conflicts(repo, ours, theirs) if path != HEAD_FILE]


def merge_base_branch(repo: Path, base: str) -> None:
    blocking = conflicts_beyond_renumber(repo, "HEAD", base)
    if blocking:
        raise RenumberError(f"merging {base} conflicts outside {HEAD_FILE}, resolve these by hand: {blocking}")
    merged = subprocess.run(
        ["git", "-C", str(repo), "merge", "--no-ff", "--no-commit", "--no-edit", base],
        capture_output=True,
        text=True,
        check=False,
    )
    in_progress = (
        subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "-q", "--verify", "MERGE_HEAD"], capture_output=True, check=False
        ).returncode
        == 0
    )
    already = (
        subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", base, "HEAD"], check=False).returncode
        == 0
    )
    if not (in_progress or already):
        raise RenumberError(f"git merge {base} failed: {(merged.stderr or merged.stdout).strip()}")
    if HEAD_FILE in _git(repo, "diff", "--name-only", "--diff-filter=U").split():
        (repo / HEAD_FILE).write_text(_git(repo, "show", f"{base}:{HEAD_FILE}"), encoding="utf-8")
        _git(repo, "add", "--", HEAD_FILE)
    unresolved = _git(repo, "diff", "--name-only", "--diff-filter=U").split()
    if unresolved:
        raise RenumberError(f"merging {base} left conflicts: {unresolved}")


def renumber(repo: Path, base: str, dry_run: bool) -> Renumbered:
    base_revs = base_revisions(repo, base)
    working = working_revisions(repo)
    unmerged = sorted(set(base_revs) - set(working))
    if unmerged:
        raise RenumberError(f"merge {base} first; this tree lacks its revisions {unmerged}")
    reserved = frozenset(path.stem for path in (repo / REPAIRS_DIR).glob("*.json"))
    base_head, moves = plan(base_revs, working, reserved)
    if not moves:
        if not dry_run:
            (repo / HEAD_FILE).write_text(base_head + "\n", encoding="utf-8")
            _git(repo, "add", "--", HEAD_FILE)
        return Renumbered(base_head, [], {}, [], [])
    skipped = skipped_base_revisions(base_revs, moves[0].old.parents[0], base_head)
    pushed, warnings = pushed_repairs(repo, base_revs, base_head, moves)
    if dry_run:
        return Renumbered(base_head, moves, pushed, warnings, [])
    staged = apply(repo, base, moves, skipped, pushed)
    verify(repo, base_revs)
    return Renumbered(base_head, moves, pushed, warnings, staged)


def run(repo: Path, base: str, dry_run: bool, merge: bool = False) -> int:
    if merge:
        merge_base_branch(repo, base)
    result = renumber(repo, base, dry_run)
    if not result.moves:
        print(f"this branch adds no revision; {HEAD_FILE} is {result.base_head}")
        return 0
    for warning in result.warnings:
        print(f"warning: {warning}")
    for move in result.moves:
        repair = (
            f" (on a remote branch: {REPAIRS_DIR}/{move.old.revision}.json)"
            if move.old.revision in result.repairs
            else ""
        )
        print(f"{move.old.revision} on {', '.join(move.old.parents)} -> {move.new_id} on {move.new_parent}{repair}")
    if dry_run:
        return 0
    for path in result.staged:
        print(f"  staged {path}")
    print(f"single head {result.moves[-1].new_id}; review the staged diff, then commit")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="origin/main", help="base branch ref (default: origin/main)")
    parser.add_argument("--dry-run", action="store_true", help="print the plan without changing any file")
    parser.add_argument(
        "--merge",
        action="store_true",
        help=f"merge the base branch first; refuses when a conflict lies outside {HEAD_FILE}",
    )
    parser.add_argument("--repo", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.merge and args.dry_run:
        parser.error("--merge changes the tree; run --dry-run after merging instead")
    try:
        repo = args.repo or Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
        return run(repo, args.base, args.dry_run, args.merge)
    except (RenumberError, SyntaxError, ValueError, KeyError) as exc:
        print(f"renumber-migration: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
