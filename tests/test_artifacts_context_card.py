from __future__ import annotations

from pathlib import Path

from tests.test_artifacts_detail_polish import _section, _section_tag
from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    _make_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)


def test_knowledge_map_card_holds_the_map_and_the_list(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Context doc")
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    head = _section_tag(text, "pd-connections-section")
    assert 'data-collapse-key="artifact-connections"' in head
    assert "is-collapsed" not in head
    assert 'id="pd-context-section"' not in text
    body = _section(text, "pd-connections-section")
    assert ">Knowledge map<" in body
    assert 'data-view="map"' in body and 'data-view="list"' in body
    assert 'id="pd-links-panel"' in body
    assert "js/artifact_connections.js" in text
    assert f'data-context-url="/api/artifacts/{pub["id"]}/context"' in body
    assert "vendor/cytoscape.min.js" in body
    assert "No connections yet" in body
    assert "js/artifact_context.js" in text
    assert "css/artifact_context.css" in text


def test_context_assets_use_tokens_only():
    js = Path("app/web/static/js/artifact_context.js").read_text(encoding="utf-8")
    css = Path("app/web/static/css/artifact_context.css").read_text(encoding="utf-8")
    assert "#" not in css
    assert "cdn" not in js.lower()
    assert "DECISION_COLORS" in js and "EDGE_KINDS" in js
    assert "getComputedStyle" in js


def test_context_map_keeps_the_page_scrollable_and_selects_the_current_artifact():
    js = Path("app/web/static/js/artifact_context.js").read_text(encoding="utf-8")
    assert "userZoomingEnabled: false" in js
    assert "evt.ctrlKey || evt.metaKey" in js
    assert "FIT_MAX_ZOOM" in js
    assert "pickCenter()" in js
    assert "MutationObserver" in js


def test_link_changes_refresh_the_context_map():
    links = Path("app/web/static/js/artifact_links.js").read_text(encoding="utf-8")
    context = Path("app/web/static/js/artifact_context.js").read_text(encoding="utf-8")
    assert links.count("artifact-links-changed") == 1
    assert 'addEventListener("artifact-links-changed"' in context
    assert "cy.destroy()" in context


def test_header_copy_link_is_a_split_button_and_links_to_share_replaces_other_links(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Share doc")
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'id="pd-copy-caret"' in text and 'aria-haspopup="menu"' in text
    menu = text.split('id="pd-copy-menu"', 1)[1].split("</ul>", 1)[0]
    for label in ("reader", "review", "presentation", "raw"):
        assert f"Copy {label} link" in menu
    card = _section(text, "pd-links")
    assert "Links to share" in text and "Other links" not in text
    assert card.count("pd-share__row") == 4
    assert "js/artifact_copy_menu.js" in text


def test_copy_menu_escapes_the_clipping_hero_and_picker_filters_after_a_wide_fetch():
    css = Path("app/web/static/css/artifact_context.css").read_text(encoding="utf-8")
    menu = Path("app/web/static/js/artifact_copy_menu.js").read_text(encoding="utf-8")
    links = Path("app/web/static/js/artifact_links.js").read_text(encoding="utf-8")
    assert "position: fixed" in css.split(".pd-split__menu {", 1)[1].split("}", 1)[0]
    assert "getBoundingClientRect" in menu
    assert "limit=25" in links and ".slice(0, 8)" in links


def test_copy_menu_flips_above_when_there_is_no_room_and_focuses_without_scrolling():
    menu = Path("app/web/static/js/artifact_copy_menu.js").read_text(encoding="utf-8")
    assert "window.innerHeight" in menu
    assert "preventScroll: true" in menu


def test_map_panel_rows_link_to_artifacts_and_highlight_their_node():
    js = Path("app/web/static/js/artifact_context.js").read_text(encoding="utf-8")
    assert 'el("a", "pd-context__neighbour-link"' in js
    assert 'label.href = "/artifacts/"' in js
    assert 'toggleClass("hot"' in js and '"focusin"' in js
    assert "Open artifact" in js
    assert "details.open = true" in js


def test_stale_hover_highlight_is_cleared_when_the_panel_rebuilds():
    js = Path("app/web/static/js/artifact_context.js").read_text(encoding="utf-8")
    assert 'cy.nodes().removeClass("hot")' in js
    assert 'removeClass("faded picked lit hot")' in js


def test_pinned_header_copy_link_has_the_same_menu(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Pinned doc")
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    bar = text.split('id="pd-stickybar"', 1)[1].split("</div>\n</div>", 1)[0]
    assert "pd-split__caret" in bar and 'aria-haspopup="menu"' in bar
    for label in ("reader", "review", "presentation", "raw"):
        assert f"Copy {label} link" in bar
    assert 'getElementById("pd-copy-caret")' not in Path("app/web/static/js/artifact_copy_menu.js").read_text(
        encoding="utf-8"
    )


def test_knowledge_map_remembers_the_layout_and_uses_distinct_node_looks():
    js = Path("app/web/static/js/artifact_context.js").read_text(encoding="utf-8")
    assert "agnes.artifact.connections.layout" in js and "rememberLayout(ringsOn)" in js
    assert 'layoutChoice ? layoutChoice === "rings" : nodes.length > 10' in js
    assert '"border-style"' not in js
    assert "--ds-map-draft" in js and "--ds-map-final" in js and "--ds-map-current" in js
    assert 'getElementById("pd-context-legend")' in js


def test_decision_saves_scroll_the_card_into_view_only_when_needed():
    js = Path("app/web/static/js/artifact_decisions.js").read_text(encoding="utf-8")
    assert "keepCardInView" in js and 'block: "start"' in js and "rect.bottom <= window.innerHeight" in js and "topInView" in js
