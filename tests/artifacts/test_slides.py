"""``author_slide_count`` — the server-side twin of slide-model.js rule 1."""

from __future__ import annotations

import pytest

from src.artifacts.slides import author_slide_count


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ('<section class="slide">a</section><section class="slide">b</section>', 2),
        ("<div data-slide>a</div><div data-slide>b</div><div data-slide>c</div>", 3),
        # Marks at any depth count, like the reader's rule 1.
        (
            '<main><div class="deck"><section class="slide title">a</section><section class="slide">b</section></div></main>',
            2,
        ),
    ],
)
def test_explicit_marks_are_an_author_deck(html, expected):
    assert author_slide_count(html) == expected


@pytest.mark.parametrize(
    "html",
    [
        "<h2>One</h2><p>x</p><h2>Two</h2><p>y</p>",  # headings: Agnes splits it
        "<p>a</p><hr><p>b</p>",  # <hr> runs: Agnes splits it
        '<section class="slide">only one</section>',  # one mark is not a deck
        # A carousel nested in a real slide: the reader falls through, so do we.
        '<section class="slide"><div class="slide">x</div></section><section class="slide">y</section>',
        '<div class="slideshow">a</div><div class="slides">b</div>',  # class token, not substring
        '<script>"<div class=slide></div><div class=slide></div>"</script>',  # never rendered
    ],
)
def test_everything_else_is_not_an_author_deck(html):
    assert author_slide_count(html) is None


@pytest.mark.parametrize(
    "html",
    [
        '<ul><li class="slide">A<li class="slide">B</ul>',  # omitted </li>
        '<ul><li class="slide"><p>A<li class="slide"><p>B</ul>',  # ... with an open <p> inside
        '<p class="slide">A<p class="slide">B',  # omitted </p>
    ],
)
def test_omitted_end_tags_are_siblings_as_in_a_browser(html):
    assert author_slide_count(html) == 2


def test_marks_in_head_are_not_slides():
    html = "<!doctype html><html><head><meta data-slide><meta data-slide></head><body><p>Report</p></body></html>"
    assert author_slide_count(html) is None


@pytest.mark.parametrize("inner", ["ul", "ol", "menu"])
def test_nested_lists_stay_nested(inner):
    html = f'<ul><li class="slide">A<{inner}><li class="slide">inner</{inner}></li><li class="slide">B</ul>'
    assert author_slide_count(html) is None


def test_void_and_unclosed_tags_do_not_confuse_nesting():
    html = '<section class="slide"><img src="x"><br><p>a</section><section class="slide"><p>b</section>'
    assert author_slide_count(html) == 2
