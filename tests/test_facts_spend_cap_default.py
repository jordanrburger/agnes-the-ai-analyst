from __future__ import annotations

import pytest


class _Ledger:
    def cost_usd_since(self, **_: object) -> float:
        return 10.0


@pytest.mark.parametrize(
    ("postgres", "facts_config", "status", "cap_usd"),
    [
        (True, {}, "under_cap", 50.0),
        (True, {"daily_spend_cap_usd": 5}, "reached", 5.0),
        (True, {"daily_spend_cap_usd": 0}, "no_cap_set", None),
        (True, {"spend_cap_enabled": False}, "off", None),
        (False, {}, "off", None),
    ],
)
def test_daily_spend_cap_defaults(monkeypatch, postgres, facts_config, status, cap_usd):
    import app.instance_config as ic
    import src.repositories as repositories
    from connectors.sharepoint import facts_pass_limits
    from connectors.sharepoint.facts_pass_limits import facts_spend_cap_state

    monkeypatch.setattr(facts_pass_limits, "_spend_reading", None)

    monkeypatch.setattr(ic, "_instance_config", {"extraction": {"facts": facts_config}})
    monkeypatch.setattr(repositories, "llm_calls_repo", lambda: _Ledger())
    monkeypatch.setattr(repositories, "use_pg", lambda: postgres)
    state = facts_spend_cap_state()
    assert state["status"] == status
    assert state["cap_usd"] == cap_usd
    assert state["blocks_extraction"] is (status == "reached")
