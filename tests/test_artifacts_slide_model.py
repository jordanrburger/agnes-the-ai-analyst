"""The DOM-free slide-detection model (design spec §3 "Slide model").

Node descriptors mirror what ``present.js`` builds from the content root:
``{kind: "element"|"text", tag, level, isSlide, depth, parentIndex, text}``,
document order, ``depth`` 0 meaning a direct child of the content root.
"""

from __future__ import annotations

from tests._slide_model_js import run_model


def node(kind="element", tag=None, level=None, is_slide=False, depth=0, parent=None, text=None):
    return {
        "kind": kind,
        "tag": tag,
        "level": level,
        "isSlide": is_slide,
        "depth": depth,
        "parentIndex": parent,
        "text": text,
    }


def test_explicit_slides_at_depth():
    # <div>            (0, depth 0, not slide)
    #   <section class="slide">Alpha</section>   (1, depth 1, slide)
    #   <section class="slide">Beta</section>    (2, depth 1, slide)
    nodes = [
        node(tag="div", depth=0, parent=None),
        node(tag="section", is_slide=True, depth=1, parent=0),
        node(kind="text", depth=2, parent=1, text="Alpha"),
        node(tag="section", is_slide=True, depth=1, parent=0),
        node(kind="text", depth=2, parent=3, text="Beta"),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "explicit"
    assert len(result["slides"]) == 2
    # nodeIndexes is the slide mark's own subtree (itself + its descendants),
    # not the ancestor path — present.js derives the visible ancestor chain
    # from the DOM directly when it shows a slide.
    assert result["slides"][0]["nodeIndexes"] == [1, 2]
    assert result["slides"][1]["nodeIndexes"] == [3, 4]


def test_nested_slide_marks_fall_through():
    """A carousel using `.slide` for something unrelated, nested inside
    another `.slide`, must not collapse the document to one hidden page —
    rule 1 falls through to the next rule that yields >=2 slides."""
    nodes = [
        node(tag="section", is_slide=True, depth=0, parent=None),
        node(tag="div", is_slide=True, depth=1, parent=0),  # nested mark
        node(tag="hr", depth=0, parent=None),
        node(tag="section", depth=0, parent=None),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] != "explicit"
    assert result["rule"] == "hr"
    assert len(result["slides"]) == 2


def test_hr_runs():
    nodes = [
        node(tag="h1", level=1, depth=0, parent=None, text="Intro"),
        node(tag="hr", depth=0, parent=None),
        node(tag="p", depth=0, parent=None),
        node(tag="hr", depth=0, parent=None),
        node(tag="p", depth=0, parent=None),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "hr"
    assert len(result["slides"]) == 3
    assert result["slides"][0]["nodeIndexes"] == [0]
    assert result["slides"][1]["nodeIndexes"] == [2]
    assert result["slides"][2]["nodeIndexes"] == [4]


def test_heading_highest_repeated_level():
    # One h1 (occurs once, not a split point), three h2 (repeated -> split).
    nodes = [
        node(tag="h1", level=1, depth=0, parent=None, text="Title"),
        node(tag="h2", level=2, depth=0, parent=None, text="One"),
        node(tag="p", depth=0, parent=None),
        node(tag="h2", level=2, depth=0, parent=None, text="Two"),
        node(tag="p", depth=0, parent=None),
        node(tag="h3", level=3, depth=0, parent=None, text="sub"),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "heading"
    assert len(result["slides"]) == 3
    assert result["slides"][0]["nodeIndexes"] == [0]
    assert result["slides"][1]["nodeIndexes"] == [1, 2]
    assert result["slides"][2]["nodeIndexes"] == [3, 4, 5]


def test_preamble_before_first_heading_is_slide_1():
    nodes = [
        node(tag="p", depth=0, parent=None),
        node(tag="h2", level=2, depth=0, parent=None, text="A"),
        node(tag="p", depth=0, parent=None),
        node(tag="h2", level=2, depth=0, parent=None, text="B"),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "heading"
    assert len(result["slides"]) == 3
    assert result["slides"][0]["nodeIndexes"] == [0]
    assert result["slides"][0]["title"] is None


def test_title_then_one_section_is_two_slides():
    nodes = [
        node(tag="h1", level=1, depth=0, parent=None, text="Q3 revenue review"),
        node(tag="p", depth=0, parent=None),
        node(tag="h2", level=2, depth=0, parent=None, text="EMEA"),
        node(tag="p", depth=0, parent=None),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "heading"
    assert [s["nodeIndexes"] for s in result["slides"]] == [[0, 1], [2, 3]]


def test_single_wrapper_is_single():
    nodes = [
        node(tag="div", depth=0, parent=None),
        node(tag="p", depth=1, parent=0),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "single"
    assert len(result["slides"]) == 1
    # The whole document is the one slide.
    assert result["slides"][0]["nodeIndexes"] == [0, 1]


def test_bare_text_nodes_counted():
    nodes = [
        node(tag="h2", level=2, depth=0, parent=None, text="A"),
        node(kind="text", depth=0, parent=None, text="bare"),
        node(tag="h2", level=2, depth=0, parent=None, text="B"),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "heading"
    assert len(result["slides"]) == 2
    assert result["slides"][0]["nodeIndexes"] == [0, 1]
    assert result["slides"][1]["nodeIndexes"] == [2]


def test_titles():
    nodes = [
        node(tag="hr", depth=0, parent=None),
        node(tag="h2", level=2, depth=0, parent=None, text="First"),
        node(kind="text", depth=1, parent=1, text="First"),
        node(tag="hr", depth=0, parent=None),
        node(tag="p", depth=0, parent=None),
    ]
    result = run_model("M.detect(nodes)", nodes=nodes)
    assert result["rule"] == "hr"
    assert len(result["slides"]) == 2
    assert result["slides"][0]["title"] == "First"
    assert result["slides"][1]["title"] is None


# --- content-root choice (PR #2961 review, second round) -------------------


def test_content_root_prefers_a_single_article_inside_main():
    """``<main><article>…</article></main>`` has one ``main`` AND one
    ``article``; it used to count two candidates and fall back to ``<body>``,
    which made the whole document one slide."""
    assert run_model("M.pickRootTag(c)", c={"article": 1, "main": 1}) == "article"


def test_content_root_falls_back_to_main_then_body():
    assert run_model("M.pickRootTag(c)", c={"article": 2, "main": 1}) == "main"
    assert run_model("M.pickRootTag(c)", c={"article": 0, "main": 1}) == "main"
    assert run_model("M.pickRootTag(c)", c={"article": 2, "main": 2}) == "body"
    assert run_model("M.pickRootTag(c)", c={"article": 0, "main": 0}) == "body"


# --- narrowing must not drop a sibling's content (PR #2961 review, round 7) -


def child(kind="element", tag=None, chrome=False, is_slide=False, text=None, empty=False):
    return {"kind": kind, "tag": tag, "chrome": chrome, "isSlide": is_slide, "text": text, "empty": empty}


def test_siblings_are_content_free_blocks_on_a_meaningful_sibling():
    """``<header>Overview</header><article>…</article>`` — narrowing to the
    article would silently drop the header's content, so the check fails."""
    kids = [child(tag="header", empty=False), child(tag="article")]
    assert run_model("M.siblingsAreContentFree(k, 1)", k=kids) is False


def test_siblings_are_content_free_allows_chrome_or_whitespace_only_siblings():
    """An empty header, Agnes chrome, a never-rendered tag, and whitespace
    text beside the candidate all carry no content of their own, so
    narrowing to the article is safe."""
    kids = [
        child(tag="header", empty=True),
        child(tag="div", chrome=True),
        child(tag="script"),
        child(kind="text", text="   "),
        child(tag="article"),
    ]
    assert run_model("M.siblingsAreContentFree(k, 4)", k=kids) is True


def test_descends_through_a_single_container_wrapper():
    kids = [
        child(kind="text", text="\n  "),
        child(tag="div"),
        child(tag="script"),
        child(tag="div", chrome=True),
        child(kind="text", text="  "),
    ]
    assert run_model("M.singleContainerChild(k)", k=kids) == 1


def test_does_not_descend_past_content_or_non_containers():
    # two real children
    assert run_model("M.singleContainerChild(k)", k=[child(tag="div"), child(tag="div")]) == -1
    # a single non-container child (a heading is content, not a wrapper)
    assert run_model("M.singleContainerChild(k)", k=[child(tag="h1")]) == -1
    # a bare text node beside the wrapper is content
    kids = [child(kind="text", text="Intro"), child(tag="section")]
    assert run_model("M.singleContainerChild(k)", k=kids) == -1
    # a lone explicit slide mark stays a slide rather than being split
    assert run_model("M.singleContainerChild(k)", k=[child(tag="section", is_slide=True)]) == -1
    for tag in ("div", "section", "main", "article"):
        assert run_model("M.singleContainerChild(k)", k=[child(tag=tag)]) == 0


# --- exit restores only what the presenter added (PR #2961 review) ---------


OWN = ["agnes-presenting", "agnes-present-scroll"]


def test_html_class_exit_is_byte_identical_when_the_author_changed_nothing():
    assert run_model("M.classAttrWithout(o, c, own)", o=None, c="agnes-presenting", own=OWN) is None
    assert run_model("M.classAttrWithout(o, c, own)", o="", c="agnes-presenting", own=OWN) == ""
    current = "a b agnes-presenting agnes-present-scroll"
    assert run_model("M.classAttrWithout(o, c, own)", o="  a   b ", c=current, own=OWN) == "  a   b "


def test_html_class_exit_keeps_author_changes_made_while_presenting():
    # author added "dark" and removed "a" during the presentation
    assert run_model("M.classAttrWithout(o, c, own)", o="a b", c="b agnes-presenting dark", own=OWN) == "b dark"
    # author removed every class of its own
    assert run_model("M.classAttrWithout(o, c, own)", o="a", c="agnes-presenting", own=OWN) == ""
    # author added a class to an html that had no class attribute
    assert run_model("M.classAttrWithout(o, c, own)", o=None, c="agnes-presenting x", own=OWN) == "x"
