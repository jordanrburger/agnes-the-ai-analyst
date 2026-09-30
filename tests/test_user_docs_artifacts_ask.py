"""The SHIPPED user guide (``app/user_docs/artifacts.md``, served at
``/documentation``) describes the ONE artifact conversation in the chat that
Ask Agnes and Discuss in Agnes both open (#2983), and the docked pane's
Pick and Region selections in the same terms the pane uses — the four
Select modes, what a chip shows, that a chart pick carries the chart's
series/label/value and bound data while the numbers come from the server,
that nothing is staged without the reader's own click or drag — and
carries the authoring note on ``data-agnes-query`` / ``Agnes.bind``.
Wording pins, so the guide and the feature move together. Chart pictures
are out of scope: the guide must not promise them."""

from __future__ import annotations

from pathlib import Path

GUIDE = Path(__file__).resolve().parents[1] / "app" / "user_docs" / "artifacts.md"


def _ask_section() -> str:
    text = GUIDE.read_text(encoding="utf-8")
    start = text.index("## Asking {{ brand }} about an artifact")
    end = text.index("## Best practices", start)
    return text[start:end]


def _flat(section: str) -> str:
    return " ".join(section.split())


def test_the_guide_names_the_four_select_modes_and_what_each_stages():
    section = _ask_section()
    assert "**Select** starts at **Text**" in section
    assert "Choose **Off**" in section
    assert "**Pick** stages what you click" in section
    assert "**Region** stages what you drag a box around" in section
    assert "one bar" in section and "Chart.js or ECharts" in section


def test_the_guide_says_what_a_chip_shows_and_where_the_numbers_come_from():
    flat = _flat(_ask_section())
    assert "**What a chip shows**" in flat
    assert "**Show all**" in flat
    assert "the chart's series and value when you picked one" in flat
    assert "the name of each data query the element is bound to" in flat
    assert (
        "A chart pick carries the chart's series, label and value and its bound data — not a picture of the chart"
        in flat
    )
    assert "always the artifact's current version's data, read on the server" in flat
    # Round-2 decision: an older version's page shows the CURRENT version's live data, and the guide says so.
    assert (
        "When you are looking at an older version, {{ brand }} is told that those numbers belong to the current version"
        in flat
    )
    assert "answers figures printed in that version from the document text" in flat


def test_the_guide_promises_no_chart_picture():
    flat = _flat(_ask_section()).lower()
    for promise in ("thumbnail", "chart image", "sent as a picture", "sees a chart image"):
        assert promise not in flat, promise


def test_the_guide_promises_nothing_is_staged_without_the_readers_own_gesture():
    flat = _flat(_ask_section())
    assert "Nothing is staged unless you are clicking or dragging yourself" in flat
    assert "cannot stage or swap a chip for you" in flat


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


CHATS = GUIDE.parent / "chats.md"


def test_the_guide_describes_one_conversation_in_the_chat():
    flat = _flat(_ask_section())
    assert "Each artifact has **one conversation** per reader in [New chat](/chat)" in flat
    assert "document docked beside the conversation" in flat
    assert "your latest conversation about this artifact, or a new one" in flat
    # Discuss lands in the same conversation when Ask is on; unbound otherwise.
    assert "lands in the same conversation whenever Ask {{ brand }} is turned on" in flat
    assert "where it is not, it opens a regular chat with the artifact already in hand" in flat


def test_the_guide_states_the_conversation_rules():
    flat = _flat(_ask_section())
    assert "**Every write asks.**" in flat and "no *Allow for session* here" in flat
    assert "the conversation is **closed**" in flat and "**Start a new conversation**" in flat
    assert "the pinned agent changes" in flat
    assert "**New conversation** next to the *Discussing:* line" in flat
    assert "**Show beside chat**" in flat and "any artifact you can read" in flat


def test_the_separate_companion_page_is_only_mentioned_as_legacy():
    section = _ask_section()
    flat = _flat(section)
    # "Open in full chat" survives only in the paragraph about older conversations.
    legacy = flat[flat.index("**Older Ask {{ brand }} conversations.**") :]
    assert flat.count("Open in full chat") == legacy.count("Open in full chat") == 1
    assert "the document on one side, a conversation about it on the other" not in flat
    assert "The page brings back your latest conversation" not in flat


def test_the_chats_guide_points_at_the_one_conversation():
    flat = _flat(CHATS.read_text(encoding="utf-8"))
    bullet = flat[flat.index("- **Discussing an artifact.**") : flat.index("- **Choosing an agent.**")]
    assert "open its one conversation here, with the document docked beside it" in bullet
    assert "**Show beside chat**" in bullet and "**New conversation**" in bullet
    assert "Every write in it asks for your approval" in bullet
