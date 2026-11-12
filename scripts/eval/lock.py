from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class LockMismatch(RuntimeError):
    pass


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digest(path: Path) -> str:
    if path.is_file():
        return file_digest(path)
    lines = "".join(
        f"{p.relative_to(path).as_posix()} {file_digest(p)}\n" for p in sorted(path.rglob("*")) if p.is_file()
    )
    return hashlib.sha256(lines.encode()).hexdigest()


@dataclass(frozen=True)
class Lock:
    raw: dict[str, Any]
    path: Path
    sha256: str

    def file(self, name: str) -> Path:
        return (self.path.parent / self.raw["files"][name]["path"]).resolve()

    def threshold(self, *keys: str) -> float:
        node: Any = self.raw["thresholds"]
        for key in keys:
            node = node[key]
        return float(node)


def load_lock(path: Path) -> Lock:
    return Lock(raw=yaml.safe_load(path.read_text()) or {}, path=path.resolve(), sha256=file_digest(path))


def verify_lock(lock: Lock) -> None:
    files = lock.raw.get("files") or {}
    if not files:
        raise LockMismatch(f"{lock.path.name} pins no files")
    bad = [
        name
        for name, entry in files.items()
        if not lock.file(name).exists() or tree_digest(lock.file(name)) != entry.get("sha256")
    ]
    if bad:
        raise LockMismatch(f"protocol files differ from {lock.path.name}: {', '.join(sorted(bad))}")


def write_lock(spec: dict[str, Any], out: Path) -> Lock:
    raw = dict(spec)
    missing = [name for name, entry in (spec.get("files") or {}).items() if not (out.parent / entry["path"]).exists()]
    if missing:
        raise LockMismatch(f"cannot lock missing files: {', '.join(sorted(missing))}")
    raw["files"] = {
        name: {"path": entry["path"], "sha256": tree_digest((out.parent / entry["path"]).resolve())}
        for name, entry in (spec.get("files") or {}).items()
    }
    out.write_text(yaml.safe_dump(raw, sort_keys=False))
    return load_lock(out)
