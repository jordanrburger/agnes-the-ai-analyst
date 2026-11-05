from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.usefixtures("server_rail")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _rail(html: str) -> str:
    return html.split('<nav class="rail', 1)[1].split("</nav>", 1)[0]


def _row(rail: str, row_id: str) -> str | None:
    m = re.search(rf'<a\b[^>]*id="{row_id}"[^>]*>.*?</a>', rail, re.DOTALL)
    return m.group(0) if m else None


def _is_on(row: str) -> bool:
    m = re.search(r'class="([^"]*)"', row)
    assert m
    return "on" in m.group(1).split()


def _rail_at(seeded_app, path: str) -> str:
    r = seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]), follow_redirects=True)
    assert r.status_code == 200, (path, r.status_code)
    return _rail(r.text)


@pytest.fixture
def _set(monkeypatch):
    def apply(knowledge: bool, named: bool) -> None:
        monkeypatch.setattr("app.web.router.get_knowledge_enabled", lambda: knowledge)
        monkeypatch.setattr("app.web.spa.get_knowledge_enabled", lambda: knowledge)
        monkeypatch.setattr("app.web.router.company_decisions_available", lambda: True)
        monkeypatch.setattr("app.web.spa.company_decisions_available", lambda: True)
        if named:
            monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")
        else:
            monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)

    return apply


@pytest.mark.parametrize("named", [False, True])
def test_knowledge_row_replaces_library_and_decisions(seeded_app, _set, named):
    _set(True, named)
    rail = _rail_at(seeded_app, "/library")
    assert _row(rail, "nav-knowledge") is not None
    assert _row(rail, "nav-decisions") is None
    assert _row(rail, "nav-artefacts") is None
    assert _row(rail, "nav-memory") is None


@pytest.mark.parametrize("named", [False, True])
def test_knowledge_row_is_absent_when_off(seeded_app, _set, named):
    _set(False, named)
    rail = _rail_at(seeded_app, "/library")
    assert _row(rail, "nav-knowledge") is None
    assert _row(rail, "nav-decisions") is not None
    assert (_row(rail, "nav-memory") is not None) is named


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize(
    "path",
    ["/knowledge/definitions", "/knowledge/decisions", "/knowledge/memory"],
)
def test_knowledge_row_lights_for_its_pages(seeded_app, _set, named, path):
    _set(True, named)
    r = seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]), follow_redirects=True)
    assert r.status_code == 200, path
    rail = _rail(r.text)
    assert _is_on(_row(rail, "nav-knowledge"))
    assert _row(rail, "nav-artefacts") is None
    data = _row(rail, "nav-data-packages")
    assert data is None or not _is_on(data)


def test_library_lights_knowledge(seeded_app, _set):
    _set(True, False)
    rail = _rail_at(seeded_app, "/library")
    assert _is_on(_row(rail, "nav-knowledge"))


def test_palette_points_decisions_at_the_knowledge_tab(seeded_app, _set):
    _set(True, False)
    html = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"])).text
    assert "/knowledge/decisions" in html
    assert "/knowledge'" in html or '"/knowledge"' in html


def _request(path: str, query: str = ""):
    from starlette.requests import Request

    return Request({"type": "http", "method": "GET", "path": path, "query_string": query.encode(), "headers": []})


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize(
    ("key", "path", "query", "target"),
    [
        ("memory_named", "/memory", "", "/knowledge/memory"),
        ("memory_named", "/memory", "q=abc", "/knowledge/memory?q=abc"),
        ("semantic_layer_tabs", "/semantic-layer", "", "/knowledge/definitions"),
        ("memory_named", "/memory", "sel=x", "/knowledge/memory?sel=x"),
        ("memory_named", "/memory", "sel=x&entity=memory_domain&bogus=1", "/knowledge/memory?sel=x&entity=memory_domain"),
        ("decisions_into_knowledge", "/decisions", "q=abc", "/knowledge/decisions?q=abc"),
        ("decisions_into_knowledge", "/decisions", "q=abc&from_chat=c1", "/knowledge/decisions?q=abc&from_chat=c1"),
        ("semantic_layer_tabs", "/semantic-layer", "q=abc&from_chat=c1", "/knowledge/definitions?q=abc&from_chat=c1"),
        ("library_named", "/library", "section=memory_domain&q=a&sel=y", "/knowledge/memory?q=a&sel=y"),
    ],
)
def test_old_index_links_open_knowledge_tabs(monkeypatch, named, key, path, query, target):
    monkeypatch.setattr("app.web.spa.get_knowledge_enabled", lambda: True)
    monkeypatch.setattr("app.web.spa.company_decisions_available", lambda: True)
    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: named)
    from app.web.spa import REDIRECTS

    assert REDIRECTS[key](_request(path, query), None) == target


@pytest.mark.parametrize("query", ["tab=all_glossary", "legacy=1"])
def test_tabbed_definitions_stay(monkeypatch, query):
    monkeypatch.setattr("app.web.spa.get_knowledge_enabled", lambda: True)
    from app.web.spa import REDIRECTS

    target = REDIRECTS["semantic_layer_tabs"](_request("/semantic-layer", query), None)
    assert target is None or not target.startswith("/knowledge")


def test_decisions_index_stays_when_decisions_are_unavailable(monkeypatch):
    monkeypatch.setattr("app.web.spa.get_knowledge_enabled", lambda: True)
    monkeypatch.setattr("app.web.spa.company_decisions_available", lambda: False)
    from app.web.spa import REDIRECTS

    assert REDIRECTS["decisions_into_knowledge"](_request("/decisions"), None) is None


@pytest.mark.parametrize("key", ["memory_named", "semantic_layer_tabs", "decisions_into_knowledge"])
def test_redirects_are_inert_when_off(monkeypatch, key):
    monkeypatch.setattr("app.web.spa.get_knowledge_enabled", lambda: False)
    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: True)
    from app.web.spa import REDIRECTS

    assert REDIRECTS[key](_request("/x"), None) is None


def test_knowledge_is_not_reachable_when_off(seeded_app, _set):
    _set(False, False)
    r = seeded_app["client"].get(
        "/knowledge/definitions", headers=_auth(seeded_app["admin_token"]), follow_redirects=False
    )
    assert r.status_code == 404


@pytest.mark.parametrize(
    ("knowledge", "path", "full"),
    [
        (True, "/semantic-layer/{slug}", True),
        (True, "/semantic-layer/{slug}/{_splat}", True),
        (True, "/semantic-layer/new", False),
        (False, "/semantic-layer/{slug}", False),
    ],
)
def test_semantic_model_pages_go_full_width_beside_the_knowledge_sidebar(monkeypatch, knowledge, path, full):
    from app.web import spa

    monkeypatch.setattr("app.web.spa.get_knowledge_enabled", lambda: knowledge)
    assert spa.full_width_under_knowledge(path) is full
