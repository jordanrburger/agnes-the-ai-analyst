from __future__ import annotations

import pytest

from app.api import agent_runtime


@pytest.mark.parametrize(
    ("run", "caller", "admin", "basis"),
    [
        ({"owner_user_id": "o", "triggered_by_user_id": "s"}, "s", False, "starter"),
        ({"owner_user_id": "o", "triggered_by_user_id": None}, "o", False, "owner"),
        ({"owner_user_id": "o", "triggered_by_user_id": "o"}, "o", False, "starter"),
        ({"owner_user_id": "o", "triggered_by_user_id": "s"}, "o", False, None),
        ({"owner_user_id": "o", "triggered_by_user_id": "s"}, "x", False, None),
        ({"owner_user_id": "o", "triggered_by_user_id": "s"}, "x", True, "admin"),
    ],
)
def test_only_the_starter_the_owner_on_their_own_authority_or_an_admin_may_cancel(run, caller, admin, basis):
    assert agent_runtime._cancel_basis(run, caller, admin) == basis


@pytest.mark.parametrize(
    ("run", "caller", "principal", "admin", "basis"),
    [
        ({"owner_user_id": "o", "triggered_by_user_id": "s", "session_id": "c"}, "s", "s", False, "starter"),
        ({"owner_user_id": "o", "triggered_by_user_id": "s", "session_id": "c"}, "s", "x", False, None),
        ({"owner_user_id": "o", "triggered_by_user_id": None, "session_id": "c"}, "o", "o", False, "owner"),
        ({"owner_user_id": "o", "triggered_by_user_id": None, "session_id": "c"}, "o", "x", False, None),
        ({"owner_user_id": "o", "triggered_by_user_id": None, "session_id": "c"}, "o", None, False, None),
        ({"owner_user_id": "o", "triggered_by_user_id": "s", "session_id": "c"}, "a", "s", True, "admin"),
    ],
)
def test_a_run_whose_session_runs_as_someone_else_is_not_the_callers_to_cancel(run, caller, principal, admin, basis):
    assert agent_runtime._cancel_basis(run, caller, admin, principal) == basis


@pytest.mark.parametrize(("switch_on", "hidden"), [(False, True), (True, False)])
def test_the_mcp_tool_is_advertised_only_while_the_switch_is_on(monkeypatch, switch_on, hidden):
    from app import switches
    from app.api.mcp.foundation_tools import feature_hidden_tool_names

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: switch_on if name == "agent_run_cancel" else real(name))
    assert ("agent_run_cancel" in feature_hidden_tool_names()) is hidden


class _Wallet:
    def __init__(self, rows):
        self.rows = rows
        self.asked: list[tuple] = []

    def turn_exposure(self, session_id, turn_id):
        self.asked.append((session_id, turn_id))
        return self.rows


_ROWS = [
    {"state": "settled", "funding_user_id": "f", "count": 2, "amount_atomic": 1_500_000},
    {"state": "signed", "funding_user_id": "f", "count": 1, "amount_atomic": 250_000},
    {"state": "reserved", "funding_user_id": "f", "count": 1, "amount_atomic": 100_000},
    {"state": "released", "funding_user_id": "f", "count": 3, "amount_atomic": 300_000},
    {"state": "refused", "funding_user_id": "f", "count": 1, "amount_atomic": 0},
]
_RUN = {"session_id": "chat_1", "turn_id": "turn_1"}


def test_the_funding_user_sees_amounts_split_into_paid_exposure_reserved_and_refused(monkeypatch):
    wallet = _Wallet(_ROWS)
    monkeypatch.setattr(agent_runtime, "wallet_repo", lambda: wallet)
    payments = agent_runtime._run_payments(_RUN, "f", False)
    assert wallet.asked == [("chat_1", "turn_1")]
    assert payments["amounts_visible"] is True
    assert payments["paid"]["count"] == 2 and payments["paid"]["amount_usd"] is not None
    assert payments["remaining_exposure"]["count"] == 1
    assert payments["reserved"]["count"] == 1
    assert payments["refused"] == 4


def test_anyone_but_the_funding_user_or_an_admin_sees_counts_only(monkeypatch):
    monkeypatch.setattr(agent_runtime, "wallet_repo", lambda: _Wallet(_ROWS))
    starter = agent_runtime._run_payments(_RUN, "someone_else", False)
    assert starter["amounts_visible"] is False
    assert all(starter[k]["amount_usd"] is None for k in ("paid", "remaining_exposure", "reserved"))
    assert starter["paid"]["count"] == 2
    admin = agent_runtime._run_payments(_RUN, "someone_else", True)
    assert admin["amounts_visible"] is True
    assert admin["paid"]["amount_usd"] == agent_runtime.atomic_to_usd(1_500_000)


def test_a_run_that_never_reached_a_turn_bought_nothing(monkeypatch):
    wallet = _Wallet(_ROWS)
    monkeypatch.setattr(agent_runtime, "wallet_repo", lambda: wallet)
    payments = agent_runtime._run_payments({"session_id": None, "turn_id": None}, "x", False)
    assert wallet.asked == []
    assert payments["paid"]["count"] == 0 and payments["refused"] == 0


def _viewer(user_id="o", admin=False, enabled=True, agent_credential=False):
    return agent_runtime.RunViewer(
        user_id=user_id, is_admin=admin, cancel_enabled=enabled, agent_credential=agent_credential
    )


_OPEN = {"owner_user_id": "o", "triggered_by_user_id": None, "trigger_kind": "api", "status": "running"}


@pytest.mark.parametrize(
    ("row", "viewer", "expected"),
    [
        (_OPEN, _viewer(), True),
        (_OPEN, _viewer(enabled=False), False),
        (_OPEN, None, False),
        ({**_OPEN, "trigger_kind": "chat"}, _viewer(), False),
        ({**_OPEN, "cancel_requested_at": "t"}, _viewer(), False),
        ({**_OPEN, "status": "queued"}, _viewer(), True),
        ({**_OPEN, "status": "succeeded", "completion_verified_at": "t"}, _viewer(), False),
        ({**_OPEN, "status": "succeeded", "completion_verified_at": None}, _viewer(), False),
        ({**_OPEN, "status": "failed", "completion_verified_at": None}, _viewer(user_id="x", admin=True), False),
        ({**_OPEN, "status": "needs_input"}, _viewer(), False),
        ({**_OPEN, "status": "cancelled"}, _viewer(), False),
        ({**_OPEN, "triggered_by_user_id": "s"}, _viewer(), False),
        ({**_OPEN, "triggered_by_user_id": "s"}, _viewer(user_id="x", admin=True), True),
        (_OPEN, _viewer(user_id="x"), False),
        (_OPEN, _viewer(agent_credential=True), False),
        (_OPEN, _viewer(user_id="x", admin=True, agent_credential=True), False),
    ],
)
def test_the_list_offers_cancel_exactly_where_the_endpoint_would_accept_it(row, viewer, expected):
    assert agent_runtime.run_can_cancel(row, viewer) is expected


@pytest.mark.parametrize(
    ("payload", "agent_credential"),
    [
        ({"typ": "agent_pat", "agent_id": "a1"}, True),
        ({"typ": "pat"}, False),
        (None, False),
    ],
)
def test_an_agent_token_is_never_offered_a_cancel_it_would_be_refused(
    monkeypatch, shared_app, payload, agent_credential
):
    from starlette.requests import Request

    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    request = Request({"type": "http", "app": shared_app, "state": {"token_payload": payload}})
    viewer = agent_runtime.run_viewer({"id": "o"}, False, request)
    assert viewer.agent_credential is agent_credential
    assert agent_runtime.run_can_cancel(_OPEN, viewer) is not agent_credential


@pytest.mark.parametrize(
    ("row", "status"),
    [
        ({}, None),
        ({"cancel_requested_at": "t"}, "requested"),
        ({"cancel_requested_at": "t", "cancel_confirmed_at": "t"}, "stopped"),
    ],
)
def test_the_list_says_whether_a_stop_is_pending_or_confirmed(row, status):
    assert agent_runtime.run_cancel_status(row) == status
