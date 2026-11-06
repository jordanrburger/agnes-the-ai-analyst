"""Renumber an open pull request's Alembic revision onto main's head, prove it, and push it.

The migration-renumber workflow runs four steps after a migration lands on main:

  select  lists the open, non-draft pull requests from this repository whose own revisions
          no longer sit on main's head (a fork, a stacked pull request, a reused id or the
          `no-auto-renumber` label keeps a pull request on the comment-only notice);
  prepare refuses, from git objects and before reading or writing a file, a branch with a
          symlink that main does not have at the same path with the same target; merges main
          into the pull request with `renumber_migration.py --merge` and refuses when that merge
          conflicts anywhere but migrations/HEAD, or when a pushed copy could not be repaired; it
          reads revision files as data and never runs the branch's code;
  prove   runs the checks a person would, executing the branch's code in a job that holds a
          read-only token: one Alembic head, the revision ratchet, an upgrade from an empty
          database, and an upgrade from each old id through its boot repair, on Postgres;
  push    prepares again with main's copy of this script and commits, on the Actions token, only
          when the tree matches the proven one; copies that commit into a new bare repository the
          pull request never touched; mints a GitHub App token and pushes from there, the one step
          that receives it, never by force, so a branch that moved is left alone; and comments the
          outcome.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from scripts.ci import migration_reparent_notice as notice_cli
from scripts.ci.migration_reparent_notice import (
    PR_REF,
    collision_notice,
    fetch_heads,
    open_prs,
    own_revision_paths,
    version_blobs,
)
from scripts.dev.renumber_migration import (
    REPAIRS_DIR,
    RenumberError,
    base_revisions,
    conflicts_beyond_renumber,
    merge_base_branch,
    own_chain,
    renumber,
    single_head,
)

OPT_OUT_LABEL = "no-auto-renumber"
MARKER = "<!-- migration-auto-renumber:{head}:{sha} -->"
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
READY = "ready"
COMMITTED = "commit.json"
PUSH_REPO = "repo.git"
SYMLINK_MODE = "120000"
MAX_NAMED_SYMLINKS = 20
FOOTER = "\n\n_Posted by the migration-renumber workflow._"


def _run(
    cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def _git(checkout: Path, *args: str) -> str:
    result = _run(["git", "-C", str(checkout), *args])
    if result.returncode != 0:
        raise RenumberError(f"git {' '.join(args[:2])} failed: {result.stderr.strip()}")
    return result.stdout


def stale(base: dict, branch: dict, head: str, own_paths: frozenset[str]) -> bool:
    if not own_paths or collision_notice(base, branch, own_paths) or not any(rid not in base for rid in branch):
        return False
    return own_chain(base, branch)[0].parents != (head,)


def select(repo: str, checkout: Path, base: str, base_branch: str) -> list[dict[str, Any]]:
    base_revs = base_revisions(checkout, base)
    head = single_head(base_revs, base)
    base_blobs = version_blobs(checkout, base)
    prs = [pr for pr in open_prs(repo, base_branch) if pr.head_repo == repo and OPT_OUT_LABEL not in pr.labels]
    fetched = fetch_heads(checkout, prs)
    targets: list[dict[str, Any]] = []
    for pr in prs:
        if pr.number not in fetched:
            continue
        ref = PR_REF.format(n=pr.number)
        try:
            if version_blobs(checkout, ref) <= base_blobs or not stale(
                base_revs, base_revisions(checkout, ref), head, own_revision_paths(repo, pr.number)
            ):
                continue
        except (RenumberError, SyntaxError, ValueError, KeyError) as exc:
            print(f"#{pr.number}: left to the notice, {exc}", file=sys.stderr)
            continue
        targets.append({"number": pr.number, "branch": pr.head_ref, "head_sha": pr.head_sha})
        print(f"#{pr.number}: {pr.head_ref} at {pr.head_sha[:9]} sits on an old parent")
    return targets


def _bot_identity() -> None:
    for role in ("AUTHOR", "COMMITTER"):
        os.environ[f"GIT_{role}_NAME"] = BOT_NAME
        os.environ[f"GIT_{role}_EMAIL"] = BOT_EMAIL


def _symlinks(checkout: Path, treeish: str) -> dict[str, str]:
    links: dict[str, str] = {}
    for line in _git(checkout, "ls-tree", "-r", "--full-tree", treeish).splitlines():
        meta, path = line.split("\t", 1)
        mode, _, blob = meta.split()
        if mode == SYMLINK_MODE:
            links[path] = blob
    return links


def _symlinks_beyond(checkout: Path, treeish: str, base_links: dict[str, str]) -> list[str]:
    return sorted(path for path, blob in _symlinks(checkout, treeish).items() if base_links.get(path) != blob)


def _symlink_refusal(paths: list[str]) -> dict[str, Any]:
    names = ", ".join(f"`{path}`" for path in paths[:MAX_NAMED_SYMLINKS])
    more = f" and {len(paths) - MAX_NAMED_SYMLINKS} more" if len(paths) > MAX_NAMED_SYMLINKS else ""
    return {
        "status": "symlinks",
        "detail": (
            f"the branch has symlinks that main does not have at the same path with the same target: {names}{more}. "
            "This workflow would follow them while it holds its push token, so it leaves this branch for you to "
            "renumber by hand"
        ),
        "symlinks": paths,
    }


def prepare(checkout: Path, branch: str, head_sha: str, base_sha: str) -> dict[str, Any]:
    _bot_identity()
    _git(checkout, "check-ref-format", "--branch", branch)
    remote = _git(checkout, "rev-parse", f"refs/remotes/origin/{branch}").strip()
    if remote != head_sha:
        return {"status": "moved", "detail": f"`{branch}` moved to {remote[:9]} after {head_sha[:9]} was selected"}
    base_links = _symlinks(checkout, base_sha)
    foreign = _symlinks_beyond(checkout, head_sha, base_links)
    if foreign:
        return _symlink_refusal(foreign)
    _git(checkout, "checkout", "-q", "-B", branch, head_sha)
    blocking = conflicts_beyond_renumber(checkout, head_sha, base_sha)
    if blocking:
        names = ", ".join(f"`{path}`" for path in blocking)
        return {"status": "conflicts", "detail": f"merging main also conflicts in {names}", "conflicts": blocking}
    merge_base_branch(checkout, base_sha)
    result = renumber(checkout, base_sha, dry_run=False)
    if result.warnings:
        return {"status": "needs-person", "detail": "; ".join(result.warnings)}
    moved = [
        move for move in result.moves if move.old.revision != move.new_id or move.old.parents != (move.new_parent,)
    ]
    if not moved:
        return {"status": "noop", "detail": "the branch already sits on main's head"}
    tree = _git(checkout, "write-tree").strip()
    foreign = _symlinks_beyond(checkout, tree, base_links)
    if foreign:
        return _symlink_refusal(foreign)
    return {
        "status": READY,
        "tree": tree,
        "base_head": result.base_head,
        "head": result.moves[-1].new_id,
        "moves": [
            {
                "old": move.old.revision,
                "new": move.new_id,
                "old_parent": move.old.parents[0],
                "parent": move.new_parent,
                "repair": move.old.revision in result.repairs,
            }
            for move in result.moves
        ],
        "staged": result.staged,
    }


def _step(name: str, cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> dict[str, Any]:
    result = _run(cmd, cwd=cwd, env=env)
    tail = (result.stdout + result.stderr).strip().splitlines()[-15:]
    return {"name": name, "ok": result.returncode == 0, "output": "\n".join(tail)}


def _stamped(url: str) -> str:
    import sqlalchemy as sa

    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    with engine.connect() as conn:
        rows = [row[0] for row in conn.execute(sa.text("SELECT version_num FROM alembic_version"))]
    engine.dispose()
    return ",".join(rows)


def prove(checkout: Path, head_sha: str, prepared: dict[str, Any]) -> dict[str, Any]:
    import pixeltable_pgserver as pgserver
    from sqlalchemy.engine import make_url

    head = str(prepared["head"])
    python = sys.executable
    steps: list[dict[str, Any]] = []
    heads = _run([python, "-m", "alembic", "heads"], cwd=checkout)
    listed = [line.split()[0] for line in heads.stdout.splitlines() if line.strip()]
    steps.append(
        {
            "name": f"one Alembic head, `{head}`",
            "ok": heads.returncode == 0 and listed == [head],
            "output": (heads.stdout + heads.stderr).strip(),
        }
    )
    steps.append(
        _step(
            "revision ratchet and id length",
            [
                python,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "tests/test_alembic_revision_ratchet.py",
                "tests/test_alembic_revision_id_length.py",
            ],
            checkout,
        )
    )
    old_tree = Path(tempfile.mkdtemp(prefix="renumber-old-"))
    _git(checkout, "worktree", "add", "-q", "--detach", "--force", str(old_tree), head_sha)
    pgdata = tempfile.mkdtemp(prefix="renumber-pg-")
    server = pgserver.get_server(pgdata, cleanup_mode="stop")
    try:
        root = make_url(server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1))
        olds: list[str | None] = [None, *(str(move["old"]) for move in prepared["moves"] if move["repair"])]
        for index, old in enumerate(olds):
            database = f"renumber_proof_{index}"
            server.psql(f"CREATE DATABASE {database};")
            url = root.set(database=database).render_as_string(hide_password=False)
            env = {**os.environ, "DATABASE_URL": url}
            if old is None:
                name = f"upgrade an empty database to `{head}`"
                ran = _step(name, [python, "-m", "alembic", "upgrade", "heads"], checkout, env)
            else:
                name = f"upgrade from `{old}` through `{REPAIRS_DIR}/{old}.json` to `{head}`"
                ran = _step(name, [python, "-m", "alembic", "upgrade", old], old_tree, env)
                if ran["ok"] and _stamped(url) != old:
                    ran = {"name": name, "ok": False, "output": f"the old tree stamped {_stamped(url)!r}, not {old!r}"}
                if ran["ok"]:
                    boot = "from src.db_pg import ensure_pg_at_head; ensure_pg_at_head()"
                    ran = _step(name, [python, "-c", boot], checkout, env)
            if ran["ok"] and _stamped(url) != head:
                ran = {**ran, "ok": False, "output": f"the database ended at {_stamped(url)!r}, not {head!r}"}
            steps.append(ran)
    finally:
        server.cleanup()
        _run(["git", "-C", str(checkout), "worktree", "remove", "--force", str(old_tree)])
    return {"passed": all(step["ok"] for step in steps), "steps": steps}


def _moves_table(prepared: dict[str, Any]) -> str:
    rows = ["| Old id | New id | Parent | Boot repair |", "|---|---|---|---|"]
    for move in prepared["moves"]:
        repair = f"`{REPAIRS_DIR}/{move['old']}.json`" if move["repair"] else "none: the old id never left this branch"
        rows.append(f"| `{move['old']}` | `{move['new']}` | `{move['old_parent']}` → `{move['parent']}` | {repair} |")
    return "\n".join(rows)


def _proof_lines(proof: dict[str, Any]) -> str:
    return "\n".join(f"- {'✅' if step['ok'] else '❌'} {step['name']}" for step in proof["steps"])


def success_comment(prepared: dict[str, Any], proof: dict[str, Any], sha: str, base_sha: str, run_url: str) -> str:
    outside = sorted(path for path in prepared["staged"] if not path.startswith("migrations/"))
    touched = (
        "Outside `migrations/` it only renamed the old id in this branch's own files: "
        + ", ".join(f"`{path}`" for path in outside)
        + "."
        if outside
        else "Nothing outside `migrations/` changed."
    )
    return (
        f"Another migration took this pull request's number on main, so the migration-renumber workflow "
        f"merged main at {base_sha[:9]} and moved this branch's revisions onto main's head "
        f"`{prepared['base_head']}` in {sha[:9]}. {touched}\n\n"
        f"{_moves_table(prepared)}\n\n"
        f"Proven before the push ([run]({run_url})):\n\n{_proof_lines(proof)}\n\n"
        "Pull before you push again (`git pull --no-rebase`): a push that does not contain this commit is "
        "rejected. CI runs again on the new head. A person's approval carries over; an approval from Devin's "
        "verdict is withdrawn and comes back once Devin has analysed the new head clean. Auto-merge stays armed "
        f"if it was. Add the `{OPT_OUT_LABEL}` label to keep the workflow off this pull request."
        f"\n\n{MARKER.format(head=prepared['head'], sha=sha)}{FOOTER}"
    )


def refusal_reason(prepared: dict[str, Any] | None, proof: dict[str, Any] | None, run_url: str) -> str:
    if prepared is None:
        why = "it could not prepare the renumber"
    elif prepared.get("status") != READY:
        why = str(prepared.get("detail") or prepared.get("status"))
    elif proof is None:
        why = "the proof job did not finish"
    elif not proof.get("passed"):
        failed = [step for step in proof["steps"] if not step["ok"]]
        details = "\n\n".join(f"{step['name']}:\n\n```\n{step['output']}\n```" for step in failed)
        why = f"the proof failed:\n\n{_proof_lines(proof)}\n\n{details}"
    else:
        why = str(proof.get("detail") or "it could not push")
    return f"The migration-renumber workflow left this pull request alone ([run]({run_url})): {why}"


def _load(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _commit_ready(
    checkout: Path, branch: str, head_sha: str, base_sha: str, proven: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    again = prepare(checkout, branch, head_sha, base_sha)
    if again.get("status") != READY or again.get("tree") != proven.get("tree"):
        raise RenumberError(
            f"preparing again with main's script gave {again.get('status')} tree {again.get('tree')}, "
            f"not the proven tree {proven.get('tree')}"
        )
    message = f"Renumber migration onto main's head {again['base_head']}\n\n" + "\n".join(
        f"{move['old']} -> {move['new']}" for move in again["moves"]
    )
    _git(checkout, "commit", "-q", "-m", message)
    parents = _git(checkout, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
    if parents != [head_sha, base_sha] or _git(checkout, "rev-parse", "HEAD^{tree}").strip() != again["tree"]:
        raise RenumberError(f"the commit has parents {parents} and is not the proven tree")
    return _git(checkout, "rev-parse", "HEAD").strip(), again


def _copy_to_clean_repo(checkout: Path, branch: str, sha: str, clean: Path) -> None:
    clean.mkdir(parents=True)
    _git(clean, "init", "-q", "--bare", "--template=")
    _git(clean, "fetch", "-q", "--no-tags", str(checkout), f"refs/heads/{branch}:refs/heads/renumbered")
    if _git(clean, "rev-parse", "refs/heads/renumbered").strip() != sha:
        raise RenumberError(f"the clean repository did not receive {sha}")


def _leave_alone(args: argparse.Namespace, checkout: Path, reason: str) -> int:
    print(f"#{args.number}: {reason}")
    _summary(reason)
    if args.number:
        return notice_cli.run(args.repo, checkout, args.base_sha, "main", False, only=args.number, reason=reason)
    return 0


def commit(args: argparse.Namespace) -> int:
    checkout = Path(args.checkout).resolve()
    push_dir = Path(args.push_dir)
    proven = _load(Path(args.prepared))
    proof = _load(Path(args.proof))
    if not args.can_push:
        reason = (
            "The migration-renumber workflow has no push credential here (the `migration-renumber` "
            "environment's GitHub App, `MIGRATION_RENUMBER_APP_CLIENT_ID` and "
            "`MIGRATION_RENUMBER_APP_PRIVATE_KEY`, released to main only), so it renumbers nothing."
        )
    elif proven is None or proven.get("status") != READY or proof is None or not proof.get("passed"):
        reason = refusal_reason(proven, proof, args.run_url)
    else:
        try:
            sha, committed = _commit_ready(checkout, args.branch, args.head_sha, args.base_sha, proven)
            _copy_to_clean_repo(checkout, args.branch, sha, push_dir / PUSH_REPO)
        except (RenumberError, SyntaxError, ValueError, KeyError) as exc:
            reason = refusal_reason(proven, {**proof, "detail": str(exc)}, args.run_url)
        else:
            (push_dir / COMMITTED).write_text(json.dumps({"sha": sha, "prepared": committed}), encoding="utf-8")
            print(f"#{args.number}: committed {sha[:9]}, ready to push onto {args.branch}")
            return 0
    return _leave_alone(args, checkout, reason)


def _push_failure(args: argparse.Namespace, checkout: Path) -> tuple[str, bool]:
    if args.push_outcome == "skipped":
        return "the workflow could not mint its GitHub App token; the run has the reason", True
    listed = _git(checkout, "ls-remote", "origin", f"refs/heads/{args.branch}").split()
    if listed[:1] != [args.head_sha]:
        return "the branch moved before the push, so it was left alone", False
    return "the push was rejected though the branch had not moved; the run has git's reason", True


def report(args: argparse.Namespace) -> int:
    checkout = Path(args.checkout).resolve()
    committed = _load(Path(args.push_dir) / COMMITTED)
    proof = _load(Path(args.proof))
    if committed is None or proof is None:
        raise RenumberError("the commit step left nothing to report")
    sha, prepared = committed["sha"], committed["prepared"]
    if args.push_outcome != "success":
        detail, broken = _push_failure(args, checkout)
        left = _leave_alone(args, checkout, refusal_reason(prepared, {**proof, "detail": detail}, args.run_url))
        return 1 if broken else left
    body = success_comment(prepared, proof, sha, args.base_sha, args.run_url)
    print(f"#{args.number}: pushed {sha[:9]} onto {args.branch}")
    _summary(body)
    if args.number:
        posted = _run(["gh", "api", f"repos/{args.repo}/issues/{args.number}/comments", "-f", f"body={body}"])
        if posted.returncode != 0:
            print(f"#{args.number}: pushed, but the comment failed: {posted.stderr.strip()}", file=sys.stderr)
            return 1
    return 0


def _summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(text + "\n\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sel = sub.add_parser("select", help="write the pull requests to renumber as a JSON list")
    sel.add_argument("--repo", required=True, help="owner/name")
    sel.add_argument("--base", default="HEAD", help="git ref of main's tip")
    sel.add_argument("--base-branch", default="main")
    sel.add_argument("--out", required=True)
    for name in ("prepare", "prove", "commit", "report"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--checkout", required=True, help="a full clone with the pull request's branch fetched")
        cmd.add_argument("--branch", required=True)
        cmd.add_argument("--head-sha", required=True)
        cmd.add_argument("--base-sha", required=True)
    for name in ("prepare", "prove", "commit"):
        sub.choices[name].add_argument("--prepared", required=True, help="the prepare result, JSON")
    sub.choices["prove"].add_argument("--out", required=True, help="the proof result, JSON")
    for name in ("commit", "report"):
        cmd = sub.choices[name]
        cmd.add_argument("--repo", required=True)
        cmd.add_argument("--number", type=int, required=True, help="the pull request, 0 for a bare branch")
        cmd.add_argument("--proof", required=True)
        cmd.add_argument("--run-url", required=True)
        cmd.add_argument("--push-dir", required=True, help="holds the clean repository and the commit result")
    sub.choices["commit"].add_argument("--can-push", action="store_true")
    sub.choices["report"].add_argument("--push-outcome", required=True, help="the push step's outcome")
    args = parser.parse_args(argv)
    try:
        if args.command == "select":
            targets = select(args.repo, Path.cwd(), args.base, args.base_branch)
            Path(args.out).write_text(json.dumps(targets), encoding="utf-8")
            return 0
        if args.command == "prepare":
            prepared = prepare(Path(args.checkout).resolve(), args.branch, args.head_sha, args.base_sha)
            Path(args.prepared).write_text(json.dumps(prepared, indent=2), encoding="utf-8")
            print(json.dumps(prepared, indent=2))
            return 0
        if args.command == "prove":
            loaded = _load(Path(args.prepared))
            if loaded is None or loaded.get("status") != READY:
                print("nothing to prove: the prepare step refused")
                return 0
            result = prove(Path(args.checkout).resolve(), args.head_sha, loaded)
            Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(_proof_lines(result))
            return 0
        if args.command == "commit":
            return commit(args)
        return report(args)
    except (RenumberError, SyntaxError, ValueError, KeyError) as exc:
        print(f"migration-auto-renumber: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
