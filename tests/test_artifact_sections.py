from __future__ import annotations

import pytest

from src.artifacts import sections as S
from src.artifacts.errors import ArtifactError

PLAIN = {"math": False}


def _ids(text: str, base: list[dict] | None = None, forced: dict[int, str] | None = None, revision: int = 1):
    parsed = S.parse(text, PLAIN)
    ids = S.reconcile(parsed, base or [], forced or {}, "ap_page", revision)
    return parsed, ids, S.rows_of(parsed, ids)


def _by_heading(rows: list[dict], heading: str) -> list[dict]:
    return [row for row in rows if row["heading"] == heading]


def test_parse_follows_the_renderer_not_a_line_scanner():
    text = "intro\n# A\nx\n#\ny\n<div>\n# fake\n</div>\n\nSetext\n======\nz\n```\n# code\n```\n"
    found = S.parse(text, PLAIN)
    assert [(s.level, s.heading) for s in found] == [(0, ""), (1, "A"), (1, ""), (1, "Setext")]
    assert found[1].end == found[2].start
    assert text[found[3].start : found[3].heading_end] == "Setext\n======\n"
    assert found[-1].end == len(text)


def test_bom_and_crlf_offsets_are_code_points_of_the_exact_source():
    text = "﻿# Hidden\r\n\r\n# B\r\nz\r\n## C\r\nc"
    found = S.parse(text, PLAIN)
    assert [s.heading for s in found] == ["", "B", "C"]
    assert text[found[1].start : found[1].end] == "# B\r\nz\r\n## C\r\nc"
    assert found[2].parent == 1


def test_sizes_are_bytes_and_hashes_cover_the_exact_utf8_slice():
    import hashlib

    text = "# Čau\nžluťoučký\n"
    only = S.parse(text, PLAIN)[0]
    assert only.size == len(text.encode("utf-8")) != len(text)
    assert only.sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_html_and_non_utf8_sources_have_no_sections_and_a_big_page_is_too_many(monkeypatch):
    assert S.outline_of(b"<h1>x</h1>", None, PLAIN).status == S.NO_SOURCE
    assert S.outline_of(b"# ok\xff", S.MARKDOWN, PLAIN).status == S.NO_SOURCE
    monkeypatch.setattr(S, "max_sections", lambda: 2)
    over = S.outline_of(b"# a\n# b\n# c\n", S.MARKDOWN, PLAIN)
    assert (over.status, over.section_count, over.sections) == (S.TOO_MANY, 3, ())


def test_a_heading_plain_text_comes_from_its_inline_tokens():
    found = S.parse("## **Revenue**\nx\n## `cost` &amp; *margin*\n## [Plan](https://x.test)  2\n", PLAIN)
    assert [section.plain for section in found] == ["Revenue", "cost & margin", "Plan 2"]
    assert found[0].heading == "**Revenue**"
    assert S.rows_of(found, ["a", "b", "c"])[0]["plain"] == "Revenue"


def test_replacing_a_section_keeps_every_other_byte_and_adds_the_missing_line_ending():
    text = "﻿\r\n# A\r\nold\r\n## A1\r\nkid\r\n# B\r\nkeep\r\n# C\r\nlast"
    parsed, _, rows = _ids(text)
    index = next(i for i, row in enumerate(rows) if row["heading"] == "A")
    spliced, check = S.splice(text, rows, index, "# A2\r\nnew\r\n## A1\r\nkid2", PLAIN)
    assert spliced == "﻿\r\n# A2\r\nnew\r\n## A1\r\nkid2\r\n# B\r\nkeep\r\n# C\r\nlast"
    assert [s.heading for s in check] == [s.heading for s in parsed[:index]] + ["A2", "A1", "B", "C"]
    last = next(i for i, row in enumerate(rows) if row["heading"] == "C")
    assert S.splice(text, rows, last, "# C\r\nend", PLAIN)[0].endswith("# B\r\nkeep\r\n# C\r\nend")


@pytest.mark.parametrize(
    "replacement",
    [
        "# A\n```\nnever closed\n",
        "## A\nwrong level\n",
        "# A\nx\n# Extra\ny\n",
        "no heading\n",
        "# A\nx\n<div>\n",
    ],
)
def test_a_replacement_that_would_change_the_neighbours_is_refused(replacement):
    text = "# A\nold\n# B\nkeep\n"
    _, _, rows = _ids(text)
    with pytest.raises(ArtifactError) as raised:
        S.splice(text, rows, 0, replacement, PLAIN)
    assert raised.value.code == "section_boundary_broken"


def test_the_intro_is_replaced_without_a_heading():
    text = "intro\n# A\nx\n"
    _, _, rows = _ids(text)
    assert S.splice(text, rows, 0, "new intro", PLAIN)[0] == "new intro\n# A\nx\n"
    with pytest.raises(ArtifactError):
        S.splice(text, rows, 0, "# heading\n", PLAIN)


def test_a_renamed_section_gets_a_new_id_for_a_new_heading_with_the_old_name():
    first = _ids("# A\none\n")[1]
    renamed_rows = _ids("# B\none\n", [], {0: first[0]}, revision=2)[2]
    again = _ids("# B\none\n# A\ntwo\n", renamed_rows, {}, revision=3)[1]
    assert again[0] == first[0]
    assert again[1] != first[0]
    assert len(set(again)) == 2


def test_deleting_and_recreating_a_section_gives_it_a_new_id():
    original = _ids("# A\none\n# B\ntwo\n")[2]
    without = _ids("# B\ntwo\n", original, revision=2)[2]
    recreated = _ids("# A\none\n# B\ntwo\n", without, revision=3)[2]
    assert _by_heading(recreated, "A")[0]["id"] != _by_heading(original, "A")[0]["id"]
    assert _by_heading(recreated, "B")[0]["id"] == _by_heading(original, "B")[0]["id"]


def test_swapped_duplicate_headings_follow_their_content_never_their_position():
    original = _ids("# X\nred\n# X\nblue\n")[2]
    swapped = _ids("# X\nblue\n# X\nred\n", original, revision=2)[2]
    assert swapped[0]["id"] == original[1]["id"]
    assert swapped[1]["id"] == original[0]["id"]


def test_a_whole_page_rename_keeps_the_id_through_the_content_hash():
    original = _ids("# A\nbody text\n")[2]
    renamed = _ids("# B\nbody text\n", original, revision=2)[2]
    assert renamed[0]["id"] == original[0]["id"]


def test_an_empty_section_is_never_matched_by_its_empty_content():
    original = _ids("# A\n")[2]
    other = _ids("# B\n", original, revision=2)[2]
    assert other[0]["id"] != original[0]["id"]


def test_a_same_parent_reorder_keeps_both_ids_and_ids_are_unique_in_a_revision():
    original = _ids("# P\n## A\na\n## B\nb\n")[2]
    reordered = _ids("# P\n## B\nb\n## A\na\n", original, revision=2)[2]
    for heading in ("P", "A", "B"):
        assert _by_heading(reordered, heading)[0]["id"] == _by_heading(original, heading)[0]["id"]
    assert len({row["id"] for row in reordered}) == len(reordered)


def test_identical_children_under_moved_parents_are_matched_by_their_parent_not_by_text():
    original = _ids("# A\n## X\nsame\n# B\n## X\nsame\n")[2]
    moved = _ids("# B\n## X\nsame\n# A\n## X\nsame\n", original, revision=2)[2]
    old_x = [row for row in original if row["heading"] == "X"]
    new_x = [row for row in moved if row["heading"] == "X"]
    parent_of = {row["id"]: row["parent_id"] for row in moved}
    assert parent_of[new_x[0]["id"]] == _by_heading(moved, "B")[0]["id"]
    assert new_x[0]["id"] == old_x[1]["id"] and new_x[1]["id"] == old_x[0]["id"]


def test_look_alike_successors_get_no_guessed_identity():
    original = _ids("# Alpha\n## Notes\nx\n# Beta\n## Notes\nx\n")[2]
    after = _ids("# Beta\n## Notes\nx\n## Notes\nx\n", original, revision=2)[2]
    old_ids = {row["id"] for row in original if row["heading"] == "Notes"}
    assert not old_ids & {row["id"] for row in after if row["heading"] == "Notes"}
    assert len({row["id"] for row in after}) == len(after)


def test_a_page_over_the_cap_is_refused_before_any_section_record_is_built(monkeypatch):
    monkeypatch.setattr(S, "max_sections", lambda: 10)

    def never(*args, **kwargs):
        raise AssertionError("sections were built for a page over the cap")

    monkeypatch.setattr(S, "build", never)
    over = S.outline_of(("# A\n" * 5000).encode(), S.MARKDOWN, PLAIN)
    assert (over.status, over.section_count) == (S.TOO_MANY, 5000)


def test_nested_headings_get_their_boundaries_and_parents_in_one_pass():
    text = "# a\n## b\n### c\n## d\n# e\n"
    found = S.parse(text, PLAIN)
    assert [(s.heading, s.parent, s.end) for s in found] == [
        ("a", None, text.index("# e")),
        ("b", 0, text.index("## d")),
        ("c", 1, text.index("## d")),
        ("d", 0, text.index("# e")),
        ("e", None, len(text)),
    ]


def test_a_changed_intro_keeps_the_child_ids_and_a_changed_child_changes_the_parent_hash():
    original = _ids("# P\nintro\n## C\nkid\n")[2]
    edited_intro = _ids("# P\nintro changed\n## C\nkid\n", original, revision=2)[2]
    assert _by_heading(edited_intro, "C")[0]["id"] == _by_heading(original, "C")[0]["id"]
    assert _by_heading(edited_intro, "C")[0]["sha256"] == _by_heading(original, "C")[0]["sha256"]
    assert _by_heading(edited_intro, "P")[0]["sha256"] != _by_heading(original, "P")[0]["sha256"]
    edited_child = _ids("# P\nintro\n## C\nkid changed\n", original, revision=2)[2]
    assert _by_heading(edited_child, "P")[0]["id"] == _by_heading(original, "P")[0]["id"]
    assert _by_heading(edited_child, "P")[0]["sha256"] != _by_heading(original, "P")[0]["sha256"]


def test_an_omitted_field_and_its_literal_placeholder_are_different_operations():
    from src.artifacts import section_edit as module

    make = lambda value: module.SectionEditor._token("a", "p", "s", "k", "# A\n", "h", {"summary": value})
    OMITTED = module.OMITTED
    assert make(OMITTED) != make("<omitted>")
    assert make(OMITTED) != make(None)
