from __future__ import annotations

from app import switches
from app.chat.answer_card import attach_card

ANSWER = (
    "Net revenue was 4.2M EUR in Q3 2026.\n\n"
    "```sources\ntable: finance_revenue\nkpi: Net revenue | 4.2M EUR | ↑ 6% vs Q2 2026\nperiod: Q3 2026\n"
    "compare: Q2 2026\nfilter: without intercompany | origin: judgment\n```"
)


def _switch_on(monkeypatch):
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "answer_card" or real(name))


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


def test_data_as_of_is_the_oldest_sync_and_unknown_when_a_table_is_unsynced_or_newer_than_the_answer(monkeypatch):
    from datetime import UTC, datetime

    from app.chat.answer_card import data_as_of
    from src import repositories

    synced = {"orders": datetime(2026, 11, 5, 6, tzinfo=UTC), "customers": datetime(2026, 11, 4, 6, tzinfo=UTC)}

    class Repo:
        def get_last_sync(self, table_id):
            return synced.get(table_id)

    monkeypatch.setattr(repositories, "sync_state_repo", Repo)
    assert data_as_of(["orders", "customers"], "2026-11-06T09:00:00+00:00") == "2026-11-04T06:00:00+00:00"
    assert data_as_of(["orders", "fx_rates"]) is None
    assert data_as_of(["orders"], datetime(2026, 11, 5, 5, tzinfo=UTC)) is None
