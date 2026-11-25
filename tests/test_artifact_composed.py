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


def test_dataset_key_order_does_not_change_the_compiled_page_and_parts_read_as_json():
    from src.artifacts.composed_publish import ComposedArtifacts, Loaded

    raw = {"content": '<agnes-table data="rows"></agnes-table>', "data": {"rows": [{"b": 1, "a": 2}], "s": "true"}}
    parts = composed.parse_parts(raw)
    reloaded = composed.Parts(
        design=parts.design,
        behaviour=parts.behaviour,
        content=parts.content,
        data={name: composed.canonical_value(value) for name, value in reversed(list(parts.data.items()))},
    )
    design = composed.ResolvedDesign(css="", fonts="", chart_library=False)

    assert composed.compile_html(parts, "T", design) == composed.compile_html(reloaded, "T", design)
    loaded = Loaded(parts=parts, manifest={"data": {"s": "x"}}, manifest_sha256="m", rows=[])
    assert ComposedArtifacts(None).part(loaded, "data", "s")["text"] == '"true"'


def test_author_css_comments_are_stripped_like_a_browser_including_unterminated_ones():
    assert composed.css_classes("/* a" * 2_000 + ".x{}#y{}") == set()
    assert composed.css_classes("/* .gone */ .kept{} /* .open") == {"kept"}


def test_paths_that_are_not_composed_work_without_the_parts_repository(monkeypatch):
    from src.artifacts import composed_publish, transfer_export
    from src.repository_errors import RequiresPostgresBackend

    def unavailable():
        raise RequiresPostgresBackend("artifact_parts")

    monkeypatch.setattr("src.repositories.artifact_parts_repo", unavailable)
    monkeypatch.setattr("src.artifacts.artifact_edit.enabled", lambda: True)
    composed = composed_publish.ComposedArtifacts(None)

    assert composed.manifest_row("a1", 1) is None and composed.load("a1", 1) is None
    assert composed.lock_state("a1") == {"locked": False}
    assert composed_publish.sweep_parts(store=None, grace_seconds=0) == 0
    assert transfer_export._composed_parts(None, "a1", 1, "base") is None
    composed_publish.enforce_look(None, "a1", None)
    composed_publish.enforce_head_look(None, "a1", 1)


def _composed_addresses(content: str, data: dict) -> tuple[dict, list[dict]]:
    from src.artifacts.sections import build_rows, outline_of
    from src.artifacts.span_sections import composed_sections

    parts = composed.Parts(design={}, behaviour="", content=composed_content.normalize(content), data=data)
    reading = composed.reading_markdown(parts, "Plan")
    rows = build_rows(outline_of(reading.encode("utf-8"), "composed_reading", {"math": False}), [], None, "ap_x", 1)
    root = composed_content.parse(parts.content)
    return composed_sections(root, rows, *composed.generated_headings(parts)), rows


def _id(rows: list[dict], plain: str, nth: int = 0) -> str:
    return [row["id"] for row in rows if row["plain"] == plain][nth]


def test_an_authored_datasets_heading_maps_and_the_generated_one_does_not():
    addresses, rows = _composed_addresses(
        '<h1 id="t">Plan</h1><h2 id="d">Datasets</h2><p id="p">Where the numbers come from.</p>',
        {"phases": [{"phase": "Build", "weeks": 3}]},
    )

    assert [(row["level"], row["plain"]) for row in rows] == [
        (1, "Plan"),
        (2, "Datasets"),
        (2, "Datasets"),
        (3, "phases"),
    ]
    authored = _id(rows, "Datasets")
    assert addresses == {"t": _id(rows, "Plan"), "d": authored, "p": authored}
    assert _id(rows, "Datasets", 1) not in addresses.values() and _id(rows, "phases") not in addresses.values()


def test_a_container_spanning_two_sections_has_no_section_the_generated_title_is_skipped_and_a_br_is_a_space():
    addresses, rows = _composed_addresses(
        '<section id="s"><h2 id="a">A</h2><p id="pa">first</p><h2 id="b">B<br>side</h2><p id="pb">second</p></section>',
        {},
    )

    a, b = _id(rows, "A"), _id(rows, "B side")
    assert [(row["level"], row["plain"]) for row in rows] == [(1, "Plan"), (2, "A"), (2, "B side")]
    assert addresses == {"s": None, "a": a, "pa": a, "b": b, "pb": b}
    assert _id(rows, "Plan") not in addresses.values()
