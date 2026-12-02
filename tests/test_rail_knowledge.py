from __future__ import annotations

import pytest

from tests._page_refusal import closed_guard, page_bootstrap


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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
        (
            "memory_named",
            "/memory",
            "sel=x&entity=memory_domain&bogus=1",
            "/knowledge/memory?sel=x&entity=memory_domain",
        ),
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
    headers = _auth(seeded_app["admin_token"])
    assert closed_guard(seeded_app["client"], "/knowledge/definitions", headers=headers) == "knowledge"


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


@pytest.mark.parametrize("on", [True, False])
def test_page_load_bootstrap_carries_brain_pages_capability(seeded_app, monkeypatch, on):
    monkeypatch.setattr("app.web.router.brain_pages_enabled", lambda: on)
    nav = page_bootstrap(seeded_app["client"], "/library", headers=_auth(seeded_app["admin_token"]))["nav"]
    assert nav["can"]["brain_pages"] is on
