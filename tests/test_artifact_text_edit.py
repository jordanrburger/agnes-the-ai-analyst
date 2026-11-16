from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from src.artifacts.text_edit import plan, validate


def _refused(document: str, pairs: list[tuple[str, str]], companion: str | None = None) -> ArtifactError:
    with pytest.raises(ArtifactError) as refused:
        plan(document, companion, pairs)
    return refused.value


def test_character_references_match_their_decoded_text_and_untouched_spellings_stay():
    document = "<p>A &amp; B&nbsp;C &#169; &#x2014; &copy2024 end</p>"

    edited = plan(document, None, [("A & B", "A < B"), ("\u2014", "-"), ("2024", "2025")]).html

    assert edited == "<p>A &lt; B&nbsp;C &#169; - &copy2025 end</p>"
    assert _refused(document, [("B C", "x")]).code == "text_not_found"


def test_a_match_that_cuts_through_a_reference_is_refused():
    refused = _refused("<p>x &NotEqualTilde; y</p>", [("≂", "=")])

    assert (refused.code, refused.status) == ("text_cuts_entity", 409)


def test_text_outside_ordinary_text_nodes_is_never_matched():
    places = {
        "<script>var a = 'Target';</script>": "not_editable_here",
        '<script type="application/json">{"k": "Target"}</script>': "not_editable_here",
        "<style>.x::after { content: 'Target' }</style>": "not_editable_here",
        "<!-- Target -->": "not_editable_here",
        "<svg><text>Target</text></svg>": "not_editable_here",
        "<math><mi>Target</mi></math>": "not_editable_here",
        "<title>Target</title>": "not_editable_here",
        "<textarea>Target</textarea>": "not_editable_here",
        "<template><p>Target</p></template>": "not_editable_here",
        "<noscript>Target</noscript>": "not_editable_here",
        '<img alt="Target">': "not_editable_here",
        "<p>Tar<b>get</b></p>": "crosses_markup",
    }
    for markup, reason in places.items():
        refused = _refused(f"<html><body>{markup}<p>other</p></body></html>", [("Target", "Changed")])
        assert (refused.code, refused.extra["reason"]) == ("text_not_found", reason), markup


def test_repeated_text_is_refused_with_context_and_overlapping_replacements_are_refused():
    ambiguous = _refused("<p>Total: 10</p><p>Grand Total: 10</p>", [("Total: 10", "Total: 11")])
    overlapping = _refused("<p>quarterly revenue</p>", [("quarterly rev", "x"), ("revenue", "y")])

    assert (ambiguous.code, ambiguous.status, ambiguous.extra["occurrences"]) == ("text_ambiguous", 409, 2)
    assert ambiguous.extra["candidates"] == ["Total: 10", "Grand Total: 10"]
    assert (overlapping.code, overlapping.status) == ("overlapping_edits", 422)
    assert _refused("<p>aaa</p>", [("aa", "b")]).extra["occurrences"] == 2


def test_every_byte_outside_the_replaced_text_is_kept():
    document = (
        "<!DOCTYPE html>\r\n<html lang='cs'>\r\n<head><style>p{color:red}</style>"
        "<script>const t = 'Příliš žluťoučký';</script></head>\r\n"
        "<body>\t<P CLASS=x>Příliš žluťoučký kůň</P>  \r\n"
        "<p>\U0001f600 emoji</p></body>\r\n</html>  "
    )

    edited = plan(document, None, [("žluťoučký kůň", "bílý kůň")])

    expected = document.replace("žluťoučký kůň</P>", "bílý kůň</P>").encode("utf-8")
    assert edited.html.encode("utf-8") == expected
    assert edited.companion is None and edited.companion_state == "none"


def test_the_companion_is_patched_in_its_text_and_keeps_its_structure():
    from src.artifacts.text_edit_companion import structure

    companion = "# Revenue\n\nEMEA total was 4.1M, see `EMEA total` and [EMEA total](https://x/a(b)EMEA total)\n"
    replacement = '*EMEA* total was [4.3M] & <rising> "fast" -- [[w]] www.example.com'

    edited = plan("<p>EMEA total was 4.1M</p>", companion, [("EMEA total was 4.1M", replacement)])

    before, after = structure(companion), structure(edited.companion)
    assert after[0] == before[0] and after[2] == before[2]
    assert after[1] == [text.replace("EMEA total was 4.1M", replacement) for text in before[1]]
    for lead in ("   # heading", "    code", "- item", "1. first", "> quote", "trailing  "):
        patched = plan("<p>Top</p>", "Top\n", [("Top", lead)]).companion
        assert structure(patched)[0] == structure("Top\n")[0], lead
        assert structure(patched)[1] == [lead], lead


def test_a_companion_that_cannot_take_the_same_change_publishes_nothing():
    cases = {
        "missing": "Nothing about it\n",
        "ambiguous": "Margin and Margin\n",
        "unsupported": "```\nMargin\n```\n\nSee `Margin` and [x](a(b)Margin)\n",
    }
    for reason, companion in cases.items():
        refused = _refused("<p>Margin</p>", [("Margin", "Gross margin")], companion)
        assert (refused.code, refused.status, refused.extra["reason"]) == ("companion_conflict", 409, reason)
    label = _refused("<p>ref</p>", [("ref", "changed")], "[Target][ref]\n\n[ref]: /url\n")
    capped = _refused("<p>Target</p>", [("Target", "Changed")], "Target\n" + "`Target`\n" * 99 + "Target\n")
    math = _refused("<p>Target</p>", [("Target", "Changed")], "Let $Target^2$ be\n")
    assert (label.extra["reason"], capped.extra["reason"], math.extra["reason"]) == (
        "unsupported",
        "ambiguous",
        "unsupported",
    )


def test_tag_names_references_and_declarations_are_read_the_way_a_browser_reads_them():
    refused = {
        '<script>const a="</scr\u0130pt>"; const Target=1;</script><p>x</p>': "text_not_found",
        "<script>a</script\x0b>Target</script><p>x</p>": "text_not_found",
        "<svg><g></math><text>Target</text></g></svg>": "document_not_editable",
        '<!DOCTYPE html PUBLIC "x>Target"><p>Safe</p>': "document_not_editable",
        "<svg><foreignObject><script>'</svg><p>Target</p>'</script></foreignObject></svg><p>x</p>": "text_not_found",
        "<p>A&#1;B Target</p>": "text_not_found",
        "<p>A&#xFFFF;B Target</p>": "text_not_found",
    }
    for document, code in refused.items():
        old = "AB Target" if "&#" in document else "Target"
        assert _refused(document, [(old, "CHANGED")]).code == code, document
    kept = plan("<p>a&#1;b &#128;</p>", None, [("b \u20ac", "c")]).html
    assert kept == "<p>a&#1;c</p>"


def test_an_edit_that_would_extend_a_neighbouring_reference_is_refused():
    for document, old, new in (("<p>&#65x</p>", "x", "0"), ("<p>&notit;</p>", "it;", "in;")):
        refused = _refused(document, [(old, new)])
        assert (refused.code, refused.status) == ("neighbouring_text_changed", 409), document


def test_text_sent_as_page_source_is_named_and_candidates_stay_short():
    source_form = _refused("<p>Tom &amp; Jerry</p>", [("Tom &amp; Jerry", "Tom & Spike")])
    long = "a" * 3000
    ambiguous = _refused(f"<p>{long}</p><p>{long}</p>", [(long, "b")])

    assert (source_form.code, source_form.extra["reason"]) == ("text_not_found", "source_form")
    assert all(len(candidate) <= 200 for candidate in ambiguous.extra["candidates"])


def test_values_that_cannot_be_stored_are_refused_before_anything_is_planned():
    for replacements in ([], [{"old_text": "", "new_text": "x"}], [{"old_text": "a\x00", "new_text": "x"}]):
        with pytest.raises(ArtifactError) as refused:
            validate(replacements, "key", None, 1)
        assert (refused.value.code, refused.value.status) == ("invalid_text_edit", 422)
    with pytest.raises(ArtifactError) as surrogate:
        validate([{"old_text": "a", "new_text": "\ud800"}], "key", None, 1)
    assert surrogate.value.code == "invalid_text_edit"
