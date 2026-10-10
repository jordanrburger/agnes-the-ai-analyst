from datetime import UTC, datetime, timedelta

import pytest
from pydantic import TypeAdapter, ValidationError

from app.api.wallet_refs import (
    AttentionView,
    LiveConditionView,
    NoticeItemView,
    agent_ref,
    exposure_view,
    live_condition_view,
    merchant_ref,
    notice_item_view,
    person_ref,
)
from src.wallet.attention import (
    NOTICE_CLASSES,
    URGENT_NOTICE_KINDS,
    AttentionSettings,
    LiveCondition,
    ScanView,
    group_attention,
    live_conditions,
    notice_incident_key,
    notice_severity,
    notice_workflow,
    reconciliation_status,
)

NOW = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)
STALE = timedelta(minutes=30)
NO_SIGNALS = {"count": 0, "amount": 0, "oldest_at": None}
NO_OUTFLOW = {"count": 0, "amount": 0, "latest_at": None}


def _conditions(**overrides):
    scan = {
        "halted_reason": None,
        "checked_at": NOW - timedelta(minutes=5),
        "checked_through": NOW - timedelta(minutes=15),
        "failure": None,
        "started_at": NOW - timedelta(days=30),
        "failure_detail": None,
    }
    settings = {"stale_after": STALE, "urgent_after": timedelta(hours=4), "alert_after": timedelta(minutes=15)}
    rename = {"scan_checked_at": "checked_at"}
    args = {
        "wallet_id": "w1",
        "balance_atomic": 50_000_000,
        "low_balance_atomic": 10_000_000,
        "awaiting": NO_SIGNALS,
        "overdue": NO_SIGNALS,
        "overdue_before_stall": 0,
        "unexplained": NO_OUTFLOW,
        "now": NOW,
    }
    for key, value in overrides.items():
        key = rename.get(key, key)
        if key in scan:
            scan[key] = value
        elif key in settings:
            settings[key] = value
        else:
            args[key] = value
    return live_conditions(scan=ScanView(**scan), settings=AttentionSettings(**settings), **args)


def test_healthy_wallet_has_no_conditions():
    assert _conditions() == []


def test_halt_outranks_stale():
    found = _conditions(halted_reason="rpc gap", scan_checked_at=NOW - timedelta(hours=5))
    assert [c.kind for c in found] == ["reconciliation_halted"]
    assert found[0].severity == "urgent"
    assert found[0].detail == "rpc gap"
    assert reconciliation_status("rpc gap", NOW - timedelta(hours=5), STALE, NOW) == "halted"


def test_halt_folds_signed_purchases_into_its_card():
    awaiting = {"count": 2, "amount": 2_040_000, "oldest_at": NOW - timedelta(hours=3)}
    found = _conditions(halted_reason="rpc gap", awaiting=awaiting, overdue=awaiting)
    assert [c.kind for c in found] == ["reconciliation_halted"]
    assert found[0].detail.startswith("rpc gap ")
    assert "2 purchases (2.04 USD" in found[0].detail


def test_stale_reconciliation_is_a_warning():
    found = _conditions(scan_checked_at=NOW - timedelta(minutes=31))
    assert [(c.kind, c.severity) for c in found] == [("reconciliation_stale", "warning")]
    assert found[0].since == NOW - timedelta(minutes=15)
    assert reconciliation_status(None, NOW - timedelta(minutes=31), STALE, NOW) == "delayed"
    assert reconciliation_status(None, NOW - timedelta(minutes=29), STALE, NOW) == "current"
    assert reconciliation_status(None, None, STALE, NOW) == "delayed"


def test_a_scan_far_behind_the_chain_is_delayed_even_when_it_ran_recently():
    behind = NOW - timedelta(hours=19)
    assert reconciliation_status(None, NOW - timedelta(minutes=1), STALE, NOW, behind) == "delayed"
    assert reconciliation_status(None, NOW - timedelta(minutes=1), STALE, NOW, NOW - timedelta(minutes=20)) == (
        "current"
    )
    found = _conditions(checked_through=behind, scan_checked_at=NOW - timedelta(minutes=1))
    assert found[0].kind == "reconciliation_stale"
    assert found[0].title == "Agnes has not checked the wallet's payments for 19 hours"
    assert "still catching up" in found[0].detail


def test_catching_up_asks_nobody_to_restore_checking():
    found = _conditions(checked_through=NOW - timedelta(hours=14), scan_checked_at=NOW - timedelta(minutes=1))
    detail = found[0].detail
    assert "checks the remaining blocks by itself" in detail
    assert "Nothing needs to be done." in detail
    assert "administrator must restore checking" not in detail


def test_a_job_that_stopped_running_still_asks_an_administrator():
    found = _conditions(checked_through=NOW - timedelta(hours=14), scan_checked_at=NOW - timedelta(hours=2))
    detail = found[0].detail
    assert "has not run recently" in detail
    assert "An Agnes administrator must restore checking." in detail
    assert "Nothing needs to be done" not in detail


def test_delayed_reconciliation_folds_overdue_purchases_into_one_card():
    awaiting = {"count": 194, "amount": 2_040_000, "oldest_at": NOW - timedelta(hours=18)}
    found = _conditions(
        checked_through=NOW - timedelta(hours=1),
        scan_checked_at=NOW - timedelta(hours=1),
        failure="provider_refused_range",
        awaiting=awaiting,
        overdue=awaiting,
    )
    assert [c.kind for c in found] == ["reconciliation_stale"]
    card = found[0]
    assert card.severity == "warning"
    assert card.title == "Agnes has not checked the wallet's payments for 60 minutes"
    assert "194 purchases (2.04 USD, the oldest signed 18 hours ago)" in card.detail
    assert "does not establish whether they succeeded or failed" in card.detail
    assert "refuses Agnes's queries as too large" in card.detail
    assert "An Agnes administrator must restore checking." in card.detail
    assert "Nothing needs to be done" not in card.detail
    assert card.action_href == "/wallet/purchases?state=signed&sort=reserved_at&order=asc"


def test_delay_escalates_to_urgent_past_the_urgent_threshold():
    found = _conditions(checked_through=NOW - timedelta(hours=5))
    assert found[0].severity == "urgent"
    found = _conditions(checked_through=NOW - timedelta(hours=1), urgent_after=timedelta(minutes=30))
    assert found[0].severity == "urgent"


def test_delay_is_urgent_when_a_purchase_was_already_overdue_before_the_stall():
    found = _conditions(checked_through=NOW - timedelta(hours=1), overdue_before_stall=1)
    assert found[0].severity == "urgent"


def test_a_never_checked_wallet_counts_its_delay_from_creation():
    found = _conditions(scan_checked_at=None, checked_through=None, started_at=NOW - timedelta(minutes=45))
    assert found[0].title == "Agnes has not checked the wallet's payments for 45 minutes"
    assert found[0].severity == "warning"
    assert "has not run recently" in found[0].detail
    assert "cannot currently confirm new payments" in found[0].detail
    old = _conditions(scan_checked_at=None, checked_through=None, started_at=NOW - timedelta(days=3))
    assert old[0].severity == "urgent"
    assert old[0].title.endswith("for 3 days")


@pytest.mark.parametrize(
    ("failure", "phrase"),
    [
        ("provider_unavailable", "is not answering"),
        ("provider_rate_limited", "is limiting Agnes's requests"),
        ("provider_capacity_insufficient", "too small for Agnes to catch up"),
        ("not_configured", "No blockchain data provider is configured"),
        ("other", "internal error"),
    ],
)
def test_delay_names_its_cause(failure, phrase):
    found = _conditions(checked_through=NOW - timedelta(hours=1), failure=failure)
    assert phrase in found[0].detail


def test_a_rate_limited_delay_says_agnes_retries_and_asks_for_no_administrator():
    found = _conditions(checked_through=NOW - timedelta(hours=1), failure="provider_rate_limited")
    assert "Agnes will retry automatically" in found[0].detail
    assert "administrator must restore checking" not in found[0].detail


def test_the_provider_answer_is_shown_under_the_cause():
    found = _conditions(
        checked_through=NOW - timedelta(hours=1),
        failure="provider_rate_limited",
        failure_detail="eth_getLogs: HTTP 429; RPC -32011; request limit reached",
    )
    assert "Provider answer: eth_getLogs: HTTP 429; RPC -32011; request limit reached" in found[0].detail
    assert found[0].detail.index("Cause:") < found[0].detail.index("Provider answer:")
    bare = _conditions(checked_through=NOW - timedelta(hours=1), failure="provider_rate_limited")
    assert "Provider answer" not in bare[0].detail


def test_other_delays_still_ask_an_administrator_to_restore_checking():
    found = _conditions(checked_through=NOW - timedelta(hours=1), failure="provider_unavailable")
    assert "An Agnes administrator must restore checking." in found[0].detail


def test_unknown_balance_gives_no_low_balance_condition():
    assert _conditions(balance_atomic=None) == []
    low = _conditions(balance_atomic=9_999_999)
    assert [c.kind for c in low] == ["low_balance"]
    assert _conditions(balance_atomic=10_000_000) == []


def test_overdue_uses_threshold():
    assert _conditions(overdue={"count": 0, "amount": 0, "oldest_at": None}) == []
    oldest = NOW - timedelta(hours=2)
    found = _conditions(overdue={"count": 3, "amount": 1_500_000, "oldest_at": oldest})
    assert [c.kind for c in found] == ["overdue_settlement"]
    assert found[0].since == oldest
    assert found[0].title == "3 purchases (1.5 USD) not confirmed on chain"
    assert found[0].detail == (
        "Agents signed these purchases more than 15 minutes ago, but the payment has not appeared on chain yet."
    )


def test_conditions_carry_stable_keys_and_next_action():
    found = _conditions(
        balance_atomic=1,
        scan_checked_at=NOW - timedelta(hours=1),
        unexplained={"count": 1, "amount": 3, "latest_at": NOW},
    ) + _conditions(overdue={"count": 1, "amount": 2, "oldest_at": NOW})
    by_kind = {c.kind: c for c in found}
    assert set(by_kind) == {"low_balance", "reconciliation_stale", "overdue_settlement", "unexplained_outflow"}
    for c in found:
        assert c.source == "live"
        assert c.key == c.incident_key == f"{c.kind}:wallet:w1"
        assert c.entity_type == "wallet"
        assert c.entity_id == "w1"
        assert c.action_label
    assert by_kind["low_balance"].action_href == "/wallet/settings#funding"
    assert by_kind["reconciliation_stale"].action_href == "/wallet/reconciliation"
    assert by_kind["unexplained_outflow"].action_href == "/wallet/reconciliation"
    assert by_kind["overdue_settlement"].action_href == "/wallet/purchases?state=signed&sort=reserved_at&order=asc"
    halted = _conditions(halted_reason="x")[0]
    assert halted.action_href == "/wallet/settings#reconciliation"
    delayed = _conditions(balance_atomic=1, scan_checked_at=NOW - timedelta(hours=1))
    assert [c.severity for c in delayed] == sorted((c.severity for c in delayed), key=lambda s: s != "urgent")
    assert delayed[-1].kind == "reconciliation_stale"


def test_notice_incident_keys_match_live_conditions():
    live = _conditions(
        balance_atomic=1,
        halted_reason=None,
        overdue={"count": 1, "amount": 2, "oldest_at": NOW},
        unexplained={"count": 1, "amount": 3, "latest_at": NOW},
    )
    keys = {c.kind: c.incident_key for c in live}
    assert notice_incident_key("wallet.low_balance", {"wallet_id": "w1", "balance_atomic": 1}) == keys["low_balance"]
    assert (
        notice_incident_key("wallet.outflow_unexplained", {"wallet_id": "w1", "tx_hash": "0xa"})
        == keys["unexplained_outflow"]
    )
    assert (
        notice_incident_key("purchase.unresolved", {"purchase_id": "p1"}, wallet_id="w1") == keys["overdue_settlement"]
    )
    halted = _conditions(halted_reason="gap")[0]
    assert notice_incident_key("wallet.scan_halted", {"wallet_id": "w1", "reason": "gap"}) == halted.incident_key
    assert notice_incident_key("merchant.new", {"merchant_id": "m1"}) == "notice:merchant.new:merchant:m1"
    assert notice_incident_key("wallet.topup", {"wallet_id": "w1", "tx_hash": "0xb"}) == "notice:wallet.topup:tx:0xb"
    assert (
        notice_incident_key("purchase.canceled", {"purchase_id": "p1", "amount_atomic": 1})
        == "notice:purchase.canceled:purchase:p1"
    )
    month = notice_incident_key("allowance.80", {"user_id": "u1", "window": "2026-10"})
    day = notice_incident_key("allowance.80", {"user_id": "u1", "window": "2026-10-04"})
    assert month == "notice:allowance.80:user:u1:2026-10"
    assert day == "notice:allowance.80:user:u1:2026-10-04"
    assert notice_incident_key("allowance.100", {"user_id": "u1"}) is None
    rpc = {"network": "base", "chain_id": 1, "expected_chain_id": 8453}
    assert notice_incident_key("wallet.rpc_mismatch", rpc) == "notice:wallet.rpc_mismatch:network:base:1"
    assert notice_incident_key("wallet.rpc_mismatch", {}) is None
    assert notice_incident_key("purchase.unresolved", {"purchase_id": "p1"}) is None
    assert notice_incident_key("unknown.kind", {}) is None


def test_notice_severity():
    for kind in (
        "wallet.scan_halted",
        "wallet.outflow_unexplained",
        "wallet.rpc_mismatch",
        "wallet.low_balance",
        "purchase.unresolved",
    ):
        assert notice_severity(kind) == "urgent"
    assert notice_severity("allowance.100") == "warning"
    assert notice_severity("wallet.topup") == "info"


def _notice(notice_id, kind, payload, **kw):
    return notice_item_view(
        notice_id=notice_id,
        kind=kind,
        payload=payload,
        title="t",
        message="m",
        created_at=NOW,
        wallet_id="w1",
        **kw,
    )


def test_group_attention_dedups_by_incident():
    live = _conditions(balance_atomic=1, overdue={"count": 1, "amount": 2, "oldest_at": NOW})
    notices = [
        _notice("n1", "wallet.low_balance", {"wallet_id": "w1"}),
        _notice("n2", "wallet.low_balance", {"wallet_id": "w1"}),
        _notice("n3", "merchant.new", {"merchant_id": "m1"}),
        _notice("n4", "wallet.low_balance", {"wallet_id": "w2"}),
    ]
    groups = group_attention([*live, *live], notices)
    by_key = {g.incident_key: g for g in groups}
    assert len(groups) == len(by_key)
    assert [n.notice_id for n in by_key["low_balance:wallet:w1"].notices] == ["n1", "n2"]
    assert by_key["low_balance:wallet:w1"].live is not None
    assert by_key["overdue_settlement:wallet:w1"].notices == []
    assert by_key["low_balance:wallet:w2"].live is None
    assert by_key["notice:merchant.new:merchant:m1"].live is None
    assert groups[0].live is not None
    assert all(g.live is None for g in groups[2:])


def test_notice_without_incident_gets_own_key():
    item = _notice("n9", "wallet.rpc_mismatch", {})
    assert item.key == "notice:n9"
    assert item.incident_key == "notice:n9"
    assert item.status == "open"
    assert item.severity == "urgent"


def test_notice_related_record():
    assert _notice("n1", "purchase.unresolved", {"purchase_id": "p-1"}).related.model_dump() == {
        "type": "purchase",
        "id": "p-1",
        "href": "/wallet/purchases/p-1",
    }
    assert _notice("n2", "purchase.unresolved", {"purchase_id": "../x"}).related is None
    assert _notice("n3", "wallet.topup", {"wallet_id": "w1"}).related is None
    assert _notice("n4", "merchant.new", {"merchant_id": "m-1"}).related.model_dump() == {
        "type": "merchant",
        "id": "m-1",
        "href": "/wallet/merchants/m-1",
    }
    assert _notice("n5", "merchant.new", {"merchant_id": "../x"}).related is None
    assert _notice("n6", "purchase.unresolved", {"purchase_id": "p-1", "merchant_id": "m-1"}).related.type == "purchase"


def test_attention_union_discriminates():
    adapter = TypeAdapter(list[AttentionView])
    live = live_condition_view(_conditions(balance_atomic=1)[0])
    notice = _notice("n1", "wallet.low_balance", {"wallet_id": "w1"})
    dumped = adapter.dump_python([live, notice], mode="json")
    parsed = adapter.validate_python(dumped)
    assert isinstance(parsed[0], LiveConditionView)
    assert isinstance(parsed[1], NoticeItemView)
    assert parsed[0].incident_key == parsed[1].incident_key
    assert "notice_id" not in dumped[0]
    with pytest.raises(ValidationError):
        adapter.validate_python([{**dumped[0], "source": "other"}])


def test_live_condition_is_not_acknowledgeable():
    view = live_condition_view(_conditions(balance_atomic=1)[0])
    assert not hasattr(view, "status")
    assert isinstance(_conditions(balance_atomic=1)[0], LiveCondition)


def test_refs():
    assert person_ref("u1", name="Ann", email="a@example.com", exists=True).model_dump() == {
        "id": "u1",
        "name": "Ann",
        "email": "a@example.com",
        "deleted": False,
    }
    assert person_ref("u2", name=None, email=None, exists=False).deleted is True
    assert person_ref(None, name=None, email=None, exists=None) is None
    assert agent_ref("a1", name="Bot", exists=True).model_dump() == {"id": "a1", "name": "Bot", "deleted": False}
    assert agent_ref("a2", name=None, exists=None).deleted is True
    assert agent_ref(None, name=None, exists=None) is None
    assert merchant_ref("m1", origin="https://x.example", display_name=None).model_dump() == {
        "id": "m1",
        "origin": "https://x.example",
        "display_name": None,
    }
    assert merchant_ref(None, origin=None, display_name=None) is None


def test_exposure_view_exact_usd():
    view = exposure_view("wallet", "w1", {"reserved": 1, "signed": 2_500_000, "count": 2}, as_of=NOW)
    assert view.model_dump() == {
        "scope": "wallet",
        "id": "w1",
        "reserved_usd": "0.000001",
        "signed_usd": "2.5",
        "count": 2,
        "as_of": NOW,
    }


def test_acknowledged_or_resolved_notice_keeps_live_condition():
    live = _conditions(balance_atomic=1)
    notices = [
        _notice("n1", "wallet.low_balance", {"wallet_id": "w1"}, status="acknowledged"),
        _notice("n2", "wallet.low_balance", {"wallet_id": "w1"}, status="resolved"),
        _notice("n3", "merchant.new", {"merchant_id": "m1"}),
    ]
    groups = {g.incident_key: g for g in group_attention(live, notices)}
    assert groups["low_balance:wallet:w1"].live is not None
    assert groups["low_balance:wallet:w1"].live.kind == "low_balance"
    assert [n.status for n in groups["low_balance:wallet:w1"].notices] == ["acknowledged", "resolved"]
    assert [n.notice_id for n in groups["notice:merchant.new:merchant:m1"].notices] == ["n3"]
    assert groups["notice:merchant.new:merchant:m1"].notices[0].status == "open"


def test_classification_table():
    assert {k for k, c in NOTICE_CLASSES.items() if c.workflow == "condition"} == {
        "purchase.unresolved",
        "wallet.low_balance",
        "wallet.scan_halted",
        "wallet.rpc_mismatch",
        "wallet.balance_shortfall",
        "access.delivery_unrecoverable",
        "access.low_balance",
    }
    assert {k for k, c in NOTICE_CLASSES.items() if c.workflow == "investigation"} == {
        "wallet.outflow_unexplained",
        "access.provisioning_failed",
        "purchase.canceled",
    }
    assert notice_workflow("merchant.new") == "activity"
    assert notice_workflow("allowance.80") == "activity"
    assert notice_workflow("something.unknown") == "activity"
    assert notice_severity("something.unknown") == "info"
    assert notice_severity("access.low_balance") == "warning"
    assert notice_severity("purchase.canceled") == "warning"
    assert {"access.delivery_unrecoverable", "access.provisioning_failed"} <= URGENT_NOTICE_KINDS
    assert "merchant.new" not in URGENT_NOTICE_KINDS


def test_notice_item_flags_automatic_resolution():
    automatic = _notice("n1", "wallet.low_balance", {"wallet_id": "w1"}, status="resolved", resolved_at=NOW)
    human = _notice(
        "n2",
        "wallet.low_balance",
        {"wallet_id": "w1"},
        status="resolved",
        resolved_at=NOW,
        resolved_by=person_ref("u1", name=None, email=None, exists=False),
    )
    assert automatic.resolved_automatically is True
    assert human.resolved_automatically is False
    assert human.workflow == "condition"
    assert _notice("n3", "wallet.low_balance", {"wallet_id": "w1"}).resolved_automatically is False


def _shortfall(status="shortfall", amount=12_500_000):
    from src.wallet.shortfall import BalanceObservation

    return BalanceObservation(
        status,
        "base-sepolia",
        "0xabc",
        "w1",
        NOW,
        block_number=77,
        chain_balance=108_500_000,
        ledger_balance=122_500_000,
        signed_pending=1_500_000,
        shortfall_atomic=amount if status == "shortfall" else 0,
    )


@pytest.mark.parametrize("override", [{}, {"halted_reason": "rpc gap"}, {"scan_checked_at": NOW - timedelta(hours=5)}])
def test_balance_shortfall_shows_whatever_the_reconciliation_status(override):
    found = [c for c in _conditions(shortfall=_shortfall(), **override) if c.kind == "balance_shortfall"]
    assert len(found) == 1
    condition = found[0]
    assert condition.severity == "urgent"
    assert condition.title == "12.5 USD below the amount Agnes can account for"
    assert "Ledger 122.5 USD" in condition.detail and "108.5 USD" in condition.detail and "block 77" in condition.detail
    assert condition.action_label == "Open reconciliation"
    assert condition.action_href == "/wallet/reconciliation"
    assert condition.incident_key == "balance_shortfall:balance:base-sepolia:0xabc"


@pytest.mark.parametrize("status", ["ok", "unknown"])
def test_balance_shortfall_is_absent_unless_a_shortfall_was_observed(status):
    assert _conditions(shortfall=_shortfall(status)) == []
    assert _conditions() == []


def test_balance_shortfall_does_not_depend_on_the_low_balance_input():
    found = _conditions(shortfall=_shortfall(), balance_atomic=None)
    assert [c.kind for c in found] == ["balance_shortfall"]


def test_balance_shortfall_outranks_an_unexplained_outflow_and_a_low_balance():
    found = _conditions(
        shortfall=_shortfall(),
        balance_atomic=1,
        unexplained={"count": 1, "amount": 1_000_000, "latest_at": NOW},
    )
    assert [c.kind for c in found] == ["balance_shortfall", "unexplained_outflow", "low_balance"]


def test_balance_shortfall_notice_is_an_urgent_condition_with_one_incident_per_balance():
    assert notice_severity("wallet.balance_shortfall") == "urgent"
    assert notice_workflow("wallet.balance_shortfall") == "condition"
    assert "wallet.balance_shortfall" in URGENT_NOTICE_KINDS
    payload = {"network": "base-sepolia", "address": "0xABC", "wallet_id": "w1"}
    assert notice_incident_key("wallet.balance_shortfall", payload) == "balance_shortfall:balance:base-sepolia:0xabc"
    assert notice_incident_key("wallet.balance_shortfall", {**payload, "wallet_id": "w2"}) == notice_incident_key(
        "wallet.balance_shortfall", payload
    )
    assert notice_incident_key("wallet.balance_shortfall", {"wallet_id": "w1"}) is None


def test_balance_shortfall_notice_groups_with_its_live_condition():
    live = _conditions(shortfall=_shortfall())
    notice = type(
        "N",
        (),
        {
            "incident_key": notice_incident_key(
                "wallet.balance_shortfall", {"network": "base-sepolia", "address": "0xabc"}
            )
        },
    )()
    groups = group_attention(live, [notice])
    assert len(groups) == 1 and groups[0].live is not None and groups[0].notices == [notice]
