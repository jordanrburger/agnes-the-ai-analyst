from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from src.artifacts.artifact_edit import validate
from src.artifacts.edit_ops import EXAMPLES, SPAN_EXAMPLE
from src.artifacts.text_edit import Planned, Replacement, outline, plan


def _plan(document: str, companion: str | None, pairs: list[tuple[str, str]]) -> Planned:
    return plan(document, companion, [Replacement(new=new, old=old) for old, new in pairs])


def _refused(document: str, pairs: list[tuple[str, str]], companion: str | None = None) -> ArtifactError:
    with pytest.raises(ArtifactError) as refused:
        _plan(document, companion, pairs)
    return refused.value


def test_character_references_match_their_decoded_text_and_untouched_spellings_stay():
    document = "<p>A &amp; B&nbsp;C &#169; &#x2014; &copy2024 end</p>"

    edited = _plan(document, None, [("A & B", "A < B"), ("\u2014", "-"), ("2024", "2025")]).html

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
        '<select name="plan"><option>Target</option></select>': "not_editable_here",
        "<select><optgroup label=g><option>Basic<option>Target</select>": "not_editable_here",
        "<datalist><option>Target</option></datalist>": "not_editable_here",
        "<button>Target</button>": "not_editable_here",
        '<img alt="Target">': "not_editable_here",
        "<p>Tar<b>get</b></p>": "crosses_markup",
    }
    for markup, reason in places.items():
        refused = _refused(f"<html><body>{markup}<p>other</p></body></html>", [("Target", "Changed")])
        assert (refused.code, refused.extra["reason"]) == ("text_not_found", reason), markup


def test_an_unclosed_option_inside_a_template_ends_with_the_template():
    document = "<template><select><option>Basic</template><p>Target</p>"

    assert _plan(document, None, [("Target", "Changed")]).html == document.replace("Target", "Changed")
    assert _refused("<select><option>Basic<p>Target</p>", [("Target", "Changed")]).code == "text_not_found"


def test_text_after_a_closed_form_control_stays_editable():
    document = "<select><option>Basic<option>Pro</select><p>Target</p>"

    assert _plan(document, None, [("Target", "Changed")]).html == document.replace("Target", "Changed")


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

    edited = _plan(document, None, [("žluťoučký kůň", "bílý kůň")])

    expected = document.replace("žluťoučký kůň</P>", "bílý kůň</P>").encode("utf-8")
    assert edited.html.encode("utf-8") == expected
    assert edited.companion is None and edited.companion_state == "none"


def test_the_companion_is_patched_in_its_text_and_keeps_its_structure():
    from src.artifacts.text_edit_companion import structure

    companion = "# Revenue\n\nEMEA total was 4.1M, see `EMEA total` and [EMEA total](https://x/a(b)EMEA total)\n"
    replacement = '*EMEA* total was [4.3M] & <rising> "fast" -- [[w]] www.example.com'

    edited = _plan("<p>EMEA total was 4.1M</p>", companion, [("EMEA total was 4.1M", replacement)])

    before, after = structure(companion), structure(edited.companion)
    assert after[0] == before[0] and after[2] == before[2]
    assert after[1] == [text.replace("EMEA total was 4.1M", replacement) for text in before[1]]
    for lead in ("   # heading", "    code", "- item", "1. first", "> quote", "trailing  "):
        patched = _plan("<p>Top</p>", "Top\n", [("Top", lead)]).companion
        assert structure(patched)[0] == structure("Top\n")[0], lead
        assert [text.rstrip() for text in structure(patched)[1]] == [lead.rstrip()], lead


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
    kept = _plan("<p>a&#1;b &#128;</p>", None, [("b \u20ac", "c")]).html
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


def test_values_that_cannot_be_stored_or_ops_that_do_not_exist_are_refused_before_planning():
    for ops in (
        [],
        [{"op": "replace_text", "old": "", "new": "x"}],
        [{"op": "replace_text", "old": "a\x00", "new": "x"}],
        [{"op": "replace_text", "old": "a", "span": "s0_000000000000", "new": "x"}],
        [{"op": "replace_text", "old": "a", "new": "\ud800"}],
    ):
        with pytest.raises(ArtifactError) as refused:
            validate(ops, "key", None, 1, None)
        assert (refused.value.code, refused.value.status) == ("invalid_edit", 422), ops
    with pytest.raises(ArtifactError) as unknown:
        validate([{"op": "rewrite_page", "html": "<p>x</p>"}], "key", None, 1, None)
    assert (unknown.value.code, unknown.value.status) == ("unsupported_op", 422)
    assert unknown.value.extra["supported_ops"][0] == "replace_text"


def test_outline_spans_edit_their_own_version_and_are_refused_on_another():
    document = "<html><head><title>T</title></head><body><h1> Q3 report </h1>\n<p>EMEA &amp; APAC</p></body></html>"
    spans = outline(document, None, 10)["data"]

    edited = plan(document, None, [Replacement(new="Q4 report", span=spans[0]["id"])])
    stale = document.replace("Q3", "Q2")

    assert [span["text"] for span in spans] == ["Q3 report", "EMEA & APAC"]
    assert edited.html == document.replace(" Q3 report ", " Q4 report ")
    with pytest.raises(ArtifactError) as refused:
        plan(stale, None, [Replacement(new="x", span=spans[0]["id"])])
    assert (refused.value.code, refused.value.status) == ("span_not_found", 409)


def test_companion_text_inside_inline_html_or_image_settings_is_not_prose():
    script = _refused(
        "<p>target_name</p>", [("target_name", "changed_name")], "a <script>const target_name=1;</script>"
    )
    style = _refused("<p>target_name</p>", [("target_name", "x")], "a <style>.target_name{}</style>")
    sized = _refused("<p>50</p>", [("50", "90")], "![alt](x.png){width=50%} Target")

    assert [refused.extra["reason"] for refused in (script, style, sized)] == ["unsupported"] * 3


def test_deleting_text_at_the_end_of_a_companion_paragraph_is_accepted():
    from src.artifacts.text_edit_companion import structure

    edited = _plan("<p>Hello Target</p>", "Hello Target\n\nNext line\n", [("Target", "")])

    assert edited.html == "<p>Hello </p>"
    assert structure(edited.companion)[1] == ["Hello", "Next line"]


def test_self_closing_svg_elements_and_long_numeric_references_leave_the_rest_editable():
    for document in ("<svg><title/><path/></svg><p>Target</p>", "<svg><script/><style/></svg><p>Target</p>"):
        assert _plan(document, None, [("Target", "Changed")]).html.endswith("<p>Changed</p>"), document
    padded = "<p>&#" + "0" * 5000 + "65; Target</p>"
    assert _plan(padded, None, [("A Target", "B Target")]).html == "<p>B Target</p>"
    assert _refused("<script/>var Target;</script><p>x</p>", [("Target", "Changed")]).code == "text_not_found"


def test_companion_raw_text_elements_stay_open_until_their_own_closing_tag():
    for companion in (
        "a <script/>const target_name=1;</script>",
        "a <style/>.target_name{}</style>",
        "a <div><script></div>const target_name=1;</script>",
    ):
        refused = _refused("<p>target_name</p>", [("target_name", "changed_name")], companion)
        assert (refused.code, refused.extra["reason"]) == ("companion_conflict", "unsupported"), companion


def test_outline_spans_say_where_they_are_so_repeated_text_can_be_told_apart():
    document = (
        '<body><h1>Plán pilotu</h1><div class="card" id="box"><p>Pilot trvá šest týdnů.<p>Více informací</div>'
        "<h2>Rozpočet <b>&amp;</b> cíle</h2><p>Více informací</p><svg><text>Nic</text></svg></body>"
    )

    spans = {span["index"]: span for span in outline(document, None, 50)["data"]}

    assert [spans[i]["text"] for i in sorted(spans)] == [
        "Plán pilotu",
        "Pilot trvá šest týdnů.",
        "Více informací",
        "Rozpočet",
        "&",
        "cíle",
        "Více informací",
    ]
    inside, below = spans[2], spans[6]
    assert (inside["path"], inside["heading"], inside["duplicates"], inside["occurrence"]) == (
        "body > div#box.card > p",
        "Plán pilotu",
        2,
        1,
    )
    assert (inside["before"], inside["after"]) == ("Pilot trvá šest týdnů.", "Rozpočet")
    assert (below["path"], below["heading"], below["occurrence"], below["after"]) == (
        "body > p",
        "Rozpočet & cíle",
        2,
        None,
    )
    assert spans[1]["duplicates"] == 1 and "before" not in spans[1]
    second_page = outline(document, outline(document, None, 2)["next_cursor"], 2)["data"]
    assert (second_page[0]["index"], second_page[0]["before"]) == (2, "Pilot trvá šest týdnů.")


def test_a_bad_operation_is_answered_with_its_fields_and_one_valid_example():
    with pytest.raises(ArtifactError) as refused:
        validate([{"op": "set_text", "block_id": "b3", "new": "x"}], "key", None, 1, None)

    assert (refused.value.code, refused.value.status) == ("invalid_edit", 422)
    assert refused.value.extra["example"] == EXAMPLES["set_text"]
    assert _server_accepts(refused.value.extra["example"])


def _server_accepts(item: dict) -> bool:
    try:
        validate([item], "key", None, 1, None)
    except ArtifactError:
        return False
    return True


@pytest.mark.parametrize(
    "item",
    [
        {"op": "insert_block", "html": "<p>x</p>", "after": "b3", "before": "b4"},
        {"op": "insert_block", "html": "<p>x</p>", "after": None},
        {"op": "insert_block", "html": "<p>x</p>", "after": "b3", "before": None},
        {"op": "insert_block", "html": "<p>x</p>", "after": ""},
        {"op": "insert_block", "html": ""},
        {"op": "replace_text", "old": "x", "span": None, "new": "y"},
        {"op": "replace_text", "old": None, "span": "s1_000000000000", "new": "y"},
        {"op": "replace_text", "old": "", "new": "y"},
        {"op": "replace_text", "old": "x", "span": "s1_000000000000", "new": "y"},
        {"op": "replace_text", "span": "", "new": "y"},
        {"op": "replace_text", "span": "s" * 65, "new": "y"},
        {"op": "replace_text", "old": "x"},
        {"op": "replace_text", "old": "x", "new": "y", "text": "z"},
        {"op": "set_text", "block_id": "3b", "text": "x"},
        {"op": "set_text", "block_id": "b3", "text": ""},
        {"op": "set_text", "block_id": "b3\n", "text": "x"},
        {"op": "set_data", "dataset": "phases", "json_pointer": "1/weeks", "value": 1},
        {"op": "set_data", "dataset": "phases", "json_pointer": "", "value": [1]},
        {"op": "set_data", "dataset": "phases", "json_pointer": "/0"},
        {"op": "set_data", "dataset": "Phases", "json_pointer": "/0", "value": 1},
        {"op": "put_data", "dataset": "phases", "json": None},
        {"op": "patch_part", "part": "content", "old": "a", "new": "b"},
        {"op": "patch_part", "part": "design", "old": "", "new": "b"},
        {"op": "patch_part", "part": "design", "old": "a", "new": ""},
        {"op": "delete_block", "block_id": "b5", "html": "<p>x</p>"},
        {"op": "rewrite_page", "html": "<p>x</p>"},
        {"op": "replace_text", "old": "x", "new": "a\u0000b"},
        {"op": "set_text", "block_id": "b1", "text": "\ud800"},
        {"op": "set_text", "block_id": "b1", "text": "emoji \U0001f600 ok"},
        {"op": "set_meta"},
        {"op": "set_meta", "title": ""},
        {"op": "set_meta", "title": "   "},
        {"op": "set_meta", "summary": ""},
        {"op": "set_meta", "summary": None},
        {"op": "set_meta", "keywords": ""},
        {"op": "set_meta", "keywords": []},
        {"op": "set_meta", "keywords": [1]},
        {"op": "set_meta", "keywords": ["k" * 41]},
        {"op": "set_meta", "title": "x", "design_system": "ds_1@1"},
        {"op": "set_meta", "data_mode": "shared"},
        {"op": "set_meta", "keywords": "revenue, emea"},
        {"op": "set_meta", "keywords": ["revenue, emea"]},
        {"op": "set_meta", "keywords": ["k"] * 21},
        {"op": "set_meta", "keywords": [" emea "]},
        {"op": "set_meta", "summary": "  " + "s" * 2000},
        {"op": "set_meta", "title": "Q4   Review"},
    ]
    + [*EXAMPLES.values(), SPAN_EXAMPLE],
)
def test_the_published_schema_and_the_server_give_the_same_verdict(item):
    import jsonschema

    from src.artifacts.edit_ops import ops_schema

    schema_accepts = jsonschema.Draft202012Validator(ops_schema()["items"]).is_valid(item)

    assert schema_accepts == _server_accepts(item), item


def test_the_mcp_edit_tool_publishes_the_typed_operations():
    from app.api import mcp_http
    from src.artifacts.edit_ops import ops_schema

    tool = {t.name: t for t in mcp_http.mcp._tool_manager.list_tools()}["artifact_edit"]

    assert tool.parameters["properties"]["ops"]["items"] == ops_schema()["items"]


def test_the_companion_keeps_new_text_readable_where_markdown_allows_it():
    companion = "# Plán pilotu\n\nPilot trvá šest týdnů.\n"

    plain = _plan("<h1>Plán pilotu</h1>", companion, [("Plán pilotu", "Plán A & B")]).companion
    markup = _plan("<h1>Plán pilotu</h1>", companion, [("Plán pilotu", "Plán & cíle <pilotu>")]).companion

    assert plain.splitlines()[0] == "# Plán A & B"
    assert markup.splitlines()[0] == "# Plán \\& cíle \\<pilotu\\>"


@pytest.mark.parametrize(
    ("document", "paths"),
    [
        ('<ul><li id="first"><p>One<li id="second">Two</ul><p>After', ["ul > li#first > p", "ul > li#second", "p"]),
        ("<table><tr><td>A<th>B<tr><td>C</table><p>D", ["table > tr > td", "table > tr > th", "table > tr > td", "p"]),
        ("<dl><dt>T<dd>D<dt>U</dl>", ["dl > dt", "dl > dd", "dl > dt"]),
        ("<div><p>x</div>y", ["div > p", ""]),
        ("<p>a<button>b</button>c", ["p", "p"]),
        ("<template><table><tr><td>Hidden</template><p>Visible</p>", ["p"]),
    ],
)
def test_outline_paths_close_elements_the_way_a_browser_does(document, paths):
    spans = outline(document, None, 50)["data"]
    edited = _plan(document, None, [(spans[0]["text"], "Z")])

    assert [span["path"] for span in spans] == paths
    assert edited.html == document.replace(spans[0]["text"], "Z", 1)


def test_outline_headings_keep_the_text_a_reader_sees_across_inline_tags():
    listed = outline("<h2>Revenue: $<strong>4.3</strong>M</h2><p>Total</p>", None, 50)["data"]
    broken = outline("<h2>Revenue<br>Forecast</h2><p>Total</p>", None, 50)["data"]
    hidden = outline('<h2>Rev<span title="<br>">enue</span><!-- <br> --></h2><p>Total</p>', None, 50)["data"]

    assert listed[-1]["heading"] == "Revenue: $4.3M"
    assert broken[-1]["heading"] == "Revenue Forecast"
    assert hidden[-1]["heading"] == "Revenue"


def test_an_outline_cursor_only_continues_the_version_it_was_issued_for():
    document = "<p>one</p><p>two</p><p>three</p>"
    first = outline(document, None, 1, version=7)

    assert outline(document, first["next_cursor"], 1, version=7)["data"][0]["text"] == "two"
    with pytest.raises(ArtifactError) as refused:
        outline(document, first["next_cursor"], 1, version=8)
    assert (refused.value.code, refused.value.status, refused.value.extra["cursor_version"]) == (
        "invalid_cursor",
        400,
        7,
    )
    with pytest.raises(ArtifactError) as unbound:
        outline(document, outline(document, None, 1)["next_cursor"], 1, version=7)
    assert unbound.value.code == "invalid_cursor"
    with pytest.raises(ArtifactError) as odd:
        outline(document, "dDp2Nx_Csg", 1, version=7)
    assert (odd.value.code, odd.value.status) == ("invalid_cursor", 400)


def _map(markdown: str) -> list[dict]:
    from src.artifacts.sections import build_rows, outline_of

    return build_rows(outline_of(markdown.encode("utf-8"), "markdown", {"math": False}), [], None, "ap_x", 1, True)


def _ids(rows: list[dict]) -> dict[str, str]:
    return {row["plain"] or "intro": row["id"] for row in rows}


def test_aligned_headings_map_every_span_to_its_section_on_every_page_of_the_outline():
    document = "<p>Intro</p><h1>Alpha</h1><p>one</p><h2>Child</h2><p>kid</p><h1>Beta</h1><p>two</p>"
    rows = _map("intro\n# Alpha\none\n## Child\nkid\n# Beta\ntwo\n")
    ids = _ids(rows)

    whole = outline(document, None, 50, version=1, sections=rows)["data"]
    first = outline(document, None, 3, version=1, sections=rows)
    paged = first["data"] + outline(document, first["next_cursor"], 50, version=1, sections=rows)["data"]

    expected = ["intro", "Alpha", "Alpha", "Child", "Child", "Beta", "Beta"]
    assert [span["section_id"] for span in whole] == [ids[name] for name in expected]
    assert [(span["text"], span["section_id"]) for span in paged] == [
        (span["text"], span["section_id"]) for span in whole
    ]


@pytest.mark.parametrize(
    ("document", "markdown"),
    [
        ("<h2>A</h2><p>x</p><h2>B</h2><p>y</p>", "## B\n\ny\n\n## A\n\nx\n"),
        ("<h2>A</h2><p>x</p><h2>a</h2><p>y</p>", "## a\n\ny\n\n## A\n\nx\n"),
    ],
)
def test_headings_that_do_not_line_up_with_the_map_leave_every_span_without_a_section(document, markdown):
    spans = outline(document, None, 50, sections=_map(markdown))

    assert [span["section_id"] for span in spans["data"]] == [None, None, None, None]


@pytest.mark.parametrize(
    ("document", "markdown"),
    [
        ("<h2><strong>Revenue</strong></h2><p>Up 4%.</p>", "## **Revenue**\n\nUp 4%.\n"),
        ("<h2>Q3 -- &quot;plan&quot; (c)...</h2><p>x</p>", '## Q3 -- "plan" (c)...\n\nx\n'),
    ],
)
def test_a_heading_aligns_across_inline_markup_and_typographer_output(document, markdown):
    rows = _map(markdown)
    spans = outline(document, None, 50, sections=rows)["data"]

    assert [span["section_id"] for span in spans] == [rows[0]["id"], rows[0]["id"]]


def test_without_a_map_no_span_names_a_section():
    spans = outline("<h1>Alpha</h1><p>one</p>", None, 50)["data"]

    assert [span["section_id"] for span in spans] == [None, None]


@pytest.mark.parametrize(
    "document",
    [
        "<h2>A</h2><h2></h2><p>after</p>",
        "<h2>A</h2><p>a</p><h2><img alt=Pricing></h2><p>p</p><h2>B</h2><p>b</p>",
        "<h2>A</h2><p>a</p><h2><button>Pricing</button></h2><h2>B</h2><p>b</p>",
    ],
)
def test_a_heading_without_text_still_counts_so_the_page_does_not_align(document):
    rows = _map("## A\n\na\n\n## B\n\nb\n" if "B" in document else "## A\n")

    assert {span["section_id"] for span in outline(document, None, 50, sections=rows)["data"]} == {None}


def test_text_after_a_heading_without_text_belongs_to_that_headings_section():
    rows = _map("## A\n\na\n\n##\n\nafter\n")
    spans = outline("<h2>A</h2><p>a</p><h2></h2><p>after</p>", None, 50, sections=rows)["data"]

    assert [(span["text"], span["section_id"]) for span in spans] == [
        ("A", rows[0]["id"]),
        ("a", rows[0]["id"]),
        ("after", rows[1]["id"]),
    ]


@pytest.mark.parametrize(
    "document",
    [
        "<h2>A</h2><button><h2>B</h2></button><p>after</p>",
        "<h2>A<span><h3>B</h3>C</span></h2>",
        "<h2>A</h2><template><h2>B</h2></template><p>after</p>",
        "<h2>A</h2><svg><h2>B</h2></svg><p>after</p>",
        "<h2>A</h2><noscript><h2>B</h2></noscript><p>after</p>",
    ],
)
def test_a_heading_the_outline_cannot_count_leaves_every_span_without_a_section(document):
    spans = outline(document, None, 50, sections=_map("## A\n\nafter\n"))["data"]

    assert {span["section_id"] for span in spans} == {None}
