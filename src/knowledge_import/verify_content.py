from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlsplit, urlunsplit

from src.knowledge_import.convert import rendered_macro_name, tiny_page_id

ALLOWED_TRANSFORMATIONS: tuple[dict[str, str], ...] = (
    {
        "name": "whitespace",
        "rule": "Runs of spaces, tabs, line breaks and non-breaking spaces count as one space; leading and "
        "trailing space is ignored.",
    },
    {
        "name": "provenance_link",
        "rule": "The generated 'Open in Confluence' line at the end of an imported page is not content.",
    },
    {
        "name": "document_frame",
        "rule": "The generated page title heading and the generated attachment list are compared by the "
        "versions and files checks, not as body content.",
    },
    {
        "name": "macro_note",
        "rule": "A macro the import replaced with an import note is reported per macro name as different, "
        "marked 'macro not preserved'; the macro's output and the note are then left out of the body "
        "comparison.",
    },
    {
        "name": "emoticon",
        "rule": "An emoticon image counts as its text fallback, as the import writes it.",
    },
    {
        "name": "comment_markup",
        "rule": "Comment bodies compare their words and their numbers with sign and decimal point in order, and "
        "their link targets as a set; other Markdown punctuation is not compared, and an empty comment may read "
        "'(empty comment)'.",
    },
    {
        "name": "mention",
        "rule": "A mention of a person (a link to their Confluence profile, a mention element or a stored user "
        "reference) becomes the plain text '@' and their display name, with no link.",
    },
    {
        "name": "confluence_ui_link",
        "rule": "A link to a known Confluence screen (a profile, a label, create page, search, a Space overview "
        "or page list) keeps its text and loses the link; a /display/<key>/<title> link and a blog link point to "
        "their page or blog post; any other link to Confluence stays a link and is reported.",
    },
    {
        "name": "comment_links",
        "rule": "Links in comments are rewritten like links in pages: page, short and viewpage links point to the "
        "imported page, links to the page's files point to the stored file and are compared as file links, and "
        "links to other Confluence screens keep only their text.",
    },
    {
        "name": "confluence_icon",
        "rule": "An image Confluence serves from /wiki/images/ becomes its alt text when it has one; without alt "
        "text a decorative control (expand and collapse arrows) is not content, and any other icon becomes its "
        "file name in brackets, which is reported as different.",
    },
    {
        "name": "file_version_by_date",
        "rule": "An image or file link that names no file version points to the version that was current when "
        "the page version was saved, or to the first version when none was.",
    },
    {
        "name": "jira_issue",
        "rule": "A single Jira issue macro is its issue key, linked to the issue; the summary and status Confluence "
        "renders from Jira at read time, or its 'Getting issue details' placeholder, are not compared.",
    },
    {
        "name": "jira_link_source",
        "rule": "A Jira issue link whose only query is src=confmacro is the same link without that query.",
    },
    {
        "name": "text_fragment",
        "rule": "A page link keeps its #anchor and drops a browser text fragment (#:~:text=...), which has no "
        "meaning on the imported page.",
    },
    {
        "name": "historical_version_link",
        "rule": "A link to the content id of an old version of a page points to that page; imported links cannot "
        "address a single version.",
    },
    {
        "name": "comment_page_link",
        "rule": "A Confluence page link in a comment (a link to a page by its title) points to the imported page, "
        "with its anchor, and reads as its link text or, without one, the page title.",
    },
    {
        "name": "comment_code_block",
        "rule": "A code block in a comment keeps its title, directly above it, its language and its code, compared "
        "exactly apart from line endings and leading and trailing blank lines, inside one fenced block; its other "
        "settings are not content, and text in code, fenced or inline, holds no links.",
    },
    {
        "name": "quoted_selection",
        "rule": "An inline comment kept as a document comment is the same comment when its body starts with "
        "the quoted selected text.",
    },
)
INVISIBLE = frozenset({"script", "style", "template", "noscript", "head", "title"})
VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
UNSAFE_SCHEMES = ("javascript:", "data:", "vbscript:", "file:", "blob:")
ASSET_PREFIX = "agnes-asset:"
PAGE_LINK_PREFIX = "/p/confluence/"
_SPACE = re.compile(r"\s+")
_NUMBER = re.compile(r"(?<![\w.,])-?\d+(?:[.,]\d+)*|\d+(?:[.,]\d+)*")
_WORD = re.compile(r"(?<![\w.,])-?\d+(?:[.,]\d+)*|[^\W_]+")
_PEOPLE = re.compile(r"^/wiki/people/[^/]+/?$")
_UI_ROUTES = (
    re.compile(r"^/wiki/people(?:/|$)"),
    re.compile(r"^/wiki/labels?(?:/|$)"),
    re.compile(r"^/wiki/pages/(?:createpage|createblogpost|resumedraft)\.action$"),
    re.compile(r"^/wiki/(?:search|dosearchsite\.action)(?:/|$)"),
    re.compile(r"^/wiki/spaces/?$"),
    re.compile(r"^/wiki/spaces/[^/]+/?$"),
    re.compile(r"^/wiki/spaces/[^/]+/(?:overview|pages)/?$"),
    re.compile(r"^/wiki/home/?$"),
)
_DECORATIVE = re.compile(
    r"^/wiki/images/icons/(?:grey_arrow_(?:down|up|left|right)|arrow_(?:down|up|left|right)|expand|collapse)"
    r"\.(?:png|gif|svg)$"
)
_BLOG = re.compile(r"^(?:/wiki)?/spaces/[^/]+/blog/\d{4}/\d{2}/\d{2}/([0-9]{1,20})(?:/|$)")
_DISPLAY = re.compile(r"^(?:/wiki)?/display/([^/]+)/([^/]+)/?$")
_FOUND_PATH = re.compile(r"^(?:/wiki)?/download/(?:attachments|thumbnails)/(\d+)/([^/]+)$")
_FOUND_API = re.compile(r"^(?:/wiki)?/rest/api/content/(\d+)/child/attachment/(?:att)?(\d+)/download$")
_MD_TARGET = re.compile(r"\]\(([^)\s]+)\)")
CONFLUENCE_LINK = "(a Confluence link to a page, file or person)"
_ATTACHMENT_PATH = re.compile(r"^(?:/wiki)?/download/(?:attachments|thumbnails)/\d+/[^/]+$")
_ATTACHMENT_API = re.compile(r"^(?:/wiki)?/rest/api/content/\d+/child/attachment/(?:att)?\d+/download$")
_PAGE_PATH = re.compile(r"^(?:/wiki)?/spaces/[^/]+/pages/([0-9]{1,20})(?:/|$)")
_DATABASE = re.compile(r"^(?:/wiki)?/spaces/[^/]+/database/([0-9]{1,20})(?:/|$)")
_PAGE_ACTION = re.compile(r"^(?:/wiki)?/pages/viewpage\.action$")
_TINY = re.compile(r"^(?:/wiki)?/x/([^/]+)/?$")
_PAGE_ID = re.compile(r"[0-9]{1,20}")
_NOTE_MACRO = re.compile(r"Content generated by the (.+?) macro is not part of this copy\.")
_MD_LINK = re.compile(r"\]\([^)\s]*\)")
_MD_AUTOLINK = re.compile(r"<https?://[^>\s]+>")
_URL = re.compile(r"\]\(([^)\s]+)\)|<(https?://[^>\s]+)>|(https?://[^\s)<>\]]+)")
_MD_LABELLED = re.compile(r"\[[^\[\]\n]*\]\(([^)\s]+)\)")
_JIRA = re.compile(r"[A-Z][A-Z0-9_]{0,63}-[0-9]{1,20}")
_BROWSE = re.compile(r"^(?:/jira)?/browse/[A-Z][A-Z0-9_]{0,63}-[0-9]{1,20}/?$")
CODE_MACROS = frozenset({"code", "noformat"})
_FENCE = re.compile(r"^(`{3,})([^`]*)$")
_CODE_TITLE = re.compile(r"^\*\*(.+)\*\*$")
_CLOSING = re.compile(r"^(`{3,}) *$")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")
_STORAGE_USER = re.compile(r"<ri:user\b[^>]*?\bri:(?:account-id|userkey)=\"([^\"]+)\"", re.IGNORECASE)
SAMPLE_CHARS = 120
EMPTY_COMMENT = "(empty comment)"


def same_jira_link(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not _BROWSE.match(parts.path):
        return url
    if parse_qsl(parts.query, keep_blank_values=True) != [("src", "confmacro")]:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment))


def _fragment(fragment: str) -> str:
    kept = fragment.split(":~:", 1)[0]
    return f"#{kept}" if kept else ""


def code_entry(title: str, language: str, body: str) -> tuple[str, str, str]:
    text = body.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return normalize(title), _SPACE.sub("", language), text


def _lf(body: str | None) -> str:
    return (body or "").replace("\r\n", "\n").replace("\r", "\n")


def markdown_code(body: str) -> list[tuple[str, str, str]]:
    lines = _lf(body).split("\n")
    out: list[tuple[str, str, str]] = []
    index = 0
    floor = 0
    while index < len(lines):
        opening = _FENCE.match(lines[index])
        if opening is None:
            index += 1
            continue
        fence, info = opening.group(1), opening.group(2)
        end = next((j for j in range(index + 1, len(lines)) if closes(lines[j], fence)), None)
        if end is None:
            out.append(("", "(an unclosed code block)", "\n".join(lines[index:])))
            break
        above = index - 1
        heading = _CODE_TITLE.match(lines[above]) if above >= floor else None
        out.append(code_entry(heading.group(1) if heading else "", info, "\n".join(lines[index + 1 : end])))
        index = end + 1
        floor = index
    return out


def closes(line: str, fence: str) -> bool:
    found = _CLOSING.match(line)
    return found is not None and len(found.group(1)) >= len(fence)


def without_code(body: str) -> str:
    kept: list[str] = []
    fence: str | None = None
    for line in _lf(body).split("\n"):
        if fence is not None:
            if closes(line, fence):
                fence = None
            continue
        opening = _FENCE.match(line)
        if opening is not None:
            fence = opening.group(1)
            continue
        kept.append(_CODE_SPAN.sub(" ", line))
    return "\n".join(kept)


def storage_code(storage: str, site: Site) -> list[tuple[str, str, str]]:
    reader = _Reader(side="source", site=site)
    reader.feed(storage or "")
    return reader.features().code


def normalize(text: str) -> str:
    return _SPACE.sub(" ", text.replace("\xa0", " ")).strip()


def words(text: str) -> list[str]:
    return _WORD.findall(text.replace("\u2212", "-"))


@dataclass
class Features:
    text: str = ""
    numbers: Counter = field(default_factory=Counter)
    links: Counter = field(default_factory=Counter)
    images: int = 0
    attachments: int = 0
    table_cells: int = 0
    code_blocks: int = 0
    macros: Counter = field(default_factory=Counter)
    hrefs: list[str] = field(default_factory=list)
    attachment_entries: list[tuple[str, int | None, str | None, str | None]] = field(default_factory=list)
    image_refs: list[tuple[Any, ...]] = field(default_factory=list)
    icon_names: list[str] = field(default_factory=list)
    attachment_refs: list[tuple[Any, ...]] = field(default_factory=list)
    code: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class Site:
    base: str
    host: str
    cloud_id: str
    titles: Callable[[str, str], str | None] | None = None
    pages: Callable[[str], str] | None = None
    space_key: str = ""
    databases: frozenset[str] = frozenset()


def site_of(
    site_url: str,
    cloud_id: str,
    titles: Callable[[str, str], str | None] | None = None,
    pages: Callable[[str], str] | None = None,
    space_key: str = "",
    databases: frozenset[str] = frozenset(),
) -> Site:
    base = site_url.rstrip("/")
    return Site(
        base=base,
        host=(urlsplit(base).hostname or "").lower(),
        cloud_id=cloud_id,
        titles=titles,
        pages=pages,
        space_key=space_key,
        databases=databases,
    )


def page_link(site: Site, page_id: str) -> str:
    target = site.pages(page_id) if site.pages is not None else page_id
    return f"{PAGE_LINK_PREFIX}{quote(site.cloud_id, safe='')}/{target}"


def titled_page(site: Site, space_key: str | None, title: str) -> str | None:
    key = space_key or site.space_key
    if site.titles is None or not key or not title:
        return None
    found = site.titles(key, title)
    return page_link(site, found) if found is not None else None


def file_ref(url: str, attrs: dict[str, str], site: Site, page_id: str) -> tuple[Any, ...]:
    parts = urlsplit(url)
    if (parts.hostname or "").lower() != site.host:
        return ("url", url)
    explicit = attrs.get("data-linked-resource-type") == "attachment"
    container = attrs.get("data-linked-resource-container-id")
    path = _FOUND_PATH.match(parts.path)
    api = _FOUND_API.match(parts.path)
    if (container and container != page_id) or any(m and m.group(1) != page_id for m in (path, api)):
        return ("foreign", url)
    if not (path or api or explicit):
        return ("url", url)
    attachment_id = api.group(2) if api else None
    filename = None
    if path:
        raw = path.group(2)
        filename = unquote(raw) if "%" in raw else raw.replace("+", " ")
    number = None
    version = parse_qs(parts.query).get("version")
    if version and version[0].isdigit():
        number = int(version[0])
    if explicit:
        attachment_id = attrs.get("data-linked-resource-id") or attachment_id
        given = attrs.get("data-linked-resource-version")
        if given and given.isdigit():
            number = int(given)
        filename = filename or attrs.get("data-linked-resource-default-alias")
    return ("file", attachment_id, filename, number)


def _absolute(url: str, site: Site) -> str | None:
    text = url.strip()
    lowered = text.lower()
    if any(lowered.startswith(scheme) for scheme in UNSAFE_SCHEMES):
        return None
    if lowered.startswith(("http://", "https://")):
        return text
    if text.startswith("//"):
        return "https:" + text
    if text.startswith("/"):
        return site.base + text
    return None


def _page_target(url: str, attrs: dict[str, str], site: Site) -> str | None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() != site.host:
        return None
    linked = attrs.get("data-linked-resource-id", "")
    database = _DATABASE.match(parts.path)
    if database and database.group(1) in site.databases:
        return f"{PAGE_LINK_PREFIX}{quote(site.cloud_id, safe='')}/{database.group(1)}"
    target: str | None = None
    if attrs.get("data-linked-resource-type") == "page" and _PAGE_ID.fullmatch(linked):
        target = linked
    elif found := (_PAGE_PATH.match(parts.path) or _BLOG.match(parts.path)):
        target = found.group(1)
    elif _PAGE_ACTION.match(parts.path):
        ids = parse_qs(parts.query).get("pageId")
        if ids and _PAGE_ID.fullmatch(ids[0]):
            target = ids[0]
    elif tiny := _TINY.match(parts.path):
        target = tiny_page_id(tiny.group(1))
    elif (display := _DISPLAY.match(parts.path)) and site.titles is not None:
        target = site.titles(unquote(display.group(1)), unquote(display.group(2).replace("+", " ")))
    if target is None:
        return None
    return page_link(site, target) + _fragment(parts.fragment)


def page_target(url: str, site: Site) -> str | None:
    return _page_target(url, {}, site)


def is_site_link(url: str, site: Site) -> bool:
    absolute = _absolute(url, site) if not url.startswith(PAGE_LINK_PREFIX) else None
    if absolute is None:
        return False
    parts = urlsplit(absolute)
    if (parts.hostname or "").lower() != site.host:
        return False
    return parts.path == "/wiki" or parts.path.startswith(("/wiki/", "/x/"))


def _on_site(url: str | None, site: Site) -> tuple[bool, str]:
    if not url:
        return False, ""
    parts = urlsplit(url)
    return (parts.hostname or "").lower() == site.host, parts.path


def mention_link(url: str | None, attrs: dict[str, str], site: Site) -> bool:
    classes = attrs.get("class", "").split()
    if {"user-mention", "confluence-userlink"} & set(classes) or attrs.get("data-account-id"):
        return True
    if attrs.get("data-linked-resource-type") == "userinfo":
        return True
    here, path = _on_site(url, site)
    return here and bool(_PEOPLE.match(path))


def ui_link(url: str, site: Site) -> bool:
    here, path = _on_site(url, site)
    return here and any(route.match(path) for route in _UI_ROUTES)


def icon(url: str | None, site: Site) -> bool:
    here, path = _on_site(url, site)
    return here and bool(_DECORATIVE.match(path))


def interface_image(url: str | None, site: Site) -> bool:
    here, path = _on_site(url, site)
    return here and path.startswith("/wiki/images/")


def _is_attachment(url: str, attrs: dict[str, str], site: Site) -> bool:
    if attrs.get("data-linked-resource-type") == "attachment":
        return True
    parts = urlsplit(url)
    if (parts.hostname or "").lower() != site.host:
        return False
    return bool(_ATTACHMENT_PATH.match(parts.path) or _ATTACHMENT_API.match(parts.path))


class _Reader(HTMLParser):
    def __init__(
        self,
        *,
        side: str,
        site: Site,
        skip_macros: frozenset[str] = frozenset(),
        page_id: str = "",
        names: Callable[[str | None], str | None] | None = None,
    ) -> None:
        super().__init__(convert_charrefs=True)
        self.side = side
        self.page_id = page_id
        self.names = names
        self.mention: list[str] | None = None
        self.mention_account = ""
        self.unresolved = 0
        self.site = site
        self.skip_macros = skip_macros
        self.out = Features()
        self.parts: list[str] = []
        self.skip: list[Any] | None = None
        self.in_main = side == "source"
        self.title_seen = False
        self.note: list[str] | None = None
        self.note_depth = 0
        self.entry: list[Any] | None = None
        self.in_attachments = 0
        self.jira: list[Any] | None = None
        self.code: list[Any] | None = None
        self.ac_links: list[list[Any]] = []
        self.pre_marks: list[int] = []

    def _skip(self, name: str) -> None:
        if name not in VOID:
            self.skip = [name, 1]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if self.skip is not None:
            if name == self.skip[0] and name not in VOID:
                self.skip[1] += 1
            return
        if self.mention is not None:
            return
        data = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if self.jira is not None:
            if name == self.jira[0] and name not in VOID:
                self.jira[1] += 1
            if name == "a" and self.jira[3] is None and data.get("href"):
                self.jira[3] = data["href"]
            return
        if self.side == "source" and self._storage_start(name, data):
            return
        if name == "ri:user" and self.side == "source":
            account = data.get("ri:account-id") or data.get("ri:userkey") or None
            shown = self.names(account) if self.names is not None else None
            if shown is None:
                self.unresolved += 1
            self.parts.append(" @" + (shown or "user:" + (account or "unknown")) + " ")
            return
        if name in INVISIBLE:
            self._skip(name)
            return
        if self.side == "destination":
            if name == "main":
                self.in_main = True
                return
            if not self.in_main:
                return
            classes = data.get("class", "").split()
            if name == "h1" and not self.title_seen:
                self.title_seen = True
                self._skip(name)
                return
            if name == "section" and "import-attachments" in classes:
                self.in_attachments = 1
                return
            if self.in_attachments:
                self._attachment_start(name, data)
                return
            if name == "p" and "import-source" in classes:
                self._skip(name)
                return
            if name == "ul" and "import-children" in classes:
                self._skip(name)
                return
            if name == "p" and "import-note" in classes:
                self.note = []
                self.note_depth = 1
                return
            if self.note is not None:
                if name == "p":
                    self.note_depth += 1
                return
        else:
            macro = (rendered_macro_name(name, data) or "").lower()
            if macro and macro in self.skip_macros:
                self.out.macros[macro] += 1
                self._skip(name)
                return
            key = data.get("data-jira-key", "").strip()
            if _JIRA.fullmatch(key) and name not in VOID:
                self.jira = [name, 1, key, data.get("href") or None if name == "a" else None]
                return
        if name in ("td", "th"):
            self.out.table_cells += 1
        elif name == "pre":
            self.out.code_blocks += 1
        elif name == "img":
            self._image(data)
        elif name == "a":
            self._anchor(data)
        if name in ("p", "div", "br", "li", "td", "th", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre"):
            self.parts.append(" ")
        if name == "pre":
            self.pre_marks.append(len(self.parts))

    def _storage_start(self, name: str, data: dict[str, str]) -> bool:
        macro = name in ("ac:structured-macro", "ac:macro")
        if self.code is not None:
            if macro:
                self.code[0] += 1
            elif name == "ac:parameter":
                self.code[4] = data.get("ac:name", "").lower()
            elif name == "ac:plain-text-body":
                self.code[4] = "body"
            return True
        if macro and data.get("ac:name", "").lower() in CODE_MACROS:
            self.code = [1, [], [], [], None]
            return True
        if name == "ac:link":
            self.ac_links.append([len(self.parts), ""])
            return True
        if name == "ri:page" and self.ac_links:
            self.ac_links[-1][1] = data.get("ri:content-title", "")
            return True
        return False

    def _storage_end(self, name: str) -> bool:
        if self.code is not None:
            if name in ("ac:parameter", "ac:plain-text-body"):
                self.code[4] = None
            elif name in ("ac:structured-macro", "ac:macro"):
                self.code[0] -= 1
                if self.code[0] == 0:
                    _, language, title, body, _ = self.code
                    self.code = None
                    self.parts.append(" " + " ".join(["".join(title), "".join(language), "".join(body)]) + " ")
                    self.out.code.append(code_entry("".join(title), "".join(language), "".join(body)))
            return True
        if name == "ac:link" and self.ac_links:
            self._ac_link_end()
            return True
        return False

    def _ac_link_end(self) -> None:
        start, title = self.ac_links.pop()
        if not normalize("".join(self.parts[start:])) and title:
            self.parts.append(title)

    def _end_jira(self) -> None:
        assert self.jira is not None
        _, _, key, href = self.jira
        self.jira = None
        self.parts.append(key)
        absolute = _absolute(href, self.site) if href else None
        if absolute is not None:
            self.out.links[same_jira_link(absolute)] += 1

    def _attachment_start(self, name: str, data: dict[str, str]) -> None:
        if name == "section":
            self.in_attachments += 1
        elif name == "li":
            self.entry = [None, [], None]
        elif name == "a" and self.entry is not None:
            self.entry[0] = data.get("href", "")

    def _image(self, data: dict[str, str]) -> None:
        classes = data.get("class", "")
        if self.side == "source" and ("emoticon" in classes or "emoji" in classes):
            self.parts.append(data.get("data-emoji-fallback") or data.get("alt") or "")
            return
        src = data.get("src", "")
        if not src:
            return
        absolute = _absolute(src, self.site)
        if self.side == "source" and interface_image(absolute, self.site):
            alt = (data.get("alt") or "").strip()
            if alt:
                self.parts.append(alt)
            elif not icon(absolute, self.site):
                name = urlsplit(absolute or "").path.rsplit("/", 1)[-1].rsplit(".", 1)[0] or "icon"
                self.parts.append(f"[{name}]")
                self.out.icon_names.append(name)
            return
        if self.side == "destination":
            if src.startswith(ASSET_PREFIX):
                self.out.images += 1
                self.out.image_refs.append(("asset", src[len(ASSET_PREFIX) :]))
            return
        self.out.images += 1
        absolute = _absolute(src, self.site)
        self.out.image_refs.append(self._file_ref(absolute, data) if absolute else ("url", src))

    def _anchor(self, data: dict[str, str]) -> None:
        href = data.get("href", "")
        if not href:
            return
        if self.side == "destination":
            self.out.hrefs.append(href)
            if href.startswith(ASSET_PREFIX):
                self.out.attachments += 1
                self.out.attachment_refs.append(("asset", href[len(ASSET_PREFIX) :]))
            else:
                self.out.links[same_jira_link(href)] += 1
            return
        if mention_link(_absolute(href, self.site), data, self.site):
            self.mention = []
            self.mention_account = data.get("data-account-id") or ""
            return
        if href.startswith("#") or href.lower().startswith("mailto:"):
            self.out.links[href] += 1
            return
        absolute = _absolute(href, self.site)
        if absolute is None:
            return
        if _is_attachment(absolute, data, self.site):
            self.out.attachments += 1
            self.out.attachment_refs.append(self._file_ref(absolute, data))
            return
        target = _page_target(absolute, data, self.site) or same_jira_link(absolute)
        if ui_link(target, self.site):
            return
        self.out.links[target] += 1

    def _file_ref(self, url: str, attrs: dict[str, str]) -> tuple[Any, ...]:
        return file_ref(url, attrs, self.site, self.page_id)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if self.skip is not None:
            if name == self.skip[0] and name not in VOID:
                self.skip[1] -= 1
                if self.skip[1] == 0:
                    self.skip = None
            return
        if self.mention is not None:
            if name == "a":
                self._end_mention()
            return
        if self.jira is not None:
            if name == self.jira[0]:
                self.jira[1] -= 1
                if self.jira[1] == 0:
                    self._end_jira()
            return
        if self.side == "source" and self._storage_end(name):
            return
        if self.side == "destination":
            if name == "main":
                self.in_main = False
                return
            if self.in_attachments:
                if name == "section":
                    self.in_attachments -= 1
                elif name == "li" and self.entry is not None:
                    self._attachment_entry()
                return
            if self.note is not None:
                if name == "p":
                    self.note_depth -= 1
                    if self.note_depth == 0:
                        found = _NOTE_MACRO.search(normalize("".join(self.note)))
                        if found:
                            self.out.macros[found.group(1).lower()] += 1
                        else:
                            self.out.macros["(unnamed note)"] += 1
                        self.note = None
                return
        if name == "pre" and self.pre_marks:
            self.out.code.append(code_entry("", "", "".join(self.parts[self.pre_marks.pop() :])))
        if name in ("p", "div", "li", "td", "th", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre"):
            self.parts.append(" ")

    def _attachment_entry(self) -> None:
        assert self.entry is not None
        href, texts, _ = self.entry
        self.entry = None
        text = normalize("".join(texts))
        found = re.match(r"^(.*) \(version (\d+)(?:; (.*))?\)$", text, re.DOTALL)
        if found is None:
            self.out.attachment_entries.append((text, None, None, "unreadable entry"))
            return
        sha = href[len(ASSET_PREFIX) :] if isinstance(href, str) and href.startswith(ASSET_PREFIX) else None
        self.out.attachment_entries.append((found.group(1), int(found.group(2)), sha, found.group(3)))

    def _end_mention(self) -> None:
        shown = normalize("".join(self.mention or [])).lstrip("@").strip()
        if not shown:
            shown = f"user:{self.mention_account}" if self.mention_account else "user"
        self.parts.append("@" + shown)
        self.mention = None

    def handle_data(self, data: str) -> None:
        if self.skip is not None or self.jira is not None:
            return
        if self.code is not None:
            slot = {"language": 1, "title": 2, "body": 3}.get(self.code[4] or "")
            if slot is not None:
                self.code[slot].append(data)
            return
        if self.mention is not None:
            self.mention.append(data)
            return
        if self.side == "destination":
            if not self.in_main:
                return
            if self.in_attachments:
                if self.entry is not None:
                    self.entry[1].append(data)
                return
            if self.note is not None:
                self.note.append(data)
                return
        self.parts.append(data)

    def unknown_decl(self, data: str) -> None:
        if self.skip is None and data.upper().startswith("CDATA["):
            self.handle_data(data[6:])

    def features(self) -> Features:
        self.close()
        if self.mention is not None:
            self._end_mention()
        if self.jira is not None:
            self._end_jira()
        while self.ac_links:
            self._ac_link_end()
        self.out.text = normalize("".join(self.parts))
        self.out.numbers = Counter(_NUMBER.findall(self.out.text.replace("\u2212", "-")))
        return self.out


def source_features(export_view: str, site: Site, skip_macros: frozenset[str], page_id: str = "") -> Features:
    reader = _Reader(side="source", site=site, skip_macros=skip_macros, page_id=page_id)
    reader.feed(export_view or "")
    return reader.features()


def destination_features(document: str, site: Site) -> Features:
    reader = _Reader(side="destination", site=site)
    reader.feed(document or "")
    return reader.features()


def _sample(left: str, right: str) -> dict[str, str]:
    index = 0
    for index, (a, b) in enumerate(zip(left, right, strict=False)):
        if a != b:
            break
    else:
        index = min(len(left), len(right))
    start = max(0, index - SAMPLE_CHARS // 3)
    return {"source": left[start : start + SAMPLE_CHARS], "destination": right[start : start + SAMPLE_CHARS]}


def compare(source: Features, destination: Features) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if source.text != destination.text:
        found.append({"check": "text", "sample": _sample(source.text, destination.text)})
    if source.numbers != destination.numbers:
        missing = sorted((source.numbers - destination.numbers).elements())[:10]
        extra = sorted((destination.numbers - source.numbers).elements())[:10]
        found.append({"check": "numbers", "missing": missing, "extra": extra})
    if source.links != destination.links:
        missing = sorted((source.links - destination.links).elements())[:10]
        extra = sorted((destination.links - source.links).elements())[:10]
        found.append({"check": "links", "missing": missing, "extra": extra})
    for check in ("table_cells", "code_blocks"):
        if getattr(source, check) != getattr(destination, check):
            found.append({"check": check, "source": getattr(source, check), "destination": getattr(destination, check)})
    return found


def markdown_links(body: str) -> list[str]:
    out: list[str] = []
    for match in _URL.finditer(_MD_LABELLED.sub(lambda found: "](" + found.group(1) + ")", without_code(body))):
        out.append(next(group for group in match.groups() if group))
    return out


def comment_link_targets(body: str) -> Counter:
    return Counter(same_jira_link(match.group(1)) for match in _MD_TARGET.finditer(without_code(body)))


class _StorageLinks(HTMLParser):
    def __init__(self, site: Site, page_id: str, file_target: Callable[[tuple[Any, ...]], str]) -> None:
        super().__init__(convert_charrefs=True)
        self.site = site
        self.page_id = page_id
        self.file_target = file_target
        self.targets: Counter = Counter()
        self.links: list[list[Any]] = []
        self.picture: dict[str, Any] | None = None

    def _target(self, href: str) -> str | None:
        if href.startswith("#") or href.lower().startswith("mailto:"):
            return href
        absolute = _absolute(href, self.site)
        if absolute is None:
            return None
        if _is_attachment(absolute, {}, self.site):
            return self.file_target(file_ref(absolute, {}, self.site, self.page_id))
        target = _page_target(absolute, {}, self.site) or same_jira_link(absolute)
        return None if ui_link(target, self.site) else target

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        data = {k.lower(): (v or "") for k, v in attrs}
        if self.picture is not None:
            if name == "ri:attachment":
                version = data.get("ri:version-at-save", "")
                self.picture["file"] = data.get("ri:filename") or None
                self.picture["version"] = int(version) if version.isdigit() else None
            elif name == "ri:page":
                title = data.get("ri:content-title", "")
                self.picture["owner"] = titled_page(self.site, data.get("ri:space-key") or None, title) or ""
            elif name in ("ri:blog-post", "ri:content-entity", "ri:space"):
                self.picture["owner"] = ""
            elif name == "ri:url":
                self.picture["url"] = data.get("ri:value") or None
            return
        if name == "a" and data.get("href"):
            target = self._target(data["href"])
            if not mention_link(_absolute(data["href"], self.site), {}, self.site) and target is not None:
                self.targets[target] += 1
        elif name == "img" and data.get("src"):
            self.targets[data["src"]] += 1
        elif name == "ac:image":
            self.picture = {"file": None, "version": None, "owner": None, "url": None}
        elif name == "ac:link":
            self.links.append([False, None, data.get("ac:anchor", "")])
        elif name == "ri:user" and self.links:
            self.links[-1][0] = True
        elif name == "ri:page" and self.links:
            found = titled_page(self.site, data.get("ri:space-key") or None, data.get("ri:content-title", ""))
            self.links[-1][1] = found + _fragment(self.links[-1][2]) if found else None

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() in ("ac:link", "ac:image"):
            self.handle_endtag(tag)

    def _picture_end(self) -> None:
        assert self.picture is not None
        found, self.picture = self.picture, None
        if found["file"] is not None:
            owner = found["owner"]
            kind = "file" if owner is None or owner == page_link(self.site, self.page_id) else "foreign"
            self.targets[self.file_target((kind, None, found["file"], found["version"]))] += 1
        elif found["url"] is not None:
            self.targets[self._target(found["url"]) or CONFLUENCE_LINK] += 1
        else:
            self.targets[CONFLUENCE_LINK] += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "ac:image" and self.picture is not None:
            self._picture_end()
            return
        if tag.lower() == "ac:link" and self.links:
            user, target, _ = self.links.pop()
            if not user:
                self.targets[target or CONFLUENCE_LINK] += 1


def storage_link_targets(
    storage: str, site: Site, page_id: str, file_target: Callable[[tuple[Any, ...]], str]
) -> Counter:
    parser = _StorageLinks(site, page_id, file_target)
    parser.feed(storage or "")
    parser.close()
    return parser.targets


def storage_accounts(storage: str) -> list[str]:
    return _STORAGE_USER.findall(storage or "")


def comment_words(body: str) -> list[str]:
    return words(_MD_AUTOLINK.sub(" ", _MD_LINK.sub("] ", body or "")))


def storage_words(
    storage: str, site: Site, names: Callable[[str | None], str | None] | None = None
) -> tuple[list[str], int]:
    reader = _Reader(side="source", site=site, names=names)
    reader.feed(storage or "")
    return words(reader.features().text), reader.unresolved


def split_quote(body: str) -> tuple[str | None, str]:
    if not body.startswith("> "):
        return None, body
    head, _, rest = body.partition("\n\n")
    lines = head.split("\n")
    if not all(line.startswith("> ") or line == ">" for line in lines):
        return None, body
    return "\n".join(line[2:] for line in lines), rest


def same_comment_body(source_words: list[str], destination_body: str) -> bool:
    if not source_words and destination_body.strip() == EMPTY_COMMENT:
        return True
    return source_words == comment_words(destination_body)
