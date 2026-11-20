from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Optional

from src.data_apps.git_repos import repo_path
from src.knowledge_repository.storage import git

AGENT_GIT_NAME = "Agnes Agent"
AGENT_GIT_EMAIL = "agent@agnes.invalid"

_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_BINARY_SNIFF_BYTES = 8000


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


def safe_path(path: str) -> str:
    if not path or "\x00" in path or "\\" in path or path.startswith("/"):
        raise UnsafePath("invalid_path")
    parts = path.split("/")
    for part in parts:
        if part in ("", ".", "..") or part.lower() == ".git":
            raise UnsafePath("invalid_path")
    name = parts[-1]
    if name == ".env" or name.startswith(".env."):
        raise UnsafePath("env_file_refused")
    return path


def _out(slug: str, *args: str) -> Optional[bytes]:
    r = git(repo_path(slug), *args)
    return r.stdout if r.returncode == 0 else None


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
    ls = _out(repo_slug, "ls-tree", "-r", "-l", "-z", sha)
    if ls is None:
        return TreeListing(sha=sha, entries=[], truncated=False)
    binary_paths = set()
    stat = _out(repo_slug, "diff", "--numstat", "-z", "--no-renames", _EMPTY_TREE, sha)
    for added, _removed, path, _old in _numstat(stat or b""):
        if added == "-":
            binary_paths.add(path)
    entries: list[TreeEntry] = []
    truncated = False
    for record in ls.split(b"\x00"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        fields = meta.decode().split()
        if len(fields) != 4 or fields[1] != "blob":
            continue
        if len(entries) >= max_entries:
            truncated = True
            break
        path = raw_path.decode("utf-8", "replace")
        entries.append(TreeEntry(path=path, size=int(fields[3]), binary=path in binary_paths))
    return TreeListing(sha=sha, entries=entries, truncated=truncated)


def read_file(repo_slug: str, sha: str, path: str, *, max_bytes: int) -> Optional[FileContent]:
    spec = f"{sha}:{path}"
    size_raw = _out(repo_slug, "cat-file", "-s", spec)
    if size_raw is None:
        return None
    size = int(size_raw.strip())
    if size > max_bytes:
        return FileContent(path=path, size=size, binary=False, too_large=True, text=None)
    data = _out(repo_slug, "cat-file", "blob", spec)
    if data is None:
        return None
    if b"\x00" in data[:_BINARY_SNIFF_BYTES]:
        return FileContent(path=path, size=size, binary=True, too_large=False, text=None)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return FileContent(path=path, size=size, binary=True, too_large=False, text=None)
    return FileContent(path=path, size=size, binary=False, too_large=False, text=text)


def changes(repo_slug: str, base: str, head: str) -> list[FileChange]:
    stat = _out(repo_slug, "diff", "--numstat", "-z", "-M", base, head)
    status = _out(repo_slug, "diff", "--name-status", "-z", "-M", base, head)
    if stat is None or status is None:
        return []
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
    rev = f"{base}..{head}" if base else head
    raw = _out(
        repo_slug,
        "-c",
        "core.quotepath=off",
        "log",
        f"--max-count={limit}",
        "--format=%x1e%H%x1f%an%x1f%ae%x1f%aI%x1f%B%x1f",
        "--name-only",
        rev,
    )
    if raw is None:
        return []
    commits: list[CommitInfo] = []
    for record in raw.decode("utf-8", "replace").split("\x1e"):
        if not record.strip():
            continue
        sha, name, email, at, message, names = record.split("\x1f", 5)
        commits.append(
            CommitInfo(
                sha=sha,
                author_name=name,
                author_email=email,
                at=datetime.fromisoformat(at),
                message=message.strip(),
                files=[f for f in names.split("\n") if f],
                agent=email == AGENT_GIT_EMAIL,
            )
        )
    return commits


def merge_base(repo_slug: str, a: str, b: str) -> Optional[str]:
    out = _out(repo_slug, "merge-base", a, b)
    return out.decode().strip() or None if out is not None else None


def is_ancestor(repo_slug: str, a: str, b: str) -> bool:
    return git(repo_path(repo_slug), "merge-base", "--is-ancestor", a, b).returncode == 0
