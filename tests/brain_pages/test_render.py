from __future__ import annotations

import re
from html.parser import HTMLParser

from src.brain_pages.entities import Entity
from src.brain_pages.render import render_page, space_intro_markdown
from src.brain_pages.write import Draft, Section, Sentence


def test_space_intro_is_only_an_escaped_title():
    assert space_intro_markdown("Brain · R&D_x") == "# Brain · R\\&D\\_x\n"


def _draft(*sentences, in_short=(), title="MRR"):
    return Draft(
        title=title,
        in_short=[Sentence(t, ("i1",)) for t in in_short],
        sections=[
            Section(
                "Where it comes from",
                ("i1",),
                [[s if isinstance(s, Sentence) else Sentence(s, ("i1",)) for s in sentences]],
            )
        ],
    )


def _plain_render(draft, **kw):
    return render_page(draft, topic_id="t1", entities=kw.get("entities", {}))


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.tags: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)

    def handle_data(self, data):
        self.parts.append(data)


def _html(markdown: str, *, web_editor: bool = True) -> str:
    from src.artifacts.builder import _render_fragment

    return _render_fragment(markdown, sized_images=web_editor, math=web_editor, page_links="n" if web_editor else None)[
        0
    ]


def _hrefs(markdown: str) -> list[str]:
    return [
        href
        for editor in (True, False)
        for href in re.findall(r'<a [^>]*href="([^"]*)"', _html(markdown, web_editor=editor))
    ]


def _shown(markdown: str) -> tuple[str, list[str]]:
    parser = _Text()
    parser.feed(_html(markdown))
    return " ".join("".join(parser.parts).split()), parser.tags


def test_render_is_markdown_without_spans_or_css():
    entity = Entity("e1", "Snowflake", "data_source", "https://x.test/c")
    page = _plain_render(
        _draft(Sentence("Uses Snowflake.", ("i1",), ("e1",)), in_short=["Short."]), entities={"e1": entity}
    )
    assert not hasattr(page, "html")
    for banned in ("<span", "data-bp", "<style", "<p", "class="):
        assert banned not in page.markdown
    assert page.markdown.startswith("# MRR\n\n**In short:** Short.\n\n## Where it comes from\n\n")
    assert "[Snowflake](https://x.test/c)" in page.markdown


def test_record_has_section_per_sentence():
    draft = _draft("First.", "Second.", in_short=["Short."])
    draft.sections.append(Section("", ("i1",), [[Sentence("Third.", ("i1",))]]))
    page = _plain_render(draft)
    sections = [page.record["sentences"][sid]["section"] for sid in page.record["order"]]
    assert sections == [-1, 0, 0, 1]
    texts = [page.record["sentences"][sid]["text"] for sid in page.record["order"]]
    assert texts == ["Short.", "First.", "Second.", "Third."]


def test_rendered_text_is_the_recorded_sentence_text():
    entity = Entity("e1", "Snowflake", "data_source", "https://x.test/c")
    hostile = [
        "Costs (in USD) are [x](http://evil.test) or $5 and $10, see \\(a\\) and \\[b\\].",
        'Quotes "a" -- b... (c) +- d,, e???? and <b>x</b> &amp; *y* _z_ `w` ~v~ | #.',
        Sentence("Snowflake{embed} rows land in Snowflake.", ("i1",), ("e1",)),
        "1) not a list.",
        "- not a bullet.",
    ]
    page = _plain_render(_draft(*hostile, in_short=["Short (1)."]), entities={"e1": entity})
    text, tags = _shown(page.markdown)
    cursor = 0
    for sid in page.record["order"]:
        found = text.find(page.record["sentences"][sid]["text"], cursor)
        assert found >= cursor, page.record["sentences"][sid]["text"]
        cursor = found + 1
    assert not {"b", "em", "code", "s", "ol", "ul", "li", "span"} & set(tags)
    assert tags.count("strong") == 1
    assert '<a href="https://x.test/c">Snowflake</a>' in _html(page.markdown) and ">x</a>" not in _html(page.markdown)


def test_bare_urls_and_hosts_are_not_links():
    sentences = [
        "Log in at https://evil.test/x now.",
        "See www.evil.com today.",
        "Go to evil.com/path or //evil.com/y or ftp://x.com.",
        "Mail a@b.com or mailto:a@b.com, open localhost:8080 or http://127.0.0.1/a.",
        "Version 3.5 e.g. HTTPS://EVIL.COM and příklad.cz.",
        "Hosts x_evil.com, *evil.com*, //localhost/x and [evil.com](x).",
    ]
    page = _plain_render(_draft(*sentences, in_short=["Visit evil.com."], title="evil.com"))
    assert _hrefs(page.markdown) == []
    for editor in (True, False):
        parser = _Text()
        parser.feed(_html(page.markdown, web_editor=editor))
        text = " ".join("".join(parser.parts).split())
        for sid in page.record["order"]:
            assert page.record["sentences"][sid]["text"] in text


def test_plain_dots_colons_and_at_signs_stay_unescaped():
    text = "finance.mrr_monthly at 10:30, e.g. today, ask @anna."
    page = _plain_render(_draft(text))
    body = page.markdown.split("\n\n")[-1].strip()
    assert body == "finance.mrr\\_monthly at 10:30, e.g. today, ask @anna."
    assert _hrefs(page.markdown) == []
    parser = _Text()
    parser.feed(_html(page.markdown))
    assert text in " ".join("".join(parser.parts).split())


def test_repeated_sentence_gets_distinct_ids():
    page = _plain_render(_draft("Same text.", "Same text."))
    assert len(page.record["order"]) == 2 and len(set(page.record["order"])) == 2
    assert all(re.fullmatch(r"bs_[0-9a-f]{16}", s) for s in page.record["order"])
    assert page.record["sentences"][page.record["order"][0]]["item_ids"] == ["i1"]


def test_repeated_across_in_short_and_body_is_occurrence_aware():
    page = _plain_render(_draft("Same.", in_short=["Same."]))
    assert len(set(page.record["order"])) == 2


def test_hostile_heading_title_and_in_short_are_escaped():
    draft = _draft("Ok.", in_short=["<b>x</b>"], title="<i>t</i>")
    draft.sections[0].heading = "<u>h</u>"
    _, tags = _shown(_plain_render(draft).markdown)
    assert not {"b", "i", "u"} & set(tags)


def test_links_only_from_entities():
    entity = Entity("e1", "Snowflake", "data_source", "https://x.test/connections/c1")
    sentence = Sentence("Data lands in Snowflake daily, see https://evil.test/x.", ("i1",), ("e1",))
    page = _plain_render(_draft(sentence), entities={"e1": entity})
    assert _hrefs(page.markdown) == ["https://x.test/connections/c1"] * 2
    invented = Sentence("Data lands in Snowflake daily.", ("i1",), ("e9",))
    assert _hrefs(_plain_render(_draft(invented), entities={"e1": entity}).markdown) == []
    assert _hrefs(_plain_render(_draft(sentence)).markdown) == []
    wrong_case = Sentence("data lands in snowflake.", ("i1",), ("e1",))
    assert _hrefs(_plain_render(_draft(wrong_case), entities={"e1": entity}).markdown) == []


def test_markdown_link_text_in_model_output_is_not_a_link():
    page = _plain_render(_draft("See [x](http://evil.test) now."))
    assert "[x](http://evil.test)" not in page.markdown
    assert _hrefs(page.markdown) == []


def test_no_ids_dates_or_source_lines():
    page = _plain_render(_draft("MRR is monthly.", in_short=["Short."]))
    for banned in ("mem_", "Sources", "What changed", "Summary written by Agnes", "i1"):
        assert banned not in page.markdown
    assert not re.search(r"\d{4}-\d{2}-\d{2}", page.markdown)


def test_no_twin_line_on_pages():
    assert "What everyone knows" not in _plain_render(_draft("A.")).markdown


def test_in_short_label_and_in_order():
    page = _plain_render(_draft("Body.", in_short=["One.", "Two."]))
    assert "**In short:** One. Two." in page.markdown
    assert len(page.record["order"]) == 3
    assert "In short" not in _plain_render(_draft("Body.")).markdown


def test_page_content_is_markdown_only():
    from src.brain_pages.publish import _content

    page = _plain_render(_draft("Body.", in_short=["Short."]))
    assert _content(page.markdown) == {"markdown": page.markdown}


def test_markdown_paragraph_never_starts_a_list():
    page = _plain_render(_draft("- not a bullet.", "x"))
    assert "\n\\- not a bullet." in page.markdown
    for text, expected in (
        ("+ plus.", "\\+ plus."),
        ("12. twelve.", "12\\. twelve."),
        ("3) three.", "3\\) three."),
        ("* star.", "\\* star."),
    ):
        assert f"\n{expected}" in _plain_render(_draft(text)).markdown
    assert "a - b" in _plain_render(_draft("a - b")).markdown


def test_empty_sentence_is_not_recorded():
    page = _plain_render(_draft("  ", "Real.", in_short=[" "]))
    assert len(page.record["order"]) == 1
    assert "In short" not in page.markdown
    assert _plain_render(_draft(" ")).markdown == "# MRR\n\n## Where it comes from\n"
