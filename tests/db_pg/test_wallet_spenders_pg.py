from __future__ import annotations

import threading
import time
import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa

from src.repositories.wallet_pg import MandatePurchaseInFlight
from src.wallet.control_audit import ControlAudit
from src.wallet.funding import resolve_funding
from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg.test_wallet_reservation_pg import (  # noqa: F401
    NOW,
    SETTINGS,
    USD,
    _setup,
    _sign,
    _state,
    merchant,
    repo,
    wallet,
)


@pytest.fixture
def people(repo):
    with repo._engine.begin() as conn:
        for uid in ("u1", "u2", "u3"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, active) VALUES (:i, :e, :n, TRUE)"),
                {"i": uid, "e": f"{uid}@example.com", "n": uid},
            )
        conn.execute(
            sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES ('a1', 'u1', 'Agent', 'agent')")
        )
        conn.execute(sa.text("INSERT INTO user_groups (id, name) VALUES ('g1', 'Analysts')"))
        conn.execute(
            sa.text("INSERT INTO user_group_members (user_id, group_id, source) VALUES ('u2', 'g1', 'manual')")
        )
    return repo


def _share(repo, mandate, spenders):
    return repo.update_mandate(
        mandate["id"],
        funding_user_id="u1",
        expected_revision=repo.get_mandate(mandate["id"])["revision"],
        values={},
        now=NOW,
        widening=False,
        spenders=spenders,
    )


def _reserve_as(repo, wallet, mandate, merchant, spender="u2", key=None):
    row, _ = repo.reserve_purchase(
        wallet_id=wallet["id"],
        mandate_id=mandate["id"],
        merchant_id=merchant["id"],
        funding_user_id="u1",
        spent_by_user_id=spender,
        idempotency_key=key or uuid.uuid4().hex,
        amount=USD,
        fields={
            "method": "GET",
            "url": "https://m.example/data",
            "request_headers": {"accept": "application/json"},
            "request_sha256": uuid.uuid4().hex,
            "purpose": "test",
            "agent_id": "a1",
        },
        now=NOW,
        settings=SETTINGS,
        expected_mandate_revision=None,
    )
    return row


def _released(repo, purchase):
    state = _state(repo, purchase["id"])
    return state.state, state.refusal


def _wait_until_blocked(engine, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            waiting = conn.execute(
                sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'")
            ).scalar_one()
        if waiting:
            return
        time.sleep(0.02)
    raise AssertionError("no backend is waiting on a lock")


def test_an_unlisted_person_cannot_reserve_on_the_owners_mandate(people, wallet, merchant):
    mandate = _setup(people, wallet)
    with pytest.raises(WalletRefused) as exc:
        _reserve_as(people, wallet, mandate, merchant)
    assert exc.value.code is Refusal.no_active_mandate


def test_a_listed_person_reserves_and_signs_with_the_payer_recorded(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    row = _reserve_as(people, wallet, mandate, merchant)
    assert (row["funding_user_id"], row["spent_by_user_id"]) == ("u1", "u2")
    assert _sign(people, row) is True


def test_a_group_member_spends_and_a_later_member_inherits(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("group", "g1")])
    assert _sign(people, _reserve_as(people, wallet, mandate, merchant, "u2")) is True
    with people._engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO user_group_members (user_id, group_id, source) VALUES ('u3', 'g1', 'manual')")
        )
    assert _sign(people, _reserve_as(people, wallet, mandate, merchant, "u3")) is True


def test_removal_between_lookup_and_reserve_refuses_the_reservation(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    assert people.owner_shared_mandate_for("a1", "u1", "u2", NOW)["id"] == mandate["id"]
    _share(people, mandate, [])
    assert people.owner_shared_mandate_for("a1", "u1", "u2", NOW) is None
    with pytest.raises(WalletRefused) as exc:
        _reserve_as(people, wallet, mandate, merchant)
    assert exc.value.code is Refusal.no_active_mandate


def test_pure_removal_during_a_reservation_succeeds_and_the_sign_is_refused(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    row = _reserve_as(people, wallet, mandate, merchant)
    revision = people.get_mandate(mandate["id"])["revision"]
    before, after = _share(people, mandate, [])
    assert after["revision"] == revision + 1
    assert _sign(people, row) is False
    assert _released(people, row) == ("released", "no_active_mandate")


def test_adding_a_spender_or_editing_terms_during_a_reservation_is_refused(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    _reserve_as(people, wallet, mandate, merchant)
    with pytest.raises(MandatePurchaseInFlight):
        _share(people, mandate, [("user", "u2"), ("user", "u3")])
    with pytest.raises(MandatePurchaseInFlight):
        people.update_mandate(
            mandate["id"],
            funding_user_id="u1",
            expected_revision=people.get_mandate(mandate["id"])["revision"],
            values={"amount_atomic": 20 * USD},
            now=NOW,
            widening=True,
            spenders=[],
        )
    assert [s["principal_id"] for s in people.spenders_of(mandate["id"])] == ["u2"]


def test_a_combined_edit_is_one_revision_and_one_audit_row(people, wallet):
    mandate = _setup(people, wallet)
    audit = ControlAudit("u1", "wallet.mandate.updated", "mandate_terms", None, f"mandate:{mandate['id']}")
    before, after = people.update_mandate(
        mandate["id"],
        funding_user_id="u1",
        expected_revision=mandate["revision"],
        values={"amount_atomic": 12 * USD},
        now=NOW,
        widening=True,
        audit=audit,
        spenders=[("user", "u2"), ("group", "g1")],
    )
    assert after["revision"] == mandate["revision"] + 1
    with people._engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'wallet.mandate.updated' AND resource = :r"),
            {"r": f"mandate:{mandate['id']}"},
        ).all()
    assert len(rows) == 1
    params = rows[0].params
    assert params["before"]["spenders"] == []
    assert params["after"]["spenders"] == ["group:g1", "user:u2"]
    assert params["after"]["amount_usd"] == "12"


def test_a_failure_inside_the_edit_leaves_terms_spenders_and_revision_unchanged(people, wallet):
    mandate = _setup(people, wallet)
    with pytest.raises(sa.exc.IntegrityError):
        people.update_mandate(
            mandate["id"],
            funding_user_id="u1",
            expected_revision=mandate["revision"],
            values={"amount_atomic": 12 * USD},
            now=NOW,
            widening=True,
            spenders=[("user", "u2"), ("team", "x")],
        )
    unchanged = people.get_mandate(mandate["id"])
    assert (unchanged["amount_atomic"], unchanged["revision"]) == (mandate["amount_atomic"], mandate["revision"])
    assert people.spenders_of(mandate["id"]) == []


def test_removing_one_spender_succeeds_after_another_lost_access(people, wallet, monkeypatch):
    from src.wallet.mandates import update_mandate_for

    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2"), ("user", "u3")])
    monkeypatch.setattr("src.wallet.runnable.can_run_agent", lambda user_id, agent_id: user_id != "u3")
    monkeypatch.setattr("src.repositories.wallet_repo", lambda: people)
    monkeypatch.setattr("src.wallet.mandates._agent_owner_id", lambda agent_id: "u1")
    owner = {"id": "u1", "email": "u1@example.com"}
    revision = people.get_mandate(mandate["id"])["revision"]
    updated = update_mandate_for(owner, mandate["id"], revision, {}, [("user", "u3")], now=NOW)
    assert updated["revision"] == revision + 1
    assert [s["principal_id"] for s in people.spenders_of(mandate["id"])] == ["u3"]


def test_an_unchanged_spender_set_without_terms_is_no_change(people, wallet):
    from src.repositories.wallet_pg import MandateNoChange

    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    with pytest.raises(MandateNoChange):
        _share(people, mandate, [("user", "u2")])


def test_a_membership_deletion_in_flight_makes_the_sign_wait_and_then_refuse(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("group", "g1")])
    row = _reserve_as(people, wallet, mandate, merchant)
    deleter = people._engine.connect()
    tx = deleter.begin()
    deleter.execute(sa.text("DELETE FROM user_group_members WHERE user_id = 'u2' AND group_id = 'g1'"))
    outcome: list[bool] = []
    thread = threading.Thread(target=lambda: outcome.append(_sign(people, row)))
    thread.start()
    _wait_until_blocked(people._engine)
    assert thread.is_alive()
    tx.commit()
    deleter.close()
    thread.join(30)
    assert outcome == [False]
    assert _released(people, row) == ("released", "no_active_mandate")


def test_user_deletion_and_a_sign_in_flight_take_their_locks_in_one_order(people, wallet, merchant):
    from src.repositories.users_pg import UsersPgRepository

    mandate = _setup(people, wallet)
    _share(people, mandate, [("group", "g1")])
    row = _reserve_as(people, wallet, mandate, merchant)
    holder = people._engine.connect()
    tx = holder.begin()
    holder.execute(
        sa.text("SELECT 1 FROM user_group_members WHERE user_id = 'u2' AND group_id = 'g1' FOR SHARE")
    ).all()
    errors: list[BaseException] = []

    def delete() -> None:
        try:
            UsersPgRepository(people._engine).delete("u2")
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=delete)
    thread.start()
    _wait_until_blocked(people._engine)
    holder.execute(sa.text("SELECT 1 FROM users WHERE id IN ('u1', 'u2') ORDER BY id FOR SHARE")).all()
    tx.commit()
    holder.close()
    thread.join(30)
    assert errors == []
    assert _sign(people, row) is False
    assert _released(people, row) == ("released", "no_active_mandate")


def test_a_sign_racing_the_real_user_deletion_never_deadlocks_or_strands_the_reservation(people, wallet, merchant):
    from src.repositories.users_pg import UsersPgRepository

    mandate = _setup(people, wallet)
    _share(people, mandate, [("group", "g1")])
    row = _reserve_as(people, wallet, mandate, merchant)
    results: list[object] = []

    def sign() -> None:
        try:
            results.append(_sign(people, row))
        except BaseException as exc:
            results.append(exc)

    def delete() -> None:
        try:
            UsersPgRepository(people._engine).delete("u2")
        except BaseException as exc:
            results.append(exc)

    threads = [threading.Thread(target=sign), threading.Thread(target=delete)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(not isinstance(r, BaseException) for r in results), results
    assert _state(people, row["id"]).state in ("signed", "released")


def test_a_sign_in_flight_makes_the_membership_deletion_wait(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("group", "g1")])
    row = _reserve_as(people, wallet, mandate, merchant)
    holder = people._engine.connect()
    tx = holder.begin()
    holder.execute(sa.text("SELECT 1 FROM user_group_members WHERE user_id = 'u2' AND group_id = 'g1' FOR SHARE")).all()
    done = threading.Event()

    def delete() -> None:
        with people._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM user_group_members WHERE user_id = 'u2' AND group_id = 'g1'"))
        done.set()

    thread = threading.Thread(target=delete)
    thread.start()
    _wait_until_blocked(people._engine)
    assert not done.is_set()
    tx.commit()
    holder.close()
    thread.join(30)
    assert done.is_set()
    assert _sign(people, row) is False


def test_a_deactivated_spender_is_refused_at_sign(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    row = _reserve_as(people, wallet, mandate, merchant)
    with people._engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u2'"))
    assert _sign(people, row) is False
    assert _released(people, row) == ("released", "no_active_mandate")


def test_a_deactivated_owner_is_refused_at_sign(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    row = _reserve_as(people, wallet, mandate, merchant)
    with people._engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u1'"))
    assert _sign(people, row) is False
    assert _released(people, row) == ("released", "no_active_mandate")


def test_a_payer_who_no_longer_owns_the_agent_is_refused_at_sign(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    row = _reserve_as(people, wallet, mandate, merchant)
    with people._engine.begin() as conn:
        conn.execute(sa.text("UPDATE agents SET owner_user_id = 'u3' WHERE id = 'a1'"))
    assert _sign(people, row) is False
    assert _released(people, row) == ("released", "no_active_mandate")


def test_a_deleted_group_stops_covering_its_members(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("group", "g1")])
    row = _reserve_as(people, wallet, mandate, merchant)
    with people._engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM user_group_members WHERE group_id = 'g1'"))
        conn.execute(sa.text("DELETE FROM user_groups WHERE id = 'g1'"))
    assert _sign(people, row) is False


def test_own_purchases_keep_their_behaviour(people, wallet, merchant):
    mandate = _setup(people, wallet)
    row = _reserve_as(people, wallet, mandate, merchant, spender="u1")
    assert _sign(people, row) is True


def test_shared_spend_counts_against_the_owners_mandate_across_spenders(people, wallet, merchant):
    mandate = _setup(people, wallet, mandate_atomic=2 * USD)
    _share(people, mandate, [("user", "u2"), ("user", "u3")])
    first = _reserve_as(people, wallet, mandate, merchant, "u2")
    assert _sign(people, first) is True
    second = _reserve_as(people, wallet, mandate, merchant, "u3")
    assert _sign(people, second) is True
    with pytest.raises(WalletRefused) as exc:
        _reserve_as(people, wallet, mandate, merchant, "u2")
    assert exc.value.code is Refusal.mandate_exhausted


def test_a_session_mandate_cannot_be_shared_through_the_repository(people, wallet, merchant):
    mandate = _setup(people, wallet, session_id="s1")
    _share(people, mandate, [("user", "u2")])
    with pytest.raises(WalletRefused) as exc:
        _reserve_as(people, wallet, mandate, merchant)
    assert exc.value.code is Refusal.no_active_mandate


def test_idempotency_is_per_spender(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2"), ("user", "u3")])
    key = "same-key"
    first = _reserve_as(people, wallet, mandate, merchant, "u2", key=key)
    assert _sign(people, first) is True
    second = _reserve_as(people, wallet, mandate, merchant, "u3", key=key)
    assert second["id"] != first["id"]


@pytest.fixture
def runnable(monkeypatch):
    monkeypatch.setattr("src.wallet.runnable.can_run_agent", lambda user_id, agent_id: True)


def test_resolver_prefers_the_callers_own_mandate(people, wallet, runnable):
    own = _setup(people, wallet, funding_user_id="u2", mandate_atomic=USD)
    shared = _setup(people, wallet)
    _share(people, shared, [("user", "u2")])
    decision = resolve_funding(people, "a1", None, "u2", NOW)
    assert (decision.source, decision.mandate["id"], decision.payer_user_id) == ("own", own["id"], "u2")


def test_resolver_uses_the_shared_mandate_when_the_own_one_lapsed_and_says_so(people, wallet, runnable):
    own = _setup(people, wallet, funding_user_id="u2", expires_at=NOW - timedelta(days=1))
    shared = _setup(people, wallet)
    _share(people, shared, [("user", "u2")])
    decision = resolve_funding(people, "a1", None, "u2", NOW)
    assert (decision.source, decision.payer_user_id) == ("shared", "u1")
    assert decision.switched_from == {"mandate_id": own["id"], "status": "expired"}


def test_resolver_resolves_a_group_and_never_shares_to_the_owner_or_the_unlisted(people, wallet, runnable):
    shared = _setup(people, wallet)
    _share(people, shared, [("group", "g1")])
    assert resolve_funding(people, "a1", None, "u2", NOW).source == "shared"
    assert resolve_funding(people, "a1", None, "u3", NOW).source == "none"
    assert resolve_funding(people, "a1", None, "u1", NOW).source == "own"


def test_resolver_requires_the_callers_run_authority(people, wallet, monkeypatch):
    shared = _setup(people, wallet)
    _share(people, shared, [("user", "u2")])
    monkeypatch.setattr("src.wallet.runnable.can_run_agent", lambda user_id, agent_id: False)
    assert resolve_funding(people, "a1", None, "u2", NOW).source == "none"


def test_removal_after_signing_stops_the_resend_of_an_undelivered_authorization(people, wallet, merchant):
    mandate = _setup(people, wallet)
    _share(people, mandate, [("user", "u2")])
    row = _reserve_as(people, wallet, mandate, merchant)
    assert _sign(people, row) is True
    assert people.send_authority_refusal(row["id"], NOW) is None
    _share(people, mandate, [])
    assert people.send_authority_refusal(row["id"], NOW) is Refusal.no_active_mandate
    assert _state(people, row["id"]).state == "signed"
