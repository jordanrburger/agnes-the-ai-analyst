from __future__ import annotations

import base64
import binascii
import functools
import html as html_lib
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlsplit, urlunsplit

from src.artifacts.transfer_projection import escape_markdown

ASSET_PREFIX = "agnes-asset:"
STATIC_MACROS = frozenset(
    {
        "code",
        "panel",
        "info",
        "note",
        "warning",
        "tip",
        "expand",
        "status",
        "toc",
        "anchor",
        "excerpt",
        "details",
        "view-file",
        "widget",
        "portfolioforjiraplan",
    }
)
VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
DROP_WITH_CONTENT = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "embed",
        "noscript",
        "template",
        "frame",
        "frameset",
        "applet",
        "svg",
        "math",
    }
)
DROP_TAG_ONLY = frozenset(
    {"html", "head", "body", "title", "meta", "link", "base", "form", "input", "button", "select", "option", "textarea"}
)
KEPT_ATTRS = frozenset(
    {
        "class",
        "id",
        "title",
        "lang",
        "dir",
        "width",
        "height",
        "colspan",
        "rowspan",
        "scope",
        "align",
        "valign",
        "start",
        "border",
        "alt",
        "datetime",
        "role",
        "aria-label",
    }
)
RENDERED_MACRO_CLASSES = {
    "childpages-macro": "children",
    "plugin_pagetree": "pagetree",
    "content-by-label": "contentbylabel",
    "search-macro": "livesearch",
    "labelsalphalist": "listlabels",
    "jira-issues": "jira",
    "content-report-table-macro": "content-report-table",
    "metadata-summary-macro": "detailssummary",
    "recently-updated": "recently-updated",
    "blog-post": "blog-posts",
    "profile-macro": "profile",
    "roadmap-macro-view": "roadmap",
    "create-from-template-button": "create-from-template",
}
PAGE_TREE_SEARCH_ACTION = "/plugins/pagetreesearch/pagetreesearch.action"
CONNECT_MACRO_ID = re.compile(r"[\w.-]+__([A-Za-z0-9-]+?)\d{19}")
UNSAFE_SCHEMES = ("javascript:", "data:", "vbscript:", "file:", "blob:")
_ATTACHMENT_PATH = re.compile(r"^(?:/wiki)?/download/(?:attachments|thumbnails)/(\d+)/([^/]+)$")
_ATTACHMENT_API = re.compile(r"^(?:/wiki)?/rest/api/content/(\d+)/child/attachment/(?:att)?(\d+)/download$")
_STORAGE_MACRO = re.compile(r"<ac:(?:structured-macro|macro)\b[^>]*?\bac:name=\"([^\"]+)\"")
_PAGE_PATH = re.compile(r"^(?:/wiki)?/spaces/[^/]+/pages/([0-9]{1,20})(?:/|$)")
DATABASE_PATH = re.compile(r"^(?:/wiki)?/spaces/[^/]+/database/([0-9]{1,20})(?:/|$)")
_PAGE_ACTION = re.compile(r"^(?:/wiki)?/pages/viewpage\.action$")
_TINY_PATH = re.compile(r"^(?:/wiki)?/x/[^/]+/?$")
_PAGE_ID = re.compile(r"[0-9]{1,20}")
_TINY_TOKEN = re.compile(r"^/x/([^/]+)/?$")
NAVIGATION_MACROS = frozenset(
    {
        "livesearch",
        "pagetree",
        "pagetreesearch",
        "children",
        "toc",
        "recently-updated",
        "contributors",
        "contributors-summary",
    }
)
_NAVIGATION_BLOCK = re.compile(
    r"<ac:(structured-macro|macro)\b[^>]*?\bac:name=\"(?:"
    + "|".join(re.escape(name) for name in sorted(NAVIGATION_MACROS))
    + r")\"[^>]*?(?:/>|>.*?</ac:\1>)",
    re.DOTALL,
)
_STRUCTURAL = re.compile(r"<(?:ac|ri):|<img\b|<!\[CDATA\[", re.IGNORECASE)
_ANY_TAG = re.compile(r"<[^>]*>", re.DOTALL)
PAGE_LINK_PREFIX = "/p/confluence/"
_COLOUR = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_BLANK_RUN = re.compile(r"\n{3,}")
_SPACE_RUN = re.compile(r"\s+")
_PEOPLE_PATH = re.compile(r"^/wiki/people/[^/]+/?$")
UI_ROUTES = (
    re.compile(r"^/wiki/people(?:/|$)"),
    re.compile(r"^/wiki/labels?(?:/|$)"),
    re.compile(r"^/wiki/pages/(?:createpage|createblogpost|resumedraft)\.action$"),
    re.compile(r"^/wiki/(?:search|dosearchsite\.action)(?:/|$)"),
    re.compile(r"^/wiki/spaces/?$"),
    re.compile(r"^/wiki/spaces/[^/]+/?$"),
    re.compile(r"^/wiki/spaces/[^/]+/(?:overview|pages)/?$"),
    re.compile(r"^/wiki/home/?$"),
)
DECORATIVE_ICON = re.compile(
    r"^/wiki/images/icons/(?:grey_arrow_(?:down|up|left|right)|arrow_(?:down|up|left|right)|expand|collapse)"
    r"\.(?:png|gif|svg)$"
)
_BLOG_PATH = re.compile(r"^(?:/wiki)?/spaces/[^/]+/blog/\d{4}/\d{2}/\d{2}/([0-9]{1,20})(?:/|$)")
_DISPLAY_PATH = re.compile(r"^(?:/wiki)?/display/([^/]+)/([^/]+)/?$")
JIRA_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,63}-[0-9]{1,20}")
_JIRA_BROWSE = re.compile(r"^(?:/jira)?/browse/[A-Z][A-Z0-9_]{0,63}-[0-9]{1,20}/?$")
TEXT_FRAGMENT = ":~:"
CODE_MACROS = frozenset({"code", "noformat"})
_MENTION_ACCOUNT = re.compile(r"<ri:user\b[^>]*?\bri:(?:account-id|userkey)=\"([^\"]+)\"", re.IGNORECASE)
_MENTION_TAG = re.compile(r"<ri:user\b[^>]*>", re.IGNORECASE)
_MENTION_KEY = re.compile(r"\bri:(account-id|userkey)=\"([^\"]*)\"", re.IGNORECASE)
_CDATA = re.compile(r"<!\[CDATA\[.*?\]\]>", re.DOTALL)


def jira_link(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not _JIRA_BROWSE.match(parts.path):
        return url
    if parse_qsl(parts.query, keep_blank_values=True) != [("src", "confmacro")]:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment))


def page_fragment(fragment: str) -> str:
    kept = fragment.split(TEXT_FRAGMENT, 1)[0]
    return f"#{kept}" if kept else ""


def code_fence(body: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", body)), default=0)
    return "`" * max(3, longest + 1)


def mention_accounts(storage: str) -> list[str]:
    return _MENTION_ACCOUNT.findall(storage or "")


def mention_keys(storage: str) -> list[str]:
    out: list[str] = []
    for tag in _MENTION_TAG.findall(_CDATA.sub("", storage or "")):
        keys = {name.lower(): value for name, value in _MENTION_KEY.findall(tag)}
        out.append(keys.get("account-id") or keys.get("userkey") or "")
    return out


def is_mention(url: str | None, attrs: dict[str, str], site_host: str) -> bool:
    classes = attrs.get("class", "").split()
    if "user-mention" in classes or "confluence-userlink" in classes or attrs.get("data-account-id"):
        return True
    if attrs.get("data-linked-resource-type") == "userinfo":
        return True
    if not url:
        return False
    parts = urlsplit(url)
    return (parts.hostname or "").lower() == site_host and bool(_PEOPLE_PATH.match(parts.path))


def is_confluence_ui_link(url: str, site_host: str) -> bool:
    parts = urlsplit(url)
    if (parts.hostname or "").lower() != site_host:
        return False
    return any(route.match(parts.path) for route in UI_ROUTES)


def is_confluence_icon(url: str | None, site_host: str) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    return (parts.hostname or "").lower() == site_host and bool(DECORATIVE_ICON.match(parts.path))


def icon_name(url: str) -> str:
    return urlsplit(url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0] or "icon"


def is_confluence_image(url: str | None, site_host: str) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    return (parts.hostname or "").lower() == site_host and parts.path.startswith("/wiki/images/")


def has_text(storage: str) -> bool:
    stripped = _NAVIGATION_BLOCK.sub(" ", storage)
    if _STRUCTURAL.search(stripped):
        return True
    stripped = html_lib.unescape(_ANY_TAG.sub(" ", stripped)).replace("\xa0", " ")
    return bool(stripped.strip())


def tiny_page_id(token: str) -> str | None:
    if not token or len(token) > 16 or "+" in token or "/" in token:
        return None
    padded = token + "A" * (-len(token) % 4)
    try:
        raw = base64.b64decode(padded, altchars=b"_-", validate=True)
    except (binascii.Error, ValueError):
        return None
    significant = raw.rstrip(b"\x00")
    if len(significant) > 8:
        return None
    value = int.from_bytes(significant, "little")
    return str(value) if value > 0 else None


def clean(value: Any) -> str:
    text = value if isinstance(value, str) else ""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@functools.cache
def stylesheet() -> str:
    from src.artifacts.builder import PAGE_TEMPLATE

    base = PAGE_TEMPLATE[PAGE_TEMPLATE.index(":root") : PAGE_TEMPLATE.index("</style>")]
    return base + EXTRA_CSS


EXTRA_CSS = """
body { max-width: 72rem; }
.table-wrap { overflow-x: auto; margin: 1rem 0; }
table.confluenceTable { display: table; width: 100%; border-collapse: collapse; table-layout: auto; }
table.confluenceTable th, table.confluenceTable td { border: 1px solid var(--border); padding: .5rem .7rem; vertical-align: top; }
table.confluenceTable th { color: #172b4d; font-weight: 600; text-align: left; }
table.confluenceTable p { margin: .25rem 0; }
table.confluenceTable li p { margin: 0; }
table.confluenceTable ul { margin: .25rem 0; padding-left: 1.2rem; }
tbody tr:hover { background: transparent; }
.status-macro { display: inline-block; padding: .05rem .4rem; border-radius: 3px; font-size: .72rem; font-weight: 700; letter-spacing: .02em; text-transform: uppercase; background: #dfe1e6; color: #253858; }
.aui-lozenge-success { background: #abf5d1; color: #006644; }
.aui-lozenge-error { background: #ffbdad; color: #bf2600; }
.aui-lozenge-current { background: #b3d4ff; color: #0747a6; }
.aui-lozenge-moved { background: #fff0b3; color: #974f0c; }
.aui-lozenge-complete { background: #eae6ff; color: #403294; }
.confluence-embedded-file-wrapper { display: block; margin: .5rem 0; }
.image-center-wrapper { text-align: center; }
.confluence-embedded-image { max-width: 100%; height: auto; border: 1px solid var(--border); border-radius: 4px; }
.code.panel { border: 1px solid var(--border); border-radius: 6px; background: var(--subtle-bg); margin: 1rem 0; overflow-x: auto; }
.code.panel pre { margin: 0; padding: .8rem 1rem; background: transparent; border: 0; font-size: .85rem; }
.confluence-information-macro { border-left: 4px solid var(--accent); background: var(--subtle-bg); padding: .6rem 1rem; margin: 1rem 0; border-radius: 4px; }
.confluence-information-macro-warning { border-left-color: #de350b; }
.confluence-information-macro-note { border-left-color: #ff991f; }
.confluence-information-macro-tip { border-left-color: #00875a; }
.confluence-information-macro-icon { display: none; }
.confluence-information-macro-body > :last-child { margin-bottom: 0; }
.expand-control-icon { display: none; }
.expand-control-text { font-weight: 600; }
.expand-content { display: block; }
.user-mention { padding: 0 .3rem; border-radius: 1rem; background: var(--subtle-bg); text-decoration: none; }
.import-file { display: inline-block; padding: .5rem .8rem; border: 1px solid var(--border); border-radius: 6px; background: var(--subtle-bg); text-decoration: none; }
.import-note { color: var(--muted); font-size: .9rem; border-left: 3px solid var(--border); padding-left: .8rem; }
.import-attachments { margin-top: 2rem; border-top: 1px solid var(--border); padding-top: .6rem; }
.import-attachments ul { list-style: none; padding-left: 0; }
.import-source { color: var(--muted); font-size: .85rem; border-top: 1px solid var(--border); margin-top: 2rem; padding-top: .6rem; }
"""


@dataclass(frozen=True)
class AttachmentMeta:
    attachment_id: str
    title: str
    versions: tuple[tuple[int, datetime], ...]
    names: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class AttachmentRef:
    attachment_id: str
    number: int
    inferred: bool


class AttachmentIndex:
    def __init__(self, items: Sequence[AttachmentMeta]) -> None:
        self._by_id: dict[str, AttachmentMeta] = {}
        self._by_title: dict[str, list[tuple[AttachmentMeta, int]]] = {}
        for item in sorted(items, key=lambda m: m.attachment_id):
            self._by_id[_numeric(item.attachment_id)] = item
            titled = dict(item.names)
            for number, _ in item.versions:
                self._by_title.setdefault(titled.get(number, item.title), []).append((item, number))

    def resolve(
        self, *, attachment_id: str | None, filename: str | None, number: int | None, when: datetime
    ) -> AttachmentRef | None:
        allowed: set[int] | None = None
        if attachment_id:
            meta = self._by_id.get(_numeric(attachment_id))
        else:
            found = self._by_title.get(filename or "", [])
            if len({m.attachment_id for m, _ in found}) != 1:
                return None
            meta = found[0][0]
            allowed = {n for m, n in found}
        if meta is None or not meta.versions:
            return None
        known = {n for n, _ in meta.versions} if allowed is None else allowed
        if number is not None:
            return AttachmentRef(meta.attachment_id, number, False) if number in known else None
        ordered = sorted((v for v in meta.versions if v[0] in known), key=lambda v: (v[1], v[0]))
        pick = ordered[0][0]
        for n, created in ordered:
            if created <= when:
                pick = n
        return AttachmentRef(meta.attachment_id, pick, True)

    def resolve_named(self, filename: str, number: int | None, when: datetime) -> AttachmentRef | None:
        named = [m for m in self._by_id.values() if filename in {m.title, *(n for _, n in m.names)}]
        if len(named) != 1 or not named[0].versions:
            return None
        meta = named[0]
        if number is not None:
            return AttachmentRef(meta.attachment_id, number, False) if number in dict(meta.versions) else None
        ordered = sorted(meta.versions, key=lambda v: (v[1], v[0]))
        pick = ordered[0][0]
        for n, created in ordered:
            if created <= when:
                pick = n
        return AttachmentRef(meta.attachment_id, pick, True)


def _numeric(value: str | None) -> str:
    text = (value or "").strip()
    return text.removeprefix("att")


@dataclass
class Converted:
    body: str
    refs: dict[tuple[str, int], bool] = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)
    stripped: Counter = field(default_factory=Counter)
    left_links: set[str] = field(default_factory=set)


def storage_macro_counts(storage: str) -> Counter:
    counts: Counter = Counter()
    for name in _STORAGE_MACRO.findall(storage or ""):
        if is_stripped_macro(name):
            counts[name.lower()] += 1
    return counts


def has_children_macro(storage: str) -> bool:
    return "children" in {name.lower() for name in _STORAGE_MACRO.findall(storage or "")}


def _rendered_macro(classes: str | None) -> str | None:
    for token in (classes or "").lower().split():
        if token in RENDERED_MACRO_CLASSES:
            return RENDERED_MACRO_CLASSES[token]
    return None


def _connect_macro(data: dict[str, str]) -> str | None:
    if "ap-container" not in data.get("class", "").lower().split():
        return None
    match = CONNECT_MACRO_ID.fullmatch(data.get("id", ""))
    return match.group(1) if match else None


def rendered_macro_name(tag: str, data: dict[str, str]) -> str | None:
    if ":" in tag:
        return None
    if data.get("data-macro-name"):
        return data["data-macro-name"]
    by_class = _rendered_macro(data.get("class"))
    if by_class:
        return by_class
    if tag == "form" and data.get("action", "").endswith(PAGE_TREE_SEARCH_ACTION):
        return "pagetreesearch"
    return _connect_macro(data)


def is_stripped_macro(name: str) -> bool:
    return name.lower() not in STATIC_MACROS


def _safe_style(value: str) -> str | None:
    lowered = value.lower()
    if any(token in lowered for token in ("url(", "expression", "javascript", "@import", "behavior", "\\")):
        return None
    return value


class _Rewriter(HTMLParser):
    def __init__(
        self,
        *,
        site_base: str,
        index: AttachmentIndex,
        shas: dict[tuple[str, int], str],
        when: datetime,
        strip_macros: bool,
        source_url: str,
        page_id: str,
        cloud_id: str,
        titles: Callable[[str, str], str | None] | None = None,
        pages: Callable[[str], str] | None = None,
        databases: frozenset[str] = frozenset(),
        children: Sequence[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__(convert_charrefs=False)
        self.children = children
        self.pages = pages
        self.databases = databases
        self.jira: list[Any] | None = None
        self.page_id = page_id
        self.cloud_id = cloud_id
        self.site_host = (urlsplit(site_base).hostname or "").lower()
        self.site_base = site_base.rstrip("/")
        self.index = index
        self.shas = shas
        self.when = when
        self.strip_macros = strip_macros
        self.source_url = source_url
        self.out: list[str] = []
        self.open: list[str] = []
        self.skip: list[Any] | None = None
        self.mention: list[str] | None = None
        self.mention_account = ""
        self.titles = titles
        self.result = Converted(body="")

    def _absolute(self, url: str) -> str | None:
        text = url.strip()
        lowered = text.lower()
        if any(lowered.startswith(scheme) for scheme in UNSAFE_SCHEMES):
            return None
        if lowered.startswith(("http://", "https://")):
            return text
        if text.startswith("//"):
            return "https:" + text
        if text.startswith("/"):
            return self.site_base + text
        return None

    def _attachment(self, url: str, attrs: dict[str, str]) -> tuple[str | None, str | None, int | None, bool]:
        parts = urlsplit(url)
        explicit = attrs.get("data-linked-resource-type") == "attachment"
        if (parts.hostname or "").lower() != self.site_host:
            return None, None, None, False
        container = attrs.get("data-linked-resource-container-id")
        if container and container != self.page_id:
            return None, None, None, False
        path = parts.path
        found = _ATTACHMENT_PATH.match(path)
        api = _ATTACHMENT_API.match(path)
        if found and found.group(1) != self.page_id:
            return None, None, None, False
        if api and api.group(1) != self.page_id:
            return None, None, None, False
        attachment_id = api.group(2) if api else None
        filename = None
        if found:
            raw = found.group(2)
            filename = unquote(raw) if "%" in raw else raw.replace("+", " ")
        number = None
        version = parse_qs(parts.query).get("version")
        if version and version[0].isdigit():
            number = int(version[0])
        if explicit:
            attachment_id = attrs.get("data-linked-resource-id") or attachment_id
            data_version = attrs.get("data-linked-resource-version")
            if data_version and data_version.isdigit():
                number = int(data_version)
            filename = filename or attrs.get("data-linked-resource-default-alias")
        return attachment_id, filename, number, bool(found or api or explicit)

    def _link_target(self, url: str, attrs: dict[str, str]) -> str | None:
        absolute = self._absolute(url)
        if absolute is None:
            return None
        attachment_id, filename, number, is_attachment = self._attachment(absolute, attrs)
        if not is_attachment:
            return absolute
        ref = self.index.resolve(attachment_id=attachment_id, filename=filename, number=number, when=self.when)
        if ref is None:
            self.result.unavailable.append(filename or attachment_id or "attachment")
            return absolute
        sha = self.shas.get((ref.attachment_id, ref.number))
        if sha is None:
            self.result.unavailable.append(filename or ref.attachment_id)
            return absolute
        self.result.refs[(ref.attachment_id, ref.number)] = ref.inferred
        return ASSET_PREFIX + sha

    def _page_link(self, url: str, attrs: dict[str, str]) -> str | None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() != self.site_host:
            return None
        linked = attrs.get("data-linked-resource-id", "")
        database = DATABASE_PATH.match(parts.path)
        if database and database.group(1) in self.databases:
            return f"{PAGE_LINK_PREFIX}{quote(self.cloud_id, safe='')}/{database.group(1)}"
        target: str | None = None
        if attrs.get("data-linked-resource-type") == "page" and _PAGE_ID.fullmatch(linked):
            target = linked
        else:
            found = _PAGE_PATH.match(parts.path) or _BLOG_PATH.match(parts.path)
            display = _DISPLAY_PATH.match(parts.path)
            if found:
                target = found.group(1)
            elif _PAGE_ACTION.match(parts.path):
                ids = parse_qs(parts.query).get("pageId")
                if ids and _PAGE_ID.fullmatch(ids[0]):
                    target = ids[0]
            elif display and self.titles is not None:
                target = self.titles(unquote(display.group(1)), unquote(display.group(2).replace("+", " ")))
        if target is None:
            tiny = _TINY_TOKEN.match(parts.path.removeprefix("/wiki"))
            if tiny:
                target = tiny_page_id(tiny.group(1))
        if target is None:
            if _TINY_PATH.match(parts.path):
                self.result.left_links.add(url.split("#", 1)[0])
            return None
        if self.pages is not None:
            target = self.pages(target)
        link = f"{PAGE_LINK_PREFIX}{quote(self.cloud_id, safe='')}/{target}"
        return link + page_fragment(parts.fragment)

    def _emit_attrs(self, tag: str, attrs: dict[str, str]) -> str:
        parts: list[str] = []
        style = _safe_style(attrs["style"]) if "style" in attrs else None
        colour = attrs.get("data-highlight-colour")
        if tag in ("th", "td") and colour and _COLOUR.match(colour):
            style = (style + ";" if style else "") + f"background:{colour}"
        for key, value in attrs.items():
            if key in KEPT_ATTRS:
                parts.append(f' {key}="{html_lib.escape(value, quote=True)}"')
        if style:
            parts.append(f' style="{html_lib.escape(style, quote=True)}"')
        return "".join(parts)

    def _child_list(self) -> None:
        children, self.children = self.children or (), None
        if not children:
            return
        items = []
        for child_id, title in children:
            target = self.pages(child_id) if self.pages is not None else child_id
            link = html_lib.escape(f"{PAGE_LINK_PREFIX}{quote(self.cloud_id, safe='')}/{target}", quote=True)
            items.append(f'<li><a href="{link}">{html_lib.escape(title, quote=False)}</a></li>')
        self.out.append('<ul class="import-children">' + "".join(items) + "</ul>")

    def _note(self, macro: str) -> str:
        link = html_lib.escape(self.source_url, quote=True)
        name = html_lib.escape(macro)
        return (
            f'<p class="import-note">Content generated by the {name} macro is not part of this copy. '
            f'<a href="{link}">Open the page in Confluence</a>.</p>'
        )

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
        if name in DROP_WITH_CONTENT:
            if name not in VOID:
                self.skip = [name, 1]
            return
        macro = rendered_macro_name(name, data)
        if macro and self.strip_macros and is_stripped_macro(macro) and ":" not in name:
            self.result.stripped[macro.lower()] += 1
            if macro.lower() == "children" and self.children is not None:
                self._child_list()
                self.children = ()
            else:
                self.out.append(self._note(macro))
            if name not in VOID:
                self.skip = [name, 1]
            return
        if name in DROP_TAG_ONLY or ":" in name:
            return
        key = data.get("data-jira-key", "").strip()
        if JIRA_KEY.fullmatch(key) and name not in VOID:
            if self.strip_macros and "confluence-jim-macro" in data.get("class", "").lower().split():
                self.result.stripped["jira"] += 1
            self.jira = [name, 1, key, data.get("href") or None if name == "a" else None]
            return
        if name == "img":
            self._image(data)
            return
        if name == "a":
            self._anchor(data)
            return
        self._open(name, self._emit_attrs(name, data))

    def _open(self, name: str, rendered: str) -> None:
        if name in VOID:
            self.out.append(f"<{name}{rendered}>")
            return
        self.open.append(name)
        self.out.append(f"<{name}{rendered}>")

    def _anchor(self, data: dict[str, str]) -> None:
        attrs = self._emit_attrs("a", data)
        href = data.get("href", "")
        if is_mention(self._absolute(href) if href else None, data, self.site_host):
            self.mention = []
            self.mention_account = data.get("data-account-id") or ""
            return
        if href.startswith("#") or href.lower().startswith("mailto:"):
            attrs += f' href="{html_lib.escape(href, quote=True)}"'
        elif href:
            target = self._link_target(href, data)
            if target is not None and not target.startswith(ASSET_PREFIX):
                target = self._page_link(target, data) or target
            if target is not None and is_confluence_ui_link(target, self.site_host):
                return
            if target is not None:
                attrs += f' href="{html_lib.escape(target, quote=True)}"'
        self._open("a", attrs)

    def _end_jira(self) -> None:
        assert self.jira is not None
        _, _, key, href = self.jira
        self.jira = None
        absolute = self._absolute(href) if href else None
        if absolute is None:
            self.out.append(html_lib.escape(key, quote=False))
            return
        target = html_lib.escape(jira_link(absolute), quote=True)
        self.out.append(f'<a href="{target}">{html_lib.escape(key, quote=False)}</a>')

    def _end_mention(self) -> None:
        text = _SPACE_RUN.sub(" ", "".join(self.mention or [])).strip().lstrip("@").strip()
        if not text:
            text = f"user:{self.mention_account}" if self.mention_account else "user"
        self.out.append(html_lib.escape("@" + text, quote=False))
        self.mention = None

    def _image(self, data: dict[str, str]) -> None:
        classes = data.get("class", "")
        if "emoticon" in classes or "emoji" in classes:
            fallback = data.get("data-emoji-fallback") or data.get("alt") or ""
            self.out.append(html_lib.escape(fallback, quote=False))
            return
        src = data.get("src", "")
        alt = data.get("alt", "")
        absolute = self._absolute(src) if src else None
        if absolute and is_confluence_image(absolute, self.site_host):
            if alt.strip():
                self.out.append(html_lib.escape(alt.strip(), quote=False))
            elif not is_confluence_icon(absolute, self.site_host):
                self.out.append(html_lib.escape(f"[{icon_name(absolute)}]", quote=False))
            return
        target = self._link_target(src, data) if src else None
        if target is None:
            if alt:
                self.out.append(html_lib.escape(alt, quote=False))
            return
        if target.startswith(ASSET_PREFIX):
            attrs = self._emit_attrs("img", data) + f' src="{html_lib.escape(target, quote=True)}"'
            self.out.append(f"<img{attrs}>")
            return
        label = html_lib.escape(alt or "image", quote=False)
        self.out.append(f'<a href="{html_lib.escape(target, quote=True)}">[{label}]</a>')

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID:
            self.handle_endtag(tag)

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
        if name in VOID or name in DROP_TAG_ONLY or ":" in name or name not in self.open:
            return
        while self.open:
            top = self.open.pop()
            self.out.append(f"</{top}>")
            if top == name:
                break

    def handle_data(self, data: str) -> None:
        if self.skip is not None or self.jira is not None:
            return
        if self.mention is not None:
            self.mention.append(data)
            return
        self.out.append(html_lib.escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if self.skip is not None or self.jira is not None:
            return
        if self.mention is not None:
            self.mention.append(html_lib.unescape(f"&{name};"))
            return
        self.out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self.skip is not None or self.jira is not None:
            return
        if self.mention is not None:
            self.mention.append(html_lib.unescape(f"&#{name};"))
            return
        self.out.append(f"&#{name};")

    def finish(self) -> Converted:
        self.close()
        if self.mention is not None:
            self._end_mention()
        if self.jira is not None:
            self._end_jira()
        while self.open:
            self.out.append(f"</{self.open.pop()}>")
        if self.children is not None:
            self._child_list()
        self.result.body = "".join(self.out)
        return self.result


def convert_body(
    export_view: str,
    *,
    site_base: str,
    index: AttachmentIndex,
    shas: dict[tuple[str, int], str],
    when: datetime,
    strip_macros: bool,
    source_url: str,
    page_id: str,
    cloud_id: str,
    titles: Callable[[str, str], str | None] | None = None,
    pages: Callable[[str], str] | None = None,
    databases: frozenset[str] = frozenset(),
    children: Sequence[tuple[str, str]] | None = None,
) -> Converted:
    rewriter = _Rewriter(
        site_base=site_base,
        index=index,
        shas=shas,
        when=when,
        strip_macros=strip_macros,
        source_url=source_url,
        page_id=page_id,
        cloud_id=cloud_id,
        titles=titles,
        pages=pages,
        databases=databases,
        children=children,
    )
    rewriter.feed(export_view or "")
    return rewriter.finish()


def comment_link_rewriter(
    *,
    site_base: str,
    index: AttachmentIndex,
    shas: dict[tuple[str, int], str],
    when: datetime,
    page_id: str,
    cloud_id: str,
    titles: Callable[[str, str], str | None] | None = None,
    pages: Callable[[str], str] | None = None,
    databases: frozenset[str] = frozenset(),
) -> Callable[[str], str | None]:
    rewriter = _Rewriter(
        site_base=site_base,
        index=index,
        shas=shas,
        when=when,
        strip_macros=False,
        source_url="",
        page_id=page_id,
        cloud_id=cloud_id,
        titles=titles,
        pages=pages,
        databases=databases,
    )

    def rewrite(href: str) -> str | None:
        if href.startswith("#") or href.lower().startswith("mailto:"):
            return href
        target = rewriter._link_target(href, {})
        if target is not None and not target.startswith(ASSET_PREFIX):
            target = rewriter._page_link(target, {}) or target
        if target is not None and is_confluence_ui_link(target, rewriter.site_host):
            return None
        return target

    return rewrite


def comment_image_resolver(
    *,
    index: AttachmentIndex,
    shas: dict[tuple[str, int], str],
    when: datetime,
    page_id: str,
    cloud_id: str,
    pages: Callable[[str], str] | None = None,
) -> Callable[[str, int | None, str | None], str | None]:
    own = f"{PAGE_LINK_PREFIX}{quote(cloud_id, safe='')}/{pages(page_id) if pages is not None else page_id}"

    def resolve(filename: str, number: int | None, owner: str | None) -> str | None:
        if owner is not None and owner != own:
            return None
        ref = index.resolve_named(filename, number, when)
        sha = shas.get((ref.attachment_id, ref.number)) if ref is not None else None
        return ASSET_PREFIX + sha if sha is not None else None

    return resolve


def comment_page_resolver(
    *,
    cloud_id: str,
    space_key: str,
    titles: Callable[[str, str], str | None] | None,
    pages: Callable[[str], str] | None = None,
) -> Callable[[str | None, str], str | None]:
    def resolve(key: str | None, title: str) -> str | None:
        found = titles(key or space_key, title) if titles is not None and (key or space_key) else None
        if found is None or not _PAGE_ID.fullmatch(found):
            return None
        return f"{PAGE_LINK_PREFIX}{quote(cloud_id, safe='')}/{pages(found) if pages is not None else found}"

    return resolve


@dataclass(frozen=True)
class AttachmentItem:
    filename: str
    number: int
    sha256: str | None
    source_url: str
    note: str | None = None
    inferred: bool = False


def attachments_html(items: Sequence[AttachmentItem]) -> str:
    if not items:
        return ""
    rows: list[str] = []
    for item in items:
        name = html_lib.escape(item.filename, quote=False)
        if item.sha256:
            link = f'<a class="import-file" href="{ASSET_PREFIX}{item.sha256}">{name}</a>'
        else:
            link = f'<a href="{html_lib.escape(item.source_url, quote=True)}">{name}</a>'
        label = f" (version {item.number}"
        if item.note:
            label += f"; {html_lib.escape(item.note, quote=False)}"
        label += ")"
        rows.append(f"<li>{link}{label}</li>")
    return '<section class="import-attachments"><h2>Attachments</h2><ul>' + "".join(rows) + "</ul></section>"


def render_document(*, title: str, body: str, attachments: str, source_url: str, footer: str) -> str:
    safe_title = html_lib.escape(title, quote=False)
    link = html_lib.escape(source_url, quote=True)
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{safe_title}</title><style>\n{stylesheet()}</style></head><body><main>\n"
        f"<h1>{safe_title}</h1>\n{body}\n{attachments}\n"
        f'<p class="import-source">{html_lib.escape(footer, quote=False)} '
        f'<a href="{link}">Open in Confluence</a></p>\n</main></body></html>\n'
    )


class _Markdown(HTMLParser):
    def __init__(
        self,
        mention: Callable[[str | None], str | None] | None = None,
        link: Callable[[str], str | None] | None = None,
        site_host: str | None = None,
        page: Callable[[str | None, str], str | None] | None = None,
        image: Callable[[str, int | None, str | None], str | None] | None = None,
    ) -> None:
        super().__init__(convert_charrefs=False)
        self.mention = mention
        self.link = link
        self.site_host = site_host
        self.page = page
        self.image = image
        self.picture: dict[str, Any] | None = None
        self.ac_links: list[list[Any]] = []
        self.code: list[Any] | None = None
        self.lines: list[str] = []
        self.blocks: list[str] = []
        self.buf: list[str] = []
        self.lists: list[list[Any]] = []
        self.pre: list[str] | None = None
        self.links: list[tuple[str, int]] = []
        self.heading = 0
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.skip: list[Any] | None = None
        self.quote = 0

    def _flush(self) -> None:
        text = _SPACE_RUN.sub(" ", "".join(self.buf)).strip() if self.pre is None else "".join(self.buf)
        self.buf = []
        if not text:
            return
        if self.heading:
            text = "#" * self.heading + " " + text
        elif self.lists and self.lists[-1][2]:
            self.lists[-1][2] = False
            depth = len(self.lists) - 1
            marker = "-" if self.lists[-1][0] == "ul" else f"{self.lists[-1][1]}."
            text = "  " * depth + marker + " " + text
        if self.quote:
            text = "> " + text
        self.lines.append(text)

    def _gap(self) -> None:
        if self.lines and self.lines[-1] != "":
            self.lines.append("")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if self.skip is not None:
            if name == self.skip[0] and name not in VOID:
                self.skip[1] += 1
            return
        data = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if self._code_start(name, data):
            return
        if name in DROP_WITH_CONTENT:
            self.skip = [name, 1]
            return
        if self.picture is not None and self._picture_part(name, data):
            return
        if name == "ac:image":
            self.picture = {"file": None, "version": None, "owner": None, "url": None}
        elif name == "ac:link":
            self.ac_links.append([None, data.get("ac:anchor", ""), len(self.buf), "", False])
        elif name == "ri:page" and self.ac_links:
            title = data.get("ri:content-title", "")
            frame = self.ac_links[-1]
            frame[3] = title
            if title and self.page is not None:
                frame[0] = self.page(data.get("ri:space-key") or None, title)
        elif name in ("ac:emoticon", "ac:emoji"):
            self.buf.append(data.get("ac:emoji-fallback", ""))
        elif name == "ri:user":
            account = data.get("ri:account-id") or data.get("ri:userkey") or None
            shown = self.mention(account) if self.mention is not None else None
            self.buf.append("@" + (shown or "user:" + (account or "unknown")) + " ")
            if self.ac_links:
                self.ac_links[-1][4] = True
        elif re.fullmatch(r"h[1-6]", name):
            self._flush()
            self._gap()
            self.heading = int(name[1])
        elif name in ("p", "div", "section", "article", "table", "tbody", "thead"):
            self._flush()
            if name != "div":
                self._gap()
        elif name in ("ul", "ol"):
            self._flush()
            self.lists.append([name, 1, False])
        elif name == "li":
            self._flush()
            if self.lists:
                if self.lists[-1][0] == "ol" and self.lists[-1][2] is None:
                    self.lists[-1][1] += 1
                self.lists[-1][2] = True
        elif name == "br":
            self.buf.append(" ")
            self._flush()
        elif name == "blockquote":
            self._flush()
            self.quote += 1
        elif name == "pre":
            self._flush()
            self._gap()
            self.pre = []
        elif name == "tr":
            self._flush()
            self.row = []
        elif name in ("td", "th"):
            self.cell = self.buf
            self.buf = []
        elif name in ("strong", "b"):
            self.buf.append("**")
        elif name in ("em", "i"):
            self.buf.append("*")
        elif name == "code" and self.pre is None:
            self.buf.append("`")
        elif name == "a" and data.get("href"):
            self.links.append((data["href"], len(self.buf)))
        elif name == "img" and data.get("src"):
            self.buf.append(f"![{data.get('alt', '')}]({data['src']})")

    def _picture_part(self, name: str, data: dict[str, str]) -> bool:
        assert self.picture is not None
        if name == "ri:attachment":
            self.picture["file"] = data.get("ri:filename") or None
            version = data.get("ri:version-at-save", "")
            self.picture["version"] = int(version) if version.isdigit() else None
            return True
        if name == "ri:page":
            title = data.get("ri:content-title", "")
            found = self.page(data.get("ri:space-key") or None, title) if self.page is not None and title else None
            self.picture["owner"] = found or ""
            return True
        if name in ("ri:blog-post", "ri:content-entity", "ri:space"):
            self.picture["owner"] = ""
            return True
        if name == "ri:url":
            self.picture["url"] = data.get("ri:value") or None
            return True
        return False

    def _picture_end(self) -> None:
        assert self.picture is not None
        found, self.picture = self.picture, None
        name = found["file"]
        if name is not None:
            target = None if self.image is None else self.image(name, found["version"], found["owner"])
            if target is None:
                self.buf.append(f"(image not imported: {escape_markdown(name)})")
                return
        elif found["url"] is not None:
            target = self.link(found["url"]) if self.link is not None else found["url"]
            if target is None:
                self.buf.append(f"(image not imported: {escape_markdown(found['url'])})")
                return
        else:
            return
        self.buf.append(f"![]({target})")

    def _code_start(self, name: str, data: dict[str, str]) -> bool:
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
            self._flush()
            self._gap()
            self.code = [1, [], [], [], None]
            return True
        return False

    def _code_end(self, name: str) -> None:
        assert self.code is not None
        if name in ("ac:parameter", "ac:plain-text-body"):
            self.code[4] = None
            return
        if name not in ("ac:structured-macro", "ac:macro"):
            return
        self.code[0] -= 1
        if self.code[0]:
            return
        _, language, title, body, _ = self.code
        self.code = None
        heading = _SPACE_RUN.sub(" ", "".join(title)).strip()
        if heading:
            self.lines.append(f"**{heading}**")
        self._block("".join(body), _SPACE_RUN.sub("", "".join(language)))

    def _block(self, code: str, info: str) -> None:
        text = code.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        fence = code_fence(text)
        self.blocks.append(f"{fence}{info}\n{text}\n{fence}")
        self.lines.append(f"\x00{len(self.blocks) - 1}\x00")
        self._gap()

    def _ac_link_end(self) -> None:
        target, anchor, start, title, user = self.ac_links.pop()
        if user:
            return
        label = _SPACE_RUN.sub(" ", "".join(self.buf[start:])).strip()
        if target:
            del self.buf[start:]
            self.buf.append(f"[{label or title}]({target}{page_fragment(anchor)})")
        elif not label:
            self.buf.append(title)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if self.skip is not None:
            if name == self.skip[0]:
                self.skip[1] -= 1
                if self.skip[1] == 0:
                    self.skip = None
            return
        if self.code is not None:
            self._code_end(name)
            return
        if name == "ac:link" and self.ac_links:
            self._ac_link_end()
            return
        if name == "ac:image" and self.picture is not None:
            self._picture_end()
            return
        if re.fullmatch(r"h[1-6]", name):
            self._flush()
            self.heading = 0
        elif name in ("p", "section", "article", "table"):
            self._flush()
            self._gap()
        elif name in ("ul", "ol"):
            self._flush()
            if self.lists:
                self.lists.pop()
            if not self.lists:
                self._gap()
        elif name == "li":
            self._flush()
        elif name == "blockquote":
            self._flush()
            self.quote = max(0, self.quote - 1)
        elif name == "pre":
            code = "".join(self.pre or [])
            self.pre = None
            self._flush()
            self._block(code, "")
        elif name in ("td", "th"):
            text = _SPACE_RUN.sub(" ", "".join(self.buf)).strip().replace("|", "\\|")
            self.buf = self.cell if self.cell is not None else []
            self.cell = None
            if self.row is not None:
                self.row.append(text)
        elif name == "tr":
            if self.row:
                self.lines.append("| " + " | ".join(self.row) + " |")
            self.row = None
        elif name in ("strong", "b"):
            self.buf.append("**")
        elif name in ("em", "i"):
            self.buf.append("*")
        elif name == "code" and self.pre is None:
            self.buf.append("`")
        elif name == "a" and self.links:
            href, start = self.links.pop()
            label = "".join(self.buf[start:]).strip() or href
            del self.buf[start:]
            target = self.link(href) if self.link is not None else href
            where = urlsplit(href)
            here = not where.hostname or (self.site_host is not None and where.hostname.lower() == self.site_host)
            if here and _PEOPLE_PATH.match(where.path):
                self.buf.append("@" + label.lstrip("@").strip())
            elif target is None:
                self.buf.append(label)
            else:
                self.buf.append(f"[{label}]({target})")

    def handle_data(self, data: str) -> None:
        if self.skip is not None:
            return
        if self.code is not None:
            slot = {"language": 1, "title": 2, "body": 3}.get(self.code[4] or "")
            if slot is not None:
                self.code[slot].append(data)
            return
        if self.pre is not None:
            self.pre.append(data)
        else:
            self.buf.append(data)

    def handle_entityref(self, name: str) -> None:
        self.handle_data(html_lib.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self.handle_data(html_lib.unescape(f"&#{name};"))

    def unknown_decl(self, data: str) -> None:
        if data.upper().startswith("CDATA["):
            self.handle_data(data[6:])


def to_markdown(
    markup: str,
    mention: Callable[[str | None], str | None] | None = None,
    link: Callable[[str], str | None] | None = None,
    site_host: str | None = None,
    page: Callable[[str | None, str], str | None] | None = None,
    image: Callable[[str, int | None, str | None], str | None] | None = None,
) -> str:
    parser = _Markdown(mention, link, site_host, page, image)
    parser.feed(markup or "")
    parser.close()
    while parser.ac_links:
        parser._ac_link_end()
    parser._flush()
    text = _BLANK_RUN.sub("\n\n", "\n".join(parser.lines)).strip()
    return re.sub("\x00([0-9]+)\x00", lambda found: parser.blocks[int(found.group(1))], text)


def clip(text: str, limit: int, note: str) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    keep = max(0, limit - len(note) - 2)
    return text[:keep].rstrip() + "\n\n" + note, True


def count_occurrences(needle: str, haystack: str) -> int:
    squashed = "".join(needle.split())
    if not squashed:
        return 0
    return "".join(haystack.split()).count(squashed)


def anchor_revision(selection: str, texts: Sequence[tuple[int, str]]) -> tuple[int | None, bool]:
    for number, text in sorted(texts, key=lambda t: t[0], reverse=True):
        found = count_occurrences(selection, text)
        if found:
            return number, found == 1
    return None, False


def addressed_revision(resolved_at: datetime | None, revisions: Sequence[tuple[int, datetime]]) -> int | None:
    if resolved_at is None:
        return None
    pick = None
    for number, created in sorted(revisions, key=lambda r: (r[1], r[0])):
        if created <= resolved_at:
            pick = number
    return pick
