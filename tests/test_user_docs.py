"""The user documentation shipped in the image (``app/user_docs/``).

Two halves:

* **Content guards** over the real pages — every page parses, links only to
  pages that exist, and never gives directions by screen position. The docs
  live with the code precisely so they change in the same pull request as
  the thing they describe; these are what make "the same pull request"
  enforceable rather than a convention.
* **Behaviour** of the four surfaces (web, REST, CLI, MCP) and of the
  per-instance rules (feature gates, placeholders), against synthetic pages
  so they do not depend on what the content currently says.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from app import documentation
from app.web.page_registry import routes_document
from tests.test_web_guide_skill_sync import ALLOWED_EXTRA_PATHS, _admin_nav_paths
from tests.test_web_nav_user_parity import _user_facing_page_routes

_LINK_RE = re.compile(r"\]\((/[^)\s]*)\)")
#: Directions by position are wrong on some instance: layouts differ (left
#: rail, top bar, customer navigation). Name the page and link its path.
_POSITIONAL_RE = re.compile(
    r"\b(sidebar|side bar|left rail|the rail|top bar|top-bar|navigation bar|nav bar|"
    r"top[- ]right|top[- ]left|bottom[- ]left|bottom[- ]right|left-hand|right-hand)\b",
    re.IGNORECASE,
)


#: Live pages outside the signed-in sweep (`_user_facing_page_routes` only
#: sees `get_current_user` routes). Each needs a reason.
_PUBLIC_PAGES: dict[str, str] = {
    "/privacy": "the /privacy SPA route — deliberately unauthenticated privacy statement",
}


@functools.cache
def _spa_only_pages() -> set[str]:
    manifest = routes_document()
    return {r["path"] for r in manifest["routes"] if r.get("spa") and "{" not in r["path"]}


@functools.cache
def _settings_area_pages() -> set[str]:
    from app.api.server_config_layout import AREAS

    return {f"/admin/server-config/{area['id']}" for area in AREAS}


@functools.cache
def _setting_links() -> set[str]:
    from app.api.server_config_layout import FIELDS, setting_path

    return {setting_path(key) for key in FIELDS}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ── Content guards over the shipped pages ────────────────────────────────


def test_every_shipped_page_parses():
    pages = documentation.all_pages()
    assert len(pages) >= 10, "the initial set is ~16 pages; did app/user_docs/ go missing from the build?"
    slugs = [p.slug for p in pages]
    assert len(slugs) == len(set(slugs))
    assert "getting-started" in slugs, "the index and the chat agent both lead with getting-started"


def test_the_docs_directory_ships_in_the_image():
    """`.dockerignore` excludes `docs/` — which is exactly why these pages
    live under `app/`. Guard against someone "tidying" them into `docs/`
    or ignoring the directory."""
    ignore = Path(".dockerignore").read_text(encoding="utf-8").splitlines()
    assert documentation.DOCS_DIR == Path("app/user_docs").resolve()
    assert not any(line.strip().rstrip("/") in ("app", "app/user_docs") for line in ignore)


@pytest.mark.parametrize("page", documentation.all_pages(), ids=lambda p: p.slug)
def test_in_app_links_point_at_live_pages(page):
    live = (
        _user_facing_page_routes()
        | _spa_only_pages()
        | _admin_nav_paths()
        | _settings_area_pages()
        | set(ALLOWED_EXTRA_PATHS)
        | set(_PUBLIC_PAGES)
    )
    slugs = {p.slug: p for p in documentation.all_pages()}
    for target in _LINK_RE.findall(page.prose()):
        path, _, anchor = target.partition("#")
        path, _, query = path.partition("?")
        path = path.rstrip("/") or "/"
        gated = {k for k in documentation.GATED_PATHS if k.startswith(f"{path}?")}
        for name, value in parse_qsl(query):
            if any(k.startswith(f"{path}?{name}=") for k in gated):
                assert f"{path}?{name}={value}" in gated, f"{page.slug}: {target!r} selects no gated tab"
        if path.startswith("/documentation/"):
            slug = path.removeprefix("/documentation/")
            assert slug in slugs or slug == "api", f"{page.slug}: links to unknown docs page {target!r}"
            if anchor and slug in slugs:
                anchors = {documentation._anchor(h) for h in slugs[slug].headings()}
                assert anchor in anchors, f"{page.slug}: {target!r} — no heading with that anchor"
            continue
        if anchor.startswith("setting-") and path in _settings_area_pages():
            assert f"{path}#{anchor}" in _setting_links(), f"{page.slug}: {target!r} names no setting in that area"
        assert path == "/documentation" or path in live, (
            f"{page.slug}: links to {target!r}, which is not a live page. Link the page "
            "that replaced it (retired browse URLs redirect into /library), or drop the link."
        )


@pytest.mark.parametrize("page", documentation.all_pages(), ids=lambda p: p.slug)
def test_no_directions_by_screen_position(page):
    hits = sorted({m.group(0) for m in _POSITIONAL_RE.finditer(page.prose())})
    assert not hits, (
        f"{page.slug} gives directions by position ({hits}). Navigation differs per "
        "instance — name the page and link its path instead: 'Open [Library](/library)'."
    )


@pytest.mark.parametrize("page", documentation.all_pages(), ids=lambda p: p.slug)
def test_pages_start_below_the_title(page):
    """The title is rendered from front matter; an H1 in the body would
    print it twice (and outrank the page's own heading)."""
    assert not re.search(r"^# ", page.prose(), re.MULTILINE), f"{page.slug}: use ## and ###, not #"


# ── Loader rules, on synthetic pages ─────────────────────────────────────


@pytest.fixture
def docs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(documentation, "DOCS_DIR", tmp_path)
    documentation.all_pages.cache_clear()
    yield tmp_path
    documentation.all_pages.cache_clear()


def _write(d: Path, slug: str, *, body: str = "Hello from {{ brand }}.\n\n## Part one\n\nText.\n", **meta) -> None:
    fm = {"title": slug.title(), "summary": f"About {slug}.", "section": "Getting started", **meta}
    lines = "\n".join(f"{k}: {v}" for k, v in fm.items())
    (d / f"{slug}.md").write_text(f"---\n{lines}\n---\n{body}", encoding="utf-8")


def test_pages_sort_by_section_then_order(docs_dir):
    _write(docs_dir, "b", order=20)
    _write(docs_dir, "a", order=30)
    _write(docs_dir, "admin-one", section="For admins", order=10)
    _write(docs_dir, "c", order=10)
    assert [p.slug for p in documentation.all_pages()] == ["c", "b", "a", "admin-one"]


@pytest.mark.parametrize(
    ("meta", "body", "error"),
    [
        ({"section": "Nowhere"}, "x\n", "unknown section"),
        ({"requires": "not_a_gate"}, "x\n", "unknown 'requires'"),
        ({"audience": "managers"}, "x\n", "'audience'"),
        ({}, "Welcome to {{ company }}\n", "unknown placeholder"),
    ],
)
def test_malformed_pages_fail_loudly(docs_dir, meta, body, error):
    _write(docs_dir, "bad", body=body, **meta)
    with pytest.raises(documentation.DocumentationError, match=error):
        documentation.all_pages()


def test_reserved_slug_is_refused(docs_dir):
    _write(docs_dir, "api")
    with pytest.raises(documentation.DocumentationError, match="reserved"):
        documentation.all_pages()


def test_a_gated_page_follows_its_feature_live(docs_dir, monkeypatch):
    _write(docs_dir, "always")
    _write(docs_dir, "apps", requires="data_apps")
    state = {"on": False}
    monkeypatch.setitem(documentation.FEATURE_GATES, "data_apps", lambda: state["on"])
    assert [p.slug for p in documentation.visible_pages()] == ["always"]
    assert documentation.get_page("apps") is None
    state["on"] = True  # an admin flips the switch — no restart, no cache
    assert documentation.get_page("apps") is not None


def test_an_unreadable_gate_hides_its_page(docs_dir, monkeypatch):
    _write(docs_dir, "apps", requires="data_apps")

    def boom() -> bool:
        raise RuntimeError("config unreadable")

    monkeypatch.setitem(documentation.FEATURE_GATES, "data_apps", boom)
    assert documentation.visible_pages() == []


def test_substitute(docs_dir):
    _write(docs_dir, "p", body="Use {{brand}} at {{ server_url }}.\n\n## Set up {{ brand }}\n")
    page = documentation.get_page("p")
    assert page is not None
    md = documentation.substitute(page.body, brand="Acme AI", server_url="https://ai.example.com")
    assert "Use Acme AI at https://ai.example.com." in md
    assert "## Set up Acme AI" in md


def test_links_to_a_hidden_page_become_text(docs_dir, monkeypatch):
    _write(
        docs_dir,
        "p",
        body="See [Apps](/documentation/apps#setup), [API](/documentation/api) and [P](/documentation/p).\n",
    )
    _write(docs_dir, "apps", requires="data_apps")
    monkeypatch.setitem(documentation.FEATURE_GATES, "data_apps", lambda: False)
    page = documentation.get_page("p")
    assert page is not None
    md = documentation.page_markdown(page, brand="B", server_url="")
    assert md.startswith("See Apps, [API](/documentation/api) and [P](/documentation/p).")


def test_search_finds_the_brand_the_instance_shows(docs_dir):
    _write(docs_dir, "getting-started", title="Getting started with {{ brand }}", body="Welcome to {{ brand }}.\n")
    _write(docs_dir, "other", body="Nothing special.\n")
    results = documentation.search("acme", brand="Acme")
    assert [p.slug for p, _s, _snip in results] == ["getting-started"]
    assert results[0][2] == "Welcome to Acme."
    assert documentation.search("brand", brand="Acme") == []
    # Markdown cleanup runs before substitution: it must not eat the brand's own characters.
    assert documentation.search("acme", brand="Acme_AI")[0][2] == "Welcome to Acme_AI."


def test_api_page_urls_use_the_public_origin(seeded_app, two_pages, monkeypatch):
    """The MCP tools self-call this API on an internal address; the links the
    agent hands the user must be the browser-facing origin."""
    monkeypatch.setenv("AGNES_BASE_URL", "https://analyst.example.com")
    listing = seeded_app["client"].get("/api/documentation", headers=_auth(seeded_app["analyst_token"])).json()
    assert listing["pages"][0]["url"] == "https://analyst.example.com/documentation/getting-started"


def test_links_to_a_switched_off_product_page_become_text(docs_dir, monkeypatch):
    _write(
        docs_dir,
        "p",
        body="Open [Agents](/agents) or the [Library](/library). [Shared](/me/issues?status=open&scope=shared).\n",
    )
    state = {"on": False, "reports": True}
    monkeypatch.setitem(documentation.FEATURE_GATES, "agent_profiles", lambda: state["on"])
    monkeypatch.setitem(documentation.FEATURE_GATES, "issue_participants", lambda: state["on"])
    monkeypatch.setitem(documentation.FEATURE_GATES, "issue_reports", lambda: state["reports"])
    page = documentation.get_page("p")
    assert page is not None
    assert documentation.page_markdown(page, brand="B", server_url="").startswith(
        "Open Agents or the [Library](/library). Shared."
    )
    state["on"] = True
    rendered = documentation.page_markdown(page, brand="B", server_url="")
    assert "[Agents](/agents)" in rendered and "[Shared](/me/issues?status=open&scope=shared)" in rendered
    state["reports"] = False
    assert "[Shared]" not in documentation.page_markdown(page, brand="B", server_url="")


def test_gated_paths_are_live_routes_with_known_gates():
    live = _user_facing_page_routes() | _spa_only_pages()
    for key, gate in documentation.GATED_PATHS.items():
        assert gate in documentation.FEATURE_GATES, f"{key}: unknown gate {gate!r}"
        assert re.split(r"[?#]", key, maxsplit=1)[0] in live, f"{key} is not a live signed-in page"


def test_search_ranks_title_over_body(docs_dir):
    _write(docs_dir, "tokens", title="Tokens", body="How tokens work.\n")
    _write(docs_dir, "other", body="Mentions a token once.\n")
    results = documentation.search("tokens", brand="Agnes")
    assert results[0][0].slug == "tokens"
    assert documentation.search("zzzz-no-match", brand="Agnes") == []


# ── The four surfaces ────────────────────────────────────────────────────


@pytest.fixture
def two_pages(docs_dir, monkeypatch):
    _write(
        docs_dir,
        "getting-started",
        title="Getting started with {{ brand }}",
        body="Open [Library](/library).\n\n## First steps\n\nAsk.\n",
    )
    _write(docs_dir, "apps", requires="data_apps", body="Apps.\n")
    monkeypatch.setitem(documentation.FEATURE_GATES, "data_apps", lambda: False)


def test_web_index_and_page(seeded_app, two_pages):
    client, token = seeded_app["client"], seeded_app["analyst_token"]
    for path in ("/documentation", "/documentation?q=first+steps"):
        index = client.get(path, headers=_auth(token))
        assert index.status_code == 200
        assert 'id="agnes-spa"' in index.text and 'id="agnes-bootstrap"' in index.text

    page = client.get("/documentation/getting-started", headers=_auth(token))
    assert page.status_code == 200
    assert 'id="agnes-spa"' in page.text

    assert client.get("/documentation/apps", headers=_auth(token)).status_code == 404
    assert client.get("/documentation/nope", headers=_auth(token)).status_code == 404


def test_documentation_api_stays_its_own_page(seeded_app, two_pages):
    """`/documentation/{slug}` is registered after `/documentation/api`."""
    resp = seeded_app["client"].get("/documentation/api", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert '"route":"/documentation/api"' in resp.text


@pytest.mark.parametrize("path", ["/documentation", "/documentation/getting-started"])
def test_web_requires_auth(seeded_app, two_pages, path):
    resp = seeded_app["client"].get(path, follow_redirects=False)
    assert resp.status_code in (302, 401, 403)


@pytest.mark.usefixtures("server_rail")
def test_account_menu_links_the_documentation(seeded_app):
    resp = seeded_app["client"].get("/skills", headers=_auth(seeded_app["analyst_token"]))
    assert 'href="/documentation">' in resp.text and "<span>Documentation</span></a>" in resp.text



def test_rest_list_search_and_get(seeded_app, two_pages):
    client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
    listing = client.get("/api/documentation", headers=headers).json()
    assert [p["slug"] for p in listing["pages"]] == ["getting-started"]
    assert listing["pages"][0]["url"].endswith("/documentation/getting-started")
    assert "{{" not in listing["pages"][0]["title"]

    found = client.get("/api/documentation", params={"q": "first steps"}, headers=headers).json()
    assert found["query"] == "first steps" and found["pages"][0]["score"] > 0

    page = client.get("/api/documentation/getting-started", headers=headers).json()
    assert page["headings"] == ["First steps"]
    assert "[Library](/library)" in page["markdown"]

    missing = client.get("/api/documentation/apps", headers=headers)
    assert missing.status_code == 404 and "GET /api/documentation" in missing.json()["detail"]


def test_rest_api_reference(seeded_app, two_pages, monkeypatch):
    client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
    page = client.get("/api/documentation/api-reference", headers=headers)
    assert page.status_code == 200
    body = page.json()
    assert body["slug"] == "api-reference" and body["markdown"].startswith("#") and body["headings"]
    assert "api-reference" not in [p["slug"] for p in client.get("/api/documentation", headers=headers).json()["pages"]]

    monkeypatch.setattr(Path, "read_text", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert client.get("/api/documentation/api-reference", headers=headers).status_code == 404


def test_rest_requires_auth(seeded_app, two_pages):
    assert seeded_app["client"].get("/api/documentation").status_code in (401, 403)


class _Resp:
    def __init__(self, status: int, payload: dict):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload


def test_cli_list_and_show(monkeypatch):
    from cli.commands import docs as docs_cmd
    from tests._cli import CliRunner

    calls = []

    def fake_get(path, params=None):
        calls.append((path, params))
        if path == "/api/documentation":
            return _Resp(200, {"query": None, "count": 1, "pages": [
                {"slug": "getting-started", "title": "Getting started", "section": "Getting started"}
            ]})  # fmt: skip
        if path == "/api/documentation/getting-started":
            return _Resp(
                200,
                {
                    "title": "Getting started",
                    "summary": "S.",
                    "markdown": "Body.",
                    "url": "http://x/documentation/getting-started",
                },
            )
        return _Resp(404, {"detail": "nope"})

    monkeypatch.setattr("cli.client.api_get", fake_get)
    runner = CliRunner()
    as_json = runner.invoke(docs_cmd.docs_app, ["list", "--json"])
    assert as_json.exit_code == 0 and '"source": "server"' in as_json.output

    out = runner.invoke(docs_cmd.docs_app, ["list"])
    assert out.exit_code == 0 and "getting-started" in out.output and "source: server" in out.output

    runner.invoke(docs_cmd.docs_app, ["list", "connect", "tools", "--limit", "5"])
    assert calls[-1] == ("/api/documentation", {"limit": 5, "q": "connect tools"})

    shown = runner.invoke(docs_cmd.docs_app, ["show", "getting-started", "--raw"])
    assert shown.exit_code == 0 and "# Getting started" in shown.output and "Body." in shown.output

    missing = runner.invoke(docs_cmd.docs_app, ["show", "nope"])
    assert missing.exit_code == 1 and "agnes docs list" in missing.output


def test_mcp_tools_are_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert {"documentation_search", "documentation_get"} <= set(FOUNDATION_TOOL_NAMES)


def test_every_shipped_page_fits_in_one_documentation_list_call():
    from app.api.documentation import MAX_LIST_LIMIT

    assert len(documentation.all_pages()) <= MAX_LIST_LIMIT, (
        "the /documentation React index lists pages with one GET /api/documentation call capped at "
        f"{MAX_LIST_LIMIT}; add pagination to the endpoint before shipping more pages"
    )


def test_purchased_access_page_follows_the_wallet_switch():
    pages = {p.slug: p for p in documentation.all_pages()}
    assert pages["purchased-access"].requires == "wallet"


@pytest.mark.parametrize(
    ("voice", "agents", "visible"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
def test_the_voice_calls_gate_needs_the_switch_and_agents(monkeypatch, voice, agents, visible):
    import app.switches

    monkeypatch.setattr(app.switches, "switch_value", lambda name: voice if name == "voice_calls" else None)
    monkeypatch.setattr(documentation, "_gate_agent_profiles", lambda: agents)
    assert documentation.FEATURE_GATES["voice_calls"]() is visible


@pytest.mark.parametrize("on", [True, False])
def test_the_semantic_annotations_page_follows_its_switch(monkeypatch, on):
    import app.switches

    monkeypatch.setattr(
        app.switches, "switch_value", lambda name: on if name == "semantic_annotations" else None
    )
    pages = {p.slug: p for p in documentation.all_pages()}
    assert pages["semantic-annotations"].requires == "semantic_annotations"
    assert documentation.FEATURE_GATES["semantic_annotations"]() is on
    assert ("semantic-annotations" in [p.slug for p in documentation.visible_pages()]) is on
