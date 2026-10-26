"""Read the bundled ``CHANGELOG.md`` for the in-app "What's new" page.

The image ships the changelog of exactly the build it runs, so the page can
never announce a version newer than the instance — an instance pinned weeks
behind ``main`` simply shows its own history. ``[Unreleased]`` is always
empty in a released image (the daily cut folds fragments into a numbered
section) and is skipped.

Parsing is cheap but the file is multi-megabyte, so the parse is cached per
file mtime; HTML for a version is rendered lazily and cached with it.

Shape of an entry, as the changelog writes it::

    - **Lead sentence the user sees.** Then the mechanism, endpoints, flags,
      hanging-indented continuation lines.

The bold lead becomes the headline; the rest is the collapsible detail. A
bullet without a bold lead (older releases) uses its first sentence.
"""

from __future__ import annotations

import html
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app import documentation
from app.markdown_render import render_safe

CHANGELOG_PATH = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
#: Pending fragments. A build between two daily cuts carries its changes here
#: rather than under a numbered heading, and the image ships the directory, so
#: its fragments are exactly what this build adds on top of the last release.
FRAGMENTS_DIR = CHANGELOG_PATH.parent / "changelog.d"
#: Pseudo-version under which the fragments are grouped.
BUILD_VERSION = "__build__"

#: Sections that carry nothing a reader of the product needs. Dropped.
HIDDEN_SECTIONS = frozenset({"internal", "test", "review", "tracker-only", "documentation"})
#: Changes a release shows before its "Show N more" button.
PREVIEW_ENTRIES = 15
#: Display order; anything unlisted follows in file order.
SECTION_ORDER = ("Overview", "Added", "Changed", "Security", "Deprecated", "Removed", "Fixed")
#: Name for the bullets some older releases list before their first heading.
OVERVIEW_SECTION = "Overview"
#: Every historical spelling of the breaking marker: ``**BREAKING**`` (the
#: current form), ``**BREAKING:**``, ``**BREAKING (ops):**``, and a whole bold
#: lead that opens with it (``**BREAKING (admin API): the lead.**``). Not
#: ``**BREAKING-adjacent …**`` or ``**BREAKING-revert …**``, which are not.
_BREAKING_MARKER_RE = re.compile(r"^\*\*BREAKING(?=\s|\(|:|\*\*)\s*(?:\([^)]*\))?\s*:?\s*(?:\*\*\s*[:—-]?\s*)?")

_VERSION_RE = re.compile(r"^## \[(?P<version>[^\]]+)\](?:\s*[-—–]\s*(?P<date>\d{4}-\d{2}-\d{2}))?")
_SECTION_RE = re.compile(r"^### (?P<name>.+?)\s*$")
#: Many historical release headings carry their first section glued onto the
#: same line: ``## [0.79.0] - 2026-08-05### Added``.
_GLUED_SECTION_RE = re.compile(r"###\s*(?P<name>.+?)\s*$")
#: A heading's category is its leading word; historical headings qualify it
#: (``### Internal (home + news work)``, ``### Internal — risk-accepted …``).
_CATEGORY_RE = re.compile(r"[A-Za-z][A-Za-z-]*")
_BOLD_LEAD_RE = re.compile(r"^\*\*(?P<lead>.+?)\*\*\s*(?P<rest>.*)$", re.DOTALL)
_SENTENCE_RE = re.compile(r"^(?P<lead>.+?[.!?])(?:\s+(?P<rest>.*))?$", re.DOTALL)
_ANCHOR_RE = re.compile(r'<a\b[^>]*?\bhref="(?P<href>[^"]*)"[^>]*>(?P<text>.*?)</a>', re.DOTALL)
_ROUTABLE_RE = re.compile(r"^(?:/|#|[a-z][a-z0-9+.-]*:)", re.IGNORECASE)


@dataclass
class Entry:
    headline_md: str
    detail_md: str
    breaking: bool
    headline_html: str = ""
    detail_html: str = ""


@dataclass
class Section:
    name: str
    entries: list[Entry] = field(default_factory=list)

    @property
    def is_removed(self) -> bool:
        return self.name.lower() == "removed"


@dataclass
class Version:
    version: str
    date: str | None
    sections: list[Section] = field(default_factory=list)
    rendered: bool = False

    @property
    def is_build(self) -> bool:
        return self.version == BUILD_VERSION

    @property
    def breaking_count(self) -> int:
        return sum(1 for s in self.sections for e in s.entries if e.breaking)

    @property
    def entry_count(self) -> int:
        return sum(len(s.entries) for s in self.sections)


def _split_entry(text: str) -> Entry:
    text = text.strip()
    marker = _BREAKING_MARKER_RE.match(text)
    breaking = marker is not None
    if marker:
        rest = text[marker.end() :]
        # When the marker closed its own bold span the lead starts fresh;
        # otherwise it opened the lead's bold span, which stays open.
        closed = marker.group(0).rstrip(" :—-").endswith("**")
        text = rest.lstrip(" :—-") if closed else "**" + rest
        # "**BREAKING (UI):** demo content removed" reads as a sentence once
        # the marker is gone, so it starts with a capital.
        text = re.sub(r"^(\*\*)?([a-z])", lambda m: (m.group(1) or "") + m.group(2).upper(), text)
    m = _BOLD_LEAD_RE.match(text)
    if m:
        lead = m["lead"].strip()
        # A bold lead that stops mid-sentence continues in the detail.
        if not lead.endswith((".", "!", "?", ":")):
            lead += "…"
        return Entry(lead, m["rest"].strip(), breaking)
    first_para, _, tail = text.partition("\n\n")
    flat = " ".join(first_para.split())
    m = _SENTENCE_RE.match(flat)
    if m and len(m["lead"]) <= 240:
        rest = ((m["rest"] or "") + ("\n\n" + tail if tail else "")).strip()
        return Entry(m["lead"], rest, breaking)
    return Entry(flat, tail.strip(), breaking)


def _flush_bullet(section: Section | None, lines: list[str]) -> None:
    if section is None or not lines:
        return
    # Drop the hanging indent the continuation lines carry.
    body = "\n".join(line.removeprefix("  ") for line in lines)
    section.entries.append(_split_entry(body))


def parse(text: str) -> list[Version]:
    versions: list[Version] = []
    version: Version | None = None
    section: Section | None = None
    bullet: list[str] = []
    headed = False  # has the current release reached its first ### heading?

    def open_section(heading: str) -> Section | None:
        m = _CATEGORY_RE.match(heading)
        category = m.group(0).lower() if m else heading.lower()
        if category in HIDDEN_SECTIONS:
            return None
        # A standard category groups under its canonical name, whatever
        # qualifier the heading carried; anything else keeps its own heading.
        name = category.capitalize() if category.capitalize() in SECTION_ORDER else heading
        assert version is not None
        found = next((s for s in version.sections if s.name == name), None)
        if found is None:
            found = Section(name)
            version.sections.append(found)
        return found

    for raw in text.splitlines():
        vm = _VERSION_RE.match(raw)
        if vm:
            _flush_bullet(section, bullet)
            bullet, section = [], None
            if vm["version"].lower() == "unreleased":
                version = None
                continue
            version = Version(vm["version"], vm["date"])
            versions.append(version)
            glued = _GLUED_SECTION_RE.search(raw[vm.end() :])
            headed = glued is not None
            if glued:
                section = open_section(glued["name"])
            continue
        if version is None:
            continue
        sm = _SECTION_RE.match(raw)
        if sm:
            _flush_bullet(section, bullet)
            bullet = []
            section = open_section(sm["name"].strip())
            headed = True
            continue
        if section is None and not headed and raw.startswith(("- ", "* ")):
            section = open_section(OVERVIEW_SECTION)
        if section is None:
            continue
        if raw.startswith(("- ", "* ")):
            _flush_bullet(section, bullet)
            bullet = [raw[2:]]
        elif bullet and (raw.startswith(" ") or raw == ""):
            bullet.append(raw)
        elif raw.strip() == "---":
            continue
        else:
            _flush_bullet(section, bullet)
            bullet = []

    _flush_bullet(section, bullet)

    order = {name: i for i, name in enumerate(SECTION_ORDER)}
    for v in versions:
        v.sections = [s for s in v.sections if s.entries]
        v.sections.sort(key=lambda s: order.get(s.name, len(order)))
    # A release with nothing user-facing (Internal only) is kept: an instance
    # may be running it, and the page says so instead of skipping the number.
    return versions


def _unlink(rendered: str, keep: Callable[[str], bool]) -> str:
    return _ANCHOR_RE.sub(lambda m: m.group(0) if keep(html.unescape(m["href"])) else m["text"], rendered)


def _routable(href: str) -> bool:
    return _ROUTABLE_RE.match(href) is not None


def _render_entry(markdown: str) -> str:
    return _unlink(render_safe(markdown), _routable) if markdown else ""


def _render(version: Version) -> None:
    if version.rendered:
        return
    for s in version.sections:
        for e in s.entries:
            e.headline_html = _render_entry(e.headline_md)
            e.detail_html = _render_entry(e.detail_md)
    version.rendered = True


def live_html(rendered: str, visible_slugs: set[str]) -> str:
    if 'href="/' not in rendered:
        return rendered

    def keep(href: str) -> bool:
        return not href.startswith("/") or href.startswith("//") or documentation.link_is_live(href, visible_slugs)

    return _unlink(rendered, keep)


_lock = threading.Lock()
_cache: tuple[float, list[Version]] | None = None


def load_versions(path: Path = CHANGELOG_PATH) -> list[Version]:
    """Parsed versions, newest first; ``[]`` when the file is absent."""
    global _cache
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []
    with _lock:
        if _cache is None or _cache[0] != mtime:
            _cache = (mtime, parse(path.read_text(encoding="utf-8")))
        return _cache[1]


def base_version(version: str) -> str:
    """``1.3.0+2026.09.123`` -> ``1.3.0``: the build stamp is a PEP 440 local
    segment (``scripts/ci/stamp_build_version.py``), the changelog knows only
    the public part."""
    return version.split("+", 1)[0]


_build_cache: tuple[tuple, Version | None] | None = None


def load_build(directory: Path = FRAGMENTS_DIR) -> Version | None:
    """The fragments in ``changelog.d/`` as one pseudo-version, or ``None``."""
    global _build_cache
    try:
        files = sorted(p for p in directory.glob("*.md") if p.name != "README.md")
        key = tuple((p.name, p.stat().st_mtime) for p in files)
    except OSError:
        return None
    with _lock:
        if _build_cache is None or _build_cache[0] != key:
            body = "\n".join(p.read_text(encoding="utf-8") for p in files)
            parsed = parse(f"## [{BUILD_VERSION}]\n{body}") if files else []
            _build_cache = (key, parsed[0] if parsed else None)
        return _build_cache[1]


def page(page_no: int, per_page: int = 10) -> tuple[list[Version], int]:
    """One page of rendered versions and the total page count. Page 1 opens
    with this build's unreleased changes when there are any."""
    versions = load_versions()
    build = load_build()
    if build is not None:
        versions = [build, *versions]
    total = max(1, -(-len(versions) // per_page))
    page_no = min(max(1, page_no), total)
    chunk = versions[(page_no - 1) * per_page : page_no * per_page]
    render(chunk)
    return chunk, total


def render(versions: list[Version]) -> None:
    with _lock:
        for v in versions:
            _render(v)
