from __future__ import annotations

import pytest

from src.artifacts.version_notes import authored_by_agnes, edit_note
from src.artifacts.visual_diff import markdown_changes, removed_words

ONE = [{"old": "3%", "new": "4%", "before": "Revenue is"}]
TWO = ONE + [{"old": "", "new": "tail", "before": "now"}]


@pytest.mark.parametrize(
    ("changes", "formatting", "agnes", "expected"),
    [
        (ONE, 0, True, "Edited with Agnes: changed “3%” to “4%”"),
        (ONE, 0, False, "Edited: changed “3%” to “4%”"),
        ([{"old": "EMEA grew 9%", "new": "EMEA grew 11%"}], 0, True, "Edited with Agnes: changed “9%” to “11%”"),
        ([{"old": "", "new": "Thanks all.", "before": "now"}], 0, False, "Edited: added “Thanks all.”"),
        ([{"old": "Draft.", "new": ""}], 0, False, "Edited: removed “Draft.”"),
        (TWO, 0, False, "Edited: changed “3%” to “4%”; added “tail”"),
        (TWO, 1, True, "Edited with Agnes: changed “3%” to “4%”; added “tail”; and 1 more"),
        (
            [{"old": f"v{i}", "new": f"w{i}"} for i in range(5)],
            0,
            False,
            "Edited: changed “v0” to “w0”; changed “v1” to “w1”; changed “v2” to “w2”; and 2 more",
        ),
        ([{"old": "$2.3M,", "new": "$2.5M,"}], 0, False, "Edited: changed “$2.3M” to “$2.5M”"),
        ([{"old": "$0.4M.", "new": "$0.6M."}], 0, True, "Edited with Agnes: changed “$0.4M” to “$0.6M”"),
        ([{"old": "", "new": "Go team."}], 0, False, "Edited: added “Go team.”"),
        ([{"old": "", "new": ""}] * 2, 0, False, "Edited: 2 changes"),
        ([{"old": "", "new": ""}] * 5, 0, True, "Edited with Agnes: 5 changes"),
        ([{"old": "", "new": ""}, {"old": "8%", "new": "9%"}], 0, False, "Edited: changed “8%” to “9%”; and 1 more"),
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
        ([{"revision": 1, "turn_id": "t"}, {"revision": 2, "receipt": {"undid": 1}}], True),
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


def test_one_edited_sentence_reads_as_one_change_of_whole_words():
    before = "<p>We now sell in Germany and the Nordics.</p><p>Next steps follow.</p>"
    after = "<p>We now sell in the Baltics.</p><p>Next steps follow.</p>"
    changes = [c for items in removed_words(after, before, merged=True).values() for c in items]
    assert len(changes) == 1
    assert edit_note(changes, 0, agnes=False) == "Edited: changed “Germany and the Nordics” to “the Baltics”"


def test_the_word_diff_for_the_page_keeps_every_changed_run_apart():
    before = "<p>We now sell in Germany and the Nordics.</p>"
    after = "<p>We now sell in the Baltics.</p>"
    changes = [c for items in removed_words(after, before).values() for c in items]
    assert len(changes) == 2


def test_listed_changes_drop_the_punctuation_both_sides_share():
    from src.artifacts.visual_diff import change_items

    assert change_items([{"old": "$2.3M,", "new": "$2.5M,", "before": "APAC"}])[0] == {
        "old": "$2.3M",
        "new": "$2.5M",
        "before": "APAC",
    }
