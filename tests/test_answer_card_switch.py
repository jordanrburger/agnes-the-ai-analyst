from __future__ import annotations

from app import switches
from app.chat.answer_card import attach_card
from tests.test_chat_answer_provenance_and_charts import _rendered_server_default_claude_md

HEADING = "## Answer card"
ANSWER = (
    "Net revenue was 4.2M EUR in Q3 2026.\n\n"
    "```sources\ntable: finance_revenue\nkpi: Net revenue | 4.2M EUR | ↑ 6% vs Q2 2026\nperiod: Q3 2026\n"
    "compare: Q2 2026\nfilter: without intercompany | origin: judgment\n```"
)


def _switch_on(monkeypatch):
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "answer_card" or real(name))


def test_the_answer_card_section_renders_only_while_the_switch_is_on(monkeypatch):
    assert HEADING not in _rendered_server_default_claude_md(is_sandbox=True)
    _switch_on(monkeypatch)
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=True)
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=False)


def test_the_sources_carry_the_parsed_card_only_while_the_switch_is_on(monkeypatch):
    off: dict = {"declared": True, "claims": []}
    attach_card(off, ANSWER)
    assert "card" not in off
    _switch_on(monkeypatch)
    on: dict = {"declared": True, "claims": []}
    attach_card(on, ANSWER)
    attach_card(plain := {"declared": False, "claims": []}, "Maya Stone owns it.")
    assert on["card"] == {
        "label": "Net revenue",
        "value": "4.2M EUR",
        "change": "↑ 6% vs Q2 2026",
        "period": "Q3 2026",
        "compare": "Q2 2026",
        "filters": [{"text": "without intercompany", "origin": "judgment"}],
        "data_as_of": None,
    }
    assert "card" not in plain
