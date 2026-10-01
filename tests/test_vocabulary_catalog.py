"""The shared chrome-string catalog (spec §4, desktop/web IA parity design).

Two guards, both about the SAME risk — the desktop and the web saying
different words for one thing:

1. structure — every key declares its text, its interpolation variables and
   the web location that owns it (a template selector, or a documented
   ``js: true`` exception for a string that only ever exists inside a
   ``<script>`` block or a standalone ``.js`` file);
2. rendered check — the text really appears at that location: rendered
   through the real Jinja templates (via the seeded FastAPI app) for a
   template-owned string, or literally present in the named source file
   (with its own ``{var}`` placeholders treated as wildcards) for a
   ``js: true`` string. Rendered, not grepped, wherever a real render is
   possible: escaping and markup changes must not fail the check, and an
   unused template must not pass it.

``clients/shared/vocabulary.json`` is authored on the desktop side (see its
own ``notes`` field); this test is the server-side half of spec §4 — filling
in every ``web.selector`` the desktop left ``null`` and correcting any
``web.file``/``selector`` pair that does not actually resolve on the web.
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG = REPO_ROOT / "clients" / "shared" / "vocabulary.json"

_VAR_RE = re.compile(r"\{([a-z_]+)\}")


# ── A minimal stdlib-only HTML tree + CSS-subset selector engine ──────────
#
# The repo has no HTML-parsing library as a DECLARED dependency (bs4/lxml are
# present in this venv only transitively, via the optional `extraction`
# extra's `markitdown[all]` — not installed by the documented `uv pip install
# ".[dev,server]"` setup). Rather than depend on that accident, parse with
# `html.parser` (stdlib) and implement just enough of CSS selectors to cover
# what the catalog actually uses: `#id`, `.class`, `tag`, attribute matches
# (`[attr='value']` / `[attr="value"]` / `[attr=value]`), compounds of those
# (`tag.class`, `tag[attr='v']`), and the descendant combinator (space).

_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


class _Node:
    __slots__ = ("attrs", "children", "parent", "tag")

    def __init__(self, tag: str, attrs: dict[str, str], parent: _Node | None):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_Node | str] = []

    def get_text(self) -> str:
        out = []
        for child in self.children:
            out.append(child if isinstance(child, str) else child.get_text())
        return "".join(out)

    def iter_elements(self):
        yield self
        for child in self.children:
            if isinstance(child, _Node):
                yield from child.iter_elements()


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("[document]", {}, None)
        self._stack = [self.root]

    def handle_starttag(self, tag, attrs_list):
        attrs = {k: (v if v is not None else "") for k, v in attrs_list}
        node = _Node(tag, attrs, self._stack[-1])
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs_list):
        attrs = {k: (v if v is not None else "") for k, v in attrs_list}
        node = _Node(tag, attrs, self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag):
        # Tolerate mismatched/unclosed tags (real HTML, not XML): pop back to
        # the nearest matching open tag if one exists, else ignore.
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag:
                del self._stack[i:]
                return

    def handle_data(self, data):
        self._stack[-1].children.append(data)


def _parse_html(html: str) -> _Node:
    builder = _TreeBuilder()
    builder.feed(html)
    return builder.root


_ATTR_RE = re.compile(r"\[([a-zA-Z_:-]+)(?:=(\"[^\"]*\"|'[^']*'|[^\]]*))?\]")
_ID_RE = re.compile(r"#([a-zA-Z0-9_-]+)")
_CLASS_RE = re.compile(r"\.([a-zA-Z0-9_-]+)")


#: A compound is: an optional tag name, then any number of `#id`, `.class`
#: or `[attr...]` tokens — nothing else. Catches a combinator (`>`, `~`,
#: `+`, `,`) or a pseudo-class (`:not(...)`) landing in a compound BEFORE it
#: silently loosens into "matches every node" (M2) — no catalog selector
#: uses any of those today, so this only ever fires for a new, unsupported
#: one, which must fail loudly rather than pass a weaker check than authored.
_COMPOUND_RE = re.compile(
    r"^[a-zA-Z][a-zA-Z0-9]*"
    r"(?:#[a-zA-Z0-9_-]+|\.[a-zA-Z0-9_-]+|\[[a-zA-Z_:-]+(?:=(?:\"[^\"]*\"|'[^']*'|[^\]]*))?\])*$"
    r"|^(?:#[a-zA-Z0-9_-]+|\.[a-zA-Z0-9_-]+|\[[a-zA-Z_:-]+(?:=(?:\"[^\"]*\"|'[^']*'|[^\]]*))?\])+$"
)


def _parse_compound(compound: str):
    """One non-whitespace selector segment -> a predicate over `_Node`."""
    if not _COMPOUND_RE.match(compound):
        raise ValueError(
            f"unsupported selector syntax {compound!r}: this matcher only understands "
            "tag/#id/.class/[attr='value'] compounds and the descendant (space) "
            "combinator — no '>', '~', '+', ',' or pseudo-classes"
        )
    rest = compound
    tag = None
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9]*", rest)
    if m:
        tag = m.group(0)
        rest = rest[m.end() :]
    attrs = []
    for name, value in _ATTR_RE.findall(rest):
        if value == "":
            attrs.append((name, None))
        else:
            attrs.append((name, value.strip("\"'")))
    # Scan `#id`/`.class` only OUTSIDE `[...]` — an attribute value can
    # itself contain `#` or `.` (e.g. `a[href='/how-it-works#connect']`),
    # which must not be mistaken for an id/class token.
    rest_sans_attrs = _ATTR_RE.sub("", rest)
    ids = _ID_RE.findall(rest_sans_attrs)
    classes = _CLASS_RE.findall(rest_sans_attrs)

    def predicate(node: _Node) -> bool:
        if tag and node.tag != tag:
            return False
        if ids and node.attrs.get("id") not in ids:
            return False
        if classes:
            node_classes = set(node.attrs.get("class", "").split())
            if not set(classes).issubset(node_classes):
                return False
        for name, value in attrs:
            if name not in node.attrs:
                return False
            if value is not None and node.attrs[name] != value:
                return False
        return True

    return predicate


def _select(root: _Node, selector: str) -> list[_Node]:
    compounds = [_parse_compound(c) for c in selector.split()]
    if not compounds:
        return []
    last = compounds[-1]
    ancestors_needed = compounds[:-1]
    matches = []
    for node in root.iter_elements():
        if node is root or not last(node):
            continue
        idx = len(ancestors_needed) - 1
        cur = node.parent
        while cur is not None and idx >= 0:
            if ancestors_needed[idx](cur):
                idx -= 1
            cur = cur.parent
        if idx < 0:
            matches.append(node)
    return matches


@pytest.fixture(scope="module")
def catalog():
    return json.loads(CATALOG.read_text())


# ── Structure ────────────────────────────────────────────────────────────


def test_catalog_shape(catalog):
    assert catalog["version"] == 1
    assert catalog["keys"], "an empty catalog would pass every other test vacuously"
    for key, entry in catalog["keys"].items():
        assert re.fullmatch(r"[a-z_]+(\.[a-z_]+)+", key), f"{key} is not a semantic id"
        assert entry["text"].strip()
        assert sorted(entry["vars"]) == sorted(set(_VAR_RE.findall(entry["text"]))), key
        web = entry["web"]
        assert web["file"], key
        selector = web.get("selector")
        if selector is None:
            assert web.get("js") is True, (
                f"{key}: a null selector must carry the documented 'js: true' "
                "exception (a string that only exists inside a <script> block "
                "or a standalone .js file) — a silent null is not allowed"
            )
        else:
            assert isinstance(selector, str) and selector.strip(), key


def test_desktop_only_entries_each_carry_a_rationale(catalog):
    for key, entry in catalog["desktop_only"].items():
        assert entry["text"].strip(), key
        assert entry["rationale"].strip(), f"{key} must say why it has no web counterpart"


def test_no_key_collides_across_keys_and_desktop_only(catalog):
    dupes = set(catalog["keys"]) & set(catalog["desktop_only"])
    assert not dupes, f"key(s) present in both 'keys' and 'desktop_only': {sorted(dupes)}"


def test_the_registry_is_printed_for_review(catalog, capsys):
    """Printing is the point (spec §4): a reviewer sees every desktop-only
    addition in the test output rather than having to diff the catalog."""
    for key, entry in sorted(catalog["desktop_only"].items()):
        print(f"desktop_only  {key}: {entry['text']!r} — {entry['rationale']}")
    assert capsys.readouterr().out


# ── Rendered check ───────────────────────────────────────────────────────

# Every Jinja template a `keys` entry names, and how to render a real page
# that includes it. `setup` (optional) prepares any data the route needs and
# returns the URL to GET; default is just the literal URL string.
_JINJA_FILES = {
    "app/web/templates/_app_rail.html",
    "app/web/templates/chat.html",
    "app/web/templates/library.html",
    "app/web/templates/agents.html",
    "app/web/templates/chats.html",
    "app/web/templates/activity_center.html",
    "app/web/templates/catalog_package_detail.html",
    "app/web/templates/marketplace_plugin_detail.html",
}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable_chat(app):
    app.state.chat_config = SimpleNamespace(enabled=True)


def _make_package_slug(client, admin_headers) -> str:
    """A real data package the admin can open directly (god-mode bypasses
    the grant check), so `/catalog/p/{slug}` renders the full detail page."""
    slug = "vocabulary-catalog-subject"
    resp = client.post(
        "/api/admin/data-packages",
        headers=admin_headers,
        json={"name": "Vocabulary catalog subject", "slug": slug},
    )
    assert resp.status_code in (201, 409), resp.text
    return slug


def _seed_library_rows(client, admin_headers, everyone_group_id: str) -> None:
    """Two data-package rows so `/library` renders its item TABLE (thead,
    stack pills, filter counts) instead of the empty state — needed for the
    `library.column_*` (fix round 1, C1) and the six dual-source keys (I2)
    that only exist inside that table.

    One package is granted `required` (always in the stack, its pill locked
    — `.lib-instack--locked`, no Remove control) and the other `available`,
    then explicitly SUBSCRIBED under classic (non-auto) membership so it
    renders the REMOVABLE in-stack pill (`.lib-instack` with a working
    `.lib-stackpill__alt` "Remove") rather than the locked one — `droppable`
    (app/library_model.py) is only ever true under classic membership. A
    THIRD package stays merely granted-available and unsubscribed, so it
    renders the "Add to my agents" state and the "Not added yet" filter
    count is non-zero.
    """
    # Each caller gets a fresh per-test DATA_DIR (the `rendered` fixture
    # redirects it via `tmp_path`), so these slugs are always new — no
    # existing-row branch to handle.
    for slug, name, requirement in (
        ("vocabulary-catalog-required", "Vocabulary catalog required", "required"),
        ("vocabulary-catalog-removable", "Vocabulary catalog removable", "available"),
        ("vocabulary-catalog-addable", "Vocabulary catalog addable", "available"),
    ):
        resp = client.post(
            "/api/admin/data-packages",
            headers=admin_headers,
            json={"name": name, "slug": slug},
        )
        assert resp.status_code == 201, resp.text
        pkg_id = resp.json()["id"]
        grant = client.post(
            "/api/admin/grants",
            headers=admin_headers,
            json={
                "group_id": everyone_group_id,
                "resource_type": "data_package",
                "resource_id": pkg_id,
                "requirement": requirement,
            },
        )
        assert grant.status_code == 201, grant.text
        if slug == "vocabulary-catalog-removable":
            sub = client.post(
                "/api/stack/subscribe",
                headers=admin_headers,
                json={"resource_type": "data_package", "resource_id": pkg_id},
            )
            assert sub.status_code == 200, sub.text


def _make_unagented_session(app, *, user_email: str) -> str:
    """A chat session with no `agent_id`, so chats.html's Agent column reads
    it as the DEFAULT agent's and labels it with the instance's short brand
    (see the `agent_kind == "default"` branch of the /chats route)."""
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from src.db import get_system_db

    repo = getattr(app.state, "chat_repo", None)
    if repo is None:
        repo = ChatRepository(get_system_db())
        app.state.chat_repo = repo
    session = repo.create_session(user_email=user_email, surface=Surface.WEB, title="Untitled chat")
    return session.id


def _archive_session(app, session_id: str) -> None:
    """Archives the session so chats.html's `{% if c.archived %}Archived{%
    endif %}` pill (chats.show_archived) has a row to render on."""
    app.state.chat_repo.archive_session(session_id)


def _register_a_table() -> None:
    """One registered table is enough to clear `/chat`'s `admin_notice`
    ("nothing registered yet") banner, which otherwise replaces the whole
    steady-state hero (Ask {brand} anything / the greeting / the doors) with
    a "Set up {brand} for your team" setup CTA — none of the strings this
    test verifies live in that CTA."""
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    if repo.get("vocabulary_catalog_table") is None:
        repo.register(
            id="vocabulary_catalog_table",
            name="Vocabulary catalog table",
            registered_by="admin1",
            source_type="local",
            query_mode="local",
        )


def _seed_a_metric() -> None:
    """One metric with no `table_name`/`tables` (so it needs no RBAC grant to
    be "visible") is enough to make library.html's Definitions strip
    (`library_definitions`, app/library_model.py) truthy — it is `{}` on an
    instance with zero metrics, zero glossary terms and no readable semantic
    model, which hides the whole `#lib-defs` block this test verifies."""
    from src.repositories import metric_repo

    repo = metric_repo()
    if not repo.get("vocabulary_catalog_metric"):
        repo.create(
            id="vocabulary_catalog_metric",
            name="vocabulary_catalog_metric",
            display_name="Vocabulary catalog metric",
            category="other",
            sql="SELECT 1",
        )


@pytest.fixture
def rendered(tmp_path, monkeypatch, seeded_app):
    """Render every Jinja template the catalog names, once, and hand back a
    {file: [parsed tree, ...]} map (the greeting special case renders the
    same template three times, once per time-of-day salutation)."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    app = seeded_app["client"].app
    client: TestClient = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    member = _auth(seeded_app["analyst_token"])

    _enable_chat(app)
    session_id = _make_unagented_session(app, user_email="admin@test.com")
    _archive_session(app, session_id)
    _register_a_table()
    _seed_a_metric()

    # The rail's "New chat" / "Chats" / recent-conversations nav is gated on
    # an EXPLICIT chat grant (`has_explicit_grant`), deliberately not on
    # admin god-mode (`_compute_can_chat` in app/web/router.py: admins reach
    # /chat by URL without seeing the nav link until chat is actually rolled
    # out to a group they're in). Same bypass tests/test_web_chats_page.py
    # uses for the identical reason.
    from app.auth import access

    monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)

    # menu.news's rail entry is behind `features.news_enabled` (off by
    # default since the admin cleanup) — force it on so the row renders.
    import app.web.router as web_router

    monkeypatch.setattr(web_router, "get_news_enabled", lambda: True)

    # /chat itself is rendered as an ORDINARY member, not the admin: chat.html
    # shows an admin-only "Set up {brand}" door in place of the "See what
    # {brand} knows" door whenever `is_user_admin` and the setup chain is
    # incomplete (app/web/router.py's `admin_notice`/`admin_setup`), and this
    # fresh instance's setup chain is never complete. The route's own gate
    # (`can_access`) needs a real grant for a non-admin, so seed one.
    from src.repositories import user_group_members_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name("Everyone")
    assert everyone, "the Everyone system group must exist"
    members = user_group_members_repo()
    if not members.has_membership("analyst1", everyone["id"]):
        members.add_member("analyst1", everyone["id"], source="test")
    # admin1 also needs Everyone membership: `/library`'s data-package rows
    # resolve through `StackResolver.browse(uid, rt)` — grant-based, not
    # admin-god-mode — so the admin render below sees nothing without it.
    if not members.has_membership("admin1", everyone["id"]):
        members.add_member("admin1", everyone["id"], source="test")
    grant = client.post(
        "/api/admin/grants",
        headers=admin,
        json={
            "group_id": everyone["id"],
            "resource_type": "chat",
            "resource_id": "chat",
            "requirement": "available",
        },
    )
    assert grant.status_code in (200, 201, 409), grant.text

    pages: dict[str, list[str]] = {}

    def _add(file: str, html: str) -> None:
        pages.setdefault(file, []).append(html)

    # _app_rail.html is shared chrome, included on every page — rendered
    # twice (member + admin) because a few of its strings only appear for
    # one audience (the admin-only "Admin" role tag; the "Continue setup"
    # variant of the getting-started card, which needs partial progress).
    r = client.get("/chat", headers=member)
    assert r.status_code == 200, r.text
    _add("app/web/templates/_app_rail.html", r.text)
    _add("app/web/templates/chat.html", r.text)

    r = client.get("/library", headers=admin)
    assert r.status_code == 200, r.text
    _add("app/web/templates/_app_rail.html", r.text)
    _add("app/web/templates/library.html", r.text)

    # A SECOND /library render, with real item rows (fix round 1, C1 + I2):
    # the first render above is a deliberately EMPTY library (needed for
    # library.empty's "Your library is empty" state) and never reaches the
    # item table at all — no `<thead>`, no stack pills, no filter counts.
    # Appending this render's tree to the same "library.html" bucket lets
    # both states' keys resolve against the one file.
    from app import instance_config

    _seed_library_rows(client, admin, everyone["id"])
    with patch.object(instance_config, "get_stack_auto_membership", return_value=False):
        r = client.get("/library", headers=admin)
        assert r.status_code == 200, r.text
        _add("app/web/templates/library.html", r.text)

    r = client.get("/agents", headers=admin)
    assert r.status_code == 200, r.text
    _add("app/web/templates/agents.html", r.text)

    r = client.get("/chats", headers=admin)
    assert r.status_code == 200, r.text
    _add("app/web/templates/chats.html", r.text)

    r = client.get("/admin/activity", headers=admin)
    assert r.status_code == 200, r.text
    _add("app/web/templates/activity_center.html", r.text)

    slug = _make_package_slug(client, admin)
    r = client.get(f"/catalog/p/{slug}", headers=admin)
    assert r.status_code == 200, r.text
    _add("app/web/templates/catalog_package_detail.html", r.text)

    r = client.get("/marketplace/curated/vocab-test/does-not-exist", headers=admin)
    assert r.status_code == 200, r.text
    _add("app/web/templates/marketplace_plugin_detail.html", r.text)

    trees = {f: [_parse_html(html) for html in htmls] for f, htmls in pages.items()}

    # The three time-of-day greetings (chat.greeting_morning/afternoon/evening):
    # `_time_of_day_greeting` reads the real server clock, so the only way to
    # observe all three deterministically is to patch it per render.
    greeting_trees = {}
    for label in ("Good morning", "Good afternoon", "Good evening"):
        with patch("app.web.router._time_of_day_greeting", return_value=label):
            r = client.get("/chat", headers=member)
            assert r.status_code == 200, r.text
            greeting_trees[label] = [_parse_html(r.text)]

    return SimpleNamespace(trees=trees, greeting_trees=greeting_trees)


def _brand() -> str:
    from app.instance_config import get_instance_brand

    return get_instance_brand()


def _brand_short() -> str:
    """The instance's SHORT brand — what the conversation list calls the
    default agent (its own row is literally named "Default", which answers
    "who am I talking to" with the mechanism)."""
    from app.instance_config import get_instance_brand_short

    return get_instance_brand_short()


def _escape_collapsing_whitespace(literal: str) -> str:
    """`re.escape`, but any run of whitespace in the literal becomes `\\s+`.

    A catalog string is authored as one line; the same text server-rendered
    can wrap across several lines of Jinja source, and `_Node.get_text()`
    preserves that as embedded newlines/indentation. Matching literal
    spaces would fail on nothing but formatting."""
    tokens = re.split(r"(\s+)", literal)
    return "".join(r"\s+" if re.fullmatch(r"\s+", t) else re.escape(t) for t in tokens if t)


def _pattern(text: str) -> re.Pattern:
    """Turn a catalog string into a regex: `{brand}` / `{brand_short}` become
    the real instance brand (known and stable within a test run), every other
    `{var}` becomes a wildcard (its value is runtime data — a session id,
    a first name, a count — that this test has no reason to predict)."""
    brand = _brand()
    parts = re.split(r"(\{[a-z_]+\})", text)
    out = []
    for part in parts:
        m = re.fullmatch(r"\{([a-z_]+)\}", part)
        if not m:
            out.append(_escape_collapsing_whitespace(part))
        elif m.group(1) == "brand":
            out.append(_escape_collapsing_whitespace(brand))
        elif m.group(1) == "brand_short":
            out.append(_escape_collapsing_whitespace(_brand_short()))
        else:
            out.append(r".*?")
    return re.compile("".join(out), re.DOTALL)


def _node_haystack(node: _Node) -> str:
    return node.get_text() + " " + " ".join(node.attrs.values())


def _selector_matches(trees: list[_Node], selector: str, pattern: re.Pattern) -> bool:
    for tree in trees:
        nodes = _select(tree, selector)
        if any(pattern.search(_node_haystack(n)) for n in nodes):
            return True
    return False


# ── The anchored js:true literal check (fix round 1, I1) ──────────────────
#
# A `js: true` key's string exists only inside a <script> block (an .html
# `web.file`) or a standalone .js file. The FIRST version of this check read
# the whole file as one blob of text — which a comment (`// the menu offering
# "Pin" on a row it had just pinned`) or a CSS rule satisfies just as well as
# the real `label: s.pinned ? "Unpin" : "Pin"`. Anchoring means: (a) restrict
# to <script> contents for an .html file — never the surrounding Jinja/HTML;
# (b) inside that, only a genuine JS string literal counts — comments are
# stripped FIRST (by the same tokenizer, so a quote inside a `//` or `/* */`
# comment is consumed as comment text, never mistaken for a string start).

_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)

#: Characters after which a bare `/` starts a REGEX literal rather than a
#: division operator — the standard heuristic (a division only ever follows
#: something a regex cannot: an identifier, number, `)`, `]`). Needed because
#: a naive quote-scanner run over source containing a regex like
#: `/[&<>"\']/g` (marketplace_plugin_detail.html) mistakes the quote INSIDE
#: the character class for the start of a real string and swallows
#: everything up to some much later, unrelated quote — silently deleting
#: real string literals (including the very ones a key needed to match)
#: from the extracted set.
_REGEX_CONTEXT_CHARS = set("([{,;:=!&|?+-*%^~<>")


def _js_string_literals(js_text: str) -> list[str]:
    """Every genuine JS string-literal BODY in `js_text` (quotes stripped) —
    comments and regex literals never contribute one — PLUS, for each
    string, its concatenation with immediately-following `+`-joined strings
    (`'"' + name + '" ...'`), so an interpolated value built by
    concatenation rather than a template literal is still one matchable
    unit. A `${...}` inside a template literal, or the raw `+ expr +` glue
    text of a concatenation, is left verbatim — the catalog's own `.*?`
    wildcard for `{var}` matches through either just fine."""
    n = len(js_text)
    i = 0
    last_significant = ""  # last non-space character emitted, for the regex heuristic
    # tokens: ("str", content) or ("gap", raw_text_between_recognized_tokens)
    tokens: list[tuple[str, str]] = []
    gap_start = 0

    def _flush_gap(end: int) -> None:
        if end > gap_start:
            tokens.append(("gap", js_text[gap_start:end]))

    while i < n:
        c = js_text[i]
        if c == "/" and i + 1 < n and js_text[i + 1] == "/":
            _flush_gap(i)
            j = js_text.find("\n", i)
            i = n if j == -1 else j
            gap_start = i
            continue
        if c == "/" and i + 1 < n and js_text[i + 1] == "*":
            _flush_gap(i)
            j = js_text.find("*/", i + 2)
            i = n if j == -1 else j + 2
            gap_start = i
            continue
        if c in ("'", '"', "`"):
            _flush_gap(i)
            quote = c
            j = i + 1
            buf = []
            while j < n and js_text[j] != quote:
                if js_text[j] == "\\" and j + 1 < n:
                    buf.append(js_text[j + 1])
                    j += 2
                    continue
                buf.append(js_text[j])
                j += 1
            tokens.append(("str", "".join(buf)))
            i = min(j + 1, n)
            gap_start = i
            last_significant = quote
            continue
        if c == "/" and (not last_significant or last_significant in _REGEX_CONTEXT_CHARS):
            j = i + 1
            in_class = False
            ok = False
            while j < n:
                ch = js_text[j]
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == "\n":
                    break
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    ok = True
                    break
                j += 1
            if ok:
                j += 1
                while j < n and js_text[j].isalpha():
                    j += 1
                _flush_gap(i)
                i = j
                gap_start = i
                last_significant = "/"
                continue
            # Not a real regex literal after all (no closing `/` on this
            # line) — fall through and treat `/` as ordinary gap text.
        if not c.isspace():
            last_significant = c
        i += 1
    _flush_gap(n)

    literals: list[str] = []
    #: Only pure `+`-concatenation glue merges two strings into one
    #: matchable unit — anything else (`;`, `{`, another quote character)
    #: means the strings belong to different expressions/statements.
    _GLUE_RE = re.compile(r"^[\s+]*[A-Za-z_$][\w$.]*[\s+]*$|^[\s+]+$")
    for idx, (kind, content) in enumerate(tokens):
        if kind != "str":
            continue
        literals.append(content)
        merged = content
        j = idx + 1
        while (
            j + 1 < len(tokens) and tokens[j][0] == "gap" and tokens[j + 1][0] == "str" and _GLUE_RE.match(tokens[j][1])
        ):
            merged += tokens[j][1] + tokens[j + 1][1]
            literals.append(merged)
            j += 2
    return literals


def _js_source_for(file: str, repo_root: Path) -> list[str]:
    """The JS text to search for `file`: the whole file for a `.js` module,
    or only the concatenated contents of its <script> blocks for an `.html`
    template — the surrounding Jinja/HTML markup is never in scope for a
    `js: true` claim."""
    source_path = repo_root / file
    text = source_path.read_text(encoding="utf-8", errors="replace")
    if file.endswith(".js"):
        return [text]
    return _SCRIPT_BLOCK_RE.findall(text)


def _js_literal_matches(file: str, pattern: re.Pattern) -> bool:
    repo_root = REPO_ROOT
    source_path = repo_root / file
    if not source_path.exists():
        return False
    for block in _js_source_for(file, repo_root):
        for literal in _js_string_literals(block):
            if pattern.search(literal):
                return True
    return False


_GREETING_KEYS = {
    "chat.greeting_morning": "Good morning",
    "chat.greeting_afternoon": "Good afternoon",
    "chat.greeting_evening": "Good evening",
}


def test_every_catalog_key_appears_in_its_rendered_page(rendered, catalog):
    missing = []
    for key, entry in catalog["keys"].items():
        web = entry["web"]
        file = web["file"]
        selector = web.get("selector")
        is_js = web.get("js") is True
        pattern = _pattern(entry["text"])

        if key in _GREETING_KEYS:
            tree = rendered.greeting_trees[_GREETING_KEYS[key]]
            if not _selector_matches(tree, selector, pattern):
                missing.append(f"{key}: selector {selector!r} did not carry {entry['text']!r}")
            continue

        # A key can carry EITHER check, or (dual-source, fix round 1 I2)
        # BOTH — a real Jinja/HTML location and a separate JS fallback
        # literal for the same string, checked independently so either one
        # drifting away from the catalog text fails the guard.
        if is_js:
            if not Path(REPO_ROOT / file).exists():
                missing.append(f"{key}: web.file {file!r} does not exist")
            elif not _js_literal_matches(file, pattern):
                missing.append(f"{key}: {entry['text']!r} not found (as an anchored JS string literal) in {file}")

        if selector is not None:
            if file not in _JINJA_FILES:
                missing.append(f"{key}: web.file {file!r} is not a rendered template this test knows")
            else:
                tree = rendered.trees[file]
                if not _selector_matches(tree, selector, pattern):
                    missing.append(f"{key}: selector {selector!r} did not carry {entry['text']!r} in {file}")

    assert not missing, "vocabulary drift:\n" + "\n".join(missing)


# ── Unit tests for the anchoring mechanism itself (fix round 1, I1) ───────


def test_js_literal_check_ignores_a_comment_only_occurrence(monkeypatch, tmp_path):
    """A quoted word inside a `//` or `/* */` comment must NOT satisfy the
    check — the exact failure mode the un-anchored whole-file grep had
    (chat_row_menu.js's own doc comment mentions `"Pin"` while the real
    label lives three lines later in an actual string literal)."""
    js = tmp_path / "comment_only.js"
    js.write_text(
        '// the menu offering "Pin" on a row it had just pinned\n'
        "/* also mentions 'Pin' here, in a block comment */\n"
        "const label = computeSomethingElse();\n"
    )
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    assert not _js_literal_matches("comment_only.js", _pattern("Pin")), (
        "a comment-only occurrence of the target text must not count as a match"
    )


def test_js_literal_check_matches_inside_a_template_literal_placeholder(monkeypatch, tmp_path):
    """A template-literal occurrence with a `${...}` placeholder must be
    found — the wildcard the catalog compiles for `{var}` matches straight
    through the interpolation syntax."""
    js = tmp_path / "template_literal.js"
    js.write_text("const label = `Hello, ${name}! Welcome back.`;\n")
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    assert _js_literal_matches("template_literal.js", _pattern("Hello, {name}! Welcome back.")), (
        "a real template-literal occurrence with a placeholder must be found"
    )


def test_js_literal_check_scopes_html_to_script_blocks_only(monkeypatch, tmp_path):
    """For an `.html` `web.file`, text outside <script>...</script> (plain
    Jinja/HTML, including its own comments) must never satisfy the check,
    even though `_js_string_literals` alone cannot tell an HTML comment from
    markup — that scoping happens one level up, in `_js_source_for`."""
    html = tmp_path / "page.html"
    html.write_text(
        "<!-- 'Ghost text' lives only in an HTML comment, never in script -->\n"
        "<p>'Ghost text' also just sits here as plain text, not JS</p>\n"
        "<script>const other = 'Something unrelated';</script>\n"
    )
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    assert not _js_literal_matches("page.html", _pattern("Ghost text"))
    assert _js_literal_matches("page.html", _pattern("Something unrelated"))
