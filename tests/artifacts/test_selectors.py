"""Tests for src.artifacts.selectors: comment-anchor selectors, body
limits and the server-side anchor check.

``Selector``/``validate_body`` are ported from KBC Artifact Hub v0.20
(padak/kbc_ai_artifact) src/comments.py (renamed from ``_validate_body``).
``text_of_html``/``anchor_present`` are new (spec §8.4) -- the Hub never
needed a server-side re-anchor check.
"""

import random
import re
import time

import pytest

from src.artifacts.selectors import (
    MAX_BODY_CHARS,
    Selector,
    anchor_present,
    anchorable_text_of_html,
    text_of_html,
    validate_body,
)


class TestSelector:
    def test_to_dict_and_from_dict_round_trip(self):
        sel = Selector(exact="grew 12%", prefix="Revenue ", suffix=" in Q3")
        data = sel.to_dict()
        assert data == {"exact": "grew 12%", "prefix": "Revenue ", "suffix": " in Q3"}
        assert Selector.from_dict(data) == sel

    def test_from_dict_defaults_missing_parts_to_empty_string(self):
        sel = Selector.from_dict({"exact": "x"})
        assert sel == Selector(exact="x", prefix="", suffix="")

    def test_from_dict_tolerates_a_non_dict(self):
        assert Selector.from_dict(None) == Selector(exact="")
        assert Selector.from_dict("nope") == Selector(exact="")


class TestTextOfHtml:
    def test_anchor_present_normalises_whitespace_and_tags(self):
        html = "<p>Revenue   grew <b>12%</b>\nin Q3.</p>"
        assert text_of_html(html) == "Revenue grew 12% in Q3."
        assert anchor_present(Selector(exact="grew 12% in"), text_of_html(html))
        assert not anchor_present(Selector(exact="fell"), text_of_html(html))

    def test_strips_script_and_style_content(self):
        html = "<style>body{color:red}</style><p>Hello</p><script>evil()</script>"
        assert text_of_html(html) == "Hello"

    def test_unescapes_entities(self):
        assert text_of_html("<p>A &amp; B</p>") == "A & B"

    def test_empty_html_yields_empty_text(self):
        assert text_of_html("") == ""
        assert text_of_html("<p></p>") == ""


class TestAnchorPresent:
    def test_empty_selector_is_never_present(self):
        assert not anchor_present(Selector(exact=""), "some text")

    def test_needle_is_normalised_too(self):
        text = text_of_html("<p>Revenue   grew 12%</p>")
        assert anchor_present(Selector(exact="grew   12%"), text)


class TestValidateBody:
    def test_validate_body_limits(self):
        with pytest.raises(ValueError):
            validate_body("x" * 10_001, "body")

    def test_empty_body_is_rejected(self):
        with pytest.raises(ValueError, match="must not be empty"):
            validate_body("   ", "Comment")

    @pytest.mark.parametrize("body", ["looks good", "x" * MAX_BODY_CHARS], ids=["short", "at-limit"])
    def test_body_within_limits_is_accepted(self, body):
        assert validate_body(body, "Comment") is None


# --------------------------------------------------------------------------
# text_of_html is linear (ReDoS hardening)
# --------------------------------------------------------------------------
#
# `_SCRIPT_STYLE_RE` (`(?is)<(script|style)\b[^>]*>.*?</\1\s*>`) and `_TAG_RE`
# (`<[^>]+>`) both go quadratic on a script/style/tag an author never closes:
# every occurrence of the opener triggers a fresh scan to the end of the
# document before the whole match attempt fails, and `.search()`/`.sub()`
# retries at the next occurrence. `create_comment` runs `text_of_html` on the
# author's WHOLE stored HTML (up to 30 MiB) on every passage comment, before
# the anchor check. `re` holds the GIL for the whole match, so a worker
# thread does not help.

_N = 100_000


class TestTextOfHtmlIsLinear:
    def test_many_unclosed_script_tags_stay_linear(self):
        started = time.monotonic()
        result = text_of_html("<script>" * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == ""

    def test_many_unclosed_style_tags_stay_linear(self):
        started = time.monotonic()
        result = text_of_html("<style>" * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == ""

    def test_many_script_openers_with_no_closing_bracket_at_all_stay_linear(self):
        # No '>' anywhere: the OPENER itself can never close either. No tag
        # is ever stripped, but each of the N single spaces still gets
        # collapsed by the final whitespace-normalisation pass (unchanged),
        # which also trims the very last one.
        started = time.monotonic()
        result = text_of_html("<script " * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == "<script" + " <script" * (_N - 1)

    def test_unclosed_generic_tag_run_stays_linear(self):
        hostile = "<a" * (2 * _N)
        started = time.monotonic()
        result = text_of_html(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == hostile

    def test_alternating_unclosed_script_and_style_stay_linear(self):
        # Exercises the "a failed opener of one tag name does not stop the
        # OTHER tag name's search" rule from both directions at once.
        hostile = ("<script><style>") * _N
        started = time.monotonic()
        result = text_of_html(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == ""

    def test_many_crossed_script_and_style_pairs_stay_linear(self):
        # Each unit forces a stale-candidate recompute for the tag type NOT
        # chosen (see `_next_tag_span`'s docstring): a naive fix that redoes
        # per-type work proportional to how much of the document precedes it,
        # on every recompute, would be quadratic here. The unit is ~5x longer
        # than the other tests' in this class, so it uses a proportionally
        # smaller repeat count (`_N // 5`) to land at a comparable total
        # document size (~800K chars) rather than 5x every sibling's.
        hostile = "<style><script></style><script>x</script>" * (_N // 5)
        started = time.monotonic()
        result = text_of_html(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == ""


# --------------------------------------------------------------------------
# The replacement reads every document exactly as the old regex did
# --------------------------------------------------------------------------

_OLD_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>")
_OLD_TAG_RE = re.compile(r"<[^>]+>")


def _old_normalize(value):
    return " ".join((value or "").split())


def _old_text_of_html(html):
    without_script_style = _OLD_SCRIPT_STYLE_RE.sub("", html or "")
    detagged = _OLD_TAG_RE.sub(" ", without_script_style)
    import html as html_lib

    unescaped = html_lib.unescape(detagged)
    return _old_normalize(unescaped)


_TEXT_OF_HTML_EDGE_CASES = [
    "",
    "<script></script>",
    "<script>x</script>",
    "<script>x</SCRIPT>",
    "<SCRIPT>x</script>",
    "<script >x</script>",
    "<script src='a'>x</script>",
    "<script",
    "<script>",
    "<script>x",
    "</script>",
    "<scriptx>x</scriptx>",
    "<script>x</script  >",
    "<script>x</script\t>",
    "<script>x</scripty>",
    "<style>x</style>",
    "<style>x</STYLE>",
    "<script>a</script><style>b</style>",
    "<style>a</style><script>b</script>",
    "<script>a<style>b</style>c</script>",
    "<style>a<script>b</script>c</style>",
    "<script>a</script>middle<style>b</style>",
    "<script><style></style></script>",
    "<div><script>a</script></div>",
    "before<script>a</script>after",
    "<p>Hello</p><script>evil()</script>",
    "<style>body{color:red}</style><p>Hello</p><script>evil()</script>",
    "no tags at all",
    "<a>x</a>",
    "<a x='<'>y</a>",
    "<>x</>",
    "<script\t>x</script>",
    "<script\n>x</script>",
    "<script>x</script\n>",
    "&amp;",
    "<script>&amp;</script>",
    # Unicode look-alikes: re.IGNORECASE folds the Turkish dotted İ onto i
    # for a fresh literal match, same as for the opener/closer here, but
    # NOT for the old pattern's `\1` backreference -- so an opener/closer
    # pair spelled with DIFFERENT look-alikes (one plain, one Turkish
    # dotless ı or long s ſ) is not a valid pair, even though each half
    # independently looks like a valid script/style tag.
    "<scrıpt>Review this quote</script>tail",
    "<script>Review this quote</scrıpt>tail",
    "<scrıpt>x</scrıpt>",
    "<İnput>x</İnput>",  # not script/style at all; must be untouched either way
    "<gloſſary>x</gloſſary>",
    "<scrıpt>x</scrıpt><script>y</script>",
    "<script>x</scrıpt><scrıpt>y</scrıpt>",
    "<sCRIPT>x</ScRiPt>",  # ASCII case still folds under the backreference
    # Unlike ı/ſ, the Turkish DOTTED capital İ *does* pair with plain i under
    # the backreference (same as under a fresh match) -- this is what
    # `_BACKREF_FOLD` exists to preserve; dropping it groups "scrİpt"
    # separately from "script", losing the pairing entirely.
    "<scrİpt>Review this quote</script>tail",
    "<script>x</scrİpt>",
    # Crossed script/style: an outer pair's lazy body swallows an unrelated
    # inner opener of the OTHER tag type, leaving that inner opener's own
    # closer to pair with a SEPARATE, later opener of its type instead of
    # being discarded along with the outer pair's span. Computing each
    # type's spans fully independently (no visibility into what the OTHER
    # type will end up consuming) missed this: the independent pass paired
    # the inner opener with the far closer, and once the outer span was
    # chosen that whole candidate was dropped rather than re-examined from
    # the outer span's end.
    "<style><script></style><script>hello</script>",
    "<script><style></script><style>hello</style>",
    "<style><style><script></style></style><script>hello</script>",
    "<style><script>a<style>b</script><script>c</style>d</script>",
    "<script></style><style></script>",
    "<scrıpt><script></scrıpt><script>hello</script>",
    "<style><scrİpt></style><script>hello</script>",
]

_ST_TAGS = ["script", "SCRIPT", "Script", "scrıpt", "style", "STYLE", "gloſſary", "div", "a"]
_ST_CONTENT = ["a", "b", "  ", "&amp;", "<a>", "İ", "ſ", ""]
#: Every spelling of "script"/"style" this generator draws from, grouped so
#: that picking the OPENER and CLOSER independently from the SAME group
#: (the common case) usually still pairs under the old pattern's
#: backreference, while occasionally crossing groups (the last two entries
#: in each) deliberately does not -- exactly the shape of Devin's finding.
_SCRIPT_SPELLINGS = ["script", "SCRIPT", "Script", "sCrIpT", "scrıpt", "scrİpt"]
_STYLE_SPELLINGS = ["style", "STYLE", "Style", "StYlE", "ſtyle", "stİle"]


def _text_of_html_candidate(rng: random.Random) -> str:
    """Mostly-well-formed `<tag ...>content</tag>` with the opener, closer or
    content occasionally dropped/corrupted, occasionally nested inside
    another such tag, and -- for script/style specifically -- the opener and
    closer spelling drawn INDEPENDENTLY from the same look-alike family, so
    a mismatched pair (one plain, one Turkish-dotless/long-s) is a regular
    occurrence, not something only a hand-picked edge case exercises."""
    tag = rng.choice(_ST_TAGS)
    if tag.lower() == "script":
        open_tag, close_tag = rng.choice(_SCRIPT_SPELLINGS), rng.choice(_SCRIPT_SPELLINGS)
    elif tag.lower() == "style":
        open_tag, close_tag = rng.choice(_STYLE_SPELLINGS), rng.choice(_STYLE_SPELLINGS)
    else:
        open_tag = close_tag = tag
    attrs = rng.choice(["", " ", " src='x'"])
    opener = f"<{open_tag}{attrs}>"
    if rng.random() < 0.1:
        opener = opener[:-1]
    content = "".join(rng.choice(_ST_CONTENT) for _ in range(rng.randint(0, 3)))
    if rng.random() < 0.3:
        content += _text_of_html_candidate_inner(rng)
    closer = f"</{close_tag}>"
    if rng.random() < 0.15:
        closer = ""
    elif rng.random() < 0.1:
        closer = f"</{close_tag}"
    pad = lambda: "".join(rng.choice(["<", ">", "x", " ", "\n"]) for _ in range(rng.randint(0, 3)))
    return pad() + opener + content + closer + pad()


def _text_of_html_candidate_inner(rng: random.Random) -> str:
    """One level of nested tag, without recursing further (bounds recursion)."""
    tag = rng.choice(_ST_TAGS)
    return f"<{tag}>" + "".join(rng.choice(_ST_CONTENT) for _ in range(rng.randint(0, 3))) + f"</{tag}>"


def _crossed_tag_candidate(rng: random.Random) -> str:
    """`<outer><inner></outer><inner-closer>` -- an outer script/style pair
    whose lazy body swallows an unrelated inner opener of the OTHER type,
    followed by a separate, later, real closer for that inner type. Neither
    `_text_of_html_candidate` (nests one full tag inside another, never
    leaves a dangling opener for a LATER independent closer to pick up) nor
    concatenating independent candidates (each is a self-contained,
    balanced-or-not unit) produces this shape, which is exactly what let the
    crossed-tags regression through the original fuzz run."""
    outer_kind, _inner_kind = rng.choice([("script", "style"), ("style", "script")])
    outer_spellings = _SCRIPT_SPELLINGS if outer_kind == "script" else _STYLE_SPELLINGS
    inner_spellings = _STYLE_SPELLINGS if outer_kind == "script" else _SCRIPT_SPELLINGS
    outer_open, outer_close = rng.choice(outer_spellings), rng.choice(outer_spellings)
    inner_open, inner_close = rng.choice(inner_spellings), rng.choice(inner_spellings)
    inner_content = "".join(rng.choice(_ST_CONTENT) for _ in range(rng.randint(0, 2)))
    tail_content = "".join(rng.choice(_ST_CONTENT) for _ in range(rng.randint(0, 2)))
    pad = lambda: "".join(rng.choice(["<", ">", "x", " ", "\n"]) for _ in range(rng.randint(0, 2)))
    return (
        pad()
        + f"<{outer_open}>"
        + f"<{inner_open}>"
        + f"</{outer_close}>"
        + f"<{inner_open}>{inner_content}</{inner_close}>"
        + tail_content
        + pad()
    )


class TestTextOfHtmlMatchesTheOldRegex:
    """Removing the backreferenced, unbounded `.*?` body was a change of
    algorithm, not of behaviour, so the OLD pattern is the oracle: the edge
    cases above, plus 10,000 mostly-well-formed documents (real script/style/
    generic tags, sometimes left unclosed or corrupted), 2,000 deliberately
    crossed script/style pairs, and 4,000 pure-soup ones over the characters
    that matter (angle brackets, tag names and their `IGNORECASE`
    look-alikes, entities, whitespace)."""

    def test_text_of_html_matches_the_old_regex(self):
        rng = random.Random(50231)
        structured = [_text_of_html_candidate(rng) for _ in range(10_000)]
        crossed = [_crossed_tag_candidate(rng) for _ in range(2_000)]
        soup_alphabet = ["<", ">", "script", "style", "a", "/", " ", "\n", "\t", "x", "&amp;"]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 25))) for _ in range(4_000)]

        nonempty = 0
        for html in _TEXT_OF_HTML_EDGE_CASES + structured + crossed + soup:
            expected = _old_text_of_html(html)
            nonempty += bool(expected)
            assert text_of_html(html) == expected, repr(html)
        assert nonempty > 500, "the generator stopped producing non-empty text; the comparison proves little"


class TestAnchorableText:
    def test_includes_script_string_literals(self):
        html = "<p>Hi</p><script>var a = {en: \"Non-human triggers\", cs: 'Ahoj'}; var t = `Tpl text`;</script>"
        text = anchorable_text_of_html(html)
        for part in ("Hi", "Non-human triggers", "Ahoj", "Tpl text"):
            assert part in text

    def test_decodes_js_escapes(self):
        html = '<script>x("Spou\\u0161t\\u{11b}če \\x41\\n\\"q\\" \\\\ ok")</script>'
        assert 'Spouštěče A "q" \\ ok' in anchorable_text_of_html(html)

    def test_surrogate_pair_escapes_combine_into_one_character(self):
        html = '<script>x("Done \\uD83D\\uDE00 today")</script>'
        assert "Done \U0001f600 today" in anchorable_text_of_html(html)

    def test_quoted_attribute_with_closing_tag_does_not_hide_body(self):
        html = '<script data-x="a > </script> b">x("Rendered row")</script>'
        assert "Rendered row" in anchorable_text_of_html(html)

    def test_literals_are_detagged_and_unescaped(self):
        html = '<script>el.innerHTML = "<td>A &amp; B</td><td>next</td>";</script>'
        assert "A & B next" in anchorable_text_of_html(html)

    def test_text_of_html_is_unchanged(self):
        html = '<p>Hello</p><script>x("secret literal")</script>'
        assert text_of_html(html) == "Hello"
        assert "secret literal" not in text_of_html(html)

    def test_absent_quote_is_still_refused(self):
        html = '<p>Hello</p><script>x("literal")</script>'
        assert not anchor_present(Selector(exact="nowhere"), anchorable_text_of_html(html))
        assert anchor_present(Selector(exact="literal"), anchorable_text_of_html(html))

    def test_quote_across_cells_without_a_space_is_present(self):
        text = text_of_html("<table><tr><td>člověka</td><td>plán</td></tr></table>")
        assert anchor_present(Selector(exact="člověkaplán"), text)
        assert anchor_present(Selector(exact="člověka plán"), text)

    def test_script_shown_attribute_text_anchors_and_resolves(self):
        from src.artifacts.selectors import quote_anchorable, resolve_anchors

        html = (
            '<abbr title="Annual revenue">ARR</abbr> grows'
            '<article data-t="No" data-slide-index="2"><p>Prices held.</p></article>'
            '<aside data-slide-id="S2" data-t="Revenue"><p>Margins rose.</p></aside>'
            '<section data-t="Costs"><p data-slide-index="4">Costs fell.</p></section>'
            '<div data-slide-id="S7" data-t="East"><p>Up.</p></div><div data-t="West" data-slide-id="S8"><p>Down.</p></div>'
            '<div data-a="1" data-b="2" data-c="3" data-t="North"><p>Flat.</p></div>'
            '<div id="n1" data-t="Reports via Gateway" data-slide-index="1" data-config=\'{"a": 1}\'>'
            '<img alt="[Draft] chart" src="c.png"><ul><li>Creates read-only access.</li></ul></div>'
            '<section data-t="Q4" data-slide-index="2" data-active="true"><p>Sales grew.</p></section>'
            '<script>x("Script note"); y("Reports via Gateway", "Reports via Gateway")</script>'
        )
        quotes = {
            "heading_and_bullet": "Reports via GatewayCreates read-only access.",
            "heading_alone": "Reports via Gateway",
            "short_heading": "Q4Sales grew.",
            "flag_word_heading": "NoPrices held.",
            "id_before_heading": "RevenueMargins rose.",
            "heading_over_metadata_only_child": "CostsCosts fell.",
            "headings_in_different_positions": "EastUp.WestDown.",
            "heading_after_three_values": "NorthFlat.",
            "part_of_a_heading": "Wes",
            "starts_inside_a_heading": "evenueMargins rose.",
            "plain_across_abbr": "ARR grows",
            "script": "Script note",
            "plain_then_script": "Sales grew. Script note",
            "short_heading_plain_and_script": "Q4Sales grew.Script note",
            "absent": "nowhere",
            "two_values_of_one_element": "S7EastUp.",
        }
        refused = {"absent", "two_values_of_one_element"}
        assert {k: quote_anchorable(Selector(exact=q), html) for k, q in quotes.items()} == {
            k: k not in refused for k in quotes
        }
        assert resolve_anchors({k: Selector(exact=q) for k, q in quotes.items()}, html) == {
            k: "missing" if k in refused else "found" for k in quotes
        }

    def test_attribute_matching_stays_bounded_when_the_quote_runs_out(self):
        from src.artifacts.selectors import quote_anchorable, resolve_anchors

        shortened = '<div data-t="Revenue"><p>grew</p></div>'
        cells = "".join('<td data-value="N/A"></td>' for _ in range(10_000)) + '<td data-value="Cleared"></td>'
        quotes = {
            "past_the_end": (shortened, "Revenuegrew 12%."),
            "repeated_cells": (f"<table><tr>{cells}</tr></table>", "N/A" * 99 + "Pending review"),
        }
        start = time.perf_counter()
        assert not any(quote_anchorable(Selector(exact=q), html) for html, q in quotes.values())
        assert {k: resolve_anchors({k: Selector(exact=q)}, html)[k] for k, (html, q) in quotes.items()} == {
            k: "missing" for k in quotes
        }
        assert time.perf_counter() - start < 2

    def test_unterminated_script_and_quotes_are_linear(self):
        html = "<script>" + '"a\\' * 20000 + "'" * 20000
        start = time.perf_counter()
        anchorable_text_of_html(html)
        assert time.perf_counter() - start < 2


class TestLocate:
    def test_one_occurrence_is_found_and_none_is_missing(self):
        from src.artifacts.selectors import Selector, locate

        assert locate(Selector(exact="bravo"), "alpha bravo charlie") == "found"
        assert locate(Selector(exact="zulu"), "alpha bravo charlie") == "missing"
        assert locate(Selector(exact="  "), "alpha") == "missing"

    def test_a_repeated_quote_is_narrowed_by_its_context(self):
        from src.artifacts.selectors import Selector, locate

        text = "red apple pie. green apple tart."
        assert locate(Selector(exact="apple", prefix="green "), text) == "found"
        assert locate(Selector(exact="apple", suffix=" pie."), text) == "found"

    def test_a_repeated_quote_with_the_same_context_is_ambiguous(self):
        from src.artifacts.selectors import Selector, locate

        text = "one apple here. one apple there."
        assert locate(Selector(exact="apple", prefix="one "), text) == "ambiguous"
        assert locate(Selector(exact="apple"), text) == "ambiguous"

    def test_a_long_repeated_quote_stops_at_the_occurrence_cap(self):
        from src.artifacts.selectors import MAX_LOCATE_OCCURRENCES, Selector, locate

        text = "a" * (MAX_LOCATE_OCCURRENCES * 100)
        assert locate(Selector(exact="a", prefix="aa"), text) == "ambiguous"
        assert locate(Selector(exact="a"), text) == "ambiguous"

    def test_context_picks_one_of_many_repeats(self):
        from src.artifacts.selectors import Selector, locate

        text = "one apple. " * 5 + "two apple. " + "one apple. " * 5
        assert locate(Selector(exact="apple", prefix="two "), text) == "found"

    def test_the_occurrence_cap_is_exact(self):
        from src.artifacts.selectors import MAX_LOCATE_OCCURRENCES, Selector, locate

        def text(count):
            return " z ".join(["apple"] * (count - 1) + ["green apple"])

        selector = Selector(exact="apple", prefix="green ")
        assert locate(selector, text(MAX_LOCATE_OCCURRENCES)) == "found"
        assert locate(selector, text(MAX_LOCATE_OCCURRENCES + 1)) == "ambiguous"

    def test_visible_text_follows_the_rendered_body(self):
        from src.artifacts.selectors import Selector, locate, visible_text_of_html

        page = (
            "<html><head><title>bravo</title><style>.bravo{}</style></head><body>"
            "<noscript>bravo</noscript><template><p>bravo</p></template>"
            "<script>var a = 'bravo';</script><p>bravo</p></body></html>"
        )
        assert locate(Selector(exact="bravo"), visible_text_of_html(page)) == "found"
        assert visible_text_of_html(page) == "bravo"

    def test_a_quoted_angle_bracket_in_an_attribute_is_not_text(self):
        from src.artifacts.selectors import Selector, locate, visible_text_of_html

        page = '<p data-note="x > bravo">bravo</p>'
        assert visible_text_of_html(page) == "bravo"
        assert locate(Selector(exact="bravo"), visible_text_of_html(page)) == "found"

    def test_a_head_without_a_body_tag_ends_at_the_first_body_content(self):
        from src.artifacts.selectors import visible_text_of_html

        assert visible_text_of_html("<html><head><title>Report</title><p>Revenue grew</p></html>") == "Revenue grew"
        assert visible_text_of_html("<html><head><title>Report</title></head>Revenue grew") == "Revenue grew"
        assert visible_text_of_html("<title>Report</title><p>Revenue grew</p>") == "Revenue grew"
        assert visible_text_of_html("Revenue <b>grew</b>") == "Revenue grew"
