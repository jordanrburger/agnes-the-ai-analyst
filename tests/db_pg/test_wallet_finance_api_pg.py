# ruff: noqa: F811
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from tests.db_pg.test_wallet_finance import (  # noqa: F401
    ADDR,
    API,
    USD,
    _halt,
    _settled_purchase,
    _sign,
    chain,
    env,
)
from tests.db_pg.test_wallet_finance import (
    _reserve as _reserve_one,
)


def _reserve(env, **kw):
    kw.setdefault("url", f"https://m.example/{uuid.uuid4().hex}")
    return _reserve_one(env, **kw)


def _signed(env, **kw):
    purchase = _reserve(env, **kw)
    _sign(env, purchase)
    return purchase


def _topup(env, amount, *, occurred_at=None):
    group = uuid.uuid4().hex
    with env["repo"]._engine.begin() as conn:
        for account, value in ((f"wallet:{env['wallet']['id']}", amount), ("external:topup", -amount)):
            conn.execute(
                sa.text(
                    "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, kind, occurred_at,"
                    " time_basis) VALUES (:i, :g, :a, :m, 'topup', :o, 'chain')"
                ),
                {"i": uuid.uuid4().hex, "g": group, "a": account, "m": value, "o": occurred_at or datetime.now(UTC)},
            )


def _reader(env):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    group = user_groups_repo().create(name="controllers", created_by="admin1")
    user_group_members_repo().add_member("reader1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(
        group_id=group["id"], resource_type="wallet", resource_id="finance-read", assigned_by="admin1"
    )
    from app.auth.jwt import create_access_token

    return {"Authorization": f"Bearer {create_access_token('reader1', 'reader@test.com')}"}


def test_overview_current_block_is_one_snapshot(env, chain, monkeypatch):
    from src.repositories import wallet_finance_repo

    _topup(env, 20 * USD)
    _settled_purchase(env, amount=3 * USD)
    _sign(env, _reserve(env, amount=2 * USD))
    _reserve(env, amount=1 * USD)
    repo = wallet_finance_repo()
    calls = []
    real = type(repo).finance_snapshot

    def spy(self, wallet_id, now):
        calls.append(wallet_id)
        return real(self, wallet_id, now)

    monkeypatch.setattr(type(repo), "finance_snapshot", spy)
    r = env["client"].get(f"{API}/overview", headers=env["fin"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert calls == [env["wallet"]["id"]]
    current = body["current"]
    assert current["ledger_balance_usd"] == "17"
    assert current["pending_usd"] == "3" and current["pending_count"] == 2
    assert current["signed_pending_usd"] == "2" and current["signed_count"] == 1
    assert current["available_usd"] == "14"
    assert current["as_of"]
    assert body["settled_month_usd"] == "3"
    assert body["period_basis"] == "reservation_date" and body["timezone"] == "UTC"
    assert body["asset"] == "USDC" and body["funds"] == "test" and body["chain_id"] == 84532
    assert body["last_deposit"]["amount_usd"] == "20"
    for gone in ("outstanding_usd", "balance_usd", "scan_cursor_block", "scan_halted_reason"):
        assert gone not in body


def test_overview_chain_has_own_observation_time(env, chain):
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["chain"]["balance_usd"] == "42" and body["chain"]["error"] is None
    observed = datetime.fromisoformat(body["chain"]["observed_at"])
    assert abs(observed - datetime.now(UTC)) < timedelta(minutes=1)


def test_overview_unknown_chain_keeps_ledger_figures(env, chain):
    _topup(env, 5 * USD)
    chain.unavailable = True
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["chain"] == {"balance_usd": None, "error": "chain_unavailable", "observed_at": None}
    assert body["current"]["ledger_balance_usd"] == "5" and body["current"]["available_usd"] == "5"
    assert not [a for a in body["action_items"] if a["kind"] == "low_balance"]


def test_overview_no_journal_available_null(env, chain):
    _reserve(env, amount=1 * USD)
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["current"]["ledger_balance_usd"] is None
    assert body["current"]["available_usd"] is None
    assert body["current"]["pending_usd"] == "1"
    assert body["last_deposit"] is None


def test_overview_reader_cannot_control(env, chain):
    reader = _reader(env)
    r = env["client"].get(f"{API}/overview", headers=reader)
    assert r.status_code == 200, r.text
    assert r.json()["can_control"] is False
    assert r.json()["can_manage_notices"] is False
    assert env["client"].get(f"{API}/overview", headers=env["fin"]).json()["can_control"] is True
    assert env["client"].get(f"{API}/overview", headers=env["fin"]).json()["can_manage_notices"] is True
    assert env["client"].get(f"{API}/overview", headers=env["admin"]).json()["can_control"] is True
    assert env["client"].post(f"{API}/freeze", headers=reader, json={"reason": "x"}).status_code == 403
    assert env["client"].get(f"{API}/overview", headers=env["owner"]).status_code == 403


def test_overview_attention_live_conditions(env, chain, monkeypatch):
    from app import instance_config

    real = instance_config.get_value

    def fake(*keys, default=None):
        if keys == ("wallet", "low_balance_usd"):
            return "100"
        return real(*keys, default=default)

    monkeypatch.setattr("app.api.wallet_finance.get_value", fake)
    _halt(env)
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    kinds = [a["kind"] for a in body["action_items"]]
    assert kinds == ["reconciliation_halted", "low_balance"]
    assert all(a["source"] == "live" for a in body["action_items"])
    assert body["action_items"][0]["key"] == f"reconciliation_halted:wallet:{env['wallet']['id']}"
    assert body["reconciliation"]["status"] == "halted"
    assert body["reconciliation"]["halted_reason"]
    assert body["low_balance_threshold_usd"] == "100"


def test_overview_status_change_is_attributed(env, chain):
    env["repo"].transition_live_wallet("active", "frozen", by="fin1", reason="audit")
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["status"] == "frozen"
    assert body["status_changed_by"] == {"id": "fin1", "name": "Fin", "email": "fin@test.com", "deleted": False}
    assert body["status_reason"] == "audit" and body["status_changed_at"]


def _set(env, purchase, **cols):
    assignments = ", ".join(f"{k} = :{k}" for k in cols)
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text(f"UPDATE wallet_purchases SET {assignments} WHERE id = :pid"), {**cols, "pid": purchase["id"]}
        )


def _page(env, headers=None, **params):
    r = env["client"].get(f"{API}/finance/purchases", headers=headers or env["fin"], params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _page_csv(env, headers=None, **params):
    r = env["client"].get(f"{API}/finance/purchases", headers=headers or env["fin"], params={**params, "format": "csv"})
    assert r.status_code == 200, r.text
    return r


def _clone_purchases(env, purchase, n):
    with env["repo"]._engine.begin() as conn:
        columns = list(
            conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'wallet_purchases'"
                    " ORDER BY ordinal_position"
                )
            ).scalars()
        )
        override = {
            "id": "md5(random()::text || g::text)",
            "idempotency_key": "md5(random()::text || g::text)",
            "nonce": "NULL",
            "tx_hash": "NULL",
            "reserved_at": "reserved_at - g * interval '1 second'",
        }
        select = ", ".join(override.get(c, f'"{c}"') for c in columns)
        names = ", ".join(f'"{c}"' for c in columns)
        conn.execute(
            sa.text(
                f"INSERT INTO wallet_purchases ({names}) SELECT {select}"
                " FROM wallet_purchases, generate_series(1, :n) g WHERE id = :pid"
            ),
            {"n": n, "pid": purchase["id"]},
        )


def _csv_rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def test_purchases_page_and_cursor(env):
    made = {_signed(env, amount=(i + 1) * USD)["id"] for i in range(5)}
    first = _page(env, limit=2)
    assert first["total"] == 5 and len(first["purchases"]) == 2 and first["last_page"] is False
    assert first["timezone"] == "UTC" and first["as_of"]
    seen = [p["id"] for p in first["purchases"]]
    cursor = first["next_cursor"]
    while cursor:
        page = _page(env, limit=2, cursor=cursor)
        seen += [p["id"] for p in page["purchases"]]
        cursor = page["next_cursor"]
    assert len(seen) == 5 and set(seen) == made
    by_amount = _page(env, sort="amount", order="asc", limit=5)["purchases"]
    assert [p["amount_usd"] for p in by_amount] == ["1", "2", "3", "4", "5"]
    row = by_amount[0]
    assert row["funding_user"] == {"id": "owner1", "name": "Owner", "email": "owner@test.com", "deleted": False}
    assert row["agent"]["id"] == "a1"
    assert row["merchant"]["origin"] == "https://m.example"
    assert row["payment_state"] == "signed" and row["delivery_outcome"] == "not_sent"


def test_purchases_last_page_flag(env):
    _signed(env)
    _signed(env)
    page = _page(env, limit=2)
    assert page["last_page"] is True and page["next_cursor"] is None
    assert _page(env, limit=1)["last_page"] is False


def test_cursor_reused_with_other_filters_422(env):
    for _ in range(3):
        _signed(env)
    cursor = _page(env, limit=1)["next_cursor"]
    c = env["client"]
    r = c.get(f"{API}/finance/purchases", headers=env["fin"], params={"limit": 1, "cursor": cursor, "agent_id": "a1"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_cursor"
    r = c.get(f"{API}/finance/purchases", headers=env["fin"], params={"cursor": cursor, "sort": "amount"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_cursor"
    r = c.get(f"{API}/finance/purchases", headers=env["fin"], params={"cursor": "%%%"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_cursor"
    assert c.get(f"{API}/finance/purchases", headers=env["fin"], params={"limit": 201}).status_code == 422


def test_purchases_state_multi_filter(env):
    settled = _settled_purchase(env)
    signed = _reserve(env)
    _sign(env, signed)
    _reserve(env)
    rows = _page(env, state=["settled", "signed"])
    assert {p["id"] for p in rows["purchases"]} == {settled["id"], signed["id"]}
    assert rows["applied_filters"]["state"] == ["settled", "signed"]
    assert env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params={"state": "x"}).status_code == 422


def test_renamed_user_new_name_same_id_in_page_and_export(env):
    _reserve(env)
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET name = 'Renamed' WHERE id = 'owner1'"))
    row = _page(env)["purchases"][0]
    assert row["funding_user"]["id"] == "owner1" and row["funding_user"]["name"] == "Renamed"
    exported = _csv_rows(_page_csv(env).text)
    assert exported[0]["funding_user_id"] == "owner1" and exported[0]["funding_user_name"] == "Renamed"
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET funding_user_id = 'gone1'"))
    row = _page(env)["purchases"][0]
    assert row["funding_user"] == {"id": "gone1", "name": None, "email": None, "deleted": True}
    assert _csv_rows(_page_csv(env).text)[0]["funding_user_id"] == "gone1"


def test_csv_streams_more_than_1000_rows(env):
    _clone_purchases(env, _reserve(env), 1100)
    r = _page_csv(env)
    assert r.headers["content-type"].startswith("text/csv")
    rows = _csv_rows(r.text)
    assert len(rows) == 1101
    assert len({row["purchase_id"] for row in rows}) == 1101


def test_csv_amounts_are_exact_strings(env):
    _signed(env, amount=1)
    _signed(env, amount=1_234_567, purpose="=SUM(A1)")
    rows = _csv_rows(_page_csv(env, sort="amount", order="asc").text)
    assert [row["amount_usd"] for row in rows] == ["0.000001", "1.234567"]
    assert rows[1]["purpose"] == "'=SUM(A1)"
    assert rows[0]["asset"] == "USDC" and rows[0]["delivery_outcome"] == "not_sent"


def test_csv_carries_export_filters_and_as_of(env):
    _reserve(env)
    since = "2020-01-01T00:00:00+00:00"
    r = _page_csv(env, agent_id="a1", state=["reserved"], since=since)
    as_of = r.headers["x-export-as-of"]
    assert datetime.fromisoformat(as_of)
    assert "wallet-purchases_2020-01-01_now.csv" in r.headers["content-disposition"]
    rows = _csv_rows(r.text)
    assert list(rows[0])[-2:] == ["export_filters", "export_as_of"]
    assert json.loads(rows[0]["export_filters"]) == {"agent_id": "a1", "since": since, "state": ["reserved"]}
    assert rows[0]["export_as_of"] == as_of


def _commit_after_as_of(monkeypatch, action):
    import src.repositories.wallet_finance_pg as finance_pg

    real = finance_pg._as_of
    pending = [action]

    def as_of_then_commit(conn):
        stamp = real(conn)
        while pending:
            pending.pop()()
        return stamp

    monkeypatch.setattr(finance_pg, "_as_of", as_of_then_commit)


def test_csv_snapshot_ignores_settlement_during_export(env, monkeypatch):
    signed = _signed(env, amount=2 * USD)
    _signed(env, amount=1 * USD)
    _commit_after_as_of(
        monkeypatch,
        lambda: env["repo"].mark_settled(signed["id"], uuid.uuid4().hex, "0x" + uuid.uuid4().hex, 100),
    )
    r = _page_csv(env, sort="amount", order="asc")
    rows = {row["purchase_id"]: row for row in _csv_rows(r.text)}
    assert rows[signed["id"]]["payment_state"] == "signed"
    settled = env["repo"].get_purchase(signed["id"])
    assert settled["state"] == "settled"
    assert settled["resolved_at"] > datetime.fromisoformat(r.headers["x-export-as-of"])


def test_page_total_and_rows_from_one_snapshot(env, monkeypatch):
    _signed(env)
    _signed(env)
    _commit_after_as_of(monkeypatch, lambda: _signed(env))
    page = _page(env)
    assert page["total"] == 2 and len(page["purchases"]) == 2
    assert _page(env)["total"] == 3


def test_csv_requires_reader(env):
    from src.repositories import agents_repo
    from tests.db_pg.test_wallet_finance import _agent_pat

    _reserve(env)
    reader = _reader(env)
    assert _page_csv(env, headers=env["fin"]).status_code == 200
    assert _page_csv(env, headers=reader).status_code == 200
    assert len(_page(env, headers=reader)["purchases"]) == 1
    r = env["client"].get(f"{API}/finance/purchases", headers=env["owner"], params={"format": "csv"})
    assert r.status_code == 403
    agent = agents_repo().get_or_create_default("owner1")
    pat = _agent_pat("owner1", "owner@test.com", agent["id"])
    r = env["client"].get(f"{API}/finance/purchases", headers=pat, params={"format": "csv"})
    assert r.status_code in (401, 403)


def _detail(env, purchase, headers=None):
    r = env["client"].get(f"{API}/finance/purchases/{purchase['id']}", headers=headers or env["fin"])
    assert r.status_code == 200, r.text
    return r.json()


def test_purchase_detail_timeline_unknown_times_are_null(env):
    purchase = _settled_purchase(env, purpose="buy data")
    _set(env, purchase, signed_at=None)
    body = _detail(env, purchase)
    events = {e["event"]: e for e in body["timeline"]}
    assert list(events) == ["reserved", "signed", "settled"]
    assert events["reserved"]["at"] is not None
    assert events["signed"]["at"] is None
    assert events["settled"]["at"] is None
    assert body["settlement"]["tx_hash"] == body["tx_hash"]
    assert body["settlement"]["explorer_url"] == f"https://sepolia.basescan.org/tx/{body['tx_hash']}"
    assert body["mandate"]["id"] == env["mandate"]["id"] and body["mandate"]["amount_usd"] == "500"
    assert body["technical"]["session_id"] == "s1" and body["technical"]["method"] == "GET"
    assert body["purpose"] == "buy data" and body["payment_state"] == "settled"
    reader = _reader(env)
    assert _detail(env, purchase, headers=reader)["id"] == purchase["id"]
    when = datetime(2026, 1, 2, tzinfo=UTC)
    _set(env, purchase, signed_at=when, first_sent_at=when, last_sent_at=when, send_attempts=2)
    events = {e["event"]: e for e in _detail(env, purchase)["timeline"]}
    assert list(events) == ["reserved", "signed", "sent", "settled"]
    assert datetime.fromisoformat(events["sent"]["at"]) == when


def test_purchase_detail_delivery_cases(env):
    empty = _settled_purchase(env)
    _set(env, empty, send_attempts=1, response_status=204, response_body=b"")
    assert _detail(env, empty)["delivery"] == {
        "outcome": "response_received",
        "response_status": 204,
        "body_retained": True,
        "body_bytes": 0,
        "truncated": False,
    }
    truncated = _settled_purchase(env)
    _set(env, truncated, send_attempts=1, response_status=200, response_body=b"x" * 10, response_truncated=True)
    delivery = _detail(env, truncated)["delivery"]
    assert delivery["outcome"] == "response_received" and delivery["body_bytes"] == 10 and delivery["truncated"]
    lost = _reserve(env)
    _sign(env, lost)
    _set(env, lost, send_attempts=3, response_status=None, response_body=None)
    delivery = _detail(env, lost)["delivery"]
    assert delivery["outcome"] == "no_response" and delivery["body_retained"] is False
    assert delivery["body_bytes"] is None
    failed = _settled_purchase(env)
    _set(env, failed, send_attempts=1, response_status=500, response_body=b"err")
    body = _detail(env, failed)
    assert body["payment_state"] == "settled" and body["delivery"]["outcome"] == "merchant_error"


def test_purchase_detail_reports_the_effective_mandate_status(env):
    purchase = _signed(env)
    assert _detail(env, purchase)["mandate"]["status"] == "active"
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE spending_mandates SET expires_at = :t WHERE id = :i"),
            {"t": datetime.now(UTC) - timedelta(minutes=1), "i": env["mandate"]["id"]},
        )
    assert _detail(env, purchase)["mandate"]["status"] == "expired"


def test_purchase_detail_404(env):
    r = env["client"].get(f"{API}/finance/purchases/missing", headers=env["fin"])
    assert r.status_code == 404 and r.json()["detail"]["code"] == "purchase_not_found"
    assert env["client"].get(f"{API}/finance/purchases/missing", headers=env["owner"]).status_code == 403


def _audits(action):
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action_prefix=action, limit=50)
    rows = [r for r in entries if r["action"] == action]
    return [json.loads(r["params"]) if isinstance(r["params"], str) else r["params"] for r in rows]


def test_merchant_counts_and_refs(env):
    _settled_purchase(env)
    _signed(env)
    env["client"].patch(
        f"{API}/merchants/{env['merchant']['id']}", headers=env["fin"], json={"status": "blocked", "reason": "scam"}
    )
    rows = {r["id"]: r for r in env["client"].get(f"{API}/merchants", headers=_reader(env)).json()}
    row = rows[env["merchant"]["id"]]
    assert row["purchase_count"] == 2 and row["settled_count"] == 1
    assert row["first_seen_agent"] == {"id": "a1", "name": None, "deleted": True}
    assert row["status_changed_by"] == {"id": "fin1", "name": "Fin", "email": "fin@test.com", "deleted": False}
    assert row["status_changed_at"] is not None
    idle, _ = env["repo"].upsert_merchant("https://idle.example", "0x" + "ee" * 20, "base-sepolia", "a1")
    rows = {r["id"]: r for r in env["client"].get(f"{API}/merchants", headers=env["fin"]).json()}
    assert rows[idle["id"]]["purchase_count"] == 0 and rows[idle["id"]]["status_changed_by"] is None


def test_merchant_list_reads_amounts_and_counts_from_one_snapshot(env, monkeypatch):
    signed = _signed(env, amount=2 * USD)
    _commit_after_as_of(
        monkeypatch,
        lambda: env["repo"].mark_settled(signed["id"], uuid.uuid4().hex, "0x" + uuid.uuid4().hex, 100),
    )
    rows = {r["id"]: r for r in env["client"].get(f"{API}/merchants", headers=env["fin"]).json()}
    row = rows[env["merchant"]["id"]]
    assert env["repo"].get_purchase(signed["id"])["state"] == "settled"
    assert row["pending_usd"] == "2" and row["spent_today_usd"] == "0"
    assert row["purchase_count"] == 1 and row["settled_count"] == 0


def test_merchant_update_returns_before_after_exposure_and_audits(env):
    _signed(env, amount=2 * USD)
    mid = env["merchant"]["id"]
    r = env["client"].patch(f"{API}/merchants/{mid}", headers=env["fin"], json={"status": "blocked", "reason": "scam"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["before"]["status"] == "observed" and body["after"]["status"] == "blocked"
    assert body["after"]["status_reason"] == "scam"
    assert body["exposure"]["scope"] == "merchant" and body["exposure"]["id"] == mid
    assert body["exposure"]["signed_usd"] == "2" and body["exposure"]["count"] == 1
    audit = _audits("wallet.merchant.update")[0]
    assert audit["before"]["status"] == "observed" and audit["after"]["status"] == "blocked"
    assert audit["reason"] == "scam"
    assert (
        env["client"].patch(f"{API}/merchants/{mid}", headers=_reader(env), json={"status": "observed"}).status_code
        == 403
    )


def test_freeze_requires_reason(env):
    c = env["client"]
    for body in (None, {}, {"reason": "   "}):
        r = c.post(f"{API}/freeze", headers=env["fin"], json=body)
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["code"] == "reason_required"
    assert c.post(f"{API}/freeze", headers=env["fin"], json={"reason": "x" * 501}).status_code == 422
    assert env["repo"].get_active_wallet()["status"] == "active"


def test_freeze_unfreeze_resume_return_before_after_exposure(env):
    _signed(env, amount=3 * USD)
    _reserve(env, amount=1 * USD)
    c = env["client"]
    r = c.post(f"{API}/freeze", headers=env["fin"], json={"reason": "  incident 7 "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["before"]["status"] == "active" and body["after"]["status"] == "frozen"
    assert body["after"]["status_reason"] == "incident 7"
    assert body["after"]["status_changed_by"]["id"] == "fin1"
    for key in ("exposure_before", "exposure"):
        assert body[key]["scope"] == "wallet" and body[key]["id"] == env["wallet"]["id"]
        assert body[key]["reserved_usd"] == "1" and body[key]["signed_usd"] == "3" and body[key]["count"] == 2
    assert _audits("wallet.freeze")[0]["reason"] == "incident 7"
    r = c.post(f"{API}/unfreeze", headers=env["fin"])
    assert r.status_code == 200, r.text
    assert r.json()["before"]["status"] == "frozen" and r.json()["after"]["status"] == "active"
    assert _audits("wallet.unfreeze")[0]["reason"] is None
    r = c.post(f"{API}/unfreeze", headers=env["fin"], json={"reason": "again"})
    assert r.status_code == 409
    _halt(env)
    r = c.post(f"{API}/resume-scan", headers=env["fin"], json={"reason": "checked"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["before"]["scan_halted_reason"] and body["after"]["scan_halted_reason"] is None
    assert body["exposure"]["signed_usd"] == "3"


def test_resume_scan_audited(env):
    _halt(env)
    r = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"reason": "checked the explorer"})
    assert r.status_code == 200, r.text
    audit = _audits("wallet.scan.resume")[0]
    assert audit["reason"] == "checked the explorer"
    assert audit["before"]["scan_halted_reason"] and audit["after"]["scan_halted_reason"] is None


def test_notice_related_record_and_incident_key(env):
    wid = env["wallet"]["id"]
    env["repo"].enqueue_notice("n1", "wallet.scan_halted", {"grant": "wallet"}, {"wallet_id": wid, "reason": "gap"})
    purchase = _signed(env)
    env["repo"].enqueue_notice("n2", "purchase.unresolved", {"grant": "wallet"}, {"purchase_id": purchase["id"]})
    env["repo"].enqueue_notice("n3", "wallet.topup", {"grant": "wallet"}, {"amount_atomic": USD})
    r = env["client"].get(f"{API}/notices", headers=_reader(env))
    assert r.status_code == 200, r.text
    notices = {n["kind"]: n for n in r.json()["notices"]}
    halted = notices["wallet.scan_halted"]
    assert halted["severity"] == "urgent" and halted["incident_key"] == f"reconciliation_halted:wallet:{wid}"
    assert halted["related"] is None
    unresolved = notices["purchase.unresolved"]
    assert unresolved["incident_key"] == f"overdue_settlement:wallet:{wid}"
    pid = purchase["id"]
    assert unresolved["related"] == {"type": "purchase", "id": pid, "href": f"/wallet/purchases/{pid}"}
    assert notices["wallet.topup"]["severity"] == "info"


def _settings(monkeypatch, values):
    from app import instance_config

    real = instance_config.get_value

    def fake(*keys, default=None):
        if len(keys) == 2 and keys[0] == "wallet" and keys[1] in values:
            return values[keys[1]]
        return real(*keys, default=default)

    monkeypatch.setattr("app.api.wallet_finance.get_value", fake)


def _scan_state(env, *, checked_at, checked_through, failure=None, failed_at=None, detail=None):
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE wallets SET scan_cursor_block = 7, scan_cursor_hash = '0xhash', scan_checked_at = :c,"
                " scan_cursor_time = :t, scan_failure = :f, scan_failed_at = :fa, scan_failure_detail = :d WHERE id = :w"
            ),
            {
                "c": checked_at,
                "t": checked_through,
                "f": failure,
                "fa": failed_at,
                "d": detail,
                "w": env["wallet"]["id"],
            },
        )


def test_overview_bad_settings_fall_back_to_defaults(env, chain, monkeypatch, caplog):
    import logging

    _scan_state(env, checked_at=datetime.now(UTC), checked_through=datetime.now(UTC))
    overdue = _signed(env)
    _set(env, overdue, signed_at=datetime.now(UTC) - timedelta(minutes=20))
    for bad in ("abc", "-5", "0", None):
        _settings(
            monkeypatch,
            {"reconciliation_stale_minutes": bad, "unresolved_alert_minutes": bad, "attention_window_days": bad},
        )
        with caplog.at_level(logging.WARNING):
            r = env["client"].get(f"{API}/overview", headers=env["fin"])
        assert r.status_code == 200, r.text
        assert "overdue_settlement" in [a["kind"] for a in r.json()["action_items"]]
    assert "unresolved_alert_minutes" in caplog.text


def test_wallet_control_flags_a_change_after_the_control(env, monkeypatch):
    from src.repositories import wallet_finance_repo

    cls = type(wallet_finance_repo())
    real = cls.exposure
    calls = []

    def racing(self, scope, scope_id):
        calls.append(scope_id)
        if len(calls) == 2:
            with env["repo"]._engine.begin() as conn:
                conn.execute(sa.text("UPDATE wallets SET status_reason = 'changed' WHERE id = :i"), {"i": scope_id})
        return real(self, scope, scope_id)

    r = env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "first"})
    assert r.status_code == 200 and r.json()["after_is_current"] is True
    monkeypatch.setattr(cls, "exposure", racing)
    r = env["client"].post(f"{API}/unfreeze", headers=env["fin"], json={"reason": "second"})
    assert r.status_code == 200, r.text
    assert r.json()["after_is_current"] is False


def test_wallet_control_exposure_before_belongs_to_the_controlled_wallet(env, monkeypatch):
    real_wallet = env["wallet"]["id"]
    cls = type(env["repo"])
    real = cls.get_active_wallet
    seen = []

    def rotated(self):
        row = real(self)
        if not seen:
            seen.append(1)
            return {**row, "id": "older-wallet"}
        return row

    monkeypatch.setattr(cls, "get_active_wallet", rotated)
    r = env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "x"})
    assert r.status_code == 200, r.text
    assert r.json()["exposure_before"]["id"] == real_wallet


def test_merchant_reason_kept_for_limits_and_reset(env):
    mid = env["merchant"]["id"]
    body = {"status": "promoted", "daily_usd": "2", "monthly_usd": "9", "reason": "contract signed"}
    r = env["client"].patch(f"{API}/merchants/{mid}", headers=env["fin"], json=body)
    assert r.status_code == 200, r.text
    assert _audits("wallet.merchant.update")[0]["reason"] == "contract signed"
    r = env["client"].patch(
        f"{API}/merchants/{mid}", headers=env["fin"], json={"status": "observed", "reason": "ended"}
    )
    assert r.status_code == 200
    assert [a["reason"] for a in _audits("wallet.merchant.update")][:2] in (
        ["ended", "contract signed"],
        ["contract signed", "ended"],
    )


def test_merchant_identities_are_joined_not_looked_up(env, monkeypatch):
    from src.repositories import users_repo

    for i in range(3):
        merchant, _ = env["repo"].upsert_merchant(f"https://m{i}.example", "0x" + f"{i:02d}" * 20, "base-sepolia", "a1")
        env["repo"].update_merchant(merchant["id"], "blocked", "r", None, None, by="owner1")
    cls = type(users_repo())
    real = cls.get_by_id
    asked = []

    def counting(self, user_id):
        asked.append(user_id)
        return real(self, user_id)

    monkeypatch.setattr(cls, "get_by_id", counting)
    rows = env["client"].get(f"{API}/merchants", headers=env["fin"]).json()
    assert sum(1 for r in rows if r["status_changed_by"]) == 3
    assert asked.count("owner1") == 0


def test_purchase_detail_block_time_falls_back_to_the_chain_event(env):
    purchase = _settled_purchase(env)
    tx = env["repo"].get_purchase(purchase["id"])["tx_hash"]
    when = datetime(2026, 3, 4, 5, 6, tzinfo=UTC)
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_chain_events (id, wallet_id, chain_id, tx_hash, log_index, block_number,"
                " block_hash, kind, purchase_id, block_time) VALUES (:i, :w, 84532, :t, 0, 77, '0xb',"
                " 'transfer_out', :p, :bt)"
            ),
            {"i": uuid.uuid4().hex, "w": env["wallet"]["id"], "t": tx, "p": purchase["id"], "bt": when},
        )
    body = _detail(env, purchase)
    assert datetime.fromisoformat(body["settlement"]["block_time"]) == when
    events = {e["event"]: e for e in body["timeline"]}
    assert datetime.fromisoformat(events["settled"]["at"]) == when


def test_long_reasons_are_a_typed_422(env):
    _halt(env)
    long = "x" * 501
    c, h = env["client"], env["fin"]
    mid = env["merchant"]["id"]
    for r in (
        c.post(f"{API}/freeze", headers=h, json={"reason": long}),
        c.post(f"{API}/unfreeze", headers=h, json={"reason": long}),
        c.post(f"{API}/resume-scan", headers=h, json={"reason": long}),
        c.patch(f"{API}/merchants/{mid}", headers=h, json={"status": "blocked", "reason": long}),
    ):
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["code"] == "reason_too_long"
    assert env["repo"].get_active_wallet()["status"] == "active"


def test_notice_of_an_old_wallet_keeps_that_wallets_incident(env):
    old = env["wallet"]["id"]
    purchase = _signed(env)
    env["repo"].create_wallet("0x" + "ef" * 20, "base-sepolia", "0x036CbD53842c5426634e7929541eC2318f3dCF7e")
    env["repo"].enqueue_notice("u1", "purchase.unresolved", {"grant": "wallet"}, {"purchase_id": purchase["id"]})
    env["repo"].enqueue_notice("u2", "purchase.unresolved", {"grant": "wallet"}, {})
    notices = {n["id"]: n for n in env["client"].get(f"{API}/notices", headers=env["fin"]).json()["notices"]}
    keys = sorted(n["incident_key"] for n in notices.values())
    assert f"overdue_settlement:wallet:{old}" in keys
    orphan = next(n for n in notices.values() if n["related"] is None)
    assert orphan["incident_key"] == f"notice:{orphan['id']}"


def test_person_lookup_only_for_people_on_wallet_records(env):
    reader = _reader(env)

    def lookup(user_id):
        return env["client"].get(f"{API}/finance/people/{user_id}", headers=reader)

    holder = lookup("owner1")
    assert holder.status_code == 200, holder.text
    assert holder.json() == {"id": "owner1", "name": "Owner", "email": "owner@test.com", "deleted": False}
    assert lookup("admin1").status_code == 200
    unrelated = lookup("fin1")
    assert unrelated.status_code == 404 and unrelated.json()["detail"]["code"] == "user_not_found"
    assert lookup("nobody").status_code == 404
    env["repo"].enqueue_notice("p1", "wallet.topup", {"grant": "wallet"}, {"amount_atomic": USD})
    notice_id = env["client"].get(f"{API}/notices", headers=env["fin"]).json()["notices"][0]["id"]
    assert env["client"].put(f"{API}/notices/{notice_id}/acknowledgement", headers=env["fin"]).status_code == 200
    assert lookup("fin1").status_code == 200
    assert env["client"].get(f"{API}/finance/people/owner1", headers=env["owner"]).status_code == 403


def test_overview_folds_unconfirmed_purchases_into_a_stalled_reconciliation(env, chain):
    now = datetime.now(UTC)
    failed_at = now - timedelta(hours=18)
    _scan_state(
        env,
        checked_at=now - timedelta(minutes=1),
        checked_through=now - timedelta(hours=19),
        failure="provider_refused_range",
        failed_at=failed_at,
    )
    for _ in range(2):
        purchase = _signed(env)
        _set(env, purchase, signed_at=now - timedelta(hours=1))
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    recon = body["reconciliation"]
    assert recon["status"] == "delayed"
    assert recon["failure"] == "provider_refused_range"
    assert datetime.fromisoformat(recon["failed_at"]) == failed_at
    assert datetime.fromisoformat(recon["checked_through"]) == now - timedelta(hours=19)
    live = [a for a in body["action_items"] if a["source"] == "live"]
    assert [a["kind"] for a in live] == ["reconciliation_stale"]
    card = live[0]
    assert card["severity"] == "urgent"
    assert card["title"] == "Agnes has not checked the wallet's payments for 19 hours"
    assert "2 purchases" in card["detail"] and "too large" in card["detail"]


def test_overview_keeps_overdue_settlement_while_reconciliation_is_current(env, chain):
    now = datetime.now(UTC)
    _scan_state(env, checked_at=now, checked_through=now - timedelta(minutes=14))
    purchase = _signed(env)
    _set(env, purchase, signed_at=now - timedelta(minutes=20))
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["reconciliation"]["status"] == "current"
    assert body["reconciliation"]["failure"] is None
    live = [a for a in body["action_items"] if a["source"] == "live"]
    assert [a["kind"] for a in live] == ["overdue_settlement"]
    assert live[0]["title"].endswith("not confirmed on chain")


def test_reconciliation_current_exposes_the_scan_failure(env, chain):
    now = datetime.now(UTC)
    _scan_state(env, checked_at=now, checked_through=now, failure="provider_unavailable", failed_at=now)
    current = env["client"].get(f"{API}/finance/reconciliation", headers=env["fin"]).json()["current"]
    assert current["scan_failure"] == "provider_unavailable"
    assert datetime.fromisoformat(current["scan_failed_at"]) == now
    assert datetime.fromisoformat(current["checked_through"]) == now


def test_overview_and_reconciliation_expose_the_failure_detail(env, chain):
    now = datetime.now(UTC)
    detail = "eth_getLogs: HTTP 429; RPC -32011; request limit reached"
    _scan_state(
        env,
        checked_at=now - timedelta(minutes=1),
        checked_through=now - timedelta(hours=2),
        failure="provider_rate_limited",
        failed_at=now - timedelta(hours=1),
        detail=detail,
    )
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["reconciliation"]["failure"] == "provider_rate_limited"
    assert body["reconciliation"]["failure_detail"] == detail
    live = [a for a in body["action_items"] if a["source"] == "live"]
    assert "limiting Agnes's requests" in live[0]["detail"]
    assert "Agnes will retry automatically" in live[0]["detail"]
    assert "administrator must restore checking" not in live[0]["detail"]
    assert f"Provider answer: {detail}" in live[0]["detail"]
    current = env["client"].get(f"{API}/finance/reconciliation", headers=env["fin"]).json()["current"]
    assert current["scan_failure"] == "provider_rate_limited"
    assert current["scan_failure_detail"] == detail


def test_the_failure_detail_is_null_when_the_scan_succeeds(env, chain):
    now = datetime.now(UTC)
    _scan_state(env, checked_at=now, checked_through=now)
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["reconciliation"]["failure_detail"] is None
    current = env["client"].get(f"{API}/finance/reconciliation", headers=env["fin"]).json()["current"]
    assert current["scan_failure_detail"] is None


def _live_kinds(body):
    return [i["kind"] for i in body["action_items"] if i["source"] == "live"]


def test_overview_balance_check_is_ok_when_the_chain_covers_the_ledger(env, chain):
    _topup(env, 20 * USD)
    chain.balances[ADDR.lower()] = 20 * USD
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    check = body["balance_check"]
    assert check["status"] == "ok" and check["shortfall_usd"] is None and check["unknown_reason"] is None
    assert check["block"] == 0 and check["observed_at"]
    assert "balance_shortfall" not in _live_kinds(body)


def test_overview_reports_a_shortfall_beyond_the_signed_purchases(env, chain):
    _topup(env, 20 * USD)
    _sign(env, _reserve(env, amount=2 * USD))
    _reserve(env, amount=3 * USD)
    chain.balances[ADDR.lower()] = 15 * USD
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["balance_check"]["status"] == "shortfall"
    assert body["balance_check"]["shortfall_usd"] == "3"
    item = next(i for i in body["action_items"] if i["kind"] == "balance_shortfall")
    assert item["severity"] == "urgent"
    assert item["title"] == "3 USD below the amount Agnes can account for"
    assert item["action_href"] == "/wallet/reconciliation"
    assert body["chain"]["balance_usd"] == "15"


def test_overview_shows_the_shortfall_while_reconciliation_is_halted(env, chain):
    _topup(env, 20 * USD)
    chain.balances[ADDR.lower()] = 5 * USD
    _halt(env)
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["reconciliation"]["status"] == "halted"
    assert {"reconciliation_halted", "balance_shortfall"} <= set(_live_kinds(body))


def test_overview_shows_the_shortfall_without_a_low_balance_threshold(env, chain, monkeypatch):
    _topup(env, 20 * USD)
    chain.balances[ADDR.lower()] = 5 * USD
    monkeypatch.setattr("app.api.wallet_finance._low_balance_threshold", lambda: None)
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert "balance_shortfall" in _live_kinds(body)


def test_overview_balance_check_is_unknown_when_the_chain_cannot_be_read(env, chain):
    _topup(env, 20 * USD)
    chain.unavailable = True
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["balance_check"]["status"] == "unknown"
    assert body["balance_check"]["unknown_reason"] == "chain_unavailable"
    assert body["balance_check"]["shortfall_usd"] is None
    assert "balance_shortfall" not in _live_kinds(body)


def test_overview_reads_the_chain_balance_before_the_database_snapshot(env, chain, monkeypatch):
    from src.repositories import wallet_finance_repo

    repo = wallet_finance_repo()
    real = type(repo).finance_snapshot
    seen = []

    def spy(self, wallet_id, now):
        seen.append(list(chain.calls))
        return real(self, wallet_id, now)

    monkeypatch.setattr(type(repo), "finance_snapshot", spy)
    chain.balances[ADDR.lower()] = 20 * USD
    env["client"].get(f"{API}/overview", headers=env["fin"])
    assert seen and "balance_at" in seen[0]


def test_search_narrows_purchases_mandates_and_notices_for_readers_only(env):
    weather = _signed(env, purpose="Počasí v Praze hourly")
    _signed(env, purpose="stock prices")
    c, fin = env["client"], env["fin"]
    hits = _page(env, q="praze POCASI")
    assert [p["id"] for p in hits["purchases"]] == [weather["id"]] and hits["total"] == 1
    assert hits["applied_filters"]["q"] == "praze POCASI"
    assert _page(env, q="owner@test.com m.example")["total"] == 2
    cursor = _page(env, q="owner", limit=1)["next_cursor"]
    reused = c.get(f"{API}/finance/purchases", headers=fin, params={"q": "stock", "limit": 1, "cursor": cursor})
    assert reused.status_code == 422 and reused.json()["detail"]["code"] == "invalid_cursor"
    mandates = c.get(f"{API}/finance/mandates", headers=fin, params={"q": "RESEARCH owner"}).json()
    assert [m["id"] for m in mandates["mandates"]] == [env["mandate"]["id"]]
    assert c.get(f"{API}/finance/mandates", headers=fin, params={"q": "research nobody"}).json()["total"] == 0
    env["repo"].enqueue_notice("n1", "wallet.topup", {"grant": "wallet"}, {"amount_atomic": USD})
    env["repo"].enqueue_notice("n2", "wallet.scan_halted", {"grant": "wallet"}, {"wallet_id": "w", "reason": "gap"})
    notices = c.get(f"{API}/notices", headers=fin, params={"q": "arrived TOPPED"}).json()["notices"]
    assert [n["kind"] for n in notices] == ["wallet.topup"]
    for path in ("finance/purchases", "finance/mandates", "notices"):
        assert c.get(f"{API}/{path}", headers=env["owner"], params={"q": "owner"}).status_code == 403
