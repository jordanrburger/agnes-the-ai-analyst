from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from src.knowledge_repository import pack_scan
from src.knowledge_repository import paths as kr_paths
from src.knowledge_repository.storage import MAIN_REF, git

REF_REFUSED = "repository_ref_refused"
LOCAL_ONLY_PATH_PUSHED = "local_only_path_pushed"
SECRET_FILE_PUSHED = "secret_file_pushed"
TOO_LARGE = "repository_too_large"
MALFORMED = "repository_push_malformed"
LEASE_NOT_HELD = "repository_lease_not_held"
LEASE_LOST = "repository_lease_lost"
BUSY = "repository_busy"

STATUS_BY_CODE = {
    REF_REFUSED: 422,
    LOCAL_ONLY_PATH_PUSHED: 422,
    SECRET_FILE_PUSHED: 422,
    TOO_LARGE: 413,
    MALFORMED: 400,
    LEASE_NOT_HELD: 409,
    LEASE_LOST: 409,
    BUSY: 409,
}

_HUMAN = {
    REF_REFUSED: "only a fast-forward push to main is accepted; no other branch, no tag, no delete",
    LOCAL_ONLY_PATH_PUSHED: "the push touches one of your Local-Only Paths, which never leave your computer",
    SECRET_FILE_PUSHED: "the push carries a file that holds secrets (.env, .mcp.json, keys)",
    TOO_LARGE: "the push makes a file or the repository larger than this instance allows",
    MALFORMED: "the push request could not be read",
    LEASE_NOT_HELD: "this repository takes writes only from the holder of its writer lease; acquire the lease first",
    LEASE_LOST: "the writer lease this push carries is no longer the current one; acquire it again and fetch first",
    BUSY: "another write to this repository is running; try again",
}


@dataclass(frozen=True)
class Command:
    old: str
    new: str
    ref: str


@dataclass
class PushRequest:
    commands: list[Command]
    capabilities: frozenset[str]
    pack: bytes | memoryview


@dataclass
class Verdict:
    code: str | None = None
    detail: str = ""
    commits: int = 0
    pack_bytes: int = 0
    new_head: str | None = None
    refs: list[str] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.code is None

    @property
    def status(self) -> int:
        return STATUS_BY_CODE.get(self.code or "", 200)


class MalformedPush(ValueError):
    pass


_PKT_LENGTH = re.compile(rb"[0-9a-fA-F]{4}")


def _pkt_length(body: bytes | memoryview, pos: int) -> int:
    raw = bytes(body[pos : pos + 4])
    if not _PKT_LENGTH.fullmatch(raw):
        raise MalformedPush("bad pkt-line length")
    return int(raw, 16)


def _is_zero(sha: str) -> bool:
    return bool(sha) and set(sha) == {"0"}


def parse(body: bytes) -> PushRequest:
    view = memoryview(body)
    pos = 0
    commands: list[Command] = []
    capabilities: frozenset[str] = frozenset()
    while True:
        length = _pkt_length(view, pos)
        if length == 0:
            pos += 4
            break
        if length < 4 or pos + length > len(view):
            raise MalformedPush("bad pkt-line length")
        line = bytes(view[pos + 4 : pos + length])
        pos += length
        line, _, caps = line.partition(b"\x00")
        if caps:
            capabilities = frozenset(caps.decode("utf-8", errors="replace").split())
        text = line.decode("utf-8", errors="replace").rstrip("\n")
        if text.startswith("shallow "):
            continue
        fields = text.split(" ")
        if len(fields) != 3:
            raise MalformedPush("bad command")
        commands.append(Command(old=fields[0], new=fields[1], ref=fields[2]))
    if "push-options" in capabilities:
        while True:
            length = _pkt_length(view, pos)
            if length == 0:
                pos += 4
                break
            if length < 4 or pos + length > len(view):
                raise MalformedPush("bad push option")
            pos += length
    if not commands:
        raise MalformedPush("no command")
    return PushRequest(commands=commands, capabilities=capabilities, pack=view[pos:])


def _refused(code: str, detail: str = "", **kwargs) -> Verdict:
    return Verdict(code=code, detail=detail, **kwargs)


def _lines(result) -> list[str]:
    return [p.decode("utf-8", errors="surrogateescape") for p in result.stdout.split(b"\x00") if p]


def _changed_paths(repo: Path, new: str, env: dict[str, str]) -> set[str]:
    changed = git(
        repo,
        "log",
        "--format=",
        "--name-only",
        "-z",
        "-m",
        "--no-renames",
        "--diff-filter=d",
        new,
        "--not",
        "--all",
        env=env,
    )
    if changed.returncode != 0:
        raise MalformedPush("could not list the pushed changes")
    tip = git(repo, "ls-tree", "-r", "-z", "--name-only", new, env=env)
    if tip.returncode != 0:
        raise MalformedPush("could not list the pushed tree")
    return set(_lines(changed)) | set(_lines(tip))


def _new_objects(repo: Path, new: str, env: dict[str, str]) -> list[str]:
    objects = git(repo, "rev-list", "--objects", new, "--not", "--all", env=env)
    if objects.returncode != 0:
        raise MalformedPush("could not list the pushed objects")
    return [line.split(" ", 1)[0] for line in objects.stdout.decode().splitlines() if line]


def _pack_objects(repo: Path, index: Path) -> set[str]:
    listed = git(repo, "show-index", input=index.read_bytes())
    if listed.returncode != 0:
        raise MalformedPush("could not list the pack")
    return {fields[1] for fields in (line.split() for line in listed.stdout.decode().splitlines()) if len(fields) >= 2}


def _all_already_stored(repo: Path, shas: set[str]) -> bool:
    if not shas:
        return True
    known = git(repo, "cat-file", "--batch-check", input="".join(f"{sha}\n" for sha in sorted(shas)).encode())
    if known.returncode != 0:
        raise MalformedPush("could not check the pack")
    return not any(line.endswith(" missing") for line in known.stdout.decode().splitlines())


def _largest_blob(repo: Path, shas: list[str], env: dict[str, str]) -> int:
    if not shas:
        return 0
    sizes = git(
        repo,
        "cat-file",
        "--batch-check=%(objecttype) %(objectsize)",
        input="".join(f"{sha}\n" for sha in shas).encode(),
        env=env,
    )
    if sizes.returncode != 0:
        raise MalformedPush("could not size the pushed objects")
    largest = 0
    for line in sizes.stdout.decode().splitlines():
        kind, _, size = line.partition(" ")
        if kind == "blob" and size.isdigit():
            largest = max(largest, int(size))
    return largest


def _commit_count(repo: Path, new: str, env: dict[str, str]) -> int:
    commits = git(repo, "rev-list", "--count", new, "--not", "--all", env=env)
    return int(commits.stdout.decode().strip() or 0) if commits.returncode == 0 else 0


def check(
    repo: Path,
    request: PushRequest,
    *,
    local_only: Iterable[str],
    max_blob_bytes: int,
    max_repository_bytes: int,
    current_size_bytes: int,
) -> Verdict:
    refs = [command.ref for command in request.commands]
    pack_bytes = len(request.pack)
    if len(request.commands) != 1:
        return _refused(REF_REFUSED, refs=refs, pack_bytes=pack_bytes)
    command = request.commands[0]
    if command.ref != MAIN_REF or _is_zero(command.new):
        return _refused(REF_REFUSED, refs=refs, pack_bytes=pack_bytes)
    if current_size_bytes + pack_bytes > max_repository_bytes:
        return _refused(TOO_LARGE, refs=refs, pack_bytes=pack_bytes)
    entries = list(local_only)
    quarantine = Path(tempfile.mkdtemp(prefix=".incoming-", dir=repo.parent))
    try:
        objects = quarantine / "objects"
        (objects / "pack").mkdir(parents=True)
        env = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects)}
        if request.pack:
            try:
                pack_scan.check_pack(
                    request.pack, max_object_bytes=max_blob_bytes, max_inflated_bytes=4 * max_repository_bytes
                )
            except pack_scan.PackRefused as exc:
                return _refused(TOO_LARGE if exc.code == "too_large" else MALFORMED, refs=refs, pack_bytes=pack_bytes)
            indexed = git(
                repo,
                "index-pack",
                "--stdin",
                "--fix-thin",
                str(objects / "pack" / "incoming.pack"),
                input=request.pack,
            )
            if indexed.returncode != 0:
                return _refused(MALFORMED, refs=refs, pack_bytes=pack_bytes)
            stored = sum(entry.stat().st_size for entry in (objects / "pack").iterdir())
            if current_size_bytes + stored > max_repository_bytes:
                return _refused(TOO_LARGE, refs=refs, pack_bytes=pack_bytes)
        exists = git(repo, "cat-file", "-e", f"{command.new}^{{commit}}", env=env)
        if exists.returncode != 0:
            return _refused(MALFORMED, refs=refs, pack_bytes=pack_bytes)
        if not _is_zero(command.old):
            ancestor = git(repo, "merge-base", "--is-ancestor", command.old, command.new, env=env)
            if ancestor.returncode != 0:
                return _refused(REF_REFUSED, refs=refs, pack_bytes=pack_bytes)
        touched = _changed_paths(repo, command.new, env)
        local = sorted(p for p in touched if kr_paths.is_local_only(p, entries))
        if local:
            return _refused(LOCAL_ONLY_PATH_PUSHED, kr_paths.top_folder(local[0]), refs=refs, pack_bytes=pack_bytes)
        if any(kr_paths.is_secret_file(p) for p in touched):
            return _refused(SECRET_FILE_PUSHED, refs=refs, pack_bytes=pack_bytes)
        new_objects = _new_objects(repo, command.new, env)
        if request.pack and not _all_already_stored(
            repo, _pack_objects(repo, objects / "pack" / "incoming.idx") - set(new_objects)
        ):
            return _refused(MALFORMED, "unreferenced objects", refs=refs, pack_bytes=pack_bytes)
        if _largest_blob(repo, new_objects, env) > max_blob_bytes:
            return _refused(TOO_LARGE, refs=refs, pack_bytes=pack_bytes)
        return Verdict(
            commits=_commit_count(repo, command.new, env), pack_bytes=pack_bytes, new_head=command.new, refs=refs
        )
    except MalformedPush:
        return _refused(MALFORMED, refs=refs, pack_bytes=pack_bytes)
    finally:
        shutil.rmtree(quarantine, ignore_errors=True)


def _pkt(payload: bytes) -> bytes:
    return f"{len(payload) + 4:04x}".encode() + payload


def refusal_message(verdict: Verdict) -> str:
    code = verdict.code or ""
    reason = f"{code}: {verdict.detail}" if verdict.detail else code
    return f"{reason} ({_HUMAN.get(code, 'refused')})"


def report_status(verdict: Verdict, capabilities: frozenset[str]) -> bytes:
    code = verdict.code or ""
    reason = f"{code} {verdict.detail}".strip()
    report = _pkt(b"unpack ok\n")
    for ref in verdict.refs or [MAIN_REF]:
        report += _pkt(f"ng {ref} {reason}\n".encode())
    report += b"0000"
    if not capabilities & {"side-band-64k", "side-band"}:
        return report
    limit = 65515 if "side-band-64k" in capabilities else 995
    out = _pkt(b"\x02" + f"agnes: {refusal_message(verdict)}\n".encode())
    for start in range(0, len(report), limit):
        out += _pkt(b"\x01" + report[start : start + limit])
    return out + b"0000"


def accepts_report(capabilities: frozenset[str]) -> bool:
    return bool(capabilities & {"report-status", "report-status-v2"})
