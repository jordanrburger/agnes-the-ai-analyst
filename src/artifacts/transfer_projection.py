from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from src.artifacts.transfer import SCHEMA_VERSION

MAX_STEM_BYTES = 120
FALLBACK_STEM = "Untitled"
HOME_STEM = "Home"
README_STEM = "README"
_FORBIDDEN = re.compile(r'[/\\:*?"<>|]')
_DEVICES = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
)
_DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def _key(stem: str) -> str:
    return unicodedata.normalize("NFC", stem).casefold()


def _cut(text: str, max_bytes: int) -> str:
    out: list[str] = []
    used = 0
    for ch in text:
        used += len(ch.encode("utf-8"))
        if used > max_bytes:
            break
        out.append(ch)
    return "".join(out)


def safe_stem(title: str) -> str:
    text = unicodedata.normalize("NFC", title or "")
    text = "".join(" " if unicodedata.category(ch) in {"Zs"} else ch for ch in text)
    text = "".join(ch for ch in text if unicodedata.category(ch) not in _DROPPED_CATEGORIES)
    text = _FORBIDDEN.sub("-", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = _cut(text, MAX_STEM_BYTES).strip(" .")
    if unicodedata.normalize("NFKC", text).split(".", 1)[0].strip().casefold() in _DEVICES:
        text = f"_{text}"
    return text


class NameAllocator:
    def __init__(self, reserved: Iterable[str] = ()) -> None:
        self._taken = {_key(stem) for stem in reserved}
        self._next: dict[str, int] = {}

    def allocate(self, title: str, extension: str) -> str:
        base = safe_stem(title) or FALLBACK_STEM
        candidate = base
        cursor = _key(_cut(base, MAX_STEM_BYTES - 6))
        number = self._next.get(cursor, 2)
        while _key(candidate) in self._taken:
            suffix = f" {number}"
            candidate = _cut(base, MAX_STEM_BYTES - len(suffix)).rstrip(" .") + suffix
            number += 1
        self._next[cursor] = number
        self._taken.add(_key(candidate))
        return f"{candidate}{extension}"


@dataclass(frozen=True)
class ReadmeLine:
    path: str
    title: str
    revision: int | None
    html_only: bool = False


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", "".join(ch for ch in text if unicodedata.category(ch) not in _DROPPED_CATEGORIES))[:200]


def render_readme(
    *,
    title: str,
    scope: str,
    exported_at: datetime,
    base_url: str,
    artifact_id: str,
    pages: list[ReadmeLine],
    trashed: list[ReadmeLine],
    link_rewrite: str = "none",
    unresolved: list[tuple[str, str, str]] | None = None,
) -> bytes:
    scope_text = (
        "every retained revision of every page, trashed pages included, and every comment and decision"
        if scope == "history"
        else "only the revision each page displayed when it was exported, with every comment and decision"
    )
    lines = [
        f"# {_plain(title) or 'Agnes artifact export'}",
        "",
        (
            "This folder is the export of one Agnes artifact. It reads like a Markdown vault and it also carries the "
            "whole artifact byte for byte, so another Agnes instance can import it."
        ),
        "",
        f"- Export schema: {SCHEMA_VERSION} (`agnes-artifact-export`)",
        f"- Scope: `{scope}` - {scope_text}",
        f"- Exported: {exported_at.strftime('%Y-%m-%d %H:%M UTC')} from {_plain(base_url)} (artifact {_plain(artifact_id)})",
        (
            "- Links between pages in the reading files point at the sibling files (`link_rewrite: projections`); "
            "the history under `.agnes/` keeps them as they were written."
            if link_rewrite == "projections"
            else "- Links inside the pages are not rewritten (`link_rewrite: none`); they keep pointing where they pointed."
        ),
        "",
        "## What is in here",
        "",
        (
            "- `Home.md` and one file per page are reading copies of the revision each page displayed. They are "
            "generated, never the source of truth."
        ),
        "- A page whose revision has no Markdown is written as an `.html` file instead.",
        (
            "- `.agnes/` holds the machine part: the manifest and the full history of every revision, with the "
            "live-data queries kept as inert evidence. Do not edit it."
        ),
        "- `assets/` is reserved and empty; images stay inline in the pages.",
        "",
        "## How to open it",
        "",
        (
            "Open this folder as a vault in Obsidian, or read the files in any Markdown editor. The `.agnes` folder is "
            "hidden by most tools. A hidden folder is not a lock: the history travels with the archive and anyone who "
            "holds the file can read it."
        ),
        "",
        "## How to import it",
        "",
        (
            "Zip the folder as it is and run `agnes artifact import FILE.zip` on the instance that should receive it. "
            "The import restores from `.agnes/` and refuses an archive whose reading files were edited, because edits "
            "to them would be lost; re-export, or put the files back as they were."
        ),
        "",
        "## Pages",
        "",
    ]
    for line in pages:
        suffix = f" (revision {line.revision})" if line.revision is not None else ""
        note = " - HTML only" if line.html_only else ""
        lines.append(f"- {_plain(line.path)}: {_plain(line.title)}{suffix}{note}")
    if trashed:
        lines += ["", "## Trashed pages (history scope)", ""]
        for line in trashed:
            lines.append(f"- {_plain(line.path)}: {_plain(line.title)}")
    if unresolved:
        lines += ["", "## Links left as written", ""]
        for path, target, reason in unresolved[:200]:
            lines.append(f"- {_plain(path)}: agnes-page:{_plain(target)} ({reason})")
        if len(unresolved) > 200:
            lines.append(f"- ... and {len(unresolved) - 200} more")
    lines.append("")
    return "\n".join(lines).encode("utf-8")
