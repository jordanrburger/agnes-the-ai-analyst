from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

MAIN_REF = "refs/heads/main"

_PLAIN_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

_SERVER_IDENTITY = {
    "GIT_AUTHOR_NAME": "Agnes",
    "GIT_AUTHOR_EMAIL": "noreply@agnes.invalid",
    "GIT_COMMITTER_NAME": "Agnes",
    "GIT_COMMITTER_EMAIL": "noreply@agnes.invalid",
}


def repositories_root() -> Path:
    return Path(os.environ.get("DATA_DIR", "/data")) / "knowledge-repositories"


def repo_path(user_id: str) -> Path:
    if not user_id:
        raise ValueError("a repository belongs to a user")
    name = user_id if _PLAIN_ID.match(user_id) else "u-" + hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:40]
    root = repositories_root().resolve()
    path = (root / f"{name}.git").resolve()
    if path.parent != root:
        raise ValueError("repository path escapes its root")
    return path


def git(
    path: Path, *args: str, input: bytes | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        input=input,
        capture_output=True,
        check=False,
        env={**os.environ, **(env or {})},
    )


def exists(user_id: str) -> bool:
    return (repo_path(user_id) / "HEAD").exists()


def init(user_id: str) -> Path:
    path = repo_path(user_id)
    if (path / "HEAD").exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".init-", dir=path.parent))
    try:
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(staging)], check=True, capture_output=True)
        for key, value in (
            ("http.receivepack", "true"),
            ("http.uploadpack", "true"),
            ("receive.denyNonFastForwards", "true"),
            ("receive.denyDeletes", "true"),
            ("receive.fsckObjects", "true"),
            ("gc.auto", "0"),
        ):
            subprocess.run(["git", "-C", str(staging), "config", key, value], check=True, capture_output=True)
        staging.rename(path)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return path


def stage_erase(user_id: str) -> Path | None:
    path = repo_path(user_id)
    if not path.exists():
        return None
    staged = path.with_name(f".erase-{path.name}-{uuid.uuid4().hex}")
    path.rename(staged)
    return staged


def restore(user_id: str, staged: Path) -> None:
    staged.rename(repo_path(user_id))


def purge_erased(user_id: str) -> bool:
    path = repo_path(user_id)
    leftovers = sorted(path.parent.glob(f".erase-{path.name}-*"))
    for doomed in leftovers:
        shutil.rmtree(doomed)
    return bool(leftovers)


def head(user_id: str) -> str | None:
    result = git(repo_path(user_id), "rev-parse", "--verify", "-q", f"{MAIN_REF}^{{commit}}")
    return result.stdout.decode().strip() or None if result.returncode == 0 else None


def size_bytes(user_id: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(repo_path(user_id)):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def tree_paths(user_id: str, ref: str = MAIN_REF) -> list[str]:
    result = git(repo_path(user_id), "ls-tree", "-r", "-z", "--name-only", ref)
    if result.returncode != 0:
        return []
    return [p.decode("utf-8", errors="surrogateescape") for p in result.stdout.split(b"\x00") if p]


def remove_from_head(user_id: str, matches: Callable[[str], bool], message: str) -> list[str]:
    path = repo_path(user_id)
    parent = head(user_id)
    if parent is None:
        return []
    doomed = [p for p in tree_paths(user_id, parent) if matches(p)]
    if not doomed:
        return []
    with tempfile.TemporaryDirectory(prefix=".index-", dir=path) as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index"), "GIT_LITERAL_PATHSPECS": "1", **_SERVER_IDENTITY}
        steps = (
            git(path, "read-tree", parent, env=env),
            git(
                path,
                "rm",
                "--cached",
                "-q",
                "--pathspec-from-file=-",
                "--pathspec-file-nul",
                input=b"".join(p.encode("utf-8", errors="surrogateescape") + b"\x00" for p in doomed),
                env=env,
            ),
        )
        if any(step.returncode != 0 for step in steps):
            raise RuntimeError("could not stage the removal of Local-Only Paths")
        tree = git(path, "write-tree", env=env)
        if tree.returncode != 0:
            raise RuntimeError("could not write the tree without Local-Only Paths")
        commit = git(path, "commit-tree", tree.stdout.decode().strip(), "-p", parent, "-m", message, env=env)
        if commit.returncode != 0:
            raise RuntimeError("could not commit the removal of Local-Only Paths")
        moved = git(path, "update-ref", MAIN_REF, commit.stdout.decode().strip(), parent)
        if moved.returncode != 0:
            raise RuntimeError("the repository moved while Local-Only Paths were being removed")
    return doomed


def replace_in_head(user_id: str, rel: str, data: bytes, message: str, parent: str) -> str:
    path = repo_path(user_id)
    blob = git(path, "hash-object", "-w", "--stdin", input=data)
    if blob.returncode != 0:
        raise RuntimeError("could not store the file")
    listed = git(path, "ls-tree", parent, "--", rel).stdout.decode("utf-8", errors="replace").split(" ", 1)[0]
    with tempfile.TemporaryDirectory(prefix=".index-", dir=path) as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index"), "GIT_LITERAL_PATHSPECS": "1", **_SERVER_IDENTITY}
        steps = (
            git(path, "read-tree", parent, env=env),
            git(
                path,
                "update-index",
                "--cacheinfo",
                f"{listed or '100644'},{blob.stdout.decode().strip()},{rel}",
                env=env,
            ),
        )
        if any(step.returncode != 0 for step in steps):
            raise RuntimeError("could not stage the file")
        tree = git(path, "write-tree", env=env)
        if tree.returncode != 0:
            raise RuntimeError("could not write the tree")
        commit = git(path, "commit-tree", tree.stdout.decode().strip(), "-p", parent, "-m", message, env=env)
        if commit.returncode != 0:
            raise RuntimeError("could not commit the file")
        sha = commit.stdout.decode().strip()
        moved = git(path, "update-ref", MAIN_REF, sha, parent)
        if moved.returncode != 0:
            raise RuntimeError("the repository moved while the file was being written")
    return sha


def server_commits_on_top(user_id: str, limit: int = 50) -> int:
    result = git(repo_path(user_id), "log", "--first-parent", "--format=%ce", "-n", str(limit), MAIN_REF)
    if result.returncode != 0:
        return 0
    count = 0
    for email in result.stdout.decode("utf-8", errors="replace").splitlines():
        if email.strip() != _SERVER_IDENTITY["GIT_COMMITTER_EMAIL"]:
            break
        count += 1
    return count


def first_commit_time_with(user_id: str, needle: str) -> str | None:
    result = git(repo_path(user_id), "log", "--reverse", "--format=%cI", "-S", needle, MAIN_REF)
    if result.returncode != 0:
        return None
    first = result.stdout.decode("utf-8", errors="replace").split("\n", 1)[0].strip()
    return first or None


def tree_blobs(user_id: str, ref: str) -> dict[str, tuple[str, int]]:
    result = git(repo_path(user_id), "ls-tree", "-r", "-z", "--long", ref)
    if result.returncode != 0:
        raise RuntimeError("could not list the repository tree")
    out: dict[str, tuple[str, int]] = {}
    for entry in result.stdout.split(b"\x00"):
        if not entry:
            continue
        meta, _, name = entry.partition(b"\t")
        fields = meta.split()
        if len(fields) < 4 or fields[1] != b"blob":
            continue
        size = int(fields[3]) if fields[3].isdigit() else 0
        out[name.decode("utf-8", errors="surrogateescape")] = (fields[2].decode(), size)
    return out


def read_blob(user_id: str, sha: str) -> bytes:
    result = git(repo_path(user_id), "cat-file", "blob", sha)
    if result.returncode != 0:
        raise RuntimeError("could not read a repository object")
    return result.stdout


def read_blob_heads(user_id: str, shas: list[str], limit: int) -> dict[str, bytes]:
    wanted = list(dict.fromkeys(shas))
    if not wanted:
        return {}
    proc = subprocess.Popen(
        ["git", "-C", str(repo_path(user_id)), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=dict(os.environ),
    )
    assert proc.stdin is not None and proc.stdout is not None
    feeder = threading.Thread(target=_feed, args=(proc.stdin, wanted), daemon=True)
    feeder.start()
    out: dict[str, bytes] = {}
    complete = False
    try:
        for _ in wanted:
            line = proc.stdout.readline()
            if not line.endswith(b"\n"):
                break
            header = line.split()
            if len(header) == 2 and header[1] == b"missing":
                continue
            if len(header) < 3 or not header[2].isdigit():
                break
            size = int(header[2])
            head = proc.stdout.read(min(size, limit))
            _skip(proc.stdout, size - len(head) + 1)
            if header[1] == b"blob":
                out[header[0].decode()] = head
        else:
            complete = True
    finally:
        proc.stdout.close()
        proc.wait()
        feeder.join()
    if not complete or proc.returncode != 0:
        raise RuntimeError("could not read repository objects")
    return out


def _feed(stream, shas: list[str]) -> None:
    try:
        stream.write("".join(f"{sha}\n" for sha in shas).encode())
    finally:
        stream.close()


def _skip(stream, count: int) -> None:
    while count > 0:
        chunk = stream.read(min(count, 1024 * 1024))
        if not chunk:
            return
        count -= len(chunk)
