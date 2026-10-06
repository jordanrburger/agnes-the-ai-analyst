from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.repositories import wallet_repo

from src.repositories.wallet_pg import (
    AmountBelowUsage,
    MandatePurchaseInFlight,
    MandateRevisionConflict,
)
from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg.test_wallet_mandates import API, _allow, _body, enabled, env  # noqa: F401
from tests.db_pg.test_wallet_reservation_pg import (  # noqa: F401
    NOW,
    SETTINGS,
    USD,
    _reserve,
    _settle,
    _setup,
    _sign,
    merchant,
    repo,
    wallet,
)


def _create(env, **over) -> dict:
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, **over))
    assert r.status_code == 201, r.text
    return r.json()


def _patch(env, mandate, who="owner", **body):
    payload = {"expected_revision": mandate["revision"], **body}
    return env["client"].patch(f"{API}/mandates/{mandate['id']}", headers=env[who], json=payload)


def _code(r) -> str:
    return r.json()["detail"]["code"]


def _edit(repo, mandate, now=NOW, widening=False, **values):
    return repo.update_mandate(
        mandate["id"],
        funding_user_id="u1",
        expected_revision=values.pop("revision", mandate["revision"]),
        values=values,
        now=now,
        widening=widening,
    )


def test_new_mandate_starts_at_revision_one(env, enabled):  # noqa: F811
    assert _create(env)["revision"] == 1


def test_edit_changes_fields_bumps_revision_and_returns_view(env, enabled):  # noqa: F811
    m = _create(env, per_purchase_cap_usd="1")
    r = _patch(env, m, task="Buy hourly weather data for Prague", amount_usd="8", per_purchase_cap_usd="2")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["task"], body["amount_usd"], body["per_purchase_cap_usd"], body["revision"]) == (
        "Buy hourly weather data for Prague",
        "8",
        "2",
        2,
    )
    assert (body["funding_user_id"], body["agent_id"], body["period"], body["id"]) == (
        m["funding_user_id"],
        m["agent_id"],
        m["period"],
        m["id"],
    )


def test_omitted_field_is_kept_and_null_cap_removes_it(env, enabled):  # noqa: F811
    m = _create(env, per_purchase_cap_usd="1")
    kept = _patch(env, m, amount_usd="6").json()
    assert kept["per_purchase_cap_usd"] == "1"
    removed = _patch(env, kept, per_purchase_cap_usd=None).json()
    assert removed["per_purchase_cap_usd"] is None and removed["revision"] == 3


def test_expires_in_days_extends_expiry(env, enabled):  # noqa: F811
    m = _create(env)
    r = _patch(env, m, expires_in_days=30)
    assert r.status_code == 200, r.text
    expires = datetime.fromisoformat(r.json()["expires_at"])
    assert expires > datetime.now(UTC) + timedelta(days=29)


def test_stale_revision_is_409_and_changes_nothing(env, enabled):  # noqa: F811
    m = _create(env)
    assert _patch(env, m, amount_usd="6").status_code == 200
    stale = _patch(env, m, amount_usd="9")
    assert stale.status_code == 409 and _code(stale) == "mandate_revision_conflict"
    current = env["client"].get(f"{API}/mandates", headers=env["owner"]).json()[0]
    assert (current["amount_usd"], current["revision"]) == ("6", 2)


def test_only_the_funding_person_may_edit(env, enabled):  # noqa: F811
    m = _create(env)
    assert _patch(env, m, who="other", amount_usd="6").status_code == 403
    assert _patch(env, m, who="admin", amount_usd="6").status_code == 403


def test_unknown_mandate_is_404(env, enabled):  # noqa: F811
    r = env["client"].patch(
        f"{API}/mandates/nope", headers=env["owner"], json={"expected_revision": 1, "amount_usd": "6"}
    )
    assert r.status_code == 404 and _code(r) == "mandate_not_found"


def test_revoked_mandate_cannot_be_edited(env, enabled):  # noqa: F811
    m = _create(env)
    assert env["client"].delete(f"{API}/mandates/{m['id']}", headers=env["owner"]).status_code == 204
    r = _patch(env, m, amount_usd="6")
    assert r.status_code == 409 and _code(r) == "mandate_not_active"


def test_edit_validates_the_resulting_object(env, enabled):  # noqa: F811
    m = _create(env, per_purchase_cap_usd="3")
    assert _code(_patch(env, m, amount_usd="2")) == "invalid_amount"
    assert _code(_patch(env, m, per_purchase_cap_usd="6")) == "invalid_amount"
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert _code(_patch(env, m, expires_at=past)) == "expires_in_the_past"
    assert _code(_patch(env, m, task="What it is for")) == "task_is_placeholder"
    assert _code(_patch(env, m, task="   ")) == "task_required"
    assert _code(_patch(env, m)) == "no_changes"
    assert _code(_patch(env, m, amount_usd=None)) == "invalid_field"
    assert _code(_patch(env, m, expires_at=past, expires_in_days=3)) == "invalid_field"
    assert _patch(env, m, amount_usd="3").status_code == 200


def test_unchanged_values_are_not_a_change(env, enabled):  # noqa: F811
    m = _create(env)
    assert _code(_patch(env, m, amount_usd=m["amount_usd"], task=m["task"])) == "no_changes"


def test_widening_needs_a_live_allowance_but_narrowing_does_not(env, enabled):  # noqa: F811
    m = _create(env)
    frozen = env["client"].put(
        f"{API}/allowances/owner1/freeze", headers=env["admin"], json={"frozen": True, "reason": "review"}
    )
    assert frozen.status_code == 200, frozen.text
    wide = _patch(env, m, amount_usd="9")
    assert wide.status_code == 403 and _code(wide) == "allowance_frozen"
    assert _code(_patch(env, m, task="Buy something else entirely")) == "allowance_frozen"
    narrow = _patch(env, m, amount_usd="3")
    assert narrow.status_code == 200, narrow.text


def test_edit_is_audited_without_the_task_text(env, enabled):  # noqa: F811
    from src.repositories import audit_repo

    m = _create(env)
    secret_task = "Buy the confidential merger report"
    assert _patch(env, m, task=secret_task, amount_usd="7").status_code == 200
    rows = audit_repo().query(action_prefix="wallet.mandate.updated", limit=10)[0]
    assert len(rows) == 1
    assert secret_task not in str(rows)
    params = rows[0]["params"]
    assert params["before"]["amount_usd"] == "5" and params["after"]["amount_usd"] == "7"
    assert params["before"]["revision"] == 1 and params["after"]["revision"] == 2
    assert params["after"]["task_changed"] is True


def test_session_token_only_agent_pat_cannot_edit(env, enabled):  # noqa: F811
    from tests.db_pg.test_wallet_mandates import _pat

    m = _create(env)
    headers = _pat("owner1", "owner@test.com", surface="stack")
    r = env["client"].patch(
        f"{API}/mandates/{m['id']}", headers=headers, json={"expected_revision": 1, "amount_usd": "6"}
    )
    assert r.status_code == 403


def test_switch_off_is_404(env, enabled, monkeypatch):  # noqa: F811
    m = _create(env)
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    assert _patch(env, m, amount_usd="6").status_code == 404


def test_revision_column_defaults_for_existing_rows(repo, wallet):  # noqa: F811
    mandate = _setup(repo, wallet)
    assert mandate["revision"] == 1


def test_edit_while_a_purchase_is_reserved_is_refused(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet)
    _reserve(repo, wallet, mandate, merchant)
    with pytest.raises(MandatePurchaseInFlight):
        _edit(repo, mandate, amount_atomic=20 * USD)
    assert repo.get_mandate(mandate["id"])["revision"] == 1


def test_edit_after_the_purchase_is_signed_is_allowed(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet)
    purchase = _reserve(repo, wallet, mandate, merchant)
    assert _sign(repo, purchase)
    _before, after = _edit(repo, mandate, per_purchase_cap_atomic=USD)
    assert after["revision"] == 2


def test_stale_revision_in_repo(repo, wallet):  # noqa: F811
    mandate = _setup(repo, wallet)
    _edit(repo, mandate, amount_atomic=11 * USD)
    with pytest.raises(MandateRevisionConflict) as exc:
        _edit(repo, mandate, amount_atomic=12 * USD)
    assert exc.value.current_revision == 2


def test_amount_floor_counts_settled_and_unresolved(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet)
    settled = _reserve(repo, wallet, mandate, merchant, amount=2 * USD)
    assert _sign(repo, settled) and _settle(repo, settled)
    signed = _reserve(repo, wallet, mandate, merchant, amount=USD)
    assert _sign(repo, signed)
    with pytest.raises(AmountBelowUsage) as exc:
        _edit(repo, mandate, amount_atomic=3 * USD - 1)
    assert exc.value.floor_atomic == 3 * USD
    _before, after = _edit(repo, mandate, amount_atomic=3 * USD)
    assert after["amount_atomic"] == 3 * USD


def test_monthly_floor_ignores_last_months_settled_usage(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet, period="monthly")
    old = _reserve(repo, wallet, mandate, merchant, amount=4 * USD, now=NOW - timedelta(days=45))
    assert _sign(repo, old, now=NOW - timedelta(days=45)) and _settle(repo, old)
    _before, after = _edit(repo, mandate, amount_atomic=USD)
    assert after["amount_atomic"] == USD


def test_monthly_floor_still_counts_unresolved_exposure_from_earlier_months(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet, period="monthly")
    old = _reserve(repo, wallet, mandate, merchant, amount=4 * USD, now=NOW - timedelta(days=45))
    assert _sign(repo, old, now=NOW - timedelta(days=45))
    with pytest.raises(AmountBelowUsage) as exc:
        _edit(repo, mandate, amount_atomic=USD)
    assert exc.value.floor_atomic == 4 * USD


def test_intent_then_edit_makes_the_reservation_refuse(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet)
    revision_seen_by_intent = mandate["revision"]
    _edit(repo, mandate, task="Something completely different")
    with pytest.raises(WalletRefused) as exc:
        repo.reserve_purchase(
            wallet_id=wallet["id"],
            mandate_id=mandate["id"],
            merchant_id=merchant["id"],
            funding_user_id="u1",
            idempotency_key=uuid.uuid4().hex,
            amount=USD,
            fields={
                "method": "GET",
                "url": "https://m.example/d",
                "request_sha256": uuid.uuid4().hex,
                "agent_id": "a1",
            },
            now=NOW,
            settings=SETTINGS,
            expected_mandate_revision=revision_seen_by_intent,
        )
    assert exc.value.code is Refusal.mandate_changed
    with repo._engine.connect() as conn:
        count = conn.execute(sa.text("SELECT count(*) FROM wallet_purchases")).scalar()
    assert count == 0


def test_reservation_with_current_revision_succeeds_after_an_edit(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet)
    _before, after = _edit(repo, mandate, per_purchase_cap_atomic=2 * USD)
    row, created = repo.reserve_purchase(
        wallet_id=wallet["id"],
        mandate_id=mandate["id"],
        merchant_id=merchant["id"],
        funding_user_id="u1",
        idempotency_key=uuid.uuid4().hex,
        amount=USD,
        fields={"method": "GET", "url": "https://m.example/d", "request_sha256": uuid.uuid4().hex, "agent_id": "a1"},
        now=NOW,
        settings=SETTINGS,
        expected_mandate_revision=after["revision"],
    )
    assert created and row["state"] == "reserved"


def test_concurrent_edits_with_one_revision_apply_exactly_once(repo, wallet):  # noqa: F811
    mandate = _setup(repo, wallet)
    outcomes: list[object] = []
    lock = threading.Lock()
    barrier = threading.Barrier(4)

    def worker(amount: int) -> None:
        barrier.wait()
        try:
            _edit(repo, mandate, amount_atomic=amount * USD)
            result: object = "ok"
        except MandateRevisionConflict:
            result = "conflict"
        with lock:
            outcomes.append(result)

    threads = [threading.Thread(target=worker, args=(11 + i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(map(str, outcomes)) == ["conflict", "conflict", "conflict", "ok"]
    assert repo.get_mandate(mandate["id"])["revision"] == 2


def test_edit_racing_a_reservation_never_leaves_a_purchase_under_the_old_terms(repo, wallet, merchant):  # noqa: F811
    for _ in range(5):
        mandate = _setup(repo, wallet, task="research")
        seen = mandate["revision"]
        barrier = threading.Barrier(2)
        results: dict[str, object] = {}

        def reserve() -> None:
            barrier.wait()
            try:
                row, _ = repo.reserve_purchase(
                    wallet_id=wallet["id"],
                    mandate_id=mandate["id"],
                    merchant_id=merchant["id"],
                    funding_user_id="u1",
                    idempotency_key=uuid.uuid4().hex,
                    amount=USD,
                    fields={
                        "method": "GET",
                        "url": "https://m.example/d",
                        "request_sha256": uuid.uuid4().hex,
                        "agent_id": "a1",
                    },
                    now=NOW,
                    settings=SETTINGS,
                    expected_mandate_revision=seen,
                )
                results["reserve"] = row
            except WalletRefused as exc:
                results["reserve"] = exc.code

        def edit() -> None:
            barrier.wait()
            try:
                _edit(repo, mandate, task="changed", widening=True)
                results["edit"] = "ok"
            except MandatePurchaseInFlight:
                results["edit"] = "in_flight"

        threads = [threading.Thread(target=reserve), threading.Thread(target=edit)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        reserved = isinstance(results["reserve"], dict)
        edited = results["edit"] == "ok"
        assert reserved != edited
        if reserved:
            assert results["edit"] == "in_flight"
        else:
            assert results["reserve"] is Refusal.mandate_changed
        with repo._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM wallet_purchases"))
            conn.execute(sa.text("DELETE FROM spending_mandates"))


def _expire_now(mandate_id: str) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE spending_mandates SET expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(minutes=1), "id": mandate_id},
        )


def test_edit_task_at_the_limit_is_accepted_and_one_over_is_refused(env, enabled):  # noqa: F811
    m = _create(env)
    ok = _patch(env, m, task="x" * 2000)
    assert ok.status_code == 200 and ok.json()["task"] == "x" * 2000
    over = _patch(env, ok.json(), task="y" * 2001)
    assert over.status_code == 422
    assert env["client"].get(f"{API}/mandates", headers=env["owner"]).json()[0]["task"] == "x" * 2000


def test_create_one_over_the_task_limit_is_refused(env, enabled):  # noqa: F811
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, task="x" * 2001))
    assert r.status_code == 422


@pytest.mark.parametrize("task", ["​", "​ ​", "\x00\x01"])
def test_invisible_only_task_is_required_on_create_and_edit(env, enabled, task):  # noqa: F811
    m = _create(env)
    assert _code(_patch(env, m, task=task)) == "task_required"
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, task=task))
    assert r.status_code == 422 and _code(r) == "task_required"


def test_control_characters_are_stripped_before_storing(env, enabled):  # noqa: F811
    m = _create(env, task="Buy\x00 weather data")
    assert m["task"] == "Buy weather data"
    edited = _patch(env, m, task="Buy\x07 hourly weather data")
    assert edited.status_code == 200 and edited.json()["task"] == "Buy hourly weather data"


def test_placeholder_with_odd_formatting_is_refused_on_create_and_edit(env, enabled):  # noqa: F811
    m = _create(env)
    for task in ("WHAT   IT IS FOR...", "wh​at the money is for?", "  Task  "):
        assert _code(_patch(env, m, task=task)) == "task_is_placeholder"
        r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, task=task))
        assert r.status_code == 422 and _code(r) == "task_is_placeholder"


def test_editing_someone_elses_mandate_matches_revoke_and_leaks_nothing(env, enabled):  # noqa: F811
    m = _create(env, task="Buy the confidential merger report", per_purchase_cap_usd="2")
    revoke = env["client"].delete(f"{API}/mandates/{m['id']}", headers=env["other"])
    edit = _patch(env, m, who="other", amount_usd="1")
    assert edit.status_code == revoke.status_code == 403
    assert _code(edit) == _code(revoke) == "not_mandate_owner"
    assert set(edit.json()["detail"]) == {"code", "message"}
    assert "confidential" not in edit.text and "merger" not in edit.text
    still = env["client"].get(f"{API}/mandates", headers=env["owner"]).json()[0]
    assert (still["amount_usd"], still["revision"], still["status"]) == ("5", 1, "active")


def test_editing_an_expired_mandate_is_refused(env, enabled):  # noqa: F811
    m = _create(env)
    _expire_now(m["id"])
    r = _patch(env, m, expires_in_days=30)
    assert r.status_code == 409 and _code(r) == "mandate_not_active"
    assert _code(_patch(env, m, amount_usd="1")) == "mandate_not_active"


def test_editing_a_finance_revoked_mandate_is_refused(env, enabled):  # noqa: F811
    m = _create(env)
    revoked = env["client"].put(
        f"{API}/finance/mandates/{m['id']}/revocation", headers=env["admin"], json={"reason": "review"}
    )
    assert revoked.status_code == 200, revoked.text
    r = _patch(env, m, amount_usd="1")
    assert r.status_code == 409 and _code(r) == "mandate_not_active"


def test_frozen_allowance_allows_every_narrowing_and_refuses_widening(env, enabled):  # noqa: F811
    m = _create(env, per_purchase_cap_usd="3")
    frozen = env["client"].put(
        f"{API}/allowances/owner1/freeze", headers=env["admin"], json={"frozen": True, "reason": "review"}
    )
    assert frozen.status_code == 200, frozen.text
    assert _code(_patch(env, m, expires_in_days=3650)) == "allowance_frozen"
    assert _code(_patch(env, m, per_purchase_cap_usd=None)) == "allowance_frozen"
    assert _code(_patch(env, m, amount_usd="9")) == "allowance_frozen"
    lower_amount = _patch(env, m, amount_usd="4")
    assert lower_amount.status_code == 200, lower_amount.text
    lower_cap = _patch(env, lower_amount.json(), per_purchase_cap_usd="1")
    assert lower_cap.status_code == 200, lower_cap.text
    earlier = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    shorter = _patch(env, lower_cap.json(), expires_at=earlier)
    assert shorter.status_code == 200, shorter.text
    assert shorter.json()["revision"] == 4


def test_edit_while_signed_is_allowed_and_the_signed_amount_is_the_floor(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet)
    signed = _reserve(repo, wallet, mandate, merchant, amount=3 * USD)
    assert _sign(repo, signed)
    _before, after = _edit(repo, mandate, task="Something else entirely")
    assert after["revision"] == 2
    with pytest.raises(AmountBelowUsage) as exc:
        _edit(repo, after, amount_atomic=3 * USD - 1, revision=after["revision"])
    assert exc.value.floor_atomic == 3 * USD
    _b, narrowed = _edit(repo, after, amount_atomic=3 * USD, revision=after["revision"])
    assert narrowed["amount_atomic"] == 3 * USD


def test_monthly_floor_counts_signed_exposure_from_last_month_but_not_settled(repo, wallet, merchant):  # noqa: F811
    mandate = _setup(repo, wallet, period="monthly")
    settled = _reserve(repo, wallet, mandate, merchant, amount=2 * USD, now=NOW - timedelta(days=40))
    assert _sign(repo, settled, now=NOW - timedelta(days=40)) and _settle(repo, settled)
    signed = _reserve(repo, wallet, mandate, merchant, amount=3 * USD, now=NOW - timedelta(days=35))
    assert _sign(repo, signed, now=NOW - timedelta(days=35))
    with pytest.raises(AmountBelowUsage) as exc:
        _edit(repo, mandate, amount_atomic=3 * USD - 1)
    assert exc.value.floor_atomic == 3 * USD


def test_list_filters_to_one_mandate_by_id_and_keeps_owner_scoping(env, enabled):  # noqa: F811
    first = _create(env)
    env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, task="Buy another dataset here"))
    mine = env["client"].get(f"{API}/mandates", headers=env["owner"], params={"mandate_id": first["id"]})
    assert [row["id"] for row in mine.json()] == [first["id"]]
    theirs = env["client"].get(f"{API}/mandates", headers=env["other"], params={"mandate_id": first["id"]})
    assert theirs.status_code == 200 and theirs.json() == []


def test_revision_conflict_carries_the_current_mandate_for_the_owner_only(env, enabled):  # noqa: F811
    m = _create(env)
    assert _patch(env, m, amount_usd="6").status_code == 200
    stale = _patch(env, m, amount_usd="9")
    assert stale.status_code == 409
    embedded = stale.json()["detail"]["mandate"]
    assert (embedded["id"], embedded["revision"], embedded["amount_usd"]) == (m["id"], 2, "6")
    stranger = _patch(env, m, who="other", amount_usd="9")
    assert stranger.status_code == 403 and "mandate" not in stranger.json()["detail"]


def test_stale_read_never_turns_a_revision_conflict_into_a_422(env, enabled, monkeypatch):  # noqa: F811
    from src.repositories.wallet_pg import WalletPgRepository

    m = _create(env)
    stale_row = wallet_repo().get_mandate(m["id"])
    assert _patch(env, m, amount_usd="8").status_code == 200
    real = WalletPgRepository.get_mandate
    reads = iter([stale_row])
    monkeypatch.setattr(
        WalletPgRepository,
        "get_mandate",
        lambda self, mandate_id: next(reads, None) or real(self, mandate_id),
    )
    late = _patch(env, m, amount_usd="5")
    assert late.status_code == 409 and _code(late) == "mandate_revision_conflict"


def test_stale_read_cap_above_amount_is_still_a_conflict_not_invalid_amount(env, enabled, monkeypatch):  # noqa: F811
    from src.repositories.wallet_pg import WalletPgRepository

    m = _create(env, per_purchase_cap_usd="1")
    stale_row = wallet_repo().get_mandate(m["id"])
    assert _patch(env, m, amount_usd="8").status_code == 200
    real = WalletPgRepository.get_mandate
    reads = iter([stale_row])
    monkeypatch.setattr(
        WalletPgRepository,
        "get_mandate",
        lambda self, mandate_id: next(reads, None) or real(self, mandate_id),
    )
    late = _patch(env, m, per_purchase_cap_usd="7")
    assert late.status_code == 409 and _code(late) == "mandate_revision_conflict"


def test_two_clients_at_the_same_revision_setting_the_same_amount_second_gets_409(env, enabled):  # noqa: F811
    m = _create(env)
    first = _patch(env, m, amount_usd="8")
    second = _patch(env, m, amount_usd="8")
    assert first.status_code == 200
    assert second.status_code == 409 and _code(second) == "mandate_revision_conflict"
