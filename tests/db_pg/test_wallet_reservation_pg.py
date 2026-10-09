from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.wallet.limits import ReservationSettings, Usage
from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
USD = 1_000_000
SETTINGS = ReservationSettings(duplicate_window_s=600, max_purchase_atomic=10 * USD, reserved_lease_s=60)


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.wallet_pg import WalletPgRepository

    return WalletPgRepository(pg_engine)


@pytest.fixture
def wallet(repo):
    return repo.create_wallet(ADDR, "base-sepolia", ASSET)


@pytest.fixture
def merchant(repo):
    row, _ = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "a1")
    return row


def _setup(repo, wallet, *, mandate_atomic=10 * USD, daily=10 * USD, monthly=100 * USD, **mandate_over):
    repo.upsert_allowance("u1", daily, monthly, False, "admin")
    fields = {
        "wallet_id": wallet["id"],
        "funding_user_id": "u1",
        "agent_id": "a1",
        "session_id": None,
        "task": "research",
        "amount_atomic": mandate_atomic,
        "period": "none",
        "per_purchase_cap_atomic": None,
        "expires_at": NOW + timedelta(days=90),
    }
    fields.update(mandate_over)
    return repo.create_mandate(**fields)


def _reserve(
    repo, wallet, mandate, merchant, *, amount=USD, key=None, sha=None, now=NOW, settings=SETTINGS, agent="a1"
):
    key = key or uuid.uuid4().hex
    row, _created = repo.reserve_purchase(
        wallet_id=wallet["id"],
        mandate_id=mandate["id"],
        merchant_id=merchant["id"],
        funding_user_id="u1",
        idempotency_key=key,
        amount=amount,
        fields={
            "method": "GET",
            "url": "https://m.example/data",
            "request_headers": {"accept": "application/json"},
            "request_sha256": sha or uuid.uuid4().hex,
            "purpose": "test",
            "agent_id": agent,
        },
        now=now,
        settings=settings,
        expected_mandate_revision=None,
    )
    return row


def _sign(repo, purchase, now=NOW, signer=ADDR):
    return repo.mark_signed(
        purchase["id"], signer, {"sig": "0x00"}, "0x" + uuid.uuid4().hex, now + timedelta(minutes=5), now=now
    )


def _settle(repo, purchase):
    return repo.mark_settled(purchase["id"], uuid.uuid4().hex, "0x" + uuid.uuid4().hex, 100)


def _state(repo, purchase_id):
    with repo._engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT state, refusal FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}
        ).one()


def _refused(fn) -> Refusal:
    with pytest.raises(WalletRefused) as exc:
        fn()
    return exc.value.code


def _race_calls(calls) -> list[object]:
    barrier = threading.Barrier(len(calls))
    results: list[object] = []
    lock = threading.Lock()

    def worker(call) -> None:
        barrier.wait()
        try:
            out: object = call()
        except WalletRefused as exc:
            out = exc.code
        with lock:
            results.append(out)

    threads = [threading.Thread(target=worker, args=(call,)) for call in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return results


def test_concurrent_reservations_never_exceed_limits(repo, wallet, merchant):
    mandate = _setup(repo, wallet, mandate_atomic=5 * USD, daily=3 * USD)
    settled = 0
    for _round in range(6):
        results = _race_calls([lambda: _reserve(repo, wallet, mandate, merchant)] * 20)
        assert len(results) == 20
        winners = [r for r in results if isinstance(r, dict)]
        refusals = {r for r in results if not isinstance(r, dict)}
        assert len(winners) <= 1
        with repo._engine.connect() as conn:
            reserved = conn.execute(
                sa.text("SELECT count(*) FROM wallet_purchases WHERE state = 'reserved'")
            ).scalar_one()
        assert reserved == len(winners)
        if not winners:
            assert refusals == {Refusal.allowance_daily_exhausted}
            break
        assert refusals <= {Refusal.purchase_in_flight}
        assert _sign(repo, winners[0]) is True
        assert _settle(repo, winners[0]) is True
        settled += USD
    assert settled == 3 * USD
    assert repo.usage_for(funding_user_id="u1") == Usage(settled=3 * USD, outstanding=0)


def test_concurrent_mandates_never_exceed_one_users_allowance(repo, wallet, merchant):
    agents = ["a1", "a2", "a3", "a4"]
    mandates = [_setup(repo, wallet, mandate_atomic=5 * USD, daily=3 * USD, agent_id=a) for a in agents]
    settled = 0
    for _round in range(6):
        calls = [
            (lambda m=m, a=a: _reserve(repo, wallet, m, merchant, agent=a))
            for m, a in zip(mandates, agents, strict=True)
            for _ in range(3)
        ]
        results = _race_calls(calls)
        assert len(results) == 12
        usage = repo.usage_for(funding_user_id="u1")
        assert usage.settled + usage.outstanding <= 3 * USD
        winners = [r for r in results if isinstance(r, dict)]
        refusals = {r for r in results if not isinstance(r, dict)}
        assert refusals <= {Refusal.purchase_in_flight, Refusal.allowance_daily_exhausted}
        assert len({w["mandate_id"] for w in winners}) == len(winners)
        if not winners:
            assert refusals == {Refusal.allowance_daily_exhausted}
            break
        for winner in winners:
            assert _sign(repo, winner) is True
            assert _settle(repo, winner) is True
            settled += USD
        usage = repo.usage_for(funding_user_id="u1")
        assert usage.settled + usage.outstanding <= 3 * USD
    assert settled == 3 * USD
    assert repo.usage_for(funding_user_id="u1") == Usage(settled=3 * USD, outstanding=0)


def test_concurrent_same_idempotency_key_returns_one_row(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    results = _race_calls([lambda: _reserve(repo, wallet, mandate, merchant, key="same", sha="s1")] * 8)
    assert all(isinstance(r, dict) for r in results), results
    assert len({r["id"] for r in results}) == 1
    with repo._engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM wallet_purchases")).scalar_one() == 1


def test_reserve_requires_merchant(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    with pytest.raises(ValueError):
        _reserve(repo, wallet, mandate, {"id": None})
    with repo._engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM wallet_purchases")).scalar_one() == 0


def test_mark_settled_refuses_purchase_without_merchant(repo, wallet):
    mandate = _setup(repo, wallet)
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, funding_user_id, spent_by_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state)"
                " VALUES ('p1', :w, :m, 'u1', 'u1', 'a1', 'k', 'GET', 'https://m.example', 'x', 1, 'signed')"
            ),
            {"w": wallet["id"], "m": mandate["id"]},
        )
    with pytest.raises(ValueError):
        repo.mark_settled("p1", "ev1", "0xt1", 1)
    assert _state(repo, "p1").state == "signed"
    with repo._engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM wallet_journal")).scalar_one() == 0


def test_idempotency_key_returns_existing_row(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    first = _reserve(repo, wallet, mandate, merchant, key="k1", sha="s1")
    again = _reserve(repo, wallet, mandate, merchant, key="k1", sha="s1")
    assert again == first
    with repo._engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM wallet_purchases")).scalar_one() == 1


def test_idempotency_key_with_different_request_conflicts(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    _reserve(repo, wallet, mandate, merchant, key="k1", sha="s1")
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, key="k1", sha="s2"))
    assert code is Refusal.idempotency_conflict


def test_mark_signed_after_revoke_or_retire_releases(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert repo.revoke_mandate(mandate["id"], "u1") is not None
    assert _sign(repo, purchase) is False
    assert tuple(_state(repo, purchase["id"])) == ("released", Refusal.no_active_mandate.value)

    mandate2 = _setup(repo, wallet, session_id="s1")
    mismatch = _reserve(repo, wallet, mandate2, merchant)
    assert _sign(repo, mismatch, signer="0x" + "99" * 20) is False
    assert tuple(_state(repo, mismatch["id"])) == ("released", Refusal.wallet_frozen.value)

    retired = _reserve(repo, wallet, mandate2, merchant)
    repo.create_wallet("0x" + "ee" * 20, "base-sepolia", ASSET)
    assert _sign(repo, retired) is False
    state = _state(repo, retired["id"])
    assert state.state == "released"
    with repo._engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM wallet_purchases WHERE nonce IS NOT NULL")).scalar_one() == 0


def test_mark_signed_success_stores_authorization(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert repo.mark_signed(purchase["id"], ADDR.upper().replace("0X", "0x"), {"sig": "0x1"}, "0xn1", NOW, now=NOW)
    assert repo.mark_signed(purchase["id"], ADDR, {"sig": "0x2"}, "0xn2", NOW, now=NOW) is False
    rows = repo.signed_purchases(wallet["id"])
    assert [r["id"] for r in rows] == [purchase["id"]]
    assert rows[0]["authorization"] == {"sig": "0x1"}
    assert rows[0]["nonce"] == "0xn1"


def test_illegal_transitions_lose(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert repo.mark_settled(purchase["id"], "ev0", "0xt0", 1) is False
    assert _sign(repo, purchase) is True
    assert repo.mark_refused(purchase["id"], Refusal.intent_rejected) is False
    assert repo.mark_released(purchase["id"], "expired_unused") is True
    assert repo.mark_released(purchase["id"], "again") is False
    assert repo.mark_settled(purchase["id"], "ev1", "0xt1", 1) is False
    assert tuple(_state(repo, purchase["id"])) == ("released", "expired_unused")
    with repo._engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM wallet_journal")).scalar_one() == 0

    refused = _reserve(repo, wallet, mandate, merchant)
    assert repo.mark_refused(refused["id"], Refusal.intent_rejected) is True
    assert _sign(repo, refused) is False
    assert tuple(_state(repo, refused["id"])) == ("refused", "intent_rejected")


def test_mark_settled_writes_one_balanced_journal_group(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant, amount=2 * USD)
    assert _sign(repo, purchase) is True
    assert repo.mark_settled(purchase["id"], "ev1", "0xt1", 77) is True
    assert repo.mark_settled(purchase["id"], "ev1", "0xt1", 77) is False
    with repo._engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT entry_group, account, amount_atomic, kind, purchase_id, chain_event_id FROM wallet_journal")
        ).all()
        purchase_row = conn.execute(
            sa.text("SELECT state, tx_hash, block_number FROM wallet_purchases WHERE id = :i"), {"i": purchase["id"]}
        ).one()
    assert len({r.entry_group for r in rows}) == 1
    assert {(r.account, r.amount_atomic) for r in rows} == {
        (f"wallet:{wallet['id']}", -2 * USD),
        (f"merchant:{merchant['id']}", 2 * USD),
    }
    assert {(r.kind, r.purchase_id, r.chain_event_id) for r in rows} == {("purchase", purchase["id"], "ev1")}
    assert tuple(purchase_row) == ("settled", "0xt1", 77)


def test_record_send_keeps_state_and_drops_oversized_body(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert _sign(repo, purchase) is True
    repo.record_send(purchase["id"], 503, {"x": "1"}, b"ok", "h1", False, {"tx": "0xabc"})
    with repo._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase["id"]}).one()
    assert (row.state, row.response_status, bytes(row.response_body), row.merchant_claim, row.send_attempts) == (
        "signed",
        503,
        b"ok",
        {"tx": "0xabc"},
        1,
    )
    repo.record_send(purchase["id"], 502, {}, b"x" * (10 * 1024 * 1024 + 1), "h2", False, None)
    with repo._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase["id"]}).one()
    assert (row.response_body, row.response_sha256, row.send_attempts) == (None, "h2", 2)
    repo.record_send(purchase["id"], 200, {}, b"x" * (2 * 1024 * 1024), "h3", False, None)
    with repo._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase["id"]}).one()
    assert (len(bytes(row.response_body)), row.response_sha256, row.send_attempts) == (2 * 1024 * 1024, "h3", 3)


def test_stale_reserved_is_fenced(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    stale = _reserve(repo, wallet, mandate, merchant, now=NOW - timedelta(seconds=120))
    assert repo.release_stale_reserved(NOW, 60) == 1
    assert repo.release_stale_reserved(NOW, 60) == 0
    assert _sign(repo, stale) is False
    assert _state(repo, stale["id"]).state == "released"
    fresh = _reserve(repo, wallet, mandate, merchant, now=NOW - timedelta(seconds=10))
    assert repo.release_stale_reserved(NOW, 60) == 0
    assert _state(repo, fresh["id"]).state == "reserved"


def test_outstanding_counts_across_the_day_boundary(repo, wallet, merchant):
    mandate = _setup(repo, wallet, daily=3 * USD)
    late = NOW.replace(hour=23, minute=59)
    signed = _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=late)
    assert _sign(repo, signed, now=late) is True
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=late + timedelta(seconds=30)))
    assert code is Refusal.allowance_daily_exhausted
    next_day = late + timedelta(minutes=2)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=next_day))
    assert code is Refusal.allowance_daily_exhausted
    assert _settle(repo, signed) is True
    assert _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=next_day)["state"] == "reserved"
    day_start = NOW.replace(hour=0, minute=0)
    assert repo.usage_for(funding_user_id="u1", since=day_start, until=day_start + timedelta(days=1)) == Usage(
        settled=2 * USD, outstanding=2 * USD
    )


def test_outstanding_from_last_month_counts_against_monthly_allowance(repo, wallet, merchant):
    mandate = _setup(repo, wallet, daily=10 * USD, monthly=3 * USD)
    october = datetime(2026, 10, 31, 23, 59, tzinfo=UTC)
    stuck = _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=october)
    assert _sign(repo, stuck, now=october) is True
    november = datetime(2026, 11, 1, 0, 1, tzinfo=UTC)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=november))
    assert code is Refusal.allowance_monthly_exhausted


def test_outstanding_from_last_month_counts_against_monthly_mandate(repo, wallet, merchant):
    mandate = _setup(repo, wallet, mandate_atomic=3 * USD, period="monthly")
    october = datetime(2026, 10, 31, 23, 59, tzinfo=UTC)
    stuck = _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=october)
    assert _sign(repo, stuck, now=october) is True
    november = datetime(2026, 11, 1, 0, 1, tzinfo=UTC)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=november))
    assert code is Refusal.mandate_exhausted


def test_monthly_standing_mandate_resets_next_month(repo, wallet, merchant):
    mandate = _setup(repo, wallet, mandate_atomic=2 * USD, period="monthly")
    october = datetime(2026, 10, 31, 23, 0, tzinfo=UTC)
    first = _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=october)
    assert _sign(repo, first, now=october) is True
    assert _settle(repo, first) is True
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=1, now=october + timedelta(minutes=30)))
    assert code is Refusal.mandate_exhausted
    november = datetime(2026, 11, 1, 0, 1, tzinfo=UTC)
    assert _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=november)["state"] == "reserved"


def test_one_off_mandate_counts_all_months(repo, wallet, merchant):
    mandate = _setup(repo, wallet, mandate_atomic=2 * USD)
    october = datetime(2026, 10, 31, 23, 0, tzinfo=UTC)
    first = _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=october)
    assert _sign(repo, first, now=october) is True
    november = datetime(2026, 11, 1, 0, 1, tzinfo=UTC)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=1, now=november))
    assert code is Refusal.mandate_exhausted


def test_promoted_merchant_budget_enforced(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    repo.set_merchant_status(merchant["id"], "observed", None, USD, USD)
    first = _reserve(repo, wallet, mandate, merchant, amount=USD)
    assert _sign(repo, first) is True
    second = _reserve(repo, wallet, mandate, merchant, amount=USD)
    assert repo.mark_refused(second["id"], Refusal.intent_rejected) is True
    repo.set_merchant_status(merchant["id"], "promoted", "trusted", USD, 5 * USD)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=1))
    assert code is Refusal.merchant_budget_exhausted
    tomorrow = NOW + timedelta(days=1)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=USD, now=tomorrow))
    assert code is Refusal.merchant_budget_exhausted
    assert _settle(repo, first) is True
    assert _reserve(repo, wallet, mandate, merchant, amount=USD, now=tomorrow)["state"] == "reserved"


def test_merchant_published_max_tightens_a_capped_mandate(repo, wallet, merchant):
    mandate = _setup(repo, wallet, per_purchase_cap_atomic=USD)
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE merchants SET published_max_atomic = 3 WHERE id = :i"), {"i": merchant["id"]})
    assert _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=4)) is Refusal.over_purchase_cap
    assert _reserve(repo, wallet, mandate, merchant, amount=3)["state"] == "reserved"


def test_capped_mandate_binds_below_a_higher_merchant_max(repo, wallet, merchant):
    mandate = _setup(repo, wallet, per_purchase_cap_atomic=3)
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE merchants SET published_max_atomic = :m WHERE id = :i"), {"m": USD, "i": merchant["id"]})
    assert _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=4)) is Refusal.over_purchase_cap


def test_purchase_caps(repo, wallet, merchant):
    mandate = _setup(repo, wallet, per_purchase_cap_atomic=USD)
    assert _refused(lambda: _reserve(repo, wallet, mandate, merchant, amount=USD + 1)) is Refusal.over_purchase_cap
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE merchants SET published_max_atomic = 3 WHERE id = :i"), {"i": merchant["id"]})
    other = _setup(repo, wallet, session_id="s2")
    assert _refused(lambda: _reserve(repo, wallet, other, merchant, amount=4)) is Refusal.over_purchase_cap
    tight = ReservationSettings(duplicate_window_s=600, max_purchase_atomic=2, reserved_lease_s=60)
    code = _refused(lambda: _reserve(repo, wallet, other, merchant, amount=3, settings=tight))
    assert code is Refusal.over_instance_ceiling


def test_duplicate_intent_refused(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    first = _reserve(repo, wallet, mandate, merchant, sha="same")
    assert _sign(repo, first) is True
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, sha="same", now=NOW + timedelta(seconds=60)))
    assert code is Refusal.duplicate_intent
    later = NOW + timedelta(seconds=SETTINGS.duplicate_window_s + 1)
    assert _settle(repo, first)
    assert _reserve(repo, wallet, mandate, merchant, sha="same", now=later)["state"] == "reserved"


def test_signed_identical_purchase_is_a_duplicate_past_the_window(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    first = _reserve(repo, wallet, mandate, merchant, sha="same")
    assert _sign(repo, first) is True
    later = NOW + timedelta(seconds=SETTINGS.duplicate_window_s + 1)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, sha="same", now=later))
    assert code is Refusal.duplicate_intent


def test_signed_identical_purchase_past_its_validity_is_a_duplicate_until_reconciled(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    first = _reserve(repo, wallet, mandate, merchant, sha="same")
    assert _sign(repo, first) is True
    past_validity = NOW + timedelta(hours=1)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, sha="same", now=past_validity))
    assert code is Refusal.duplicate_intent
    assert repo.mark_released(first["id"], "expired_unused")
    assert _reserve(repo, wallet, mandate, merchant, sha="same", now=past_validity)["state"] == "reserved"


def test_settled_identical_purchase_is_a_duplicate_only_inside_the_window(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    first = _reserve(repo, wallet, mandate, merchant, sha="same")
    assert _sign(repo, first) is True
    assert _settle(repo, first)
    inside = NOW + timedelta(seconds=SETTINGS.duplicate_window_s - 1)
    code = _refused(lambda: _reserve(repo, wallet, mandate, merchant, sha="same", now=inside))
    assert code is Refusal.duplicate_intent
    outside = NOW + timedelta(seconds=SETTINGS.duplicate_window_s + 1)
    assert _reserve(repo, wallet, mandate, merchant, sha="same", now=outside)["state"] == "reserved"


def test_different_request_is_allowed_while_an_identical_one_is_signed(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    first = _reserve(repo, wallet, mandate, merchant, sha="same")
    assert _sign(repo, first) is True
    later = NOW + timedelta(seconds=SETTINGS.duplicate_window_s + 1)
    assert _reserve(repo, wallet, mandate, merchant, sha="other", now=later)["state"] == "reserved"


def _signed_purchase(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert _sign(repo, purchase) is True
    return mandate, purchase


def test_send_authority_allows_a_signed_purchase_with_its_authority_intact(repo, wallet, merchant):
    _, purchase = _signed_purchase(repo, wallet, merchant)
    assert repo.send_authority_refusal(purchase["id"], NOW) is None


def test_send_authority_refuses_after_the_mandate_is_revoked_or_expired(repo, wallet, merchant):
    mandate, purchase = _signed_purchase(repo, wallet, merchant)
    assert repo.send_authority_refusal(purchase["id"], mandate["expires_at"]) is Refusal.no_active_mandate
    repo.revoke_mandate(mandate["id"], "u1")
    assert repo.send_authority_refusal(purchase["id"], NOW) is Refusal.no_active_mandate


def test_send_authority_refuses_a_block_on_any_merchant_row_of_the_origin(repo, wallet, merchant):
    _, purchase = _signed_purchase(repo, wallet, merchant)
    sibling, _ = repo.upsert_merchant("https://m.example", "0x" + "77" * 20, "base-sepolia", "a1")
    repo.update_merchant(sibling["id"], "blocked", "scam", None, None)
    assert repo.send_authority_refusal(purchase["id"], NOW) is Refusal.merchant_blocked


@pytest.mark.parametrize(
    ("halt", "expected"),
    [("user_frozen", Refusal.user_frozen), ("wallet_frozen", Refusal.wallet_frozen), ("halted", Refusal.wallet_halted)],
)
def test_send_authority_keeps_the_wallet_and_allowance_checks(repo, wallet, merchant, halt, expected):
    _, purchase = _signed_purchase(repo, wallet, merchant)
    if halt == "user_frozen":
        repo.upsert_allowance("u1", 10 * USD, 100 * USD, True, "admin")
    elif halt == "wallet_frozen":
        repo.set_wallet_status(wallet["id"], "frozen")
    else:
        with repo._engine.begin() as conn:
            conn.execute(sa.text("UPDATE wallets SET scan_halted_reason = 'cursor hash changed'"))
    assert repo.send_authority_refusal(purchase["id"], NOW) is expected


def test_send_authority_check_changes_no_purchase_state(repo, wallet, merchant):
    mandate, purchase = _signed_purchase(repo, wallet, merchant)
    repo.revoke_mandate(mandate["id"], "u1")
    assert repo.send_authority_refusal(purchase["id"], NOW) is Refusal.no_active_mandate
    assert tuple(_state(repo, purchase["id"])) == ("signed", None)


def test_purchase_in_flight_refused(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    _reserve(repo, wallet, mandate, merchant)
    assert _refused(lambda: _reserve(repo, wallet, mandate, merchant)) is Refusal.purchase_in_flight


def test_reservation_refuses_inactive_wallet_missing_allowance_and_foreign_mandate(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    foreign = _setup(repo, wallet, funding_user_id="u2")
    assert _refused(lambda: _reserve(repo, wallet, foreign, merchant)) is Refusal.no_active_mandate
    expired = _setup(repo, wallet, session_id="s9", expires_at=NOW)
    assert _refused(lambda: _reserve(repo, wallet, expired, merchant)) is Refusal.no_active_mandate
    with repo._engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM wallet_allowances"))
    assert _refused(lambda: _reserve(repo, wallet, mandate, merchant)) is Refusal.allowance_missing
    repo.upsert_allowance("u1", USD, USD, False, "admin")
    repo.set_wallet_status(wallet["id"], "frozen")
    assert _refused(lambda: _reserve(repo, wallet, mandate, merchant)) is Refusal.wallet_frozen


def test_reservation_rejects_unknown_fields(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    with pytest.raises(ValueError):
        repo.reserve_purchase(
            wallet_id=wallet["id"],
            mandate_id=mandate["id"],
            merchant_id=merchant["id"],
            funding_user_id="u1",
            idempotency_key="k",
            amount=1,
            fields={"method": "GET", "url": "u", "request_sha256": "s", "state": "settled"},
            now=NOW,
            settings=SETTINGS,
            expected_mandate_revision=None,
        )


def _wait_for_row_lock_waiter(engine) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            waiting = conn.execute(
                sa.text("SELECT count(*) FROM pg_locks WHERE locktype IN ('transactionid', 'tuple') AND NOT granted")
            ).scalar_one()
        if waiting:
            return
        time.sleep(0.05)
    raise AssertionError("the reservation never waited on the row lock")


def _race_against_uncommitted(repo, statement: str, params: dict, call):
    out: dict[str, object] = {}

    def run() -> None:
        try:
            out["result"] = call()
        except WalletRefused as exc:
            out["result"] = exc.code

    with repo._engine.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.text(statement), params)
        t = threading.Thread(target=run)
        t.start()
        _wait_for_row_lock_waiter(repo._engine)
        tx.commit()
    t.join(30)
    return out["result"]


def test_frozen_user_and_blocked_merchant_rechecked_under_lock(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    result = _race_against_uncommitted(
        repo,
        "UPDATE wallet_allowances SET frozen = true WHERE user_id = 'u1'",
        {},
        lambda: _reserve(repo, wallet, mandate, merchant),
    )
    assert result is Refusal.user_frozen

    repo.upsert_allowance("u1", 10 * USD, 100 * USD, False, "admin")
    result = _race_against_uncommitted(
        repo,
        "UPDATE merchants SET status = 'blocked' WHERE id = :i",
        {"i": merchant["id"]},
        lambda: _reserve(repo, wallet, mandate, merchant),
    )
    assert result is Refusal.merchant_blocked

    repo.set_merchant_status(merchant["id"], "observed", None, None, None)
    purchase = _reserve(repo, wallet, mandate, merchant)
    result = _race_against_uncommitted(
        repo,
        "UPDATE wallet_allowances SET frozen = true WHERE user_id = 'u1'",
        {},
        lambda: _sign(repo, purchase),
    )
    assert result is False
    assert tuple(_state(repo, purchase["id"])) == ("released", Refusal.user_frozen.value)


def test_reserve_reports_whether_it_inserted(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    fields = {"method": "GET", "url": "https://m.example/data", "request_sha256": "same"}
    args = {
        "wallet_id": wallet["id"],
        "mandate_id": mandate["id"],
        "merchant_id": merchant["id"],
        "funding_user_id": "u1",
        "idempotency_key": "k-created",
        "amount": USD,
        "fields": fields,
        "now": NOW,
        "settings": SETTINGS,
        "expected_mandate_revision": None,
    }
    first, created = repo.reserve_purchase(**args)
    again, created_again = repo.reserve_purchase(**args)
    assert created is True
    assert created_again is False
    assert again["id"] == first["id"]


def test_record_send_keeps_delivered_response_and_claim(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert _sign(repo, purchase)
    repo.record_send(purchase["id"], 200, {"a": "1"}, b"deliverable", "sha", False, {"success": True})
    repo.record_send(purchase["id"], 402, {"b": "2"}, b"nope", "sha2", False, None)
    repo.record_send(purchase["id"], None, None, None, None, False, None)
    with repo._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase["id"]}).one()
    assert row.response_status == 200
    assert bytes(row.response_body) == b"deliverable"
    assert row.response_headers == {"a": "1"}
    assert row.merchant_claim == {"success": True}
    assert row.send_attempts == 3


def test_record_send_overwrites_failures_until_delivery(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert _sign(repo, purchase)
    repo.record_send(purchase["id"], 500, {"a": "1"}, b"boom", "sha", False, None)
    repo.record_send(purchase["id"], 200, {"b": "2"}, b"ok", "sha2", False, {"success": True})
    with repo._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM wallet_purchases WHERE id = :i"), {"i": purchase["id"]}).one()
    assert row.response_status == 200
    assert bytes(row.response_body) == b"ok"
    assert row.merchant_claim == {"success": True}


def test_blocked_origin_refuses_every_payee_under_lock(repo, wallet, merchant):
    mandate = _setup(repo, wallet)
    sibling, _ = repo.upsert_merchant("https://m.example", "0x" + "77" * 20, "base-sepolia", "a1")
    pending = _reserve(repo, wallet, mandate, sibling)
    repo.update_merchant(merchant["id"], "blocked", "scam", None, None)
    assert _sign(repo, pending) is False
    assert tuple(_state(repo, pending["id"])) == ("released", Refusal.merchant_blocked.value)
    session = _setup(repo, wallet, session_id="s2")
    assert _refused(lambda: _reserve(repo, wallet, session, sibling)) is Refusal.merchant_blocked
    elsewhere, _ = repo.upsert_merchant("https://other.example", "0x" + "77" * 20, "base-sepolia", "a1")
    assert _reserve(repo, wallet, session, elsewhere)["state"] == "reserved"
