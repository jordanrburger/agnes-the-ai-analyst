#!/usr/bin/env python3

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REGISTRY = Path("web") / "mirrors.json"


def load_mirrors(root: Path) -> list[dict]:
    try:
        data = json.loads((root / REGISTRY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    mirrors = data.get("mirrors") if isinstance(data, dict) else None
    return [m for m in mirrors if isinstance(m, dict)] if isinstance(mirrors, list) else []


def _paths(mirror: dict, key: str) -> list[str]:
    value = mirror.get(key)
    return [p for p in value if isinstance(p, str) and p] if isinstance(value, list) else []


def _covers(entry: str, rel: str) -> bool:
    entry = entry.rstrip("/")
    return rel == entry or rel.startswith(entry + "/")


def _relative(path: str, root: Path) -> str | None:
    absolute = Path(os.path.realpath(path if os.path.isabs(path) else root / path))
    try:
        return absolute.relative_to(os.path.realpath(root)).as_posix()
    except ValueError:
        return None


def _compare(mirror: dict) -> str:
    return f"pnpm --dir web gates:structure -g '{mirror['path']} has'"


def _head_notice(rel: str, mirror: dict, head: str, twin: str) -> str:
    twin_files = ", ".join(f"`{p}`" for p in _paths(mirror, twin))
    return (
        f"`{rel}` is the {head} head of `{mirror['path']}`, which has a second head at "
        f"`{mirror['legacy']}` (web/mirrors.json). A change to this page changes both heads in one "
        f"change; the other head is {twin_files}. Compare the pair: `{_compare(mirror)}`."
    )


def _shared_notice(rel: str, hits: list[tuple[dict, str]]) -> str:
    pages = "; ".join(f"`{m['path']}` ({note})" for m, note in hits)
    compares = " and ".join(f"`{_compare(m)}`" for m, _ in hits)
    return (
        f"`{rel}` is loaded by both heads of {pages} (web/mirrors.json). An edit here changes the "
        f"React page and its `/_legacy` twin at once. Compare: {compares}."
    )


def notice_for(path: str, root: Path) -> str:
    rel = _relative(path, root)
    if rel is None:
        return ""
    notices = []
    shared_hits = []
    for mirror in load_mirrors(root):
        if not isinstance(mirror.get("path"), str) or not isinstance(mirror.get("legacy"), str):
            continue
        if any(_covers(p, rel) for p in _paths(mirror, "react")):
            notices.append(_head_notice(rel, mirror, "React", "jinja"))
        elif any(_covers(p, rel) for p in _paths(mirror, "jinja")):
            notices.append(_head_notice(rel, mirror, "Jinja", "react"))
        shared = mirror.get("shared")
        for item in shared if isinstance(shared, list) else []:
            if isinstance(item, dict) and item.get("path") == rel:
                shared_hits.append((mirror, str(item.get("note", ""))))
    if shared_hits:
        notices.append(_shared_notice(rel, shared_hits))
    return "\n\n".join(notices)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    tool_input = payload.get("tool_input")
    path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
    if not isinstance(path, str) or not path:
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd())
    message = notice_for(path, root)
    if message:
        output = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}
        sys.stdout.write(json.dumps(output) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
