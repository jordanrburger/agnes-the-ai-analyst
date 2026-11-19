from __future__ import annotations


def test_the_daily_spend_cap_does_not_block_an_instance_without_the_postgres_ledger(monkeypatch):
    import app.instance_config as ic
    from connectors.sharepoint.facts_pass_limits import facts_spend_cap_state

    monkeypatch.setattr(ic, "_instance_config", {"extraction": {"facts": {}}})
    state = facts_spend_cap_state()
    assert state["status"] == "off"
    assert state["blocks_extraction"] is False
