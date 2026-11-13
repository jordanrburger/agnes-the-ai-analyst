from __future__ import annotations

import posixpath

ROOTS = ("/work", "/home/agent")
LISTING_SCRIPT = (
    "import json, os, sys\n"
    "rows = []\n"
    "for entry in os.scandir(sys.argv[1]):\n"
    "    info = entry.stat(follow_symlinks=False)\n"
    "    kind = 'symlink' if entry.is_symlink() else 'dir' if entry.is_dir() else 'file' if entry.is_file() else 'other'\n"
    "    rows.append({'name': entry.name, 'size': info.st_size, 'mtime': info.st_mtime, 'type': kind})\n"
    "rows.sort(key=lambda row: row['name'])\n"
    "print(json.dumps(rows))\n"
)


def within_roots(path: str) -> bool:
    return any(path == root or path.startswith(root + "/") for root in ROOTS)


def lexical_path(value: str) -> str | None:
    if not value.startswith("/") or value.startswith("//") or "\x00" in value:
        return None
    if ".." in value.split("/"):
        return None
    normalised = posixpath.normpath(value)
    return normalised if within_roots(normalised) else None
