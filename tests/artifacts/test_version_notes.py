from __future__ import annotations

import pytest

from src.artifacts.version_notes import authored_by_agnes, edit_note
from src.artifacts.visual_diff import markdown_changes

ONE = [{"old": "3%", "new": "4%", "before": "Revenue is"}]
TWO = ONE + [{"old": "", "new": "tail", "before": "now"}]


@pytest.mark.parametrize(
    ("changes", "formatting", "agnes", "expected"),
    [
        (ONE, 0, True, "Edited with Agnes: 3% → 4%"),
        (ONE, 0, False, "Edited: 3% → 4%"),
        (TWO, 0, False, "Edited: 2 changes"),
        (TWO, 1, True, "Edited with Agnes: 3 changes"),
        ([], 1, False, "Edited: 1 formatting change"),
        ([], 0, True, "Edited with Agnes"),
    ],
)
def test_the_note_names_what_changed_and_who_made_it(changes, formatting, agnes, expected):
    assert edit_note(changes, formatting, agnes=agnes) == expected


@pytest.mark.parametrize(
    ("revisions", "expected"),
    [
        ([{"revision": 1, "turn_id": "t"}, {"revision": 2, "chat_session_id": "s"}], True),
        ([{"revision": 1, "turn_id": "t"}, {"revision": 2}], False),
        ([{"revision": 1, "turn_id": "t"}, {"revision": 2, "restored_from": 1}], True),
        ([{"revision": 0}], False),
    ],
)
def test_a_copy_is_agnes_only_when_every_revision_came_from_a_chat_turn(revisions, expected):
    assert authored_by_agnes(revisions) is expected


@pytest.mark.parametrize(
    ("before", "after", "text", "formatting"),
    [
        ("Hello world now", "Hello **world** now", 0, 1),
        ("# Title\n\nRevenue is 3%", "# Title\n\nRevenue is 4%", 1, 0),
        ("Revenue is 3%", "Revenue is 3% and rising", 1, 0),
        ("same", "same", 0, 0),
    ],
)
def test_markdown_formatting_only_changes_are_counted_apart_from_text(before, after, text, formatting):
    found = markdown_changes(before, after)
    assert (len(found["text"]), found["formatting"]) == (text, formatting)
