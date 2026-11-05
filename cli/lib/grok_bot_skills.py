from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

MANIFEST = ".agnes-managed.json"


@dataclass
class SyncResult:
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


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
        if skill_file.resolve().is_relative_to(root):
            owners.setdefault(skill_file.parent.name, []).append(skill_file.parent)
    return {
        (name if len(folders) == 1 else f"{name}-{folder.parent.parent.name}"): folder
        for name, folders in owners.items()
        for folder in folders
    }


def _copy(source: Path, target: Path) -> None:
    staging = target.with_name(f".{target.name}.agnes-tmp")
    shutil.rmtree(staging, ignore_errors=True)
    for path in _files(source):
        destination = staging / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)


def sync_skills(marketplace: Path, library: Path) -> SyncResult:
    result = SyncResult()
    manifest = library / MANIFEST
    try:
        previous = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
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
        result.removed.append(slug)
    if current != previous:
        manifest.write_text(json.dumps(current, indent=2, sort_keys=True), encoding="utf-8")
    return result
