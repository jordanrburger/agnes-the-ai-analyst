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
