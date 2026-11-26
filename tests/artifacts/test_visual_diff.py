"""Block-level text comparison behind the side-by-side preview highlight."""

from __future__ import annotations

import pytest

from src.artifacts.visual_diff import MAX_KEY_CHARS, block_texts, changed_keys, changed_words, removed_words

BASE = """
<html><head><style>p { color: red }</style><script>var x = "<p>no</p>";</script></head>
<body>
<h1>Quarterly report</h1>
<p>Revenue grew   by
 ten percent.</p>
<ul><li>North</li><li>South</li></ul>
<table><tr><th>Region</th><th>Sales</th></tr><tr><td>North</td><td>100</td></tr></table>
<template><p>hidden</p></template>
</body></html>
"""


def test_block_texts_normalizes_and_skips_script_style_template():
    blocks = block_texts(BASE)
    assert blocks[:2] == ["Quarterly report", "Revenue grew by ten percent."]
    assert "hidden" not in blocks
    assert "no" not in blocks
    assert not any("color" in b for b in blocks)


def test_block_texts_removes_zero_width_and_skips_empty():
    assert block_texts("<p>a\u200bb</p><p>   </p><li></li>") == ["ab"]


def test_identical_documents_have_no_changes():
    assert changed_keys(BASE, BASE) == []


def test_added_paragraph_is_changed_on_the_new_side_only():
    new = BASE.replace("</ul>", "</ul><p>A brand new finding.</p>")
    assert changed_keys(new, BASE) == ["A brand new finding."]
    assert changed_keys(BASE, new) == []


def test_removed_paragraph_is_changed_on_the_old_side():
    new = BASE.replace("<p>Revenue grew   by\n ten percent.</p>", "")
    assert changed_keys(BASE, new) == ["Revenue grew by ten percent."]
    assert changed_keys(new, BASE) == []


def test_changed_list_item():
    new = BASE.replace("<li>South</li>", "<li>South-East</li>")
    assert changed_keys(new, BASE) == ["South-East"]
    assert changed_keys(BASE, new) == ["South"]


def test_changed_table_cell():
    new = BASE.replace("<td>100</td>", "<td>120</td>")
    assert changed_keys(new, BASE) == ["120"]


def test_changed_text_in_a_card_box():
    old = '<div class="kpi"><div><b>42 days</b> Median cycle</div><div><b>31</b> Deals</div></div>'
    new = old.replace("42 days", "39 days")
    assert block_texts(new) == ["39 days Median cycle", "31 Deals"]
    assert changed_keys(new, old) == ["39 days Median cycle"]


def test_box_with_blocks_inside_is_not_its_own_block():
    assert block_texts("<div><p>One</p><section><h2>Two</h2></section></div>") == ["One", "Two"]


def test_keys_are_truncated():
    long = "x" * 1000
    keys = changed_keys(f"<p>{long}</p>", "")
    assert keys == ["x" * MAX_KEY_CHARS]


def test_garbage_input_never_raises():
    assert changed_keys("<p><li><td>unclosed", "<<<>>></p></p>") == ["unclosed"]


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        (
            "<p>Revenue grew ten percent</p>",
            "<p>Revenue fell sharply ten percent</p>",
            {"Revenue grew ten percent": [{"old": "fell sharply", "new": "grew", "before": "Revenue"}]},
        ),
        (
            "<p>kept</p><p>tail</p>",
            "<p>kept</p><p>gone block</p><p>tail</p>",
            {"tail": [{"old": "gone block", "new": "", "before": ""}]},
        ),
        (
            "<p>a</p><p>b</p>",
            "<p>a</p><p>b</p><p>cut at end</p>",
            {"b": [{"old": "cut at end", "new": "", "before": ""}]},
        ),
        (
            "<p>Revenue grew ten percent and more.</p>",
            "<p>Revenue grew ten percent</p>",
            {
                "Revenue grew ten percent and more.": [
                    {"old": "", "new": "and more.", "before": "Revenue grew ten percent"}
                ]
            },
        ),
        (
            "<p>Hello there world</p>",
            "<p>Hello there</p>",
            {"Hello there world": [{"old": "", "new": "world", "before": "Hello there"}]},
        ),
        (
            "<p>Brand new block</p><p>Revenue is 4% now</p>",
            "<p>Revenue is 3% now</p>",
            {"Revenue is 4% now": [{"old": "3%", "new": "4%", "before": "Revenue is"}]},
        ),
        ("<p>same</p>", "<p>same</p>", {}),
        (
            "<p>same " + "n" * 2100 + "</p>",
            "<p>same " + "o" * 2100 + "</p>",
            {("same " + "n" * 2100)[:MAX_KEY_CHARS]: [{"old": "same " + "o" * 1995, "new": "", "before": ""}]},
        ),
    ],
    ids=[
        "replaced-words",
        "deleted-block",
        "deleted-at-end",
        "trailing-words-in-a-block",
        "trailing-word-after-anchor",
        "new-block-before-an-edited-one",
        "unchanged",
        "oversize-block-falls-back-whole",
    ],
)
def test_removed_words_follow_the_diff_opcodes(new, old, expected):
    assert removed_words(new, old) == expected


def test_changed_number_in_a_sentence_marks_only_that_word():
    new = BASE.replace("by\n ten percent", "by\n twelve percent")
    assert changed_words(new, BASE) == {"Revenue grew by twelve percent.": [[16, 22]]}
    assert changed_words(BASE, new) == {"Revenue grew by ten percent.": [[16, 19]]}


def test_rewritten_block_has_no_word_marks():
    new = BASE.replace("<li>South</li>", "<li>Entirely different wording here</li>")
    assert changed_words(new, BASE) == {}


def test_a_block_around_one_block_with_the_same_text_counts_once():
    assert block_texts("<blockquote><p>Escalate</p></blockquote>") == ["Escalate"]
    old = "<table><tr><td><div>42 days</div></td></tr></table><ul><li><p>Ship it</p></li></ul>"
    new = old.replace("42 days", "39 days")
    assert block_texts(new) == ["39 days", "Ship it"]
    assert changed_keys(new, old) == ["39 days"]
