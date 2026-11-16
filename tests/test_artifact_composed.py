from __future__ import annotations

import pytest

from src.artifacts import composed, composed_content
from src.artifacts.errors import ArtifactError


@pytest.mark.parametrize(
    "fragment",
    [
        "<p>a</p><script>alert(1)</script>",
        '<p style="color:red">a</p>',
        '<p onclick="steal()">a</p>',
        '<a href=" JaVa&#10;script:alert(1)">a</a>',
        '<img src="data:text/html;base64,PHNjcmlwdD4=">',
        '<iframe src="https://example.com"></iframe>',
        "<style>p{}</style>",
        "<svg><script>alert(1)</script></svg>",
    ],
)
def test_content_outside_the_allow_list_is_refused(fragment):
    with pytest.raises(ArtifactError) as refused:
        composed_content.normalize(fragment)

    assert refused.value.code == "content_grammar"


def test_a_dataset_cannot_close_its_script_element_in_the_compiled_page():
    parts = composed.Parts(
        design={"system": None, "bundle": None, "css": ""},
        behaviour="",
        content=composed_content.normalize('<p>x</p><agnes-chart data="rows" x="a" y="b"></agnes-chart>'),
        data={"rows": [{"a": "</script><script>alert(1)</script>", "b": 1}]},
    )

    page = composed.compile_html(parts, "T", composed.ResolvedDesign(css="", fonts="", chart_library=False))

    assert page.count("<script") == page.count("</script>")
    assert "</script><script>alert(1)" not in page
    assert "&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_names_and_ids_with_a_trailing_newline_and_too_deep_content_are_refused():
    with pytest.raises(ArtifactError):
        composed.check_dataset_name("phases\n")
    with pytest.raises(ArtifactError) as refused:
        composed_content.normalize('<p id="b1\n">x</p>')
    assert refused.value.code == "content_grammar"
    with pytest.raises(ArtifactError) as deep:
        composed_content.normalize("<div>" * 300 + "x" + "</div>" * 300)
    assert deep.value.code == "content_grammar"


def test_a_large_dataset_is_cut_in_the_reading_markdown():
    rows = [{"n": index, "label": "x" * 50} for index in range(5000)]
    parts = composed.Parts(
        design={"system": None, "bundle": None, "css": ""}, behaviour="", content="<p>x</p>", data={"big": rows}
    )

    reading = composed.reading_markdown(parts, "T")

    assert len(reading) < composed.READING_DATASET_CHARS + 2000
    assert "of 5000 rows; read the whole dataset with artifact_part_read" in reading
