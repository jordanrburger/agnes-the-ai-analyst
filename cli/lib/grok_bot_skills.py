from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from cli.profile import agnes_home, atomic_write_text

MANIFEST = ".agnes-managed.json"
PENDING = ""
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
SKILL_GLOB = "plugins/*/skills/*/SKILL.md"


@dataclass
class SyncResult:
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def opted_in() -> bool:
    return (agnes_home() / "grok-bot-skills").is_file()


def library_dir() -> Path | None:
    data_dir = Path.home() / "agent-data"
    return data_dir / "workflows" if data_dir.is_dir() else None


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file() and not p.is_symlink())


def _digest(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in _files(folder):
        data = path.read_bytes()
        executable = b"x" if path.stat().st_mode & 0o111 else b"-"
        for part in (path.relative_to(folder).as_posix().encode(), executable, str(len(data)).encode(), data):
            digest.update(part + b"\0")
    return digest.hexdigest()


def _wanted(marketplace: Path) -> dict[str, Path]:
    root = marketplace.resolve()
    owners: dict[str, list[Path]] = {}
    for skill_file in sorted(marketplace.glob(SKILL_GLOB)):
        folder = skill_file.parent
        names = (folder.name, folder.parent.parent.name)
        in_clone = skill_file.resolve() == root.joinpath(*skill_file.relative_to(marketplace).parts)
        if in_clone and all(_SAFE_NAME.fullmatch(n) for n in names):
            owners.setdefault(folder.name, []).append(folder)
    wanted = {
        name: folders[0]
        for name, folders in owners.items()
        if len(folders) == 1 or len({_digest(folder) for folder in folders}) == 1
    }
    for name, folders in owners.items():
        if name in wanted:
            continue
        for folder in folders:
            base = f"{name}-{folder.parent.parent.name}"
            slug, count = base, 2
            while slug in wanted:
                slug, count = f"{base}-{count}", count + 1
            wanted[slug] = folder
    return wanted


def _copy(source: Path, target: Path) -> None:
    staging = Path(tempfile.mkdtemp(prefix=".agnes-", suffix=".tmp", dir=target.parent))
    try:
        for path in _files(source):
            destination = staging / path.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, destination)
        shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _read_manifest(manifest: Path) -> dict[str, str]:
    try:
        stored = json.loads(manifest.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(stored, dict):
        raise TypeError(f"{manifest} is not a JSON object")
    return {k: v for k, v in stored.items() if _SAFE_NAME.fullmatch(k)}


def _write_manifest(manifest: Path, entries: dict[str, str]) -> None:
    atomic_write_text(manifest, json.dumps(entries, indent=2, sort_keys=True))


def sync_skills(marketplace: Path, library: Path) -> SyncResult:
    result = SyncResult()
    manifest = library / MANIFEST
    previous = _read_manifest(manifest)
    library.mkdir(parents=True, exist_ok=True)
    wanted = _wanted(marketplace)
    digests: dict[str, str] = {}
    for slug, source in wanted.items():
        if slug in previous or not (library / slug).exists():
            digests[slug] = _digest(source)
        else:
            result.skipped.append(slug)
    stale = [
        slug
        for slug, digest in digests.items()
        if previous.get(slug) != digest or not (library / slug / "SKILL.md").is_file()
    ]
    if stale:
        _write_manifest(manifest, {**previous, **dict.fromkeys(stale, PENDING)})
    for slug in stale:
        _copy(wanted[slug], library / slug)
        result.written.append(slug)
    for slug in previous.keys() - digests.keys():
        shutil.rmtree(library / slug, ignore_errors=True)
        if (library / slug).exists():
            digests[slug] = PENDING
            result.failed.append(slug)
        else:
            result.removed.append(slug)
    if digests != previous:
        _write_manifest(manifest, digests)
    return result
