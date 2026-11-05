from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from cli.profile import atomic_write_text

MANIFEST = ".agnes-managed.json"
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


@dataclass
class SyncResult:
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def library_dir() -> Path | None:
    data_dir = Path.home() / "agent-data"
    return data_dir / "workflows" if data_dir.is_dir() else None


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file() and not p.is_symlink())


def _digest(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in _files(folder):
        digest.update(path.relative_to(folder).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _wanted(marketplace: Path) -> dict[str, Path]:
    root = marketplace.resolve()
    owners: dict[str, list[Path]] = {}
    for skill_file in sorted(marketplace.glob("plugins/*/skills/*/SKILL.md")):
        folder = skill_file.parent
        names = (folder.name, folder.parent.parent.name)
        if skill_file.resolve().is_relative_to(root) and all(_SAFE_NAME.fullmatch(n) for n in names):
            owners.setdefault(folder.name, []).append(folder)
    wanted = {name: folders[0] for name, folders in owners.items() if len(folders) == 1}
    for name, folders in owners.items():
        for folder in folders if len(folders) > 1 else []:
            base = f"{name}-{folder.parent.parent.name}"
            slug, count = base, 2
            while slug in wanted:
                slug, count = f"{base}-{count}", count + 1
            wanted[slug] = folder
    return wanted


def _copy(source: Path, target: Path) -> None:
    staging = target.with_name(f".{target.name}.agnes-tmp")
    shutil.rmtree(staging, ignore_errors=True)
    for path in _files(source):
        destination = staging / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)


def _read_manifest(manifest: Path) -> dict[str, str]:
    try:
        stored = json.loads(manifest.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(stored, dict):
        raise ValueError(f"{manifest} is not a JSON object")
    return {k: v for k, v in stored.items() if _SAFE_NAME.fullmatch(k)}


def sync_skills(marketplace: Path, library: Path) -> SyncResult:
    result = SyncResult()
    manifest = library / MANIFEST
    previous = _read_manifest(manifest)
    library.mkdir(parents=True, exist_ok=True)
    current: dict[str, str] = {}
    for slug, source in _wanted(marketplace).items():
        target = library / slug
        if slug not in previous and target.exists():
            result.skipped.append(slug)
            continue
        current[slug] = _digest(source)
        if previous.get(slug) != current[slug] or not target.is_dir():
            _copy(source, target)
            result.written.append(slug)
    for slug in previous.keys() - current.keys():
        shutil.rmtree(library / slug, ignore_errors=True)
        if (library / slug).exists():
            current[slug] = previous[slug]
            result.failed.append(slug)
        else:
            result.removed.append(slug)
    if current != previous:
        atomic_write_text(manifest, json.dumps(current, indent=2, sort_keys=True))
    return result
