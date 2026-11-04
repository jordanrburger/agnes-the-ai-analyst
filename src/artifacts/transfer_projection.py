from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from src.artifacts.transfer import SCHEMA_VERSION

MAX_STEM_BYTES = 120
FALLBACK_STEM = "Untitled"
HOME_STEM = "Home"
README_STEM = "README"
COMMENTS_STEM = "Comments"
DECISIONS_STEM = "Decisions"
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
    extras: list[tuple[str, str]] | None = None,
    assets: int = 0,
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
        *[f"- `{path}` {text}" for path, text in (extras or [])],
        (
            "- `.agnes/` holds the machine part: the manifest and the full history of every revision, with the "
            "live-data queries kept as inert evidence. Do not edit it."
        ),
        (
            f"- `assets/` holds the {assets} uploaded file(s) the pages use, named by checksum. The reading files "
            "point at them with relative paths; `.agnes/` keeps the original `agnes-asset:` markers."
            if assets
            else "- `assets/` is empty: the pages use no uploaded files."
        ),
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


_ESCAPE = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~$&:=])")
_PAGE_REF = re.compile(r"agnes-page:(home|ap_[0-9a-f]{32})(?![0-9A-Za-z_])")


def _clean(text: str) -> str:
    return "".join(
        ch for ch in text if ch in "\n" or unicodedata.category(ch) not in _DROPPED_CATEGORIES
    ).replace("\r\n", "\n").replace("\r", "\n")


def escape_markdown(text: str) -> str:
    return _ESCAPE.sub(r"\\\1", _clean(text))


def _line(text: str | None) -> str:
    return escape_markdown(" ".join(_clean(text or "").split()))


def _inline(text: str, link: Callable[[str], tuple[str, str] | None] | None) -> str:
    if link is None:
        return escape_markdown(text)
    out: list[str] = []
    cursor = 0
    for match in _PAGE_REF.finditer(_clean(text)):
        found = link(match.group(1))
        if found is None:
            continue
        out.append(escape_markdown(_clean(text)[cursor : match.start()]))
        out.append(f"[{_line(found[0])}]({quote(found[1], safe='/')})")
        cursor = match.end()
    out.append(escape_markdown(_clean(text)[cursor:]))
    return "".join(out)


def _quote_block(text: str, link: Callable[[str], tuple[str, str] | None] | None, prefix: str = "") -> list[str]:
    return [f"{prefix}> {_inline(line, link)}".rstrip() for line in (_clean(text).split("\n") or [""])]


_EPOCH = datetime.min.replace(tzinfo=UTC)


def _when(value: datetime | None) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC") if value else "unknown date"


def render_comments(
    *,
    pages: list[tuple[str, str, bool]],
    comments: list[Any],
    link: Callable[[str], tuple[str, str] | None] | None,
) -> bytes | None:
    if not comments:
        return None
    lines = ["# Comments", "", "Generated from the export. Edits here are lost; the import reads `.agnes` only.", ""]
    for page_id, title, trashed in pages:
        mine = [c for c in comments if c.target.page_id == page_id]
        if not mine:
            continue
        lines += [f"## {_line(title) or 'Untitled'}{' (trashed)' if trashed else ''}", ""]
        revisions = sorted({c.target.revision for c in mine}, key=lambda r: (r is None, r or 0))
        for revision in revisions:
            lines += [f"### {'Whole page' if revision is None else f'Revision {revision}'}", ""]
            blocks = [
                (c.created_at or _EPOCH, _comment_block(c, link)) for c in mine if c.target.revision == revision
            ]
            for _, block in sorted(blocks):
                lines += block
    return "\n".join(lines).encode("utf-8")


def _comment_block(c: Any, link: Callable[[str], tuple[str, str] | None] | None) -> list[str]:
    who = _line(c.author_name or "unknown")
    status = c.status + (f" in revision {c.addressed_in_revision}" if c.addressed_in_revision else "")
    lines = [f"- **{who}**, {_when(c.created_at)}, {status}"]
    exact = (c.target.selector or {}).get("exact") if isinstance(c.target.selector, dict) else None
    if exact:
        lines += ["", "  Quote:", ""] + _quote_block(str(exact)[:500], None, "  ")
    if c.title:
        lines += ["", f"  {_line(c.title)}"]
    lines += [""] + _quote_block(c.body, link, "  ")
    for reply in sorted(c.replies, key=lambda r: (r.created_at or _EPOCH, r.author_name or "", r.body)):
        lines += ["", f"  - **{_line(reply.author_name or 'unknown')}**, {_when(reply.created_at)}", ""]
        lines += _quote_block(reply.body, link, "    ")
    lines.append("")
    return lines


def render_decisions(
    *,
    pages: dict[str, str],
    decisions: list[Any],
    comments: list[Any],
    link: Callable[[str], tuple[str, str] | None] | None,
) -> bytes | None:
    if not decisions:
        return None
    titles = {d.id: d.title for d in decisions}
    threads = {c.id: f"{_line(c.author_name or 'unknown')}, {_when(c.created_at)}" for c in comments}
    lines = ["# Decisions", "", "Generated from the export. Edits here are lost; the import reads `.agnes` only.", ""]
    def block(d: Any) -> list[str]:
        out = [f"## {_line(d.title) or 'Untitled'}", ""]
        out.append(f"- Outcome: {d.outcome}")
        out.append(f"- Decided by: {_line(d.decided_by_name or 'unknown')}, {_when(d.decided_at)}")
        if d.target is not None:
            where = _line(pages.get(d.target.page_id, d.target.page_id))
            revision = f", revision {d.target.revision}" if d.target.revision is not None else ""
            out.append(f"- Target: {where}{revision}")
        if d.supersedes and titles.get(d.supersedes):
            out.append(f"- Supersedes: {_line(titles.get(d.supersedes, ''))}")
        sources = sorted(threads[t] for t in d.source_thread_ids if t in threads)
        if sources:
            out.append(f"- Source comments: {'; '.join(sources)}")
        if d.statement:
            out += ["", "Statement:", ""] + _quote_block(d.statement, link)
        if d.rationale:
            out += ["", "Rationale:", ""] + _quote_block(d.rationale, link)
        out.append("")
        return out

    for _, rendered in sorted((d.decided_at, block(d)) for d in decisions):
        lines += rendered
    return "\n".join(lines).encode("utf-8")
