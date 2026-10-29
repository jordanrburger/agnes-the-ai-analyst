from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

pytestmark = pytest.mark.pg_only

PERSON = "sp-person"
MODEL = "claude-haiku-4-5"


@pytest.fixture
def cap(monkeypatch):
    from app import instance_config

    state = {"usd": 0.04}
    real = instance_config.get_value

    def fake(*keys, default=None):
        if keys == ("personal_agent", "autonomous_budget_usd"):
            return state["usd"]
        return real(*keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", fake)
    return state


@pytest.fixture
def person(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import users_repo

    users_repo().create(id=PERSON, email=f"{PERSON}@example.com", name=PERSON)
    return PERSON


def test_reservation_refuses_over_cap_with_outstanding_unknown(person, cap):
    from src.personal_agent import spend

    first = spend.reserve(person, "pab_1", MODEL, 10000, 1000)
    second = spend.reserve(person, "pab_1", MODEL, 10000, 1000)
    assert first and second
    assert spend.reserve(person, "pab_1", MODEL, 10000, 1000) is None

    spend.mark_unknown(first)
    assert spend.reserve(person, "pab_1", MODEL, 10000, 1000) is None
    assert spend.month_state(person)["unknown_count"] == 1

    spend.settle(second, {"input_tokens": 100, "output_tokens": 10})
    spend.settle(second, {"input_tokens": 999999, "output_tokens": 999999})
    state = spend.month_state(person)
    assert state["settled_usd"] == pytest.approx(0.00015)
    assert spend.reserve(person, "pab_1", MODEL, 10000, 1000) is not None


def test_concurrent_reservations_never_exceed_cap(person, cap):
    from src.personal_agent import spend

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: spend.reserve(person, "pab_2", MODEL, 10000, 1000), range(8)))

    granted = [r for r in results if r]
    bound = spend.upper_bound_usd(MODEL, 10000, 1000)
    assert len(granted) == 2
    assert bound * len(granted) <= Decimal(str(cap["usd"]))


def test_budget_reported_exhausted_when_one_reservation_no_longer_fits(person, cap):
    from src.personal_agent import spend

    bound = spend.upper_bound_usd(MODEL, 10000, 1000)
    cap["usd"] = float(bound) * 1.5
    assert spend.month_state(person, MODEL)["exhausted"] is False

    assert spend.reserve(person, "pab_3", MODEL, 10000, 1000) is not None
    state = spend.month_state(person, MODEL)
    assert state["remaining_usd"] > 0
    assert state["exhausted"] is True


def test_upper_bound_prices_output_at_the_long_prompt_rate():
    from decimal import Decimal

    from src.llm_pricing import call_cost_usd
    from src.personal_agent import spend

    bound = spend.upper_bound_usd("claude-haiku-5-5", 150000, 1000)

    assert bound >= Decimal(str(call_cost_usd(model="claude-haiku-5-5", input_tokens=150000, output_tokens=1000)))
    assert bound >= Decimal(
        str(call_cost_usd(model="claude-haiku-5-5", cache_creation_tokens=150000, output_tokens=1000))
    )


def test_month_state_prices_with_the_wake_model_not_the_chat_pin(person, cap, monkeypatch):
    from app import switches
    from src.personal_agent import spend
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import agents_repo

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "personal_artifact_agent" else real(name)
    )
    binding = ensure_personal_agent(person)
    assert spend.month_state(person)["exhausted"] is False

    agents_repo().update(binding["agent_id"], model="claude-opus-5")

    assert spend.month_state(person)["exhausted"] is False
