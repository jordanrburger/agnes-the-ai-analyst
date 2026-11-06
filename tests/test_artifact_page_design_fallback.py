from __future__ import annotations

import pytest

from src.artifacts import page_design
from src.artifacts.errors import DesignSystemInvalid


def _render(ref: str | None, markdown: str = "# T\ntext\n"):
    return page_design.render_page(
        markdown, None, design_systems=object(), store=object(), web_editor=True, fallback_design_ref=ref, media=None
    )


def test_a_stored_design_is_applied_when_the_source_has_no_header(monkeypatch):
    seen: list[str] = []

    def load(ref, systems, store):
        seen.append(ref)
        return page_design.PageDesign(ref=ref, name="n", style='<style id="agnes-design">MARK</style>', fonts={})

    monkeypatch.setattr(page_design, "load_page_design", load)
    assert "MARK" in _render("ds_a@1").html
    assert seen == ["ds_a@1"]
    assert "MARK" not in _render(None).html


def test_a_stored_design_that_cannot_be_loaded_refuses_the_render(monkeypatch):
    def load(ref, systems, store):
        raise DesignSystemInvalid("gone")

    monkeypatch.setattr(page_design, "load_page_design", load)
    with pytest.raises(DesignSystemInvalid):
        _render("ds_a@1")
