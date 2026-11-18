from __future__ import annotations

import re
from html.parser import HTMLParser

import pytest

from src.artifacts.sheets.errors import SheetInputError
from src.artifacts.sheets.render import cell_style, column_width, render_html, safe_link

_ALLOWED_STYLE = re.compile(
    r"^(?:(?:font-weight:700|font-style:italic|text-decoration:underline|color:#[0-9a-f]{6}"
    r"|background:#[0-9a-f]{6}|text-align:(?:left|center|right|justify)|width:\d+px)(?:;|$))+$"
)
HOSTILE_TEXT = '<script>alert(1)</script>"><img src=x onerror=alert(1)></style><style>*{x:y}'
HOSTILE_NAME = "</style><script>alert(2)</script>'\""


class FakeModel:
    def __init__(self, sheets, cells, links=None, widths=None):
        self.sheets = sheets
        self.cells = cells
        self.links = links or {}
        self.widths = widths or {}

    def get_worksheets_properties(self):
        return [{"name": name, "state": state} for name, state in self.sheets]

    def get_all_cells(self):
        return list(self.cells)

    def get_formatted_cell_value(self, sheet, row, column):
        return self.cells[(sheet, row, column)].get("text", "")

    def get_cell_value(self, sheet, row, column):
        return self.cells[(sheet, row, column)].get("value")

    def get_cell_style(self, sheet, row, column):
        return self.cells[(sheet, row, column)].get("style", {})

    def get_links(self, sheet):
        return self.links.get(sheet, [])

    def get_column_width(self, sheet, column):
        return self.widths.get((sheet, column), 90.0)


class Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict]] = []
        self.data: list[str] = []
        self.styles: list[str] = []
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self._in_style = tag == "style"

    def handle_endtag(self, tag):
        if tag == "style":
            self._in_style = False

    def handle_data(self, data):
        (self.styles if self._in_style else self.data).append(data)


def _parse(document: str) -> Collector:
    collector = Collector()
    collector.feed(document)
    collector.close()
    return collector


def _hostile_model() -> FakeModel:
    cells = {
        (0, 1, 1): {"text": HOSTILE_TEXT, "value": HOSTILE_TEXT},
        (0, 1, 2): {
            "text": "styled",
            "value": "styled",
            "style": {
                "font": {"b": True, "i": True, "u": True, "color": "red;background:url(https://evil.example/x)"},
                "fill": {"color": "#00FF00"},
                "alignment": {"horizontal": "center;position:fixed"},
            },
        },
        (0, 2, 1): {"text": "js", "value": "js"},
        (0, 2, 2): {"text": "data", "value": "data"},
        (0, 3, 1): {"text": "ok", "value": "ok"},
        (0, 3, 2): {"text": "12.50", "value": 12.5, "style": {"font": {"color": [1, 0.5]}}},
        (1, 1, 1): {"text": "hidden value", "value": "hidden value"},
    }
    links = {
        0: [
            {"row": 2, "column": 1, "type": "External", "target": "javascript:alert(1)"},
            {"row": 2, "column": 2, "type": "External", "target": "data:text/html,<script>alert(1)</script>"},
            {"row": 3, "column": 1, "type": "External", "target": 'https://ok.example/a?b="c"onmouseover=x'},
        ]
    }
    widths = {(0, 1): float("nan"), (0, 2): 1e9}
    return FakeModel([(HOSTILE_NAME, "visible"), ("Secret", "hidden")], cells, links, widths)


def test_hostile_cell_text_links_styles_and_names_render_inert():
    document = render_html(_hostile_model(), HOSTILE_NAME, 1_000_000, resolve_color=lambda colour: "#fff;x:y")
    parsed = _parse(document)
    tags = {tag for tag, _ in parsed.tags}
    assert "script" not in tags and "img" not in tags
    assert sum(1 for tag, _ in parsed.tags if tag == "style") == 1
    for _tag, attrs in parsed.tags:
        assert not any(name.startswith("on") for name in attrs)
        if "style" in attrs:
            assert _ALLOWED_STYLE.match(attrs["style"]), attrs["style"]
    anchors = [attrs for tag, attrs in parsed.tags if tag == "a"]
    assert anchors == [{"href": 'https://ok.example/a?b="c"onmouseover=x', "rel": "noopener noreferrer"}]
    assert HOSTILE_TEXT in parsed.data
    assert parsed.data.count(HOSTILE_NAME) == 3
    assert "hidden value" in parsed.data
    assert "2 sheets" in parsed.data
    styles = "".join(parsed.styles)
    assert "evil.example" not in styles and "alert" not in styles
    assert "width:800px" in document and "width:90px" in document


@pytest.mark.parametrize(
    "target",
    [
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        " javascript:alert(1)",
        "java\tscript:alert(1)",
        "data:text/html,x",
        "vbscript:x",
        "http:/no-host",
        "//evil.example/x",
        "https://ok.example/\\evil",
        None,
    ],
)
def test_only_absolute_http_links_survive(target):
    assert safe_link(target) is None


def test_a_failing_link_lookup_is_not_hidden():
    model = FakeModel([("S", "visible")], {(0, 1, 1): {"text": "x", "value": "x"}})

    def broken(sheet):
        raise RuntimeError("links unavailable")

    model.get_links = broken
    with pytest.raises(RuntimeError):
        render_html(model, "t", 1_000_000)


def test_style_and_width_allowlist():
    assert safe_link("https://ok.example/a") == "https://ok.example/a"
    assert cell_style({"font": {"color": "#12345g"}, "fill": {"color": "#ffffff;x"}}) == ""
    assert cell_style({"font": {"b": "yes", "color": "#ABCDEF"}}) == "color:#abcdef"
    assert cell_style({"alignment": {"horizontal": "general"}}) == ""
    assert column_width(-5) == 24 and column_width(True) == 90 and column_width("9") == 90


def test_page_over_the_html_cap_is_refused_naming_the_limit():
    wide = FakeModel([("S", "visible")], {(0, 1048576, 16384): {"text": "x", "value": "x"}})
    with pytest.raises(SheetInputError) as refused:
        render_html(wide, "t", 30 * 1024 * 1024)
    assert refused.value.code == "sheet_limit" and refused.value.limit == "max_html_bytes"
    rows = {(0, row, 1): {"text": "y" * 200, "value": "y"} for row in range(1, 200)}
    with pytest.raises(SheetInputError) as refused:
        render_html(FakeModel([("S", "visible")], rows), "t", 20_000)
    assert refused.value.limit == "max_html_bytes"
