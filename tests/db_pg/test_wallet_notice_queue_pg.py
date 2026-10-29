# ruff: noqa: F811
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg.test_wallet_finance import API, USD, _halt, _reserve, chain, env  # noqa: F401


def _notice(env, key, kind, payload, *, recipients=None, created_at=None):
    env["repo"].enqueue_notice(key, kind, recipients or {"grant": "wallet"}, payload)
    with env["repo"]._engine.begin() as conn:
        if created_at is not None:
            conn.execute(
                sa.text("UPDATE wallet_notices SET created_at = :c WHERE dedupe_key = :k"), {"c": created_at, "k": key}
            )
        return conn.execute(sa.text("SELECT id FROM wallet_notices WHERE dedupe_key = :k"), {"k": key}).scalar_one()


def _reader(env):
    from app.auth.jwt import create_access_token
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    group = user_groups_repo().create(name="controllers", created_by="admin1")
    user_group_members_repo().add_member("reader1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(
        group_id=group["id"], resource_type="wallet", resource_id="finance-read", assigned_by="admin1"
    )
    return {"Authorization": f"Bearer {create_access_token('reader1', 'reader@test.com')}"}


def _audits(action):
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action_prefix=action, limit=50)
    rows = [r for r in entries if r["action"] == action]
    return [(r, json.loads(r["params"]) if isinstance(r["params"], str) else r["params"]) for r in rows]


def _ack(env, notice_id, headers=None):
    return env["client"].put(f"{API}/notices/{notice_id}/acknowledgement", headers=headers or env["fin"])


def _resolve(env, notice_id, body, headers=None):
    return env["client"].put(f"{API}/notices/{notice_id}/resolution", headers=headers or env["fin"], json=body)


@pytest.fixture
def mail(monkeypatch):
    state = {"smtp": True, "sent": [], "emails": [], "fail_email": 0}
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: state["smtp"])
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload: state["sent"].append((user, payload["kind"]))
    )

    def send(user, subject, text, html_body):
        if state["fail_email"]:
            state["fail_email"] -= 1
            return False
        state["emails"].append((user["id"], subject))
        return True

    monkeypatch.setattr("src.artifacts.share_notify.send_user_email", send)
    return state


@pytest.fixture
def settings_client(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.wallet_notice_settings import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _deliver(env):
    from src.wallet.notices import deliver_pending

    return deliver_pending(env["repo"])


def test_acknowledge_records_who_when_before_after(env):
    nid = _notice(env, "n1", "merchant.new", {"merchant_id": env["merchant"]["id"], "origin": "https://m.example"})
    r = _ack(env, nid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["before"]["status"] == "open" and body["before"]["acknowledged_by"] is None
    after = body["after"]
    assert after["status"] == "acknowledged"
    assert after["acknowledged_by"] == {"id": "fin1", "name": "Fin", "email": "fin@test.com", "deleted": False}
    assert abs(datetime.fromisoformat(after["acknowledged_at"]) - datetime.now(UTC)) < timedelta(minutes=1)
    assert body["after_is_current"] is True
    row, params = _audits("wallet.notice.acknowledge")[0]
    assert row["user_id"] == "fin1" and row["resource"] == f"notice:{nid}"
    assert params["before"]["acknowledged_by"] is None and params["after"]["acknowledged_by"] == "fin1"
    again = _ack(env, nid)
    assert again.status_code == 409 and again.json()["detail"]["code"] == "notice_already_acknowledged"
    assert _ack(env, "missing").json()["detail"]["code"] == "notice_not_found"


def test_unresolved_filter_lists_open_and_acknowledged_but_not_resolved(env):
    open_id = _notice(env, "u1", "wallet.topup", {"amount_atomic": USD})
    acked_id = _notice(env, "u2", "wallet.topup", {"amount_atomic": USD})
    resolved_id = _notice(env, "u3", "wallet.topup", {"amount_atomic": USD})
    assert _ack(env, acked_id).status_code == 200
    assert _resolve(env, resolved_id, {"note": "done"}).status_code == 200
    listed = env["client"].get(f"{API}/notices?status=unresolved", headers=env["fin"])
    assert listed.status_code == 200, listed.text
    assert {n["id"] for n in listed.json()["notices"]} == {open_id, acked_id}


def test_resolve_requires_note(env):
    nid = _notice(env, "n1", "wallet.topup", {"amount_atomic": USD})
    for body in ({}, {"note": "   "}, {"note": 5}, {"note": ["x"]}):
        r = _resolve(env, nid, body)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "note_required"
    too_long = _resolve(env, nid, {"note": "x" * 1001})
    assert too_long.status_code == 422 and too_long.json()["detail"]["code"] == "note_too_long"
    r = _resolve(env, nid, {"note": "checked the explorer"})
    assert r.status_code == 200, r.text
    after = r.json()["after"]
    assert after["status"] == "resolved" and after["resolved_by"]["id"] == "fin1"
    assert after["resolution_note"] == "checked the explorer" and after["resolved_at"]
    _row, params = _audits("wallet.notice.resolve")[0]
    assert params["reason"] == "checked the explorer"
    assert _resolve(env, nid, {"note": "again"}).json()["detail"]["code"] == "notice_already_resolved"
    assert _ack(env, nid).json()["detail"]["code"] == "notice_already_resolved"


def test_acknowledging_notice_keeps_live_condition(env, chain):
    wid = env["wallet"]["id"]
    _halt(env)
    nid = _notice(env, "h1", "wallet.scan_halted", {"wallet_id": wid, "reason": "gap"})
    assert _ack(env, nid).status_code == 200
    attention = env["client"].get(f"{API}/overview", headers=env["fin"]).json()["action_items"]
    key = f"reconciliation_halted:wallet:{wid}"
    assert attention[0]["source"] == "live" and attention[0]["key"] == key
    assert attention[1]["source"] == "notice" and attention[1]["incident_key"] == key
    assert attention[1]["notice_id"] == nid and attention[1]["status"] == "acknowledged"
    assert attention[1]["acknowledged_by"]["id"] == "fin1"


def test_resolving_one_incident_leaves_other_notices_open(env, chain):
    wid = env["wallet"]["id"]
    halted = _notice(env, "h1", "wallet.scan_halted", {"wallet_id": wid, "reason": "gap"})
    merchant = _notice(env, "m1", "wallet.outflow_unexplained", {"wallet_id": wid, "amount_atomic": USD})
    old = _notice(
        env,
        "old",
        "wallet.outflow_unexplained",
        {"wallet_id": wid, "amount_atomic": USD},
        created_at=datetime.now(UTC) - timedelta(days=30),
    )
    assert _resolve(env, halted, {"note": "resumed"}).status_code == 200
    other = env["client"].get(f"{API}/notices/{merchant}", headers=env["fin"]).json()
    assert other["status"] == "open" and other["resolved_at"] is None
    attention = env["client"].get(f"{API}/overview", headers=env["fin"]).json()["action_items"]
    notice_ids = [a["notice_id"] for a in attention if a["source"] == "notice"]
    assert notice_ids == [merchant, old]
    assert halted not in notice_ids


def test_attention_notice_references_are_batched(env, chain, monkeypatch):
    from src.repositories.wallet_pg import WalletPgRepository

    purchase = _reserve(env)
    nid = _notice(env, "u1", "merchant.new", {"merchant_id": env["merchant"]["id"]})
    assert _ack(env, nid).status_code == 200
    unresolved = _notice(env, "p1", "purchase.unresolved", {"purchase_id": purchase["id"]})

    import app.api.wallet_finance as wallet_finance

    def refuse(*_a, **_k):
        raise AssertionError("per-notice lookup")

    looked_up: list[str | None] = []
    person = wallet_finance._person

    def counted(user_id):
        looked_up.append(user_id)
        return person(user_id)

    monkeypatch.setattr(WalletPgRepository, "get_purchase", refuse)
    monkeypatch.setattr(wallet_finance, "_person", counted)
    r = env["client"].get(f"{API}/overview", headers=env["fin"])
    listed_response = env["client"].get(f"{API}/notices", headers=env["fin"])
    assert looked_up == [env["wallet"].get("status_changed_by")]
    assert r.status_code == 200, r.text
    overview = r.json()
    attention = overview["action_items"] + overview["activity_items"]
    acked = next(a for a in attention if a.get("notice_id") == nid)
    assert acked["acknowledged_by"]["email"] == "fin@test.com"
    assert not any(a.get("notice_id") == unresolved for a in attention)
    assert any(a.get("kind") == "reconciliation_stale" for a in overview["action_items"])
    assert listed_response.status_code == 200, listed_response.text
    listed = listed_response.json()["notices"]
    assert any(n["id"] == unresolved for n in listed)
    assert any(n["id"] == nid and n["acknowledged_by"]["name"] == "Fin" for n in listed)


def test_resolving_notice_keeps_live_condition_and_siblings(env, chain):
    wid = env["wallet"]["id"]
    _halt(env)
    first = _notice(env, "h1", "wallet.scan_halted", {"wallet_id": wid, "reason": "gap"})
    second = _notice(env, "h2", "wallet.scan_halted", {"wallet_id": wid, "reason": "gap again"})
    assert _resolve(env, first, {"note": "seen"}).status_code == 200
    attention = env["client"].get(f"{API}/overview", headers=env["fin"]).json()["action_items"]
    key = f"reconciliation_halted:wallet:{wid}"
    assert [(a["source"], a.get("notice_id")) for a in attention] == [("live", None), ("notice", second)]
    assert attention[0]["key"] == key and attention[1]["incident_key"] == key
    assert env["client"].get(f"{API}/notices/{second}", headers=env["fin"]).json()["status"] == "open"


def test_each_lane_discloses_its_own_cap(env, chain, monkeypatch):
    wid = env["wallet"]["id"]
    _notice(env, "a", "wallet.topup", {"amount_atomic": USD})
    _notice(env, "o1", "wallet.outflow_unexplained", {"wallet_id": wid, "amount_atomic": USD})
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert overview["action_truncated"] is False and overview["activity_truncated"] is False
    _notice(env, "b", "wallet.topup", {"amount_atomic": 2 * USD})
    _notice(env, "o2", "wallet.outflow_unexplained", {"wallet_id": wid, "amount_atomic": 2 * USD})
    monkeypatch.setattr("app.api.wallet_finance._ATTENTION_NOTICE_LIMIT", 1)
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert overview["action_truncated"] is True and overview["activity_truncated"] is False
    assert len([a for a in overview["action_items"] if a["source"] == "notice"]) == 1
    monkeypatch.setattr("app.api.wallet_finance._ACTIVITY_NOTICE_LIMIT", 1)
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert overview["activity_truncated"] is True and len(overview["activity_items"]) == 1


def test_activity_never_displaces_an_old_investigation(env, chain, monkeypatch):
    wid = env["wallet"]["id"]
    old = _notice(
        env,
        "old",
        "wallet.outflow_unexplained",
        {"wallet_id": wid, "amount_atomic": USD},
        created_at=datetime.now(UTC) - timedelta(days=90),
    )
    for index in range(5):
        _notice(env, f"t{index}", "wallet.topup", {"amount_atomic": USD})
    monkeypatch.setattr("app.api.wallet_finance._ACTIVITY_NOTICE_LIMIT", 2)
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert [a["notice_id"] for a in overview["action_items"] if a["source"] == "notice"] == [old]
    assert len(overview["activity_items"]) == 2 and overview["activity_truncated"] is True


def test_activity_window_and_reviewed_events(env, chain):
    inside = _notice(
        env,
        "in",
        "merchant.new",
        {"merchant_id": "m1", "origin": "https://a.example"},
        created_at=datetime.now(UTC) - timedelta(days=6, hours=23),
    )
    _notice(
        env, "out", "merchant.new", {"merchant_id": "m2"}, created_at=datetime.now(UTC) - timedelta(days=7, hours=1)
    )
    assert _resolve(env, inside, {"note": "Reviewed"}).status_code == 200
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert [(a["notice_id"], a["status"], a["workflow"]) for a in overview["activity_items"]] == [
        (inside, "resolved", "activity")
    ]
    assert all(a.get("workflow") != "activity" for a in overview["action_items"])
    assert overview["activity_items"][0]["resolved_automatically"] is False


def test_unclassified_kind_shows_as_recent_activity(env, chain):
    legacy = _notice(env, "legacy", "wallet.legacy_alert", {"wallet_id": "w-old"})
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert [a["notice_id"] for a in overview["activity_items"]] == [legacy]
    assert all(a.get("notice_id") != legacy for a in overview["action_items"])


def test_notice_views_carry_message_workflow_and_automatic_flag(env):
    nid = _notice(env, "p", "purchase.unresolved", {"purchase_id": "x", "amount_atomic": USD})
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE wallet_notices SET payload = jsonb_set(payload, '{merchant_origin}', '\"https://shop.example\"') WHERE id = :i"
            ),
            {"i": nid},
        )
    shown = env["client"].get(f"{API}/notices/{nid}", headers=env["fin"]).json()
    assert shown["workflow"] == "condition" and shown["resolved_automatically"] is False
    assert "1 USD" in shown["message"] and "https://shop.example" in shown["message"]
    assert env["repo"].resolve_notices_automatically("purchase.unresolved", {"purchase_id": "x"}, "done") == 1
    after = env["client"].get(f"{API}/notices/{nid}", headers=env["fin"]).json()
    assert after["status"] == "resolved" and after["resolved_automatically"] is True
    assert after["resolved_by"] is None and after["resolution_note"] == "Resolved automatically: done"


def test_status_filter(env):
    open_id = _notice(env, "a", "wallet.topup", {"amount_atomic": USD})
    acked = _notice(env, "b", "wallet.topup", {"amount_atomic": 2 * USD})
    resolved = _notice(env, "c", "wallet.topup", {"amount_atomic": 3 * USD})
    _ack(env, acked)
    _resolve(env, resolved, {"note": "fine"})
    c, h = env["client"], env["fin"]
    for status, expected in (("open", open_id), ("acknowledged", acked), ("resolved", resolved)):
        notices = c.get(f"{API}/notices", headers=h, params={"status": status}).json()["notices"]
        assert [(n["id"], n["status"]) for n in notices] == [(expected, status)]
    assert len(c.get(f"{API}/notices", headers=h).json()["notices"]) == 3
    bad = c.get(f"{API}/notices", headers=h, params={"status": "closed"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_status"


def test_notice_read_for_reader(env):
    nid = _notice(env, "n1", "wallet.topup", {"amount_atomic": USD})
    reader = _reader(env)
    r = env["client"].get(f"{API}/notices/{nid}", headers=reader)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == nid and body["status"] == "open" and body["severity"] == "info"
    assert body["payload"] == {"amount_atomic": USD} and body["incident_key"]
    assert body["title"] == "Agent Wallet topped up" and body["resolution_note"] is None
    missing = env["client"].get(f"{API}/notices/nope", headers=reader)
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "notice_not_found"
    assert env["client"].get(f"{API}/notices/{nid}", headers=env["owner"]).status_code == 403


def test_reader_cannot_acknowledge(env):
    nid = _notice(env, "n1", "wallet.topup", {"amount_atomic": USD})
    reader = _reader(env)
    assert _ack(env, nid, reader).status_code == 403
    assert _resolve(env, nid, {"note": "x"}, reader).status_code == 403
    assert env["client"].get(f"{API}/notices/{nid}", headers=reader).json()["status"] == "open"


def test_email_unavailable_without_smtp(env, mail, settings_client):
    mail["smtp"] = False
    body = settings_client.get(f"{API}/notice-settings", headers=env["fin"]).json()
    assert body["email_available"] is False and body["email_mode"] == "all"
    assert "not set up" in body["explanation"]
    _notice(env, "n1", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    assert _deliver(env) == (1, 0)
    assert ("fin1", "wallet.low_balance") in mail["sent"]
    assert mail["emails"] == []


def test_settings_explanation_names_the_instance_brand(env, mail, settings_client, monkeypatch):
    monkeypatch.setattr("app.api.wallet_notice_settings.get_instance_brand_short", lambda: "Acme")
    settings_client.put(f"{API}/notice-settings", headers=env["fin"], json={"email_mode": "none"})
    mail["smtp"] = False
    body = settings_client.get(f"{API}/notice-settings", headers=env["fin"]).json()
    assert "arrive in Acme." in body["explanation"] and "arrive in Acme only." in body["explanation"]
    assert "Agnes" not in body["explanation"]


def test_reader_is_a_wallet_wide_notice_recipient(env, mail, settings_client):
    reader = _reader(env)
    body = settings_client.get(f"{API}/notice-settings", headers=reader).json()
    assert body["eligible_for"] == "wallet_notices" and body["email_available"] is True
    manager = settings_client.get(f"{API}/notice-settings", headers=env["fin"]).json()
    assert manager["eligible_for"] == "wallet_notices"
    funding_user = settings_client.get(f"{API}/notice-settings", headers=env["owner"])
    assert funding_user.status_code == 200 and funding_user.json()["eligible_for"] == "addressed_only"
    changed = settings_client.put(f"{API}/notice-settings", headers=env["owner"], json={"email_mode": "urgent"})
    assert changed.status_code == 200 and changed.json()["email_mode"] == "urgent"
    _notice(env, "n1", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    assert _deliver(env) == (1, 0)
    assert "reader1" in {u for u, _ in mail["sent"]} | {u for u, _ in mail["emails"]}
    assert "fin1" in {u for u, _ in mail["emails"]}


def test_addressed_recipient_gets_email_per_mode(env, mail, settings_client):
    reader = _reader(env)
    _notice(env, "a1", "allowance.100", {"user_id": "reader1", "window": "2026-10"}, recipients={"user_id": "reader1"})
    assert _deliver(env) == (1, 0)
    assert ("reader1", "Spending Allowance used") in mail["emails"]
    r = settings_client.put(f"{API}/notice-settings", headers=reader, json={"email_mode": "none"})
    assert r.status_code == 200, r.text
    assert r.json()["email_mode"] == "none"
    _notice(env, "a2", "allowance.80", {"user_id": "reader1", "window": "2026-11"}, recipients={"user_id": "reader1"})
    assert _deliver(env) == (1, 0)
    assert [u for u, k in mail["sent"] if k == "allowance.80"] == ["reader1"]
    assert len([u for u, _ in mail["emails"] if u == "reader1"]) == 1
    _row, params = _audits("wallet.notice_settings.update")[0]
    assert params == {"before": "all", "after": "none"}
    bad = settings_client.put(f"{API}/notice-settings", headers=reader, json={"email_mode": "sometimes"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_email_mode"
    wrong_type = settings_client.put(f"{API}/notice-settings", headers=reader, json={"email_mode": 5})
    assert wrong_type.status_code == 422 and wrong_type.json()["detail"]["code"] == "invalid_email_mode"


def test_email_mode_urgent_skips_info(env, mail, settings_client):
    assert (
        settings_client.put(f"{API}/notice-settings", headers=env["fin"], json={"email_mode": "urgent"}).json()[
            "email_mode"
        ]
        == "urgent"
    )
    _notice(env, "t", "wallet.topup", {"amount_atomic": USD})
    _notice(env, "l", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    assert _deliver(env) == (2, 0)
    fin_mail = [subject for user, subject in mail["emails"] if user == "fin1"]
    assert fin_mail == ["Agent Wallet balance is low"]
    assert ("fin1", "wallet.topup") in mail["sent"]


def test_preference_change_between_attempts_applies(env, mail):
    from src.repositories import wallet_repo

    _notice(env, "l", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    mail["fail_email"] = 10
    assert _deliver(env) == (0, 1)
    wallet_repo().set_notice_settings("fin1", "none")
    wallet_repo().set_notice_settings("admin1", "none")
    mail["fail_email"] = 0
    assert _deliver(env) == (1, 0)
    assert mail["emails"] == []
    assert len([u for u, k in mail["sent"] if u == "fin1"]) == 1


def test_send_failure_retries(env, mail):
    _notice(env, "l", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    mail["fail_email"] = 1
    assert _deliver(env) == (0, 1)
    assert _deliver(env) == (1, 0)
    recipients = sorted(u for u, _ in mail["emails"])
    assert recipients == sorted({"fin1", "admin1"})
    assert sorted(u for u, _ in mail["sent"]) == sorted({"fin1", "admin1"})
    with env["repo"]._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT attempts, delivered_at, emailed_to FROM wallet_notices")).one()
    assert row.attempts == 1 and row.delivered_at is not None and sorted(row.emailed_to) == ["admin1", "fin1"]


def test_attention_queue_groups_notices_under_live_condition():
    from src.wallet.attention import AttentionSettings, ScanView, attention_queue, live_conditions

    now = datetime.now(UTC)
    live = live_conditions(
        wallet_id="w1",
        balance_atomic=None,
        low_balance_atomic=0,
        scan=ScanView(halted_reason="gap", checked_at=now, checked_through=now, failure=None, started_at=now),
        settings=AttentionSettings(
            stale_after=timedelta(minutes=30), urgent_after=timedelta(hours=4), alert_after=timedelta(minutes=15)
        ),
        awaiting={"count": 0},
        overdue={"count": 0},
        overdue_before_stall=0,
        unexplained={"count": 0},
        now=now,
    )
    key = live[0].incident_key
    notices = [
        {"key": "notice:a", "incident_key": "notice:merchant.new:merchant:m1", "status": "open", "created_at": now},
        {"key": "notice:b", "incident_key": key, "status": "acknowledged", "created_at": now},
        {"key": "notice:c", "incident_key": key, "status": "resolved", "created_at": now},
        {"key": "notice:d", "incident_key": key, "status": "open", "created_at": now - timedelta(days=9)},
    ]
    queue = attention_queue(live, notices, since=now - timedelta(days=7))
    assert [getattr(i, "key", None) or i["key"] for i in queue] == [key, "notice:b", "notice:a"]


def test_notice_settings_default_and_repo(env):
    from src.repositories import wallet_repo

    repo = wallet_repo()
    assert repo.get_notice_settings("fin1") == "all"
    repo.set_notice_settings("fin1", "urgent")
    repo.set_notice_settings("fin1", "none")
    assert repo.get_notice_settings("fin1") == "none"
    with pytest.raises(ValueError):
        repo.set_notice_settings("fin1", "weekly")


def test_duckdb_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    headers = {"Authorization": f"Bearer {token}"}
    calls = (
        ("GET", f"{API}/notices/n1", {}),
        ("PUT", f"{API}/notices/n1/acknowledgement", {}),
        ("PUT", f"{API}/notices/n1/resolution", {"json": {"note": "fine"}}),
        ("GET", f"{API}/notice-settings", {}),
        ("PUT", f"{API}/notice-settings", {"json": {"email_mode": "none"}}),
        ("GET", f"{API}/finance/mandates/m1", {}),
    )
    for method, url, kwargs in calls:
        r = client.request(method, url, headers=headers, **kwargs)
        assert r.status_code == 501, (method, url, r.text)
        assert r.json()["error"] == "requires_postgres_backend"


def _mute(settings_client, headers, kinds):
    return settings_client.put(f"{API}/notice-settings", headers=headers, json={"muted_kinds": kinds})


def test_muted_kinds_round_trip_and_keep_email_mode(env, settings_client):
    settings_client.put(f"{API}/notice-settings", headers=env["fin"], json={"email_mode": "urgent"})
    r = _mute(settings_client, env["fin"], ["wallet.topup", "merchant.new", "wallet.topup"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["muted_kinds"] == ["merchant.new", "wallet.topup"] and body["email_mode"] == "urgent"
    assert {k["kind"] for k in body["mutable_kinds"]} == {
        "merchant.new",
        "allowance.80",
        "allowance.100",
        "wallet.topup",
        "access.delivery_recovered",
        "access.expiring",
        "access.expired",
    }
    assert all(k["label"] for k in body["mutable_kinds"])
    again = settings_client.get(f"{API}/notice-settings", headers=env["fin"]).json()
    assert again["muted_kinds"] == ["merchant.new", "wallet.topup"]
    assert settings_client.get(f"{API}/notice-settings", headers=env["owner"]).json()["muted_kinds"] == []
    assert _mute(settings_client, env["fin"], []).json()["muted_kinds"] == []
    muted_audits = [p for _r, p in _audits("wallet.notice_settings.update") if "muted_after" in p]
    assert {"muted_before": [], "muted_after": ["merchant.new", "wallet.topup"]} in [
        {"muted_before": p["muted_before"], "muted_after": p["muted_after"]} for p in muted_audits
    ]


@pytest.mark.parametrize("kind", ["purchase.unresolved", "wallet.outflow_unexplained", "wallet.low_balance", "nope"])
def test_muting_a_non_mutable_kind_is_refused(env, settings_client, kind):
    r = _mute(settings_client, env["fin"], ["wallet.topup", kind])
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["code"] == "notice_kind_not_mutable" and r.json()["detail"]["kinds"] == [kind]
    assert settings_client.get(f"{API}/notice-settings", headers=env["fin"]).json()["muted_kinds"] == []


def test_overview_hides_only_the_callers_muted_kinds(env, settings_client):
    topup = _notice(env, "m1", "wallet.topup", {"amount_atomic": USD})
    merchant = _notice(env, "m2", "merchant.new", {"merchant_id": env["merchant"]["id"], "origin": "https://m.example"})
    action = _notice(env, "m3", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    _mute(settings_client, env["fin"], ["wallet.topup"])
    mine = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert [a["notice_id"] for a in mine["activity_items"]] == [merchant]
    assert action in {a.get("notice_id") for a in mine["action_items"]}
    other = _reader(env)
    theirs = env["client"].get(f"{API}/overview", headers=other).json()
    assert {a["notice_id"] for a in theirs["activity_items"]} == {topup, merchant}
    log = env["client"].get(f"{API}/notices", headers=env["fin"]).json()["notices"]
    assert {topup, merchant, action} <= {n["id"] for n in log}


def test_muted_recipient_is_recorded_so_a_later_retry_after_unmute_does_not_send(
    env, mail, settings_client, monkeypatch
):
    reader = _reader(env)
    _mute(settings_client, reader, ["wallet.topup"])
    notice_id = _notice(env, "t3", "wallet.topup", {"amount_atomic": USD})
    import app.notifications as notifications

    real = notifications.publish_notification

    def flaky(user_id, payload):
        if user_id == "fin1":
            raise RuntimeError("down")
        return real(user_id, payload)

    monkeypatch.setattr(notifications, "publish_notification", flaky)
    _deliver(env)
    row = env["repo"].get_notice(notice_id)
    assert "reader1" in (row["delivered_to"] or [])
    monkeypatch.setattr(notifications, "publish_notification", real)
    _mute(settings_client, reader, [])
    _deliver(env)
    assert "reader1" not in {u for u, k in mail["sent"] if k == "wallet.topup"}


def test_delivery_skips_a_muted_recipient_and_does_not_retry(env, mail, settings_client):
    reader = _reader(env)
    _mute(settings_client, reader, ["wallet.topup"])
    _notice(env, "t1", "wallet.topup", {"amount_atomic": USD})
    assert _deliver(env) == (1, 0)
    first_round = {u for u, k in mail["sent"] if k == "wallet.topup"}
    assert "fin1" in first_round and "reader1" not in first_round
    assert "reader1" not in {u for u, _ in mail["emails"]}
    assert "fin1" in {u for u, _ in mail["emails"]}
    assert _deliver(env) == (0, 0)
    _notice(env, "t2", "wallet.topup", {"amount_atomic": USD})
    _mute(settings_client, reader, [])
    assert _deliver(env) == (1, 0)
    assert "reader1" in {u for u, k in mail["sent"] if k == "wallet.topup"}


def test_a_delivered_notice_lands_in_each_recipients_inbox(env, monkeypatch):
    from src.repositories import notifications_inbox_repo

    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: False)
    nid = _notice(env, "inbox1", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    _deliver(env)
    [item] = notifications_inbox_repo().list_for_user("fin1")
    assert item["kind"] == "wallet.low_balance" and item["url"] == "/wallet"
    assert item["target_type"] == "wallet_notice" and item["target_id"] == nid
    assert item["title"] == "Agent Wallet" and item["body"] == "Balance low · 1 of 2 USD"
    assert item["event_key"] == f"wallet_notice:{nid}"


def test_a_retried_notice_after_a_failed_email_keeps_one_inbox_item(env, monkeypatch):
    from src.repositories import notifications_inbox_repo

    state = {"fail": 1}

    def send(user, subject, text, html_body):
        if state["fail"]:
            state["fail"] -= 1
            return False
        return True

    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: True)
    monkeypatch.setattr("src.artifacts.share_notify.send_user_email", send)
    nid = _notice(env, "retry1", "wallet.low_balance", {"balance_atomic": USD, "threshold_atomic": 2 * USD})
    assert _deliver(env) == (0, 1)
    assert _deliver(env) == (1, 0)
    for uid in ("fin1", "admin1"):
        items = [i for i in notifications_inbox_repo().list_for_user(uid) if i["target_id"] == nid]
        assert len(items) == 1, uid


def test_a_halted_scan_keeps_its_upstream_reason_out_of_the_inbox(env, monkeypatch):
    import app.notifications as notifications
    from src.repositories import notifications_inbox_repo

    live: list[dict] = []
    real = notifications.publish_notification

    def spy(user, payload, **kw):
        live.append(payload)
        return real(user, payload, **kw)

    monkeypatch.setattr("app.notifications.publish_notification", spy)
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: False)
    reason = "rpc https://node.internal.example:8545 returned 502 for block 991"
    nid = _notice(env, "halt1", "wallet.scan_halted", {"reason": reason})
    _deliver(env)
    [item] = [i for i in notifications_inbox_repo().list_for_user("fin1") if i["target_id"] == nid]
    assert reason not in (item["body"] or "") and "node.internal" not in (item["body"] or "")
    assert item["title"] == "Agent Wallet" and item["body"] == "Reconciliation halted"
    assert not any(reason in p.get("message", "") for p in live)


def test_a_stalled_reconciliation_folds_existing_unresolved_purchase_notices():
    from src.wallet.attention import AttentionSettings, ScanView, attention_queue, live_conditions

    now = datetime.now(UTC)
    settings = AttentionSettings(
        stale_after=timedelta(minutes=30), urgent_after=timedelta(hours=4), alert_after=timedelta(minutes=15)
    )
    notice = {"key": "notice:p", "incident_key": "overdue_settlement:wallet:w1", "status": "open", "created_at": now}

    def queue(checked_at):
        live = live_conditions(
            wallet_id="w1",
            balance_atomic=None,
            low_balance_atomic=0,
            scan=ScanView(
                halted_reason=None, checked_at=checked_at, checked_through=checked_at, failure=None, started_at=now
            ),
            settings=settings,
            awaiting={"count": 1, "amount": 1000},
            overdue={"count": 0},
            overdue_before_stall=0,
            unexplained={"count": 0},
            now=now,
        )
        return [getattr(i, "key", None) or i["key"] for i in attention_queue(live, [notice])]

    assert "notice:p" not in queue(now - timedelta(hours=2))
    assert queue(now) == ["notice:p"]


def test_folded_purchase_notices_do_not_crowd_other_actions_out_of_a_stalled_overview(env, chain, monkeypatch):
    import app.api.wallet_finance as wallet_finance

    monkeypatch.setattr(wallet_finance, "_ATTENTION_NOTICE_LIMIT", 2)
    wid = env["wallet"]["id"]
    older = _notice(
        env,
        "o1",
        "wallet.outflow_unexplained",
        {"wallet_id": wid, "amount_atomic": 1, "tx_hash": "0x1"},
        created_at=datetime.now(UTC) - timedelta(hours=1),
    )
    for n in range(3):
        _notice(env, f"p{n}", "purchase.unresolved", {"purchase_id": f"missing-{n}", "wallet_id": wid})
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    ids = [a.get("notice_id") for a in overview["action_items"]]
    assert older in ids
    assert overview["action_truncated"] is False


def test_an_unlinked_purchase_notice_stays_visible_while_reconciliation_is_stalled(env, chain):
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM wallet_notices"))
    unlinked = _notice(env, "u-unlinked", "purchase.unresolved", {"purchase_id": "missing"})
    linked = _notice(env, "u-linked", "purchase.unresolved", {"purchase_id": "x", "wallet_id": env["wallet"]["id"]})
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    ids = [a.get("notice_id") for a in overview["action_items"]]
    assert unlinked in ids
    assert linked not in ids


def test_a_stalled_action_lane_keeps_its_cap_and_reports_truncation(env, chain, monkeypatch):
    import app.api.wallet_finance as wallet_finance

    monkeypatch.setattr(wallet_finance, "_ATTENTION_NOTICE_LIMIT", 2)
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM wallet_notices"))
    wid = env["wallet"]["id"]
    for n in range(2):
        _notice(env, f"o{n}", "wallet.outflow_unexplained", {"wallet_id": wid, "amount_atomic": 1, "tx_hash": f"0x{n}"})
    for n in range(2):
        _notice(env, f"u{n}", "purchase.unresolved", {"purchase_id": f"missing-{n}"})
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    notices = [a for a in overview["action_items"] if a["source"] == "notice"]
    assert len(notices) == 2
    assert overview["action_truncated"] is True


def test_linked_purchase_notices_past_the_cap_do_not_mark_a_stalled_lane_truncated(env, chain, monkeypatch):
    import app.api.wallet_finance as wallet_finance

    monkeypatch.setattr(wallet_finance, "_ATTENTION_NOTICE_LIMIT", 2)
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM wallet_notices"))
    wid = env["wallet"]["id"]
    old = datetime.now(UTC) - timedelta(hours=1)
    unlinked = _notice(env, "u0", "purchase.unresolved", {"purchase_id": "missing"}, created_at=old)
    for n in range(3):
        _notice(env, f"l{n}", "purchase.unresolved", {"purchase_id": f"x{n}", "wallet_id": wid})
    overview = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert [a.get("notice_id") for a in overview["action_items"] if a["source"] == "notice"] == [unlinked]
    assert overview["action_truncated"] is False
