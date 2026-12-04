from __future__ import annotations

import dataclasses
import functools
import json
import logging
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.agnes_features.availability import CAPABILITY_KEYS
from app.agnes_features.diagram import mermaid_source, mm_text, parse_diagram, parse_fields

log = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
PAGES_DIR = PACKAGE_DIR / "pages"
NEWS_PATH = PACKAGE_DIR / "news.json"
MEDIA_PATH = PACKAGE_DIR / "media.json"
STATIC_DIR = PACKAGE_DIR.parent / "web" / "static" / "agnes-features"
STATIC_URL_PREFIX = "/static/agnes-features/"

OVERVIEW_SLUG = "overview"
TECHNICAL_SLUG = "technical"
RESERVED_SLUGS = frozenset({"news", "whats-new", OVERVIEW_SLUG})

BUILDER_DIVIDER_LABEL = "For builders"
BUILDER_DIVIDER_DESCRIPTION = (
    "How it works, how to build on it and how to extend it, for developers and hackathon teams."
)

EditorialStatus = Literal["available", "admin_turns_on", "experimental"]
Maturity = Literal["stable", "experimental"]
NewsKind = Literal["new", "improved", "fixed", "changed", "deprecated", "removed"]
DateBasis = Literal["release_date", "main_merge"]
Importance = Literal["major", "normal"]
Audience = Literal["everyone", "admin"]

STATUS_BY_BADGE: dict[str, EditorialStatus] = {
    "Available": "available",
    "Admin turns on": "admin_turns_on",
    "Experimental": "experimental",
}
_BADGE_RE = "|".join(re.escape(b) for b in sorted(STATUS_BY_BADGE, key=len, reverse=True))
_CAPABILITY_KEY_RE = r"(?:\s+\[([a-z0-9_]+)\])?"
_CARD_RE = re.compile(r"^\*\*(.+?)\*\*\s+·\s+(" + _BADGE_RE + r")" + _CAPABILITY_KEY_RE + r"\s+—\s+(.*)$", re.DOTALL)
_REQ_LABEL_RE = re.compile(r"\*\*Requires:\*\*\s*")
_REQ_PARA_RE = re.compile(r"^\*\*Requires:\*\*")
_IN_PRODUCT_RE = re.compile(r"^\*\*In \{\{ brand \}\}:\*\*\s*(.*)$", re.DOTALL)
_STATUS_RE = re.compile(r"^>\s*\*\*Status:\*\*\s*(.*?)" + _CAPABILITY_KEY_RE + r"\s*$", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_ID_SUFFIX_RE = re.compile(r"\s*\{#([\w-]+)\}\s*$")
_LIST_RE = re.compile(r"^\s{0,3}[-*+]\s+|^\s{0,3}\d+[.)]\s+")
_DIVIDER_RE = re.compile(r"^\*?\s*Below: for builders\s*\*?$")
_LINK_ONLY_RE = re.compile(r"^\[([^\]]+)\]\(([^)\s]+)\)$")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
BRAND_PLACEHOLDER = "{{ brand }}"
DEFAULT_BRAND = "Agnes"
_SPECIAL_FENCES = ("diagram", "screenshot")


@dataclass(frozen=True)
class PageSpec:
    slug: str
    pillar: str | None


CATALOG: tuple[PageSpec, ...] = (
    PageSpec(OVERVIEW_SLUG, None),
    PageSpec("ask-agnes", "p01"),
    PageSpec("company-data", "p02"),
    PageSpec("metrics", "p03"),
    PageSpec("company-knowledge", "p04"),
    PageSpec("agents", "p05"),
    PageSpec("artifacts", "p06"),
    PageSpec("data-apps", "p07"),
    PageSpec("skills-and-plugins", "p08"),
    PageSpec("your-tools", "p09"),
    PageSpec("governance", "p10"),
    PageSpec("agent-wallet", "p11"),
    PageSpec(TECHNICAL_SLUG, "platform"),
)
PLATFORM_THEME_TITLE = "Across Agnes"


@dataclass(frozen=True)
class Prose:
    markdown: str


@dataclass(frozen=True)
class CardSpec:
    title: str
    href: str | None
    text: str
    requires: str | None
    status: EditorialStatus
    capability: str | None


@dataclass(frozen=True)
class Capabilities:
    cards: tuple[CardSpec, ...]


@dataclass(frozen=True)
class DiagramSpec:
    title: str
    kind: str
    mermaid: str
    caption: str


@dataclass(frozen=True)
class Screenshot:
    src: str
    width: int
    height: int
    alt: str
    caption: str


@dataclass(frozen=True)
class Divider:
    label: str
    description: str


Block = Prose | Capabilities | DiagramSpec | Screenshot | Divider


@dataclass(frozen=True)
class SectionSpec:
    id: str
    title: str
    builder: bool
    blocks: tuple[Block, ...]


@dataclass(frozen=True)
class TrustPoint:
    title: str
    text: str
    href: str | None
    link_label: str | None


@dataclass(frozen=True)
class PageContent:
    slug: str
    pillar: str | None
    title: str
    location: str | None
    status: EditorialStatus | None
    capability: str | None
    requires: str | None
    outcome: str | None
    trust_points: tuple[TrustPoint, ...]
    intro: tuple[Block, ...]
    sections: tuple[SectionSpec, ...]


@dataclass(frozen=True)
class NewsEntry:
    id: str
    date: str
    date_basis: DateBasis
    pillar: str
    kind: NewsKind
    status: EditorialStatus
    importance: Importance
    audience: Audience
    title: str
    summary: str
    requires: str | None
    action: str | None
    page_slug: str | None
    anchor: str | None


@dataclass(frozen=True)
class NewsEdition:
    coverage_start: str
    reviewed_through_date: str
    reviewed_through_commit: str
    generated_at: str
    entries: tuple[NewsEntry, ...]


def _slugify(text: str) -> str:
    text = re.sub(r"[`*_\[\]()]", "", text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text.lower())
    return re.sub(r"[\s_-]+", "-", text).strip("-") or "section"


def _plain(inline_markdown: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", inline_markdown)
    return re.sub(r"[*_`]", "", s).strip()


def _is_fence(line: str) -> bool:
    return line.lstrip().startswith("```")


def _blocks(lines: list[str]) -> Iterator[tuple[str, int, int]]:
    i, n = 0, len(lines)

    def paragraph_end(start: int) -> int:
        j = start + 1
        while (
            j < n
            and lines[j].strip()
            and not _LIST_RE.match(lines[j])
            and not _is_fence(lines[j])
            and not _HEADING_RE.match(lines[j])
        ):
            j += 1
        return j

    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if _is_fence(line):
            j = i + 1
            while j < n and not _is_fence(lines[j]):
                j += 1
            yield "fence", i, min(j + 1, n)
            i = j + 1
            continue
        if _HEADING_RE.match(line):
            yield "heading", i, i + 1
            i += 1
            continue
        if line.lstrip().startswith("|"):
            j = i + 1
            while j < n and lines[j].lstrip().startswith("|"):
                j += 1
            yield "table", i, j
            i = j
            continue
        j = paragraph_end(i)
        yield ("item" if _LIST_RE.match(line) else "para"), i, j
        i = j


def _joined(lines: list[str], a: int, b: int, strip_list: bool = False) -> str:
    text = " ".join(line.strip() for line in lines[a:b])
    if strip_list:
        text = _LIST_RE.sub("", text, count=1)
    return text


def _status_from(badge: str) -> EditorialStatus:
    return STATUS_BY_BADGE[badge]


def _parse_trust_point(item: str) -> TrustPoint:
    m = re.match(r"^\*\*(.+?)\*\*,?\s*(.*?)\s*(\[[^\]]+\]\([^)]+\))?\s*$", item)
    if not m:
        return TrustPoint(title=item, text="", href=None, link_label=None)
    head, rest, link = m.group(1), m.group(2), m.group(3)
    rest = rest[0].upper() + rest[1:] if rest else rest
    lm = _LINK_ONLY_RE.match(link) if link else None
    return TrustPoint(
        title=head,
        text=rest,
        href=lm.group(2) if lm else None,
        link_label=lm.group(1) if lm else None,
    )


@dataclass
class _Hero:
    location: str | None = None
    status: EditorialStatus | None = None
    capability: str | None = None
    requires: str | None = None
    outcome: str | None = None
    trust: list[TrustPoint] | None = None
    body_start: int = 0


def _parse_hero(hero_lines: list[str], is_overview: bool) -> _Hero:
    hero = _Hero(trust=[])
    consumed = 0
    body_start = len(hero_lines)
    for kind, a, b in _blocks(hero_lines):
        if a < consumed:
            continue
        text = _joined(hero_lines, a, b)
        m_in = _IN_PRODUCT_RE.match(text)
        m_st = _STATUS_RE.match(text)
        if kind == "para" and m_in:
            hero.location = m_in.group(1).strip()
        elif kind == "para" and m_st:
            hero.status = _status_from(m_st.group(1).strip()) if m_st.group(1).strip() in STATUS_BY_BADGE else None
            hero.capability = m_st.group(2)
        elif kind == "para" and _REQ_PARA_RE.match(text):
            hero.requires = _REQ_LABEL_RE.sub("", text, count=1).strip()
        elif kind == "para" and text.startswith(">") and hero.outcome is None:
            hero.outcome = " ".join(line.lstrip(">").strip() for line in hero_lines[a:b])
        elif kind == "para" and hero.outcome is None and not text.startswith(("---", "**How")):
            hero.outcome = text
        elif kind == "item" and is_overview and not hero.trust:
            items = []
            end = a
            for kind2, a2, b2 in _blocks(hero_lines[a:]):
                if kind2 != "item":
                    break
                items.append(_joined(hero_lines, a + a2, a + b2, strip_list=True))
                end = a + b2
            hero.trust = [_parse_trust_point(item) for item in items]
            consumed = end
            body_start = end
            continue
        else:
            body_start = a
            break
        body_start = b
    hero.body_start = body_start
    return hero


def _split_sections(body: list[str]) -> list[tuple[str | None, list[str]]]:
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    in_fence = False
    for line in body:
        if _is_fence(line):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            sections.append((line[3:], []))
        else:
            sections[-1][1].append(line)
    return sections


def _extract_divider(lines: list[str]) -> tuple[list[str], bool]:
    in_fence = False
    for i, line in enumerate(lines):
        if _is_fence(line):
            in_fence = not in_fence
        if not in_fence and _DIVIDER_RE.match(line.strip()):
            j = i - 1
            while j >= 0 and not lines[j].strip():
                j -= 1
            start = j if j >= 0 and lines[j].strip() == "---" else i
            return lines[:start] + lines[i + 1 :], True
    return lines, False


def _card_from(match: re.Match[str], requires_override: str | None = None) -> CardSpec:
    title_raw, badge, key, rest = match.group(1), match.group(2), match.group(3), match.group(4)
    parts = _REQ_LABEL_RE.split(rest, maxsplit=1)
    requires = parts[1].strip() if len(parts) == 2 else None
    link = _LINK_ONLY_RE.match(title_raw.strip())
    return CardSpec(
        title=link.group(1) if link else title_raw,
        href=link.group(2) if link else None,
        text=parts[0].strip(),
        requires=requires or requires_override,
        status=_status_from(badge),
        capability=key,
    )


def _collect_cards(lines: list[str], blist: list[tuple[str, int, int]], k: int) -> tuple[list[CardSpec], int, int]:
    cards: list[CardSpec] = []
    end = blist[k][2]
    while k < len(blist):
        kind, a, b = blist[k]
        if kind not in ("item", "para"):
            break
        text = _joined(lines, a, b, strip_list=(kind == "item"))
        m = _CARD_RE.match(text)
        if m:
            cards.append(_card_from(m))
        elif kind == "para" and _REQ_PARA_RE.match(text) and cards and cards[-1].requires is None:
            last = cards[-1]
            cards[-1] = CardSpec(
                title=last.title,
                href=last.href,
                text=last.text,
                requires=_REQ_LABEL_RE.sub("", text, count=1).strip(),
                status=last.status,
                capability=last.capability,
            )
        else:
            break
        end = b
        k += 1
    return cards, end, k


def _screenshot_for(
    page_slug: str, n: int, fields: dict[str, str], media: dict[tuple[str, int], dict]
) -> Screenshot | None:
    entry = media.get((page_slug, n))
    if entry is None:
        return None
    return Screenshot(
        src=STATIC_URL_PREFIX + entry["file"],
        width=entry["width"],
        height=entry["height"],
        alt=entry["alt"],
        caption=fields.get("caption", ""),
    )


def _section_blocks(
    lines: list[str], page_slug: str, media: dict[tuple[str, int], dict], shot_counter: list[int]
) -> list[Block]:
    out: list[Block] = []
    blist = list(_blocks(lines))
    pos = 0
    k = 0

    def flush_prose(upto: int) -> None:
        text = "\n".join(lines[pos:upto]).strip("\n")
        if text.strip():
            out.append(Prose(markdown=text))

    while k < len(blist):
        kind, a, b = blist[k]
        if kind == "fence":
            info = lines[a].strip()[3:].strip()
            if info in _SPECIAL_FENCES:
                fields = parse_fields("\n".join(lines[a + 1 : b - 1]))
                flush_prose(a)
                if info == "diagram":
                    diagram, _issues = parse_diagram(fields)
                    if diagram.nodes:
                        out.append(
                            DiagramSpec(
                                title=diagram.title,
                                kind=diagram.kind,
                                mermaid=mermaid_source(diagram),
                                caption=diagram.caption,
                            )
                        )
                else:
                    shot_counter[0] += 1
                    shot = _screenshot_for(page_slug, shot_counter[0], fields, media)
                    if shot is not None:
                        out.append(shot)
                pos = b
            k += 1
            continue
        if kind in ("item", "para"):
            text = _joined(lines, a, b, strip_list=(kind == "item"))
            if _CARD_RE.match(text):
                cards, end, k = _collect_cards(lines, blist, k)
                flush_prose(a)
                out.append(Capabilities(cards=tuple(cards)))
                pos = end
                continue
        k += 1
    flush_prose(len(lines))
    return out


def parse_page(slug: str, pillar: str | None, raw: str, media: dict[tuple[str, int], dict]) -> PageContent:
    lines = _COMMENT_RE.sub("", raw).rstrip().split("\n")
    h1 = next((i for i, line in enumerate(lines) if line.startswith("# ")), None)
    if h1 is None:
        raise ValueError(f"{slug}: no H1")
    rest = lines[h1 + 1 :]
    end_hero = next((i for i, line in enumerate(rest) if line.startswith("## ")), len(rest))
    hero = _parse_hero(rest[:end_hero], is_overview=slug == OVERVIEW_SLUG)
    body = rest[hero.body_start :]
    shot_counter = [0]
    used_ids: set[str] = set()
    intro: tuple[Block, ...] = ()
    sections: list[SectionSpec] = []
    builder = False
    for heading, section_lines in _split_sections(body):
        lines_wo_divider, found_divider = _extract_divider(section_lines)
        blocks = _section_blocks(lines_wo_divider, slug, media, shot_counter)
        if found_divider:
            blocks.append(Divider(label=BUILDER_DIVIDER_LABEL, description=BUILDER_DIVIDER_DESCRIPTION))
        if heading is None:
            intro = tuple(blocks)
        else:
            m = _ID_SUFFIX_RE.search(heading)
            title = _ID_SUFFIX_RE.sub("", heading)
            base = m.group(1) if m else _slugify(title.replace(BRAND_PLACEHOLDER, DEFAULT_BRAND))
            section_id, n = base, 2
            while section_id in used_ids:
                section_id = f"{base}-{n}"
                n += 1
            used_ids.add(section_id)
            sections.append(SectionSpec(id=section_id, title=_plain(title), builder=builder, blocks=tuple(blocks)))
        if found_divider:
            builder = True
    return PageContent(
        slug=slug,
        pillar=pillar,
        title=lines[h1][2:].strip(),
        location=hero.location,
        status=hero.status,
        capability=hero.capability,
        requires=hero.requires,
        outcome=hero.outcome,
        trust_points=tuple(hero.trust or ()),
        intro=intro,
        sections=tuple(sections),
    )


def _load_media() -> dict[tuple[str, int], dict]:
    doc = json.loads(MEDIA_PATH.read_text(encoding="utf-8"))
    media: dict[tuple[str, int], dict] = {}
    for entry in doc["images"]:
        if not (STATIC_DIR / entry["file"]).is_file():
            log.warning(
                "agnes features: image %s is listed in the manifest but missing; blocks using it are dropped",
                entry["file"],
            )
            continue
        media[(entry["page"], entry["n"])] = entry
    return media


def _capability_keys(pages: dict[str, PageContent]) -> set[str]:
    keys: set[str] = set()
    for page in pages.values():
        if page.capability:
            keys.add(page.capability)
        for block in (*page.intro, *(b for s in page.sections for b in s.blocks)):
            if isinstance(block, Capabilities):
                keys.update(c.capability for c in block.cards if c.capability)
    return keys


def _with_brand(value: object, brand: str) -> object:
    if isinstance(value, str):
        from app.instance_config import fix_brand_articles

        return (
            fix_brand_articles(value.replace(BRAND_PLACEHOLDER, brand), brand) if BRAND_PLACEHOLDER in value else value
        )
    if isinstance(value, tuple):
        return tuple(_with_brand(v, brand) for v in value)
    if isinstance(value, DiagramSpec):
        return dataclasses.replace(
            value,
            title=value.title.replace(BRAND_PLACEHOLDER, brand),
            mermaid=value.mermaid.replace(BRAND_PLACEHOLDER, mm_text(brand)),
            caption=value.caption.replace(BRAND_PLACEHOLDER, brand),
        )
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.replace(
            value, **{f.name: _with_brand(getattr(value, f.name), brand) for f in dataclasses.fields(value)}
        )
    return value


def _branded_page(page: PageContent, brand: str) -> PageContent:
    branded = _with_brand(page, brand)
    assert isinstance(branded, PageContent)
    return branded


def _brand() -> str:
    from app.instance_config import get_instance_brand_short

    return get_instance_brand_short()


@functools.cache
def _raw_pages() -> dict[str, PageContent]:
    media = _load_media()
    pages: dict[str, PageContent] = {}
    for spec in CATALOG:
        raw = (PAGES_DIR / f"{spec.slug}.md").read_text(encoding="utf-8")
        pages[spec.slug] = parse_page(spec.slug, spec.pillar, raw, media)
    unknown = sorted(_capability_keys(pages) - CAPABILITY_KEYS)
    if unknown:
        raise ValueError(f"agnes features: unknown capability key(s) in the pages: {', '.join(unknown)}")
    return pages


@functools.lru_cache(maxsize=4)
def _branded_pages(brand: str) -> dict[str, PageContent]:
    return {slug: _branded_page(page, brand) for slug, page in _raw_pages().items()}


def load_pages() -> dict[str, PageContent]:
    return _branded_pages(_brand())


def get_page(slug: str) -> PageContent | None:
    if slug in RESERVED_SLUGS:
        return None
    return load_pages().get(slug)


def maturity_of(status: EditorialStatus) -> Maturity:
    return "experimental" if status == "experimental" else "stable"


def get_overview() -> PageContent:
    return load_pages()[OVERVIEW_SLUG]


def page_order() -> tuple[str, ...]:
    return tuple(spec.slug for spec in CATALOG)


def _split_link(link: str) -> tuple[str | None, str | None]:
    path, _, anchor = link.partition("#")
    slug = path.removeprefix("/features").removeprefix("/") or OVERVIEW_SLUG
    return slug, anchor or None


@functools.cache
def _raw_news() -> NewsEdition:
    doc = json.loads(NEWS_PATH.read_text(encoding="utf-8"))
    entries = []
    for e in doc["entries"]:
        slug, anchor = _split_link(e["link"])
        entries.append(
            NewsEntry(
                id=e["id"],
                date=e["date"],
                date_basis=e["date_basis"],
                pillar=e["pillar"],
                kind=e["kind"],
                status=_status_from(e["status"]),
                importance=e["importance"],
                audience=e.get("audience", "everyone"),
                title=e["title_en"],
                summary=e["summary_en"],
                requires=e.get("requires_en"),
                action=e.get("action_en") if e.get("action_required") else None,
                page_slug=slug,
                anchor=anchor,
            )
        )
    return NewsEdition(
        coverage_start=doc["coverage_start"],
        reviewed_through_date=doc["reviewed_through_date"],
        reviewed_through_commit=doc["reviewed_through_commit"],
        generated_at=doc["generated_at"],
        entries=tuple(entries),
    )


@functools.lru_cache(maxsize=4)
def _branded_news(brand: str) -> NewsEdition:
    branded = _with_brand(_raw_news(), brand)
    assert isinstance(branded, NewsEdition)
    return branded


def load_news() -> NewsEdition:
    return _branded_news(_brand())


def clear_caches() -> None:
    _raw_pages.cache_clear()
    _branded_pages.cache_clear()
    _raw_news.cache_clear()
    _branded_news.cache_clear()
