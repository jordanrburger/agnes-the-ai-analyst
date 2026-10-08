from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from cli.main import app as cli_app
from tests._cli import CliRunner
from tests.db_pg.test_wallet_finance import API, env
from tests.test_cli_api_parity import _patch_cli_to_testclient

__all__ = ["env"]

USD = 1_000_000
runner = CliRunner()


@pytest.fixture
def wallet_cli(env, monkeypatch):
    token = env["admin"]["Authorization"].split(" ", 1)[1]
    _patch_cli_to_testclient(monkeypatch, ["cli.commands.admin_wallet"], env["client"], token)
    return env


def _cli(*args: str) -> None:
    result = runner.invoke(cli_app, ["admin", "wallet", *args])
    assert result.exit_code == 0, result.output


def _strip(value):
    if isinstance(value, dict):
        return {
            k: _strip(v)
            for k, v in value.items()
            if not k.endswith("_at")
            and k not in {"id", "user_id", "agent_id", "merchant_id", "mandate_id", "origin", "pay_to"}
        }
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def _audit(action):
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action_prefix=action, limit=50)
    rows = [r for r in entries if r["action"] == action]
    decoded = [json.loads(r["params"]) if isinstance(r["params"], str) else r["params"] for r in rows]
    params = _strip(next(p for p in decoded if "before" in p))
    before = params.pop("before")
    return {**params, "before_status": before["status"] if before else None}


def _wallet(env):
    row = env["repo"].get_wallet(env["wallet"]["id"])
    return {k: row[k] for k in ("status", "status_reason", "status_changed_by", "scan_halted_reason")}


def test_freeze_and_unfreeze_parity(wallet_cli):
    env, c = wallet_cli, wallet_cli["client"]

    assert c.post(f"{API}/freeze", headers=env["admin"], json={"reason": "incident"}).status_code == 200
    api_frozen = (_wallet(env), _audit("wallet.freeze"))
    assert c.post(f"{API}/unfreeze", headers=env["admin"], json={"reason": "fixed"}).status_code == 200
    api_unfrozen = (_wallet(env), _audit("wallet.unfreeze"))

    _cli("freeze", "--reason", "incident")
    cli_frozen = (_wallet(env), _audit("wallet.freeze"))
    _cli("unfreeze", "--reason", "fixed")
    cli_unfrozen = (_wallet(env), _audit("wallet.unfreeze"))

    assert cli_frozen == api_frozen
    assert cli_unfrozen == api_unfrozen
    assert api_frozen[0]["status"] == "frozen" and api_frozen[1]["reason"] == "incident"


def test_resume_scan_parity(wallet_cli):
    from src.repositories.wallet_pg import NoticeDraft

    env, c = wallet_cli, wallet_cli["client"]
    wallet_id = env["wallet"]["id"]

    env["repo"].halt_scan(wallet_id, "reorg", NoticeDraft("k1", "wallet.scan_halted", {}, {}))
    assert c.post(f"{API}/resume-scan", headers=env["admin"], json={"reason": "checked"}).status_code == 200
    api_state = (_wallet(env), _audit("wallet.scan.resume"))

    env["repo"].halt_scan(wallet_id, "reorg", NoticeDraft("k2", "wallet.scan_halted", {}, {}))
    _cli("resume-scan", "--reason", "checked", "--yes")
    cli_state = (_wallet(env), _audit("wallet.scan.resume"))

    assert cli_state == api_state
    assert api_state[0]["scan_halted_reason"] is None and api_state[1]["reason"] == "checked"


def test_allowance_set_parity(wallet_cli):
    from src.repositories import users_repo

    env, c = wallet_cli, wallet_cli["client"]
    users_repo().create(id="pa", email="pa@test.com", name="Pa")
    users_repo().create(id="pc", email="pc@test.com", name="Pc")

    body = {"daily_usd": "2", "monthly_usd": "10", "frozen": True, "frozen_reason": "abuse"}
    assert c.put(f"{API}/allowances/pa", headers=env["admin"], json=body).status_code == 200
    api_state = (_strip(env["repo"].get_allowance("pa")), _audit("wallet.allowance.set"))

    _cli("allowance", "set", "pc", "--daily", "2", "--monthly", "10", "--frozen", "--reason", "abuse")
    cli_state = (_strip(env["repo"].get_allowance("pc")), _audit("wallet.allowance.set"))

    assert cli_state == api_state
    assert api_state[0]["frozen"] is True and api_state[1]["reason"] == "abuse"


def _new_mandate(env, agent_id):
    return env["repo"].create_mandate(
        wallet_id=env["wallet"]["id"],
        funding_user_id="owner1",
        agent_id=agent_id,
        session_id=None,
        task="research",
        amount_atomic=5 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=3),
    )


def test_mandate_revoke_parity(wallet_cli):
    env, c = wallet_cli, wallet_cli["client"]
    first, second = _new_mandate(env, "a2"), _new_mandate(env, "a3")

    r = c.put(f"{API}/finance/mandates/{first['id']}/revocation", headers=env["admin"], json={"reason": "leak"})
    assert r.status_code == 200
    api_state = (_strip(env["repo"].get_mandate(first["id"])), _audit("wallet.mandate.revoke"))

    _cli("mandate", "revoke", second["id"], "--reason", "leak")
    cli_state = (_strip(env["repo"].get_mandate(second["id"])), _audit("wallet.mandate.revoke"))

    assert cli_state == api_state
    assert api_state[0]["status"] == "revoked"


def _merchant(env, merchant_id):
    return _strip(next(m for m in env["repo"].list_merchants() if m["id"] == merchant_id))


def test_merchant_controls_parity(wallet_cli):
    env, c = wallet_cli, wallet_cli["client"]
    api_m, _ = env["repo"].upsert_merchant("https://api.example", "0x" + "11" * 20, "base-sepolia", "a1")
    cli_m, _ = env["repo"].upsert_merchant("https://cli.example", "0x" + "22" * 20, "base-sepolia", "a1")
    steps = [
        ({"status": "blocked", "reason": "scam"}, ["block", "--reason", "scam"]),
        (
            {"status": "promoted", "daily_usd": "2", "monthly_usd": "9"},
            ["promote", "--daily-usd", "2", "--monthly-usd", "9"],
        ),
        ({"status": "observed", "reason": "cleared"}, ["unblock", "--reason", "cleared"]),
    ]
    for payload, args in steps:
        r = c.patch(f"{API}/merchants/{api_m['id']}", headers=env["admin"], json=payload)
        assert r.status_code == 200
        api_state = (_merchant(env, api_m["id"]), _audit("wallet.merchant.update"))
        _cli("merchant", args[0], cli_m["id"], *args[1:])
        cli_state = (_merchant(env, cli_m["id"]), _audit("wallet.merchant.update"))
        assert cli_state == api_state, payload


def _new_notice(env, key):
    env["repo"].enqueue_notice(key, "wallet.topup", {"grant": "wallet"}, {"amount_atomic": USD})
    return next(n["id"] for n in env["repo"].list_notices(limit=50) if n["dedupe_key"] == key)


def _notice_state(env, notice_id):
    body = env["client"].get(f"{API}/notices/{notice_id}", headers=env["admin"]).json()
    return _strip(
        {
            k: body[k]
            for k in ("status", "acknowledged_by", "acknowledged_at", "resolved_by", "resolved_at", "resolution_note")
        }
    )


def _notice_audit(action):
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action_prefix=action, limit=50)
    row = next(r for r in entries if r["action"] == action)
    return _strip(json.loads(row["params"]) if isinstance(row["params"], str) else row["params"])


def test_notice_acknowledge_parity(wallet_cli):
    env, c = wallet_cli, wallet_cli["client"]
    api_n, cli_n = _new_notice(env, "api"), _new_notice(env, "cli")

    assert c.put(f"{API}/notices/{api_n}/acknowledgement", headers=env["admin"]).status_code == 200
    api_state = (_notice_state(env, api_n), _notice_audit("wallet.notice.acknowledge"))
    _cli("notice", "ack", cli_n)
    cli_state = (_notice_state(env, cli_n), _notice_audit("wallet.notice.acknowledge"))

    assert cli_state == api_state
    assert api_state[0]["status"] == "acknowledged" and api_state[0]["acknowledged_by"]["deleted"] is False


def test_notice_resolve_parity(wallet_cli):
    env, c = wallet_cli, wallet_cli["client"]
    api_n, cli_n = _new_notice(env, "api"), _new_notice(env, "cli")

    r = c.put(f"{API}/notices/{api_n}/resolution", headers=env["admin"], json={"note": "checked the explorer"})
    assert r.status_code == 200
    api_state = (_notice_state(env, api_n), _notice_audit("wallet.notice.resolve"))
    _cli("notice", "resolve", cli_n, "--note", "checked the explorer")
    cli_state = (_notice_state(env, cli_n), _notice_audit("wallet.notice.resolve"))

    assert cli_state == api_state
    assert api_state[0]["resolution_note"] == "checked the explorer"
    assert api_state[1]["reason"] == "checked the explorer"


def _settings_audit():
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action_prefix="wallet.notice_settings.update", limit=50)
    row = next(r for r in entries if r["action"] == "wallet.notice_settings.update")
    params = json.loads(row["params"]) if isinstance(row["params"], str) else row["params"]
    return row["user_id"], params


def test_notice_settings_parity(wallet_cli, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.wallet_notice_settings import router

    env = wallet_cli
    settings_app = FastAPI()
    settings_app.include_router(router)
    client = TestClient(settings_app)
    token = env["admin"]["Authorization"].split(" ", 1)[1]
    _patch_cli_to_testclient(monkeypatch, ["cli.commands.admin_wallet"], client, token)
    admin_id = _admin_id(env)

    assert client.put(f"{API}/notice-settings", headers=env["admin"], json={"email_mode": "urgent"}).status_code == 200
    api_state = (env["repo"].get_notice_settings(admin_id), _settings_audit())
    assert client.put(f"{API}/notice-settings", headers=env["admin"], json={"email_mode": "all"}).status_code == 200
    _cli("notice-settings", "--email", "urgent")
    cli_state = (env["repo"].get_notice_settings(admin_id), _settings_audit())

    assert cli_state == (api_state[0], (admin_id, {"before": "all", "after": "urgent"}))
    assert api_state == ("urgent", (admin_id, {"before": "all", "after": "urgent"}))

    result = runner.invoke(cli_app, ["admin", "wallet", "notice-settings", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == client.get(f"{API}/notice-settings", headers=env["admin"]).json()


def _admin_id(env):
    from app.auth.jwt import verify_token

    return verify_token(env["admin"]["Authorization"].split(" ", 1)[1])["sub"]
