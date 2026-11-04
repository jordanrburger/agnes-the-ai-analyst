"""`instance.logo_mark_svg` renders at two sites on /chat (the hero and the
rail's collapsed strip). A mark whose fill is `url(#grad)` resolved to the
gradient inside the HIDDEN copy and painted nothing (browse QA walk,
2026-09-24). Each render site now scopes the ids it emits."""

from __future__ import annotations

import re

import pytest

MARK = (
    '<svg viewBox="0 0 28 28"><defs><linearGradient id="g"><stop offset="0"/></linearGradient>'
    "<filter id='soft'/></defs>"
    '<rect fill="url(#g)" filter="url( \'#soft\' )" width="28" height="28"/><use href="#g"/></svg>'
)


def test_ids_and_references_are_suffixed_together():
    from app.web.route_helpers import svg_scope

    out = str(svg_scope(MARK, "hero"))
    assert 'id="g--hero"' in out and "id='soft--hero'" in out
    assert 'fill="url(#g--hero)"' in out
    assert "url( '#soft--hero' )" in out
    assert 'href="#g--hero"' in out
    # Nothing is left pointing at an unscoped id.
    assert not re.search(r"#g[\"')]", out) and "#soft'" not in out


def test_svg_without_ids_is_untouched():
    from app.web.route_helpers import svg_scope

    plain = '<svg><rect fill="#333"/></svg>'
    assert str(svg_scope(plain, "x")) == plain
    assert str(svg_scope("", "x")) == ""


def test_unreferenced_ids_keep_their_name():
    from app.web.route_helpers import svg_scope

    out = str(svg_scope('<svg id="root"><g id="g"/><rect fill="url(#g)"/></svg>', "x"))
    assert 'id="root"' in out and 'id="g--x"' in out


@pytest.mark.usefixtures("server_rail")
def test_chat_page_renders_each_copy_with_its_own_ids(seeded_app, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("AGNES_INSTANCE_LOGO_SVG", '<svg viewBox="0 0 100 30"><text>Logo</text></svg>')
    monkeypatch.setenv("AGNES_INSTANCE_LOGO_MARK_SVG", MARK)
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
    seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)
    html = seeded_app["client"].get("/chat", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}).text
    ids = re.findall(r'id="(g--[a-z-]+)"', html)
    assert ids, "the mark did not render"
    assert len(ids) == len(set(ids)), f"duplicate gradient ids on one page: {ids}"
    assert 'fill="url(#g)"' not in html
