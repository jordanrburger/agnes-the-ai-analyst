"""A general question gets an answer, not a discovery pass — and "a picture"
gets a picture.

Observed on a live instance (2026-09-22), the same question in two harnesses.
Asked "can you make me a picture of the various consumption models of a
custom proposal generation AI solution?" — a question naming no table,
document, client or figure of the organization — the Agnes web chat opened
with a glossary search and a knowledge search (the second alone took 7.6 s
and returned chunks of an unrelated board deck), led its answer with a
paragraph about what the semantic layer does not define, drew two mermaid
flowcharts and closed with a ``sources`` block of assumptions. A plain
assistant with no tools answered the same question faster, as a designed
illustration, with no preface — and the people comparing the two called the
grounded answer "less great". Nothing in the prompt was wrong by its own
terms: every rule it carries says how to find the folder, read the file and
cite the source, and none said when NOT to.

Re-run with the new rule delivered in-band on a live instance: zero tool
calls, an inline ``<svg>`` infographic of six models on a
predictable-to-value axis, the organization caveat gone from the opening
line. That run is the evidence; a prompt cannot be proven by a unit test, so
what this file pins is the CONTRACT reaching every carrier:

1. ``config/claude_md_template.txt`` — the server-rendered default, for the
   chat sandbox (``is_sandbox=True``) and a laptop (``agnes init``).
2. ``app/initial_workspace_default/CLAUDE.md`` — the bundled chat-sandbox
   fallback, pinned byte-equal to the sandbox render like the "Charts"
   section (CONTRIBUTING.md sync-map row).
3. ``app/chat/agent_profile.py::GENERAL_QUESTION_RAILS`` — a persona
   REPLACES the file wholesale, so a rule that lives only in the file never
   reaches a persona-backed agent (the #2590 lesson, one section over).
"""

from __future__ import annotations
from app.instance_config import with_brand

import re

import pytest

from app.chat import agent_profile
from app.chat.sources import parse_claims
from app.chat.types import Surface
from tests.test_agent_profile_spawn import _agent_row
from tests.test_chat_answer_provenance_and_charts import (
    SERVER_DEFAULT_TEMPLATE,
    WORKSPACE_CLAUDE_MD,
    _collapse_ws,
    _read,
    _rendered_server_default_claude_md,
    _section,
)

GENERAL_HEADING = "General questions — answer first, then offer to check"
PICTURES_HEADING = "Pictures and illustrations"


def _general_carriers() -> dict[str, str]:
    """``{carrier name: section body}`` for every place the rule has to be."""
    return {
        "bundled CLAUDE.md": _section(_read(WORKSPACE_CLAUDE_MD), GENERAL_HEADING),
        "server default (sandbox)": _section(_rendered_server_default_claude_md(is_sandbox=True), GENERAL_HEADING),
        "server default (laptop)": _section(_rendered_server_default_claude_md(is_sandbox=False), GENERAL_HEADING),
        "persona rail": _section(with_brand(agent_profile.GENERAL_QUESTION_RAILS), GENERAL_HEADING),
    }


# ── The rule itself, on every carrier ───────────────────────────────────────


def test_every_carrier_tells_the_agent_when_not_to_search():
    """The whole point: a discovery pass is the default everywhere else in
    the prompt, so the exception has to be stated, bounded and placed."""
    for name, section in _general_carriers().items():
        text = _collapse_ws(section)
        assert "Do not open with a discovery pass" in text, f"{name}: the rule must forbid the reflexive search"
        assert "no document search, no knowledge search, no catalog call" in text, (
            f"{name}: name the calls that are NOT to be made, or the model picks one anyway"
        )
        assert "One glossary lookup" in text, (
            f"{name}: the one cheap, binding check is allowed — a governed term still wins"
        )
        assert "ONE sentence at the END" in text and "never as the opening line" in text, (
            f"{name}: the caveat about the organization's own definition goes last, not first — "
            "the preface was half of what made the grounded answer read as worse"
        )


def test_every_carrier_keeps_organization_questions_on_the_full_rails():
    """The rule is an exception, not a loophole: the moment a question names
    something of the organization it is back on find-the-folder and cite."""
    for name, section in _general_carriers().items():
        text = _collapse_ws(section)
        assert "it is not a general question" in text, (
            f"{name}: the rule must say where it stops — a client, a document, a figure someone saw"
        )
        assert '"our pricing"' in text, f"{name}: the tell-tale organization referent has to be named"


def test_every_carrier_teaches_the_one_line_sources_block():
    """A general answer still ends with provenance — one ``assumption:`` line
    saying nothing of the organization's data was consulted — and the line
    must actually parse, or the example teaches a shape that renders as
    "origin not stated"."""
    for name, section in _general_carriers().items():
        fences = re.findall(r"```sources\n(.*?)```", section, re.DOTALL)
        assert len(fences) == 1, f"{name}: exactly one worked example of the one-line block"
        claims = parse_claims(fences[0])
        assert len(claims) == 1, f"{name}: the block is ONE line"
        (claim,) = claims
        assert claim.kind == "assumption", f"{name}: nothing was read or queried, so the only honest kind is assumption"
        assert claim.origin == "judgment", f"{name}: the origin badge must be the closed-vocabulary 'judgment'"
        assert "general knowledge" in claim.ref, f"{name}: the statement has to say what the answer rests on"
        assert claim.why, f"{name}: a why the reader can check, same contract as every other assumption line"


def test_every_carrier_cites_a_glossary_term_it_actually_used():
    """The one lookup the rule allows can return something. When it does and
    the answer leans on it, the "nothing of ours was consulted" line is false
    and the citation is missing: the provenance contract files a looked-up
    term as `glossary:`, never as an assumption (review on this PR)."""
    for name, section in _general_carriers().items():
        text = _collapse_ws(section)
        assert "cite it as a `glossary:` line" in text, f"{name}: a governed term the answer used is a source"
        assert "not an assumption" in text, f"{name}: say why it cannot ride on the assumption line"


def test_no_carrier_promises_what_the_chat_shows_for_the_block():
    """An assumption-only block still renders "Sources — none declared", the
    reason sitting in the collapsed Assumptions row (``renderSourcesChips``),
    and a reply carrying a picture shows that row regardless
    (``_bubbleHasFigure`` counts an svg). The first draft told the agent the
    reader would see "nothing of ours was consulted" instead: a claim about
    the UI that the UI does not keep, which is the overclaim the provenance
    rails exist to prevent (review on this PR)."""
    for name, section in _general_carriers().items():
        assert "rather than an oversight" not in _collapse_ws(section), f"{name}: do not describe the rendering"


# ── Pictures: the channel the chat renders that is neither chart nor diagram ─


def test_the_sandbox_render_names_the_picture_channel():
    """Inline ``<svg>`` is the only visual a chat reply can carry that is not
    a matplotlib chart or a mermaid block — see
    test_chat_answer_provenance_and_charts for why that channel exists at
    all. A request for "a picture" used to land on the Diagrams rule and come
    back as a flowchart of boxes; the section has to name the third kind and
    say how to draw it so the sanitizer keeps it."""
    section = _collapse_ws(_section(_rendered_server_default_claude_md(is_sandbox=True), PICTURES_HEADING))
    assert "inline `<svg>`" in section
    assert 'viewBox="0 0 960 540"' in section, "the one size the chat's responsive-SVG pass expects"
    assert 'width="960" height="540"' in section, (
        "measured in the live chat: a short reply's bubble is shrink-to-fit, so an svg with only a "
        "viewBox (or width=100%) rendered at the text's width, 534 of 880 px; the absolute width is "
        "what fills the column, and the chat's max-width caps it"
    )
    assert "shrinks to the width of the text around it" in section, "say what happens without it"
    assert "`data:` URIs" in section, "the failing alternative has to be named to be refused"
    assert "neither is an illustration" in section, "a picture is not a chart and not a diagram — say so"
    assert "not a poster" in section, "bound the size, or the reply is a 60 s stream of markup"
    assert "labeled" in section and "labelled" not in section, "American English, per the prompt's own rule"


def test_the_laptop_render_tells_the_agent_to_act_on_its_surface():
    """A terminal has no SVG renderer: the laptop render must not promise the
    inline channel unconditionally, same pattern as the Charts section."""
    section = _collapse_ws(_section(_rendered_server_default_claude_md(is_sandbox=False), PICTURES_HEADING))
    assert "in a **chat**" in section and "in a **terminal**" in section
    assert 'width="960" height="540"' in section, "the same root attributes on both surfaces"
    assert "tell the user the path" in section, "a file path IS reachable outside a chat surface — say so"
    assert "the chat renders it in place" not in section.split("in a **chat**")[0], (
        "the sandbox-only claim must not precede the surface split on a laptop"
    )


def test_the_persona_rail_names_the_picture_channel_too():
    rail = _collapse_ws(with_brand(agent_profile.GENERAL_QUESTION_RAILS))
    assert "inline `<svg>`" in rail
    assert 'viewBox="0 0 960 540" width="960" height="540"' in rail
    assert "neither is an illustration" in rail


# ── Drift guards: bundled file == sandbox render ───────────────────────────


@pytest.mark.parametrize("heading", [GENERAL_HEADING, PICTURES_HEADING])
def test_the_bundled_file_matches_the_sandbox_render(heading: str):
    bundled = _section(_read(WORKSPACE_CLAUDE_MD), heading)
    rendered = _section(_rendered_server_default_claude_md(is_sandbox=True), heading)
    assert bundled == rendered, (
        f"the {heading!r} section differs between {WORKSPACE_CLAUDE_MD} and "
        f"{SERVER_DEFAULT_TEMPLATE}'s is_sandbox=True render — keep them identical"
    )


# ── The persona carrier is wired, not just defined ─────────────────────────


def test_the_persona_rail_is_appended_to_every_persona(monkeypatch):
    """Ungated, like the file-delivery rails: there is no instance where a
    general question is better served by a search returning chunks about
    something else. Ordered after the document rails (it is their exception)
    and before the file rails (which it does not change)."""
    monkeypatch.setenv("AGNES_FACTS_ENABLED", "0")
    md = agent_profile.build_profile(_agent_row(system_prompt="You write poems."), surface=Surface.WEB).claude_md
    assert with_brand(agent_profile.GENERAL_QUESTION_RAILS) in md
    assert md.index(with_brand(agent_profile.DOCUMENT_SEARCH_RAILS)) < md.index(
        with_brand(agent_profile.GENERAL_QUESTION_RAILS)
    )
    assert md.index(with_brand(agent_profile.GENERAL_QUESTION_RAILS)) < md.index(
        with_brand(agent_profile.FILE_DELIVERY_RAILS)
    )


def test_the_persona_rail_says_it_holds_regardless_of_the_persona():
    """Every appended rail opens with the same sentence, so an author reading
    their persona's rendered prompt knows which parts they cannot remove."""
    assert "holds regardless of the persona" in _collapse_ws(with_brand(agent_profile.GENERAL_QUESTION_RAILS))


def test_a_persona_is_told_to_file_and_tell_only_on_postgres(monkeypatch):
    from src import repositories

    monkeypatch.setenv("AGNES_FACTS_ENABLED", "0")
    row = _agent_row(system_prompt="You write poems.")
    monkeypatch.setattr(repositories, "use_pg", lambda: False)
    assert "report_cant_answer" not in agent_profile.build_profile(row, surface=Surface.WEB).claude_md
    monkeypatch.setattr(repositories, "use_pg", lambda: True)
    assert (
        with_brand(agent_profile.CANT_ANSWER_RAILS) in agent_profile.build_profile(row, surface=Surface.WEB).claude_md
    )
