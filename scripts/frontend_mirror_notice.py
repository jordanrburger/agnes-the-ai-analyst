#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PAGES_DIR = REPO_ROOT / "web" / "pages"


def load_registry(pages_dir: Path = PAGES_DIR) -> list[dict]:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    try:
        from app.web.page_registry import mirrors_document

        data = mirrors_document(pages_dir)
        return [*data["mirrors"], *data.get("staged", [])]
    except (OSError, ValueError, KeyError, TypeError, ImportError):
        return []


def _relative(path: str) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(REPO_ROOT.resolve())
        except ValueError:
            return path
    return p.as_posix()


def _covers(entry_path: str, edited: str) -> bool:
    entry_path = entry_path.rstrip("/")
    return edited == entry_path or edited.startswith(f"{entry_path}/")


def _heads(entry: dict) -> list[tuple[str, str, str]]:
    return [
        *(("react head", p, "") for p in entry["heads"]["react"]),
        *(("jinja head", p, "") for p in entry["heads"]["jinja"]),
        *(("shared file", s["path"], s["note"]) for s in entry["shared"]),
    ]


def _flipped_lines(m: dict, edited: str, kind: str) -> list[str]:
    return [
        f"frontend-mirror: {edited} is a {kind} of a page that currently has TWO heads.",
        f"  {m['route']}  (React, flipped {m['flipped']})",
        f"  {m['legacy_route']}  (Jinja twin)",
        *(f"  jinja:  {p}" for p in m["heads"]["jinja"]),
        *(f"  react:  {p}" for p in m["heads"]["react"]),
    ]


def _staged_lines(m: dict, edited: str, kind: str) -> list[str]:
    return [
        f"frontend-mirror: {edited} is a {kind} of a page whose React head is built but not live yet.",
        f"  {m['route']}  (served by Jinja; the React head is staged, spa:false in its web/pages fragment)",
        *(f"  jinja:  {p}" for p in m["heads"]["jinja"]),
        *(f"  react:  {p}" for p in m["heads"]["react"]),
    ]


def notices_for(path: str, registry: list[dict] | None = None) -> list[str]:
    edited = _relative(path)
    out: list[str] = []
    for m in registry if registry is not None else load_registry():
        hit = next((h for h in _heads(m) if _covers(h[1], edited)), None)
        if hit is None:
            continue
        kind, _, note = hit
        flipped = "legacy_route" in m
        lines = _flipped_lines(m, edited, kind) if flipped else _staged_lines(m, edited, kind)
        if note:
            lines.append(f"  why:    {note}")
        if flipped:
            lines.append(f'  verify: pnpm --dir web gates -- --grep "{m["route"]}"')
            lines.append("  Change both heads, or say in the PR body why one side is deliberately different.")
        else:
            lines.append("  verify: flip spa:true in your working copy to render the React head (docs/frontend-spa.md)")
            lines.append(
                "  Change both heads, or say in the PR body that the React head is left behind;"
                " the structural parity gate fails on the drift when the page flips."
            )
        out.append("\n".join(lines))
    return out


def _hook_payload_path(raw: str) -> str:
    try:
        payload = json.loads(raw)
        path = str(payload.get("tool_input", {}).get("file_path", ""))
        cwd = payload.get("cwd")
    except (ValueError, AttributeError):
        return ""
    if path and isinstance(cwd, str) and cwd and not Path(path).is_absolute():
        return str(Path(cwd) / path)
    return path


def main(argv: list[str]) -> int:
    if argv[1:] == ["--hook"]:
        path = _hook_payload_path(sys.stdin.read())
        notices = notices_for(path) if path else []
        if notices:
            context = "\n\n".join(notices)
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}}))
        return 0
    if len(argv) != 2:
        return 0
    for notice in notices_for(argv[1]):
        print(notice, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
