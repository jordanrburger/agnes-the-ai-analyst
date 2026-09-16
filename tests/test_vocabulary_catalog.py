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


def _parse_compound(compound: str):
    """One non-whitespace selector segment -> a predicate over `_Node`."""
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


def _make_unagented_session(app, *, user_email: str) -> str:
    """A chat session with no `agent_id`, so chats.html's Agent column falls
    back to the "Default agent" label (app/web/router.py:11163)."""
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


def _escape_collapsing_whitespace(literal: str) -> str:
    """`re.escape`, but any run of whitespace in the literal becomes `\\s+`.

    A catalog string is authored as one line; the same text server-rendered
    can wrap across several lines of Jinja source, and `_Node.get_text()`
    preserves that as embedded newlines/indentation. Matching literal
    spaces would fail on nothing but formatting."""
    tokens = re.split(r"(\s+)", literal)
    return "".join(r"\s+" if re.fullmatch(r"\s+", t) else re.escape(t) for t in tokens if t)


def _pattern(text: str) -> re.Pattern:
    """Turn a catalog string into a regex: `{brand}` becomes the real
    instance brand (known and stable within a test run), every other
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


def _literal_matches(file_text: str, pattern: re.Pattern) -> bool:
    return pattern.search(file_text) is not None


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
        pattern = _pattern(entry["text"])

        if key in _GREETING_KEYS:
            tree = rendered.greeting_trees[_GREETING_KEYS[key]]
            if not _selector_matches(tree, selector, pattern):
                missing.append(f"{key}: selector {selector!r} did not carry {entry['text']!r}")
            continue

        if selector is None:
            # Documented js:true exception: the string only exists in source
            # (a standalone .js file, or an inline <script> in an .html file).
            source_path = REPO_ROOT / file
            if not source_path.exists():
                missing.append(f"{key}: web.file {file!r} does not exist")
                continue
            text = source_path.read_text(encoding="utf-8", errors="replace")
            if not _literal_matches(text, pattern):
                missing.append(f"{key}: {entry['text']!r} not found (literally) in {file}")
            continue

        if file not in _JINJA_FILES:
            missing.append(f"{key}: web.file {file!r} is not a rendered template this test knows")
            continue

        tree = rendered.trees[file]
        if not _selector_matches(tree, selector, pattern):
            missing.append(f"{key}: selector {selector!r} did not carry {entry['text']!r} in {file}")

    assert not missing, "vocabulary drift:\n" + "\n".join(missing)
