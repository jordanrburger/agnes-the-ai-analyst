"""Widget islands (ADR-FE-7): a second Vite input hosted in a Jinja page."""

from __future__ import annotations

import pytest

from app.web import spa

ENTRY = "src/islands/deck-preview/main.tsx"


def test_emits_the_entry_tags_from_the_manifest(monkeypatch) -> None:
    monkeypatch.setattr(spa, "dev_server_from_env", lambda: None)
    monkeypatch.setattr(spa, "brand_tokens_css", lambda: "")
    monkeypatch.setattr(
        spa,
        "read_manifest",
        lambda: {ENTRY: {"file": "assets/deck-preview-abc.js", "css": ["assets/deck-preview-abc.css"]}},
    )
    html = str(spa.island_tags(ENTRY))
    assert '<script type="module" src="/static/spa/assets/deck-preview-abc.js"></script>' in html
    assert '<link rel="stylesheet" href="/static/spa/assets/deck-preview-abc.css">' in html


def test_a_missing_build_emits_nothing(monkeypatch) -> None:
    monkeypatch.setattr(spa, "dev_server_from_env", lambda: None)
    monkeypatch.setattr(spa, "read_manifest", lambda: None)
    assert str(spa.island_tags(ENTRY)) == ""


def test_an_unlisted_entry_is_refused() -> None:
    with pytest.raises(ValueError):
        spa.island_tags("src/main.tsx")


def test_brand_tokens_ride_along_when_an_operator_brand_is_active(monkeypatch) -> None:
    monkeypatch.setattr(spa, "dev_server_from_env", lambda: None)
    monkeypatch.setattr(spa, "brand_tokens_css", lambda: "[data-agnes-spa-portal]{--ds-primary:red}")
    monkeypatch.setattr(spa, "read_manifest", lambda: {ENTRY: {"file": "a.js"}})
    assert "<style data-agnes-island-tokens>" in str(spa.island_tags(ENTRY))


def test_the_global_is_registered() -> None:
    from app.web.router import templates

    assert templates.env.globals["spa_island_tags"] is spa.island_tags


def test_every_island_entry_is_a_vite_input() -> None:
    from pathlib import Path

    config = (Path(__file__).resolve().parents[1] / "web" / "vite.config.ts").read_text()
    for entry in spa.ISLAND_ENTRIES:
        assert f"'{entry}'" in config, f"{entry} is listed in ISLAND_ENTRIES but is not a Vite input"


def test_the_access_page_hosts_the_share_request_review() -> None:
    """Review on a waiting share opens the Requests tab's own review panel in
    place. The page owns the mount and loads the island; its Review links stay
    real links to the request until the island marks the mount ready."""
    from tests.helpers.access_page import access_js, access_template

    tpl = access_template()
    assert 'data-agnes-island="share-request-review"' in tpl
    assert "spa_island_tags('src/islands/share-request-review/main.tsx')" in tpl
    js = access_js()
    assert 'island.dataset.ready !== "1"' in js, "a missing island bundle must leave the link working"
    assert '"agnes:share-request-open"' in js
    assert '"agnes:share-requests-changed"' in js
