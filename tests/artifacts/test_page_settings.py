from __future__ import annotations

from pathlib import Path

import pytest

from src.artifacts import page_settings
from src.artifacts.builder import build_from_markdown, page_settings_of, render_markdown

ROOT = Path(__file__).resolve().parents[2]
BODY = "# Title\n\nSome words.\n"


def _header(agnes: str) -> str:
    return f"---\nagnes:\n{agnes}---\n\n{BODY}"


@pytest.mark.parametrize(
    "markdown",
    [
        _header("  font:\n    heading: comic\n    body: 7\n  width: huge\n"),
        _header("  font: serif\n  width: [wide]\n"),
        _header("  font:\n    heading: Serif\n  width: WIDE\n"),
        "---\nagnes: &a\n  width: wide\n---\n\n" + BODY,
        "---\nx: &a wide\nagnes:\n  width: *a\n---\n\n" + BODY,
        "---\nagnes:\n  width: wide\n  pad: " + "x" * 5000 + "\n---\n\n" + BODY,
        BODY,
    ],
)
def test_unknown_values_and_aliases_read_as_the_defaults(markdown):
    assert page_settings_of(markdown) == page_settings.PageSettings()


def test_known_values_keep_unknown_keys_out_of_the_way():
    found = page_settings_of(_header("  font:\n    heading: serif\n    size: 9\n  width: full\n  mode: slides\n"))
    assert found == page_settings.PageSettings(heading="serif", body="default", width="full")


def test_a_font_choice_bakes_the_font_files_into_the_page():
    html = render_markdown(_header("  font:\n    body: serif\n"), None, web_editor=True).html
    assert "/_static/fonts" not in html
    assert html.count("@font-face") == 6
    assert html.count("data:font/woff2;base64,") == 6
    assert "unicode-range:U+0100-02BA" in html and "font-weight:400 700" in html
    assert "font-style:italic" in html
    assert '--agnes-body-font:"Source Serif 4"' in html


def test_default_is_inter_and_wide_changes_the_measure():
    html = render_markdown(_header("  width: wide\n"), None, web_editor=True).html
    assert "font-family:'Inter'" in html and "Source Serif" not in html
    assert "main{max-width:72rem}" in html


def test_switch_off_renders_exactly_the_old_page():
    for markdown in (BODY, _header("  font:\n    heading: serif\n  width: wide\n")):
        off = render_markdown(markdown, None, web_editor=False)
        assert off.html == build_from_markdown(markdown).html
        assert "agnes-page" not in off.html


def test_publish_builds_with_the_one_render_function(monkeypatch):
    from app import switches
    from src.artifacts.service import ArtifactsService

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "artifact_web_editor" else real(name))
    markdown = _header("  font:\n    heading: sans\n  width: full\n")
    built, _, _ = ArtifactsService._build({"markdown": markdown}, None)
    assert built.html == render_markdown(markdown, None, web_editor=True).html


def test_the_editor_carries_a_byte_copy_of_the_typography_and_the_fonts_ship_their_licence():
    server = ROOT / "src" / "artifacts" / "typography.json"
    assert (
        server.read_bytes() == (ROOT / "web" / "src" / "features" / "artifact-editor" / "typography.json").read_bytes()
    )
    for family in page_settings.typography()["families"].values():
        folder = ROOT / "app" / "web" / "static" / "artifacts" / "fonts" / family["directory"]
        assert (folder / "OFL.txt").is_file()
        assert all((folder / face["file"]).is_file() for face in family["faces"])
