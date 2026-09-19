"""An agent TEMPLATE and a running AGENT are two objects with one noun in
common, and until TCRD-282 they also shared one robot glyph — on the Library's
Agent-templates band, the rail's Agents link and the chat's agent picker at
once. The noun stays ("Agent template" is decided); the MARK is what now tells
them apart: a template wears a sheet-with-a-face (the document that describes
a role), a running agent keeps the robot.

Pinned in every file the mark lives in, because a kind's glyph has two
sources by design — the `kind_glyph` macro is the original and
`static/js/kind_glyph.js` its transcription — and the JS copy once fell six
kinds behind (see tests/test_web_library.py's `definitions` pin, which this
follows).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MACRO = ROOT / "app/web/templates/macros/_catalog_card.html"
JS = ROOT / "app/web/static/js/kind_glyph.js"
ROUTER = ROOT / "app/web/router.py"
# The Library row-gathering body (incl. `_SECTION_KINDS` and the installed
# agent-template sweep this file greps) moved into app/library_model.py.
LIBRARY_MODEL = ROOT / "app/library_model.py"
SKILLS = ROOT / "app/web/templates/skills.html"
DETAIL = ROOT / "app/web/templates/marketplace_item_detail.html"

# The sheet (folded corner) and the face inside it — the two strokes that make
# the drawing a template rather than either of its parents ('doc', 'agent').
SHEET = 'd="M6 3h8l4 4v14H6z"'
FACE = '<rect x="8.5" y="12" width="7" height="5" rx="1.5"'
# The running agent's robot, which must stay exactly where it was.
ROBOT = 'd="M12 4v4M8.5 13h.01M15.5 13h.01"'


def _macro_branch(kind: str) -> str:
    src = MACRO.read_text(encoding="utf-8")
    m = re.search(rf"\{{%- elif kind == '{kind}' -%\}}(.*?)\{{%- (?:elif|else)", src, re.DOTALL)
    assert m, f"kind_glyph has no '{kind}' branch"
    return m.group(1)


def _js_entry(kind: str) -> str:
    src = JS.read_text(encoding="utf-8")
    m = re.search(rf"^  {kind}: '(<svg.*?</svg>)',$", src, re.MULTILINE)
    assert m, f"kind_glyph.js has no '{kind}' key"
    return m.group(1)


def test_the_template_glyph_is_in_both_sources_and_is_the_same_drawing():
    macro = _macro_branch("agent_template")
    js = _js_entry("agent_template")
    assert SHEET in macro and FACE in macro
    assert SHEET in js and FACE in js
    macro_svg = re.search(r"<svg.*?</svg>", macro, re.DOTALL).group(0)
    assert macro_svg == js, "the same drawing, not two drawings of the same idea"


def test_a_running_agent_keeps_the_robot():
    """`agent` is what /admin/access, the rail and the chat picker resolve —
    those are the running agents, and their mark is unchanged."""
    assert ROBOT in _macro_branch("agent")
    assert ROBOT in _js_entry("agent")
    assert SHEET not in _js_entry("agent")


def test_the_two_kinds_are_distinguishable_at_a_glance():
    assert _js_entry("agent") != _js_entry("agent_template")


def test_the_library_draws_templates_with_the_template_glyph():
    """The band head resolves its glyph through `_SECTION_KINDS`; each
    template row (swept or installed) names its glyph explicitly. Colour stays
    the agent hue on purpose — the two kinds are one family, told apart by
    shape."""
    src = LIBRARY_MODEL.read_text(encoding="utf-8")
    assert '"agent": ("agent", "agent_template"),' in src
    assert '{"plugin": "plugins", "agent": "agent_template"}.get(_etype, "doc")' in src
    installed = src.split('if (inst.get("type") or "").lower() != "agent":', 1)[1].split('type_key="agent"', 1)[0]
    assert 'glyph="agent_template"' in installed


def test_the_builder_type_card_and_the_detail_hero_agree():
    """/skills is where a template is authored and /marketplace/flea/<id> where
    it is read; both must show the mark the Library shows, or the thing changes
    shape between the three pages that hold it."""
    skills = SKILLS.read_text(encoding="utf-8")
    assert re.search(rf"^    agent: '<svg[^\n]*{re.escape(SHEET)}[^\n]*{re.escape(FACE)}", skills, re.MULTILINE)
    detail = DETAIL.read_text(encoding="utf-8")
    assert "glyph=('agent_template' if kind == 'agent' else None)" in detail
    assert "type_label=('Agent template' if kind == 'agent' else kind|capitalize)" in detail
