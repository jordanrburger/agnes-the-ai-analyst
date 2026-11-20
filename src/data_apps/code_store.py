from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from datetime import datetime
from typing import Literal, Optional

from src.data_apps.git_repos import repo_path
from src.knowledge_repository.storage import git

AGENT_GIT_NAME = "Agnes"
AGENT_GIT_EMAIL = "agent@agnes.invalid"

_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_BINARY_SNIFF_BYTES = 8000
_BINARY_CHUNK = 500


class CodeStoreError(RuntimeError):
    pass


class UnsafePath(ValueError):
    def __init__(self, code: Literal["invalid_path", "env_file_refused"]):
        super().__init__(code)
        self.code = code


@dataclass
class TreeEntry:
    path: str
    size: int
    binary: bool


@dataclass
class TreeListing:
    sha: str
    entries: list[TreeEntry]
    truncated: bool


@dataclass
class FileContent:
    path: str
    size: int
    binary: bool
    too_large: bool
    text: Optional[str]


@dataclass
class FileChange:
    path: str
    status: Literal["A", "M", "D", "R"]
    added: int
    removed: int
    binary: bool
    old_path: Optional[str]


@dataclass
class CommitInfo:
    sha: str
    author_name: str
    author_email: str
    at: datetime
    message: str
    files: list[str]
    agent: bool


def is_env_name(name: str) -> bool:
    return name == ".env" or name.startswith(".env.")


def safe_path(path: str, *, allow_env: bool = False) -> str:
    if not path or "\\" in path or path.startswith("/") or any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        raise UnsafePath("invalid_path")
    parts = path.split("/")
    for part in parts:
        if part in ("", ".", "..") or part.lower() == ".git":
            raise UnsafePath("invalid_path")
    name = parts[-1]
    if not allow_env and is_env_name(name):
        raise UnsafePath("env_file_refused")
    return path


def _run(slug: str, *args: str, input: Optional[bytes] = None, env: Optional[dict[str, str]] = None) -> bytes:
    r = git(repo_path(slug), *args, input=input, env=env)
    if r.returncode != 0:
        raise CodeStoreError(r.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
    return r.stdout


_SHA = re.compile(r"[0-9a-f]{40}")


def _sha(slug: str, value: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise CodeStoreError("not a commit sha")
    r = git(repo_path(slug), "rev-parse", "--verify", "--end-of-options", f"{value}^{{commit}}")
    if r.returncode != 0:
        raise CodeStoreError(f"unknown revision {value}")
    return value


def _numstat(raw: bytes) -> list[tuple[str, str, str, Optional[str]]]:
    tokens = raw.split(b"\x00")
    rows = []
    i = 0
    while i < len(tokens):
        head = tokens[i]
        if not head:
            i += 1
            continue
        added, removed, path = head.decode("utf-8", "replace").split("\t", 2)
        old = None
        if path == "":
            old = tokens[i + 1].decode("utf-8", "replace")
            path = tokens[i + 2].decode("utf-8", "replace")
            i += 2
        rows.append((added, removed, path, old))
        i += 1
    return rows


def list_tree(repo_slug: str, sha: str, *, max_entries: int) -> TreeListing:
    sha = _sha(repo_slug, sha)
    ls = _run(repo_slug, "ls-tree", "-r", "-l", "-z", sha)
    selected: list[tuple[str, int]] = []
    truncated = False
    for record in ls.split(b"\x00"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        fields = meta.decode().split()
        if len(fields) != 4 or fields[1] != "blob":
            continue
        if len(selected) >= max_entries:
            truncated = True
            break
        selected.append((raw_path.decode("utf-8", "replace"), int(fields[3])))
    binary_paths: set[str] = set()
    for start in range(0, len(selected), _BINARY_CHUNK):
        chunk = [f":(literal){path}" for path, _ in selected[start : start + _BINARY_CHUNK]]
        stat = _run(repo_slug, "diff", "--numstat", "-z", "--no-renames", _EMPTY_TREE, sha, "--", *chunk)
        for added, _removed, path, _old in _numstat(stat):
            if added == "-":
                binary_paths.add(path)
    entries = [TreeEntry(path=path, size=size, binary=path in binary_paths) for path, size in selected]
    return TreeListing(sha=sha, entries=entries, truncated=truncated)


DEV_CONFIG_DIR = "keboola-config/supervisord-dev/"


def has_dev_configs(repo_slug: str, rev: str) -> bool:
    try:
        r = git(repo_path(repo_slug), "ls-tree", "--name-only", "-z", "--end-of-options", rev, DEV_CONFIG_DIR)
    except Exception:
        return False
    if r.returncode != 0:
        return False
    return any(name.endswith(".conf") for name in r.stdout.decode("utf-8", "replace").split("\x00") if name)


def read_file(repo_slug: str, sha: str, path: str, *, max_bytes: int) -> Optional[FileContent]:
    sha = _sha(repo_slug, sha)
    spec = f"{sha}:{path}"
    size_run = git(repo_path(repo_slug), "cat-file", "-s", spec)
    if size_run.returncode != 0:
        return None
    size = int(size_run.stdout.strip())
    if size > max_bytes:
        return FileContent(path=path, size=size, binary=False, too_large=True, text=None)
    data = _run(repo_slug, "cat-file", "blob", spec)
    if b"\x00" in data[:_BINARY_SNIFF_BYTES]:
        return FileContent(path=path, size=size, binary=True, too_large=False, text=None)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return FileContent(path=path, size=size, binary=True, too_large=False, text=None)
    return FileContent(path=path, size=size, binary=False, too_large=False, text=text)


def changes(repo_slug: str, base: str, head: str) -> list[FileChange]:
    base = _sha(repo_slug, base)
    head = _sha(repo_slug, head)
    stat = _run(repo_slug, "diff", "--numstat", "-z", "-M", base, head)
    status = _run(repo_slug, "diff", "--name-status", "-z", "-M", base, head)
    tokens = status.split(b"\x00")
    letters: list[str] = []
    i = 0
    while i < len(tokens):
        code = tokens[i].decode()
        if not code:
            i += 1
            continue
        letters.append(code[0])
        i += 3 if code[0] in "RC" else 2
    out: list[FileChange] = []
    for letter, (added, removed, path, old) in zip(letters, _numstat(stat)):
        is_binary = added == "-"
        kind = letter if letter in ("A", "D", "R") else "M"
        out.append(
            FileChange(
                path=path,
                status=kind,
                added=0 if is_binary else int(added),
                removed=0 if is_binary else int(removed),
                binary=is_binary,
                old_path=old,
            )
        )
    return out


def commits_between(repo_slug: str, base: Optional[str], head: str, *, limit: int = 200) -> list[CommitInfo]:
    head = _sha(repo_slug, head)
    rev = f"{_sha(repo_slug, base)}..{head}" if base else head
    raw = _run(
        repo_slug,
        "log",
        "-z",
        "--raw",
        "--no-renames",
        f"--max-count={limit}",
        "--format=%H%x00%an%x00%ae%x00%aI%x00%B",
        rev,
    )
    tokens = raw.decode("utf-8", "replace").split("\x00")
    commits: list[CommitInfo] = []
    i = 0
    while i < len(tokens):
        if tokens[i] == "":
            i += 1
            continue
        if i + 4 >= len(tokens):
            raise CodeStoreError("malformed git log output")
        sha, name, email, at, message = tokens[i : i + 5]
        i += 5
        files: list[str] = []
        while i < len(tokens) and tokens[i].lstrip("\n").startswith(":"):
            if i + 1 >= len(tokens):
                raise CodeStoreError("malformed git log output")
            files.append(tokens[i + 1])
            i += 2
        commits.append(
            CommitInfo(
                sha=sha,
                author_name=name,
                author_email=email,
                at=datetime.fromisoformat(at),
                message=message.strip(),
                files=files,
                agent=email == AGENT_GIT_EMAIL,
            )
        )
    return commits


def merge_base(repo_slug: str, a: str, b: str) -> Optional[str]:
    a = _sha(repo_slug, a)
    b = _sha(repo_slug, b)
    r = git(repo_path(repo_slug), "merge-base", a, b)
    if r.returncode == 0:
        return r.stdout.decode().strip() or None
    if r.returncode == 1 and not r.stderr.strip():
        return None
    raise CodeStoreError(r.stderr.decode("utf-8", "replace").strip() or "git merge-base failed")


def is_ancestor(repo_slug: str, a: str, b: str) -> bool:
    a = _sha(repo_slug, a)
    b = _sha(repo_slug, b)
    r = git(repo_path(repo_slug), "merge-base", "--is-ancestor", a, b)
    if r.returncode == 0:
        return True
    if r.returncode == 1:
        return False
    raise CodeStoreError(r.stderr.decode("utf-8", "replace").strip() or "git merge-base failed")


@dataclass
class Put:
    path: str
    data: bytes


@dataclass
class Delete:
    path: str


@dataclass
class Move:
    src: str
    dst: str


@dataclass
class Restore:
    path: str
    from_sha: str


Op = Put | Delete | Move | Restore


class StaleBase(Exception):
    def __init__(self, paths: list[str]):
        super().__init__(", ".join(paths))
        self.paths = paths


class BranchMoved(Exception):
    pass


def _touched(ops: list[Op]) -> list[str]:
    paths: list[str] = []
    for op in ops:
        if isinstance(op, Move):
            paths += [op.src, op.dst]
        else:
            paths.append(op.path)
    return paths


def _entry(slug: str, rev: str, path: str, env: Optional[dict[str, str]] = None) -> Optional[tuple[str, str]]:
    if env is None:
        raw = _run(slug, "ls-tree", "-z", rev, "--", path, env={"GIT_LITERAL_PATHSPECS": "1"})
    else:
        raw = _run(slug, "ls-files", "-s", "-z", "--", path, env=env)
    for record in raw.split(b"\x00"):
        if not record:
            continue
        meta, _, name = record.partition(b"\t")
        if name.decode("utf-8", "replace") != path:
            continue
        fields = meta.decode().split()
        if env is None:
            return (fields[0], fields[2]) if fields[1] == "blob" else None
        return fields[0], fields[1]
    return None


def _set(slug: str, env: dict[str, str], path: str, entry: Optional[tuple[str, str]]) -> None:
    if entry is None:
        _run(slug, "update-index", "-z", "--index-info", input=f"0 {'0' * 40}\t{path}\x00".encode(), env=env)
    else:
        mode, sha = entry
        _run(slug, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}", env=env)


def write_commit(
    repo_slug: str,
    branch: str,
    *,
    base: str,
    ops: list[Op],
    author_name: str,
    author_email: str,
    message: str,
) -> str:
    for path in _touched(ops):
        safe_path(path)
    base = _sha(repo_slug, base)
    for op in ops:
        if isinstance(op, Restore):
            _sha(repo_slug, op.from_sha)
    ref = f"refs/heads/{branch}"
    head = _run(repo_slug, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    if head != base:
        moved = _run(repo_slug, "diff", "--name-only", "-z", "--no-renames", base, head).split(b"\x00")
        changed = {p.decode("utf-8", "replace") for p in moved if p}
        clash = sorted(changed & set(_touched(ops)))
        if clash:
            raise StaleBase(clash)
    identity = {
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
    }
    with tempfile.TemporaryDirectory(prefix=".index-", dir=repo_path(repo_slug)) as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index"), "GIT_LITERAL_PATHSPECS": "1", **identity}
        _run(repo_slug, "read-tree", head, env=env)
        for op in ops:
            if isinstance(op, Put):
                blob = _run(repo_slug, "hash-object", "-w", "--stdin", input=op.data).decode().strip()
                existing = _entry(repo_slug, head, op.path, env)
                _set(repo_slug, env, op.path, (existing[0] if existing else "100644", blob))
            elif isinstance(op, Delete):
                _set(repo_slug, env, op.path, None)
            elif isinstance(op, Move):
                source = _entry(repo_slug, head, op.src, env)
                if source is None:
                    raise CodeStoreError(f"{op.src} does not exist")
                _set(repo_slug, env, op.src, None)
                _set(repo_slug, env, op.dst, source)
            else:
                _set(repo_slug, env, op.path, _entry(repo_slug, op.from_sha, op.path))
        tree = _run(repo_slug, "write-tree", env=env).decode().strip()
        new = _run(repo_slug, "commit-tree", tree, "-p", head, "-m", message, env=env).decode().strip()
    updated = git(repo_path(repo_slug), "update-ref", ref, new, head)
    if updated.returncode != 0:
        current = git(repo_path(repo_slug), "rev-parse", "--verify", f"{ref}^{{commit}}")
        if current.returncode == 0 and current.stdout.decode().strip() != head:
            raise BranchMoved(branch)
        raise CodeStoreError(updated.stderr.decode("utf-8", "replace").strip() or "git update-ref failed")
    return new


def fast_forward_branch(repo_slug: str, branch: str, new_sha: str, *, expected_old: str) -> str:
    new = _sha(repo_slug, new_sha)
    old = _sha(repo_slug, expected_old)
    if not is_ancestor(repo_slug, old, new):
        raise CodeStoreError(f"{branch} cannot be fast-forwarded")
    ref = f"refs/heads/{branch}"
    updated = git(repo_path(repo_slug), "update-ref", ref, new, old)
    if updated.returncode != 0:
        current = git(repo_path(repo_slug), "rev-parse", "--verify", f"{ref}^{{commit}}")
        if current.returncode == 0 and current.stdout.decode().strip() != old:
            raise BranchMoved(branch)
        raise CodeStoreError(updated.stderr.decode("utf-8", "replace").strip() or "git update-ref failed")
    return new


Resolution = Literal["mine", "theirs"] | bytes

_UPDATE_MESSAGE = "Updated the draft from live"


@dataclass
class Conflict:
    path: str
    kind: Literal["content", "binary", "delete_modify"]
    base: Optional[str]
    mine: Optional[str]
    theirs: Optional[str]


@dataclass
class MergeResult:
    sha: Optional[str]
    conflicts: list[Conflict]
    merged: list[str]


def _stage_text(slug: str, blob: Optional[str], max_bytes: int) -> Optional[str]:
    if blob is None or int(_run(slug, "cat-file", "-s", blob).strip()) > max_bytes:
        return None
    return _run(slug, "cat-file", "blob", blob).decode("utf-8")


def _is_binary_blob(slug: str, blob: Optional[str]) -> bool:
    if blob is None:
        return False
    data = _run(slug, "cat-file", "blob", blob)
    if b"\x00" in data[:_BINARY_SNIFF_BYTES]:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def merge_main(
    repo_slug: str,
    branch: str,
    *,
    base: str,
    main: str,
    resolutions: dict[str, Resolution],
    author_name: str,
    author_email: str,
    open_max_bytes: int = 524288,
) -> MergeResult:
    base = _sha(repo_slug, base)
    main = _sha(repo_slug, main)
    resolutions = {safe_path(p, allow_env=True): r for p, r in resolutions.items()}
    for path, choice in resolutions.items():
        if isinstance(choice, bytes) and is_env_name(path.rsplit("/", 1)[-1]):
            raise UnsafePath("env_file_refused")
    ref = f"refs/heads/{branch}"
    head = _run(repo_slug, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    if head != base:
        raise BranchMoved(branch)
    current_main = _run(repo_slug, "rev-parse", "--verify", "refs/heads/main^{commit}").decode().strip()
    if current_main != main:
        raise BranchMoved("main")
    merged_run = git(repo_path(repo_slug), "merge-tree", "--write-tree", "--no-messages", "-z", head, main)
    if merged_run.returncode not in (0, 1):
        raise CodeStoreError(merged_run.stderr.decode("utf-8", "replace").strip() or "git merge-tree failed")
    records = [r for r in merged_run.stdout.split(b"\x00")]
    tree = records[0].decode().strip()
    stages: dict[str, dict[int, tuple[str, str]]] = {}
    if merged_run.returncode == 1:
        for record in records[1:]:
            if not record:
                continue
            meta, tab, name = record.partition(b"\t")
            fields = meta.decode("utf-8", "replace").split()
            if not tab or len(fields) != 3 or fields[2] not in ("1", "2", "3"):
                raise CodeStoreError("unparseable merge output")
            mode, blob, stage = fields
            stages.setdefault(name.decode("utf-8", "replace"), {})[int(stage)] = (mode, blob)
        if not stages:
            raise CodeStoreError("merge reported conflicts but none could be read")
    unknown = sorted(set(resolutions) - set(stages))
    if unknown:
        raise CodeStoreError(f"not a conflicted path: {', '.join(unknown)}")
    changed_raw = _run(repo_slug, "diff", "--name-only", "-z", "--no-renames", head, tree).split(b"\x00")
    merged = sorted({p.decode("utf-8", "replace") for p in changed_raw if p} - set(stages))
    unresolved: list[Conflict] = []
    for path in sorted(stages):
        if path in resolutions:
            continue
        s = stages[path]
        blobs = {n: (s[n][1] if n in s else None) for n in (1, 2, 3)}
        if is_env_name(path.rsplit("/", 1)[-1]):
            kind_env: Literal["content", "binary", "delete_modify"] = (
                "delete_modify" if 1 in s and (2 not in s or 3 not in s) else "content"
            )
            unresolved.append(Conflict(path=path, kind=kind_env, base=None, mine=None, theirs=None))
            continue
        binary = any(_is_binary_blob(repo_slug, b) for b in blobs.values())
        if binary:
            kind: Literal["content", "binary", "delete_modify"] = "binary"
            texts: dict[int, Optional[str]] = {1: None, 2: None, 3: None}
        else:
            kind = "delete_modify" if 1 in s and (2 not in s or 3 not in s) else "content"
            texts = {n: _stage_text(repo_slug, blobs[n], open_max_bytes) for n in (1, 2, 3)}
        unresolved.append(Conflict(path=path, kind=kind, base=texts[1], mine=texts[2], theirs=texts[3]))
    if unresolved:
        return MergeResult(sha=None, conflicts=unresolved, merged=merged)
    identity = {
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
    }
    with tempfile.TemporaryDirectory(prefix=".index-", dir=repo_path(repo_slug)) as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index"), "GIT_LITERAL_PATHSPECS": "1", **identity}
        _run(repo_slug, "read-tree", tree, env=env)
        for path, choice in resolutions.items():
            if isinstance(choice, bytes):
                blob = _run(repo_slug, "hash-object", "-w", "--stdin", input=choice).decode().strip()
                existing = stages[path].get(2) or stages[path].get(3)
                _set(repo_slug, env, path, (existing[0] if existing else "100644", blob))
            elif choice in ("mine", "theirs"):
                _set(repo_slug, env, path, stages[path].get(2 if choice == "mine" else 3))
            else:
                raise CodeStoreError(f"invalid resolution for {path}")
        final = _run(repo_slug, "write-tree", env=env).decode().strip()
        new = _run(repo_slug, "commit-tree", final, "-p", head, "-p", main, "-m", _UPDATE_MESSAGE, env=env)
        new = new.decode().strip()
    updated = git(repo_path(repo_slug), "update-ref", ref, new, head)
    if updated.returncode != 0:
        again = git(repo_path(repo_slug), "rev-parse", "--verify", f"{ref}^{{commit}}")
        if again.returncode == 0 and again.stdout.decode().strip() != head:
            raise BranchMoved(branch)
        raise CodeStoreError(updated.stderr.decode("utf-8", "replace").strip() or "git update-ref failed")
    return MergeResult(sha=new, conflicts=[], merged=merged)
