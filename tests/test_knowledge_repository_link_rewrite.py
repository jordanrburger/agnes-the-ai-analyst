from __future__ import annotations

import pytest

from src.knowledge_repository.shared import LinkRewriter

NOTE = "knowledge-base/projects/agnes/plan.md"
VISIBLE = "knowledge-base/projects/agnes/design.md"
HIDDEN = "knowledge-base/people/sam.md"


class _Live:
    def prime(self, paths: list[str]) -> None:
        pass

    def normal(self, path: str) -> bool:
        return path in (NOTE, VISIBLE)


def _rewriter() -> LinkRewriter:
    return LinkRewriter(NOTE, [NOTE, VISIBLE, HIDDEN], _Live())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[[knowledge-base/people/sam|Sam N]]", "Sam N"),
        ("[[people/sam]]", "sam"),
        ("![[assets/secret.png]]", "secret.png"),
        ("[[people/foo[1]|Foo]]", "Foo"),
        ("[[a\\|b]]", "b"),
        ("[[people/Sam.MD|people/sam]]", "Sam"),
        ("[x [y] z](../../people/sam.md)", "x [y] z"),
        ("[z](../../people/sam)", "z"),
        ("![alt](../../people/x.png)", "alt"),
        ("[](../../people/sam.md)", "sam"),
        ('[d](../../people/sam.md "t")', "d"),
        ("[d](<../../people/sam.md>)", "d"),
        ("[d](%2E%2E/%2E%2E/people/sam.md)", "d"),
        ("[d](../../people/a]b.md)", "d"),
        ("[d](obsidian://open?file=people/sam)", "d"),
        ("[ref]: ../../people/sam.md", "[ref]: sam"),
        ("see knowledge-base/people/sam.md ok", "see sam ok"),
        ("[ok](http://a) and [z](../../people/sam)", "[ok](http://a) and z"),
        ("[[knowledge-base/projects/agnes/design|D]]", "[[knowledge-base/projects/agnes/design|D]]"),
        ("[d](design.md)", "[d](design.md)"),
        ("[d](https://x.io/a/b.md)", "[d](https://x.io/a/b.md)"),
    ],
)
def test_a_link_the_reader_cannot_see_shows_its_text_and_others_stay(text, expected):
    assert _rewriter().line(text) == expected


@pytest.mark.parametrize(
    ("chunk", "expected"),
    [("x [[people/sa", "x "), ("m|Sam]] and more", " and more")],
)
def test_a_link_cut_at_a_chunk_edge_leaves_no_fragment(chunk, expected):
    assert _rewriter().chunk(chunk) == expected


def test_frontmatter_keeps_names_and_drops_paths():
    rewriter = _rewriter()
    note = '---\nparticipants:\n  - "[[people/sam|Sam N]]"\nrelated: knowledge-base/people/sam\n---\n# Body\n'
    assert rewriter.note(note) == '---\nparticipants:\n  - "Sam N"\nrelated: sam\n---\n# Body\n'
    value = {"participants": ["[[people/sam|Sam N]]"], "related": "knowledge-base/people/sam", "n": 3}
    assert rewriter.value(value) == {"participants": ["Sam N"], "related": "sam", "n": 3}
