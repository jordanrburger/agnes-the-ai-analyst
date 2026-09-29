"""The SHIPPED user guide (``app/user_docs/artifacts.md``, served at
``/documentation``) describes the companion page's Pick and Region
selections (Ask Agnes phase 3) in the same terms the page uses — the four
Select modes, what a chip shows, that a chart image reaches the model as a
picture while the numbers come from the server, that nothing is staged
without the reader's own click or drag, that an image may be dropped as
too large — and carries the authoring note on ``data-agnes-query`` /
``Agnes.bind``. Wording pins, so the guide and the feature move together."""

from __future__ import annotations

from pathlib import Path

GUIDE = Path(__file__).resolve().parents[1] / "app" / "user_docs" / "artifacts.md"


def _ask_section() -> str:
    text = GUIDE.read_text(encoding="utf-8")
    start = text.index("## Asking {{ brand }} about an artifact")
    end = text.index("## Best practices", start)
    return text[start:end]


def test_the_guide_names_the_four_select_modes_and_what_each_stages():
    section = _ask_section()
    assert "**Select** starts at **Text**" in section
    assert "Choose **Off**" in section
    assert "**Pick** stages what you click" in section
    assert "**Region** stages what you drag a box around" in section
    assert "one bar" in section and "Chart.js or ECharts" in section


def test_the_guide_says_what_a_chip_shows_and_how_an_image_reaches_the_model():
    section = _ask_section()
    assert "**What a chip shows**" in section
    assert "**Show all**" in section
    assert "name of each\n  data query" in section or "name of each data query" in section
    assert "thumbnail of every chart" in section
    assert "sees a chart image as a picture" in section
    flat = " ".join(section.split())
    assert "always the artifact's current version's data, read on the server, never the picture" in flat
    # Round-2 decision: an older version's page shows the CURRENT version's live data, and the guide says so.
    assert (
        "When you are looking at an older version, {{ brand }} is told that those numbers belong to the current version"
        in flat
    )
    assert "answers figures printed in that version from the document text" in flat
    assert "too large to send" in section and "unavailable" in section
    flat = " ".join(section.split())
    assert "A chart drawn as an SVG (d3 and the like) is not sent as a picture" in flat
    assert (
        "did not fit into the same delivery as an earlier file you attached reaches {{ brand }} with the next question"
        in flat
    )
    assert "a chart too large to send at all is dropped and reported as unavailable" in flat


def test_the_guide_promises_nothing_is_staged_without_the_readers_own_gesture():
    section = _ask_section()
    assert "Nothing\n  is staged unless you are clicking or dragging yourself" in section or (
        "Nothing is staged unless you are clicking or dragging yourself" in section
    )
    assert "cannot stage or swap a chip for you" in section


def test_the_guide_tells_authors_how_to_bind_charts_to_their_data():
    text = GUIDE.read_text(encoding="utf-8")
    note = text[text.index("**For authors: binding charts to their data.**") :]
    note = note[: note.index("## Following and presenting")]
    assert 'data-agnes-query="<query name>"' in note
    assert 'data-agnes-key="<row key>"' in note
    assert "Agnes.bind(element, name, key)" in note
    # Brand placeholder, never the literal product name in prose.
    assert "{{ brand }}" in note


def test_the_ask_section_uses_the_brand_placeholder_only():
    section = _ask_section()
    prose = section.replace("Agnes.bind(", "")  # the JS identifier is not prose
    assert "Agnes" not in prose
