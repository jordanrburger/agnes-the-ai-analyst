"""The `/agents` builder tells its viewer about the limit that actually stops them.

Written from a real report: two people building agents were refused with
"You've reached your daily spend cap" in chat and "This agent has used its
budget for the month" in the builder, while the builder's Boundaries section
said "Monthly tokens: No cap" under a heading claiming an admin managed it.
Nothing on the page named the limit that had fired — `chat.daily_anthropic_
spend_usd`, one per person, instance-wide — so neither of them could tell
what had run out, or when it would come back.

The page now embeds that limit and the viewer's own spend against it
(``ag-limits-data``). The spend must be the SAME number the send gate compares
against, or the page would promise headroom the gate then refuses — so these
tests read it back through ``enforce_sender_limits`` rather than restating the
price formula.
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from app.chat.config import ChatConfig

ANALYST_EMAIL = "analyst@test.com"


@pytest.fixture(autouse=True)
def _fresh_counters():
    """The day's spend lives in the process-wide coordination singleton —
    start and end every test on an empty one."""
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _limits(body: str):
    m = re.search(r'<script type="application/json" id="ag-limits-data">(.*?)</script>', body, re.DOTALL)
    assert m, "ag-limits-data script tag not found in /agents page"
    return json.loads(m.group(1))


def _today_utc(limits: dict) -> dict:
    """``limits`` without ``as_of``, after checking it dates the figure to today (UTC)."""
    from datetime import UTC, datetime

    as_of = datetime.fromisoformat(limits["as_of"])
    assert as_of.tzinfo is not None and as_of.astimezone(UTC).date() == datetime.now(UTC).date()
    return {k: v for k, v in limits.items() if k != "as_of"}


def _spend_tokens(email: str, tokens_in: int, tokens_out: int) -> None:
    """Record spend the way a finished turn does: the per-day coordination counters."""
    from app.chat.manager import _DAILY_TOKENS_TTL_SEC, ChatManager
    from app.coordination.factory import coordination

    key_in, key_out = ChatManager._daily_token_keys(email)
    coordination().incr(key_in, amount=tokens_in, ttl_s=_DAILY_TOKENS_TTL_SEC)
    coordination().incr(key_out, amount=tokens_out, ttl_s=_DAILY_TOKENS_TTL_SEC)


def _chat_state(client, cap: float) -> ChatConfig:
    """What the app's startup CHAT-INIT puts on ``app.state`` — lifespan does
    not run under the shared TestClient, so the test does it (the fixture's
    teardown restores the pristine state)."""
    from app.chat.persistence import ChatRepository
    from src.db import get_system_db
    from src.repositories import use_pg

    config = ChatConfig(daily_anthropic_spend_usd=cap)
    client.app.state.chat_config = config
    client.app.state.chat_repo = ChatRepository(None if use_pg() else get_system_db())
    return config


def test_page_embeds_the_daily_cap_and_the_viewers_spend(seeded_app):
    client = seeded_app["client"]
    _chat_state(client, 7.5)
    # 1M in + 100k out at the gate's price (the most expensive general tier,
    # $5 / $25 per MTok) is exactly $7.50: the cap, reached.
    _spend_tokens(ANALYST_EMAIL, 1_000_000, 100_000)

    resp = client.get("/agents/build", headers=_auth(seeded_app["analyst_token"]))

    assert resp.status_code == 200, resp.text
    assert _today_utc(_limits(resp.text)) == {"daily_cap_usd": 7.5, "spent_today_usd": 7.5, "limit_reached": True}


def test_the_page_and_the_send_gate_agree_on_what_was_spent(seeded_app):
    """The page says "used up" exactly when the gate refuses — same number."""
    from app.chat.manager import enforce_sender_limits

    client = seeded_app["client"]
    config = _chat_state(client, 7.5)
    _spend_tokens(ANALYST_EMAIL, 1_000_000, 100_000)

    limits = _limits(client.get("/agents/build", headers=_auth(seeded_app["analyst_token"])).text)
    assert limits["limit_reached"] is True

    with pytest.raises(RuntimeError, match="daily_budget_exhausted"):
        asyncio.run(enforce_sender_limits(client.app.state.chat_repo, config, ANALYST_EMAIL, "chat-1"))


def test_cents_rounded_up_to_the_cap_are_not_reported_as_reached(seeded_app):
    """$7.496 displays as $7.50, but the gate still admits a turn — so the
    verdict must come from the unrounded figure (Devin review on #3048)."""
    from app.chat.manager import enforce_sender_limits

    client = seeded_app["client"]
    config = _chat_state(client, 7.5)
    _spend_tokens(ANALYST_EMAIL, 1_499_200, 0)  # 1 499 200 x $5/MTok = $7.496

    limits = _limits(client.get("/agents/build", headers=_auth(seeded_app["analyst_token"])).text)

    assert limits["spent_today_usd"] == 7.5
    assert limits["limit_reached"] is False
    asyncio.run(enforce_sender_limits(client.app.state.chat_repo, config, ANALYST_EMAIL, "chat-1"))


def test_spend_is_the_viewers_own(seeded_app):
    """Keyed on the sender like the gate: someone else's spend is not yours."""
    client = seeded_app["client"]
    _chat_state(client, 7.5)
    _spend_tokens("someone-else@test.com", 1_000_000, 100_000)

    limits = _limits(client.get("/agents/build", headers=_auth(seeded_app["analyst_token"])).text)

    assert _today_utc(limits) == {"daily_cap_usd": 7.5, "spent_today_usd": 0.0, "limit_reached": False}


def test_a_disabled_cap_reads_as_no_limit_and_is_not_metered(seeded_app, monkeypatch):
    """`0` disables the cap; the gate then never reads the counters, nor does the page."""
    from app.chat import manager

    def _must_not_read(*_a, **_k):
        raise AssertionError("daily spend read with the cap disabled")

    monkeypatch.setattr(manager, "daily_spend_usd", _must_not_read)
    client = seeded_app["client"]
    _chat_state(client, 0)

    limits = _limits(client.get("/agents/build", headers=_auth(seeded_app["analyst_token"])).text)

    assert limits == {"daily_cap_usd": 0.0, "spent_today_usd": None, "limit_reached": False, "as_of": None}


def test_an_unreadable_counter_still_renders_the_page(seeded_app, monkeypatch):
    """The readout is a courtesy: a failed read shows the cap without a figure."""
    from app.chat import manager

    def _boom(*_a, **_k):
        raise RuntimeError("coordination backend exploded")

    monkeypatch.setattr(manager, "daily_spend_usd", _boom)
    client = seeded_app["client"]
    _chat_state(client, 7.5)

    resp = client.get("/agents/build", headers=_auth(seeded_app["analyst_token"]))

    assert resp.status_code == 200, resp.text
    assert _limits(resp.text) == {"daily_cap_usd": 7.5, "spent_today_usd": None, "limit_reached": None, "as_of": None}


def test_a_chat_config_without_the_cap_leaves_the_readout_out(seeded_app):
    """A partial config (tests and odd deployments set one) must not 500 the page."""
    from types import SimpleNamespace

    client = seeded_app["client"]
    client.app.state.chat_config = SimpleNamespace(enabled=True)

    resp = client.get("/agents/build", headers=_auth(seeded_app["analyst_token"]))

    assert resp.status_code == 200, resp.text
    assert _limits(resp.text) is None


def test_a_read_that_straddles_midnight_is_dated_to_the_earlier_day(seeded_app, monkeypatch):
    """The counter is keyed on the UTC date at read time; stamping the figure
    AFTER the read would date yesterday's balance to today, and the page would
    show it — possibly "used up" — all day (Devin review on #3048)."""
    from datetime import UTC, datetime

    from app.chat import manager
    from app.services import agent_builder_page

    class _Clock(datetime):
        current = datetime(2026, 9, 29, 23, 59, 59, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    def _read_across_midnight(*_a, **_k):
        _Clock.current = datetime(2026, 9, 30, 0, 0, 1, tzinfo=UTC)
        return 7.5

    monkeypatch.setattr(agent_builder_page, "datetime", _Clock)
    monkeypatch.setattr(manager, "daily_spend_usd", _read_across_midnight)
    client = seeded_app["client"]
    _chat_state(client, 7.5)

    limits = _limits(client.get("/agents/build", headers=_auth(seeded_app["analyst_token"])).text)

    assert limits["as_of"].startswith("2026-09-29T23:59:59")
