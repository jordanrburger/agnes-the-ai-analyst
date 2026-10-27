from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.artifacts import diagram_svg

CASES = json.loads((Path(__file__).parent / "fixtures" / "diagram_svg_cases.json").read_text(encoding="utf-8"))

OUTPUTS = json.loads((Path(__file__).parent / "fixtures" / "diagram_svg_outputs.json").read_text(encoding="utf-8"))
CAPTION = "Parní & <stroj> č"

SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 400">'
    '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
    '<path d="M0 0L10 5L0 10z" fill="#666666"/></marker></defs>'
    '<line x1="220" y1="60" x2="300" y2="60" stroke="#666666" marker-end="url(#arrow)"/></svg>'
)


def expand(entry: dict) -> str:
    repeat = entry.get("repeat")
    text = entry["svg"]
    if repeat:
        text = text.replace("{{R}}", repeat[0] * repeat[1])
        text = text.replace("{{C}}", (repeat[2] * repeat[1]) if len(repeat) > 2 else "")
    return text


@pytest.mark.parametrize("entry", CASES, ids=[entry["name"] for entry in CASES])
def test_the_shared_adversarial_cases(entry):
    text = expand(entry)
    if not entry["valid"]:
        with pytest.raises(diagram_svg.DiagramRejected):
            diagram_svg.sanitize_svg(text)
        return
    out = diagram_svg.sanitize_svg(text)
    for needle in entry.get("contains", []):
        assert needle in out
    for needle in entry.get("absent", []):
        assert needle not in out
    assert len(out.encode("utf-8")) <= diagram_svg.MAX_BYTES
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox=')


def test_ids_are_prefixed_per_insert_and_references_follow():
    first = diagram_svg.sanitize_svg(SVG, prefix="dAAAA1111")
    second = diagram_svg.sanitize_svg(SVG, prefix="dBBBB2222")
    assert 'id="dAAAA1111-arrow"' in first and 'marker-end="url(#dAAAA1111-arrow)"' in first
    assert 'id="dBBBB2222-arrow"' in second and 'marker-end="url(#dBBBB2222-arrow)"' in second
    assert 'id="arrow"' not in first and "url(#arrow)" not in first
    assert set(re.findall(r'id="([^"]+)"', first)).isdisjoint(re.findall(r'id="([^"]+)"', second))


def test_every_new_reference_kind_is_rewritten_with_the_ids():
    svg = next(entry["svg"] for entry in CASES if entry["name"].startswith("an illustration with"))
    first = diagram_svg.sanitize_svg(svg, prefix="dAAAA1111")
    second = diagram_svg.sanitize_svg(svg, prefix="dBBBB2222")
    ids = set(re.findall(r'\bid="([^"]+)"', first))
    references = set(re.findall(r"url\(#([^)]+)\)", first)) | set(re.findall(r'href="#([^"]+)"', first))
    assert len(references) >= 6 and references <= ids
    assert ids.isdisjoint(re.findall(r'\bid="([^"]+)"', second))


def test_a_prefix_that_would_outgrow_the_browser_id_limit_is_refused():
    with pytest.raises(diagram_svg.DiagramRejected):
        diagram_svg.sanitize_svg(SVG, prefix="d" * 10)
    assert diagram_svg.sanitize_svg(SVG, prefix="d" * 9)


def test_two_diagrams_without_a_given_prefix_get_different_ids():
    one = diagram_svg.build_figure("A", SVG)
    two = diagram_svg.build_figure("B", SVG)
    assert re.findall(r'id="([^"]+)"', one) != re.findall(r'id="([^"]+)"', two)


def test_the_figure_is_canonical_and_has_no_blank_line():
    figure = diagram_svg.build_figure("Parní stroj: pára <b>pohání</b> píst & kolo", SVG)
    assert figure.startswith('<figure class="agnes-diagram" data-agnes-diagram="1"><figcaption>')
    assert figure.endswith("</svg></figure>")
    assert "<b>" not in figure
    assert "Parní stroj: pára &lt;b&gt;pohání&lt;/b&gt; píst &amp; kolo" in figure
    assert not re.search(r"\n[ \t]*\n", figure)


def test_text_with_blank_lines_is_flattened():
    svg = SVG.replace("</defs>", '</defs><text x="1" y="1">a\n\n\nb</text>')
    figure = diagram_svg.build_figure("c", svg)
    assert not re.search(r"\n[ \t]*\n", figure)
    assert "a b" in figure


@pytest.mark.parametrize("caption", ["", "   ", "x" * 300, "a" + chr(0) + "b", "a" + chr(0x202E) + "b"])
def test_a_bad_caption_is_rejected(caption):
    with pytest.raises(diagram_svg.DiagramRejected):
        diagram_svg.build_figure(caption, SVG)


def test_the_models_bytes_are_never_passed_through():
    noisy = SVG.replace("<line ", '<line   stroke-width = "1"   ').replace("</svg>", "\n\n   </svg>")
    out = diagram_svg.sanitize_svg(noisy, prefix="dCCCC3333")
    assert "\n" not in out
    assert "   " not in out


def test_server_outputs_are_the_committed_fixture_the_browser_check_reads():
    valid = [entry for entry in CASES if entry["valid"]]
    assert sorted(OUTPUTS) == sorted(entry["name"] for entry in valid)
    for entry in valid:
        figure = diagram_svg.build_figure(CAPTION, expand(entry), prefix="dtest0000")
        assert figure == OUTPUTS[entry["name"]], entry["name"]
        assert not re.search(r"\n[ \t]*\n", figure), entry["name"]


class _Native:
    _model = "claude-opus-4-6"


class _AutoMode:
    _model = "claude-opus-4-6"

    def _get_strategies(self):
        return ["a", "b", "c"]


def test_the_output_cap_keeps_a_minimal_drawing_within_the_daily_limit(monkeypatch):
    from decimal import Decimal

    from src.artifacts import editor_assistant as core
    from src.artifacts import editor_assistant_diagram as diagram
    from src.artifacts import editor_assistant_spend as spend

    monkeypatch.setattr(spend, "daily_limit", lambda: Decimal(2))
    size = core.encoded_size(diagram.SYSTEM_PROMPT, diagram.OUTPUT_SCHEMA, diagram.build_prompt("Draw a cat", "", ""))
    caps = {}
    for label, extractor in (("native", _Native()), ("auto", _AutoMode())):
        cap = diagram.output_cap(extractor, extractor._model)
        caps[label] = cap
        assert diagram.MIN_OUTPUT_TOKENS <= cap <= diagram.MAX_OUTPUT_TOKENS
        bound = spend.reservation_bound(
            extractor._model,
            size,
            spend.worst_case_output_tokens(extractor, cap, diagram.MAX_ATTEMPTS),
            spend.max_attempts(extractor, diagram.MAX_ATTEMPTS),
        )
        assert bound <= Decimal(2)
    assert caps["native"] == diagram.MAX_OUTPUT_TOKENS
    assert diagram.MIN_OUTPUT_TOKENS < caps["auto"] < diagram.MAX_OUTPUT_TOKENS


def test_the_output_cap_counts_the_system_rules_and_document_actually_reserved(monkeypatch):
    from decimal import Decimal

    from src.artifacts import editor_assistant as core
    from src.artifacts import editor_assistant_diagram as diagram
    from src.artifacts import editor_assistant_spend as spend

    monkeypatch.setattr(spend, "daily_limit", lambda: Decimal(2))
    extractor = _AutoMode()
    system = diagram.SYSTEM_PROMPT + diagram.DOCUMENT_RULES
    prompt = diagram.build_prompt("Draw a cat", "", "", None, "ž" * 14400)
    cap = diagram.output_cap(extractor, extractor._model, system, prompt)
    assert diagram.MIN_OUTPUT_TOKENS <= cap < diagram.MAX_OUTPUT_TOKENS
    bound = spend.reservation_bound(
        extractor._model,
        core.encoded_size(system, diagram.OUTPUT_SCHEMA, prompt),
        spend.worst_case_output_tokens(extractor, cap, diagram.MAX_ATTEMPTS),
        spend.max_attempts(extractor, diagram.MAX_ATTEMPTS),
    )
    assert bound <= Decimal(2)
