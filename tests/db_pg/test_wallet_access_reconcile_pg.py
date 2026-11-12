from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
import sqlalchemy as sa
from starlette.requests import Request
from starlette.responses import Response

from tests.db_pg.test_wallet_access_buy_pg import (
    BOUNDARIES,
    Crash,
    _buy,
    _crash_after,
    _expire_lease,
    _request,
    _service,
    world,
)
from tests.db_pg.test_wallet_access_purchase_pg import (
    TOKEN,
    USD,
    CountingSigner,
    _tables_containing,
    account,
    repo,
    repos,
)
from tests.wallet.fake_apify import FakeApify

__all__ = ["account", "repo", "repos", "world"]

LIFETIME = timedelta(days=14)


@pytest.fixture
def access_repo(repos):
    return repos[1]


@dataclass
class BalanceApify(FakeApify):
    balance_body: bytes = b'{"remainingBalanceUsd": 0.2, "expiresAt": "2026-10-18T10:44:47.957Z"}'
    balance_status: int = 200
    balance_calls: int = 0

    def _balance(self, request: Request) -> Response:
        self.balance_calls += 1
        return Response(self.balance_body, status_code=self.balance_status, headers=self._headers("application/json"))


class BrokenTransport(httpx2.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"refused {TOKEN}")


def _inner(fake=None):
    return httpx2.ASGITransport(app=fake or FakeApify(token=TOKEN))


def _reconcile(inner=None, now=None):
    from src.wallet.access_reconcile import reconcile_access

    return asyncio.run(asyncio.wait_for(reconcile_access(now or datetime.now(UTC), inner=inner or _inner()), 60))


def _sql(engine, statement, **params):
    with engine.begin() as conn:
        return conn.execute(sa.text(statement), params)


def _notices(repo, kind):
    return [n for n in repo.list_notices(limit=200) if n["kind"] == kind]


def _vault(name):
    from src.repositories import system_secrets_repo

    return system_secrets_repo().get(name)


def _source(access):
    from src.repositories import mcp_sources_repo

    return mcp_sources_repo().get(access["mcp_source_id"])


def _bought(repo, access_repo, account):
    view, _ = _buy(_service(repo, account))
    return access_repo.get_access(view.access_id), access_repo.active_credential(view.access_id)


def _age_balance(access_repo, credential_id, minutes=120):
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET balance_observed_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=minutes),
        id=credential_id,
    )


def _open(access_repo):
    from src.wallet.service import access_fingerprint

    cred, created = access_repo.open_operation(
        adapter="apify",
        buying_agent_id="a1",
        manager_user_id="u1",
        idempotency_key=uuid.uuid4().hex,
        fingerprint=access_fingerprint(
            adapter="apify", amount_atomic=USD, renew_access_id=None, share_everyone=False, group_ids=()
        ),
        amount_atomic=USD,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=LIFETIME,
    )
    assert created
    return cred


def _stored(access_repo, status, *, scrub_until=None, due=True):
    from src.repositories.wallet_access_pg import credential_secret_name

    cred = _open(access_repo)
    assert access_repo.store_credential(cred["id"], cred["operation_token"], f"tok-{cred['id']}")
    past = datetime.now(UTC) - timedelta(minutes=1)
    future = datetime.now(UTC) + timedelta(days=3)
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET status = :s, scrub_until = :scrub, cleanup_after = :c,"
        " failure_reason = :reason WHERE id = :id",
        s=status,
        scrub=scrub_until,
        c=past if due else future,
        reason="validation_failed" if status == "failed" else None,
        id=cred["id"],
    )
    return cred, credential_secret_name(cred["id"])


@pytest.mark.parametrize(("owner", "boundary", "final", "signatures"), BOUNDARIES)
def test_reconciler_resumes_pending_operations(
    owner, boundary, final, signatures, repo, access_repo, world, account, monkeypatch
):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.repositories.wallet_pg import WalletPgRepository

    cls = WalletAccessPgRepository if owner == "access" else WalletPgRepository
    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    monkeypatch.setattr("src.wallet.access_provision._service", lambda: service)
    restore = getattr(cls, boundary)
    monkeypatch.setattr(cls, boundary, _crash_after(cls, boundary))
    req = _request()
    with pytest.raises(Crash):
        _buy(service, req)
    monkeypatch.setattr(cls, boundary, restore)
    credential = access_repo.credential_by_key("u1", req.idempotency_key)
    _expire_lease(access_repo, credential["id"])
    report = _reconcile()
    if boundary == "reserve_purchase":
        assert report.resumed == 1 and report.failed_operations == 0
        assert access_repo.credential(credential["id"])["status"] == "pending"
        repo.release_stale_reserved(datetime.now(UTC) + timedelta(hours=1), 0)
        _expire_lease(access_repo, credential["id"])
        report = _reconcile()
    access = access_repo.get_access(credential["access_id"])
    assert access["status"] == final
    assert report.resumed == (0 if boundary == "activate_credential" else 1)
    assert report.failed_operations == (0 if final == "active" else 1)
    assert signer.calls == signatures
    if final == "active":
        assert _source(access)["enabled"] is True
        assert access_repo.credential(credential["id"])["projection_done"] is True
    assert _reconcile().resumed == 0
    assert signer.calls == signatures
    assert _tables_containing(repo, TOKEN) == []


def test_abandoned_operation_releases_slot(repo, access_repo, world):
    cred = _open(access_repo)
    _reconcile()
    assert access_repo.credential(cred["id"])["status"] == "pending"
    _expire_lease(access_repo, cred["id"])
    report = _reconcile()
    current = access_repo.credential(cred["id"])
    assert (current["status"], current["failure_reason"]) == ("failed", "abandoned")
    assert access_repo.get_access(cred["access_id"])["status"] == "failed"
    pending = _sql(
        access_repo._engine,
        "SELECT count(*) FROM access_credentials WHERE access_id = :a AND status = 'pending'",
        a=cred["access_id"],
    ).scalar()
    assert pending == 0
    assert report.failed_operations == 1
    assert access_repo.stale_operations(datetime.now(UTC)) == []


def test_expired_access_disabled_and_notified(repo, access_repo, world, account):
    access, _ = _bought(repo, access_repo, account)
    assert _source(access)["enabled"] is True
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=1),
        id=access["id"],
    )
    report = _reconcile()
    current = access_repo.get_access(access["id"])
    assert current["status"] == "expired" and current["projection_enabled"] is False
    assert _source(current)["enabled"] is False
    assert report.expired == 1
    notices = _notices(repo, "access.expired")
    assert len(notices) == 1
    assert notices[0]["recipients"] == {"user_id": "u1"}
    assert notices[0]["payload"]["access_id"] == access["id"]
    _reconcile()
    assert len(_notices(repo, "access.expired")) == 1


def test_revoked_projection_still_enabled_is_disabled(repo, access_repo, world, account):
    access, _ = _bought(repo, access_repo, account)
    assert access_repo.revoke(access["id"], "finance", "done")
    assert _source(access)["enabled"] is True
    _reconcile()
    assert _source(access)["enabled"] is False


def test_expiry_notice_once(repo, access_repo, world, account):
    access, cred = _bought(repo, access_repo, account)
    soon = datetime.now(UTC) + timedelta(hours=24)
    _sql(access_repo._engine, "UPDATE purchased_access SET expires_at = :t WHERE id = :id", t=soon, id=access["id"])
    report = _reconcile()
    _reconcile()
    notices = _notices(repo, "access.expiring")
    assert len(notices) == 1 and report.notices >= 1
    assert notices[0]["recipients"] == {"user_id": "u1"}
    assert notices[0]["payload"]["credential_id"] == cred["id"]
    assert datetime.fromisoformat(notices[0]["payload"]["expires_at"]) == soon


def test_expiry_notice_skips_far_expiry(repo, access_repo, world, account):
    _bought(repo, access_repo, account)
    _reconcile()
    assert _notices(repo, "access.expiring") == []


def test_stale_usage_becomes_unknown(repo, access_repo, world, account):
    access, cred = _bought(repo, access_repo, account)
    fields = {
        "access_id": access["id"],
        "credential_id": cred["id"],
        "tool": "apify_search_actors",
        "caller_user_id": "u1",
        "funding_user_id": "u1",
        "credential_kind": "agent_session",
    }
    old = access_repo.start_usage(**fields)
    edge = access_repo.start_usage(**fields)
    fresh = access_repo.start_usage(**fields)
    now = datetime.now(UTC)
    _sql(
        access_repo._engine,
        "UPDATE access_usage SET started_at = :t WHERE id = :id",
        t=now - timedelta(seconds=361),
        id=old,
    )
    _sql(
        access_repo._engine,
        "UPDATE access_usage SET started_at = :t WHERE id = :id",
        t=now - timedelta(seconds=350),
        id=edge,
    )
    report = _reconcile(now=now)
    rows = {
        r.id: (r.state, r.outcome)
        for r in _sql(access_repo._engine, "SELECT id, state, outcome FROM access_usage").all()
    }
    assert rows[old] == ("finished", "unknown")
    assert rows[edge] == ("started", None)
    assert rows[fresh] == ("started", None)
    assert report.stale_usage == 1


@pytest.mark.parametrize("failure", ["unauthorized", "unreachable", "not_json", "missing_vault_row"])
def test_balance_failure_is_unknown_not_zero(failure, repo, access_repo, world, account):
    from src.repositories import system_secrets_repo
    from src.repositories.wallet_access_pg import credential_secret_name

    _, cred = _bought(repo, access_repo, account)
    assert access_repo.credential(cred["id"])["balance_atomic"] == USD
    _age_balance(access_repo, cred["id"])
    inner = _inner(BalanceApify(token=TOKEN, balance_status=401))
    if failure == "unreachable":
        inner = BrokenTransport()
    if failure == "not_json":
        inner = _inner(BalanceApify(token=TOKEN, balance_body=b"<html>"))
    if failure == "missing_vault_row":
        system_secrets_repo().delete(credential_secret_name(cred["id"]))
        inner = _inner(BalanceApify(token=TOKEN))
    before = datetime.now(UTC)
    report = _reconcile(inner=inner)
    current = access_repo.credential(cred["id"])
    assert current["balance_status"] == "unknown"
    assert current["balance_atomic"] == USD
    assert current["balance_observed_at"] >= before
    assert report.balances == 1
    assert _notices(repo, "access.low_balance") == []


def test_balance_parse_error_is_recorded_unknown(repo, access_repo, world, account, monkeypatch, caplog):
    from src.wallet.access_adapters import adapter_for

    def explode(self, body):
        raise OverflowError("unparseable")

    monkeypatch.setattr(type(adapter_for("apify")), "parse_balance", explode)
    _, cred = _bought(repo, access_repo, account)
    _age_balance(access_repo, cred["id"])
    before = datetime.now(UTC)
    with caplog.at_level("WARNING"):
        report = _reconcile(inner=_inner(BalanceApify(token=TOKEN)))
    current = access_repo.credential(cred["id"])
    assert current["balance_status"] == "unknown"
    assert current["balance_atomic"] == USD
    assert current["balance_observed_at"] >= before
    assert report.balances == 1 and report.errors == 0
    assert "balance unparseable (OverflowError)" in caplog.text
    assert access_repo.balance_poll_due(datetime.now(UTC) - timedelta(minutes=60)) == []


def test_balance_poll_waits_for_interval(repo, access_repo, world, account):
    _, cred = _bought(repo, access_repo, account)
    fake = BalanceApify(token=TOKEN)
    report = _reconcile(inner=_inner(fake))
    assert fake.balance_calls == 0 and report.balances == 0
    _age_balance(access_repo, cred["id"], minutes=61)
    report = _reconcile(inner=_inner(fake))
    assert fake.balance_calls == 1 and report.balances == 1
    current = access_repo.credential(cred["id"])
    assert (current["balance_status"], current["balance_atomic"]) == ("ok", 200_000)


def test_low_balance_notice_once_per_day(repo, access_repo, world, account):
    access, cred = _bought(repo, access_repo, account)
    fake = BalanceApify(token=TOKEN)
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(fake))
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(fake))
    assert fake.balance_calls == 2
    notices = _notices(repo, "access.low_balance")
    assert len(notices) == 1
    assert notices[0]["recipients"] == {"grant": "wallet", "user_id": "u1"}
    payload = notices[0]["payload"]
    assert payload["access_id"] == access["id"]
    assert (payload["balance_atomic"], payload["threshold_atomic"]) == (200_000, 500_000)
    assert notices[0]["dedupe_key"].endswith(f"{cred['id']}:{datetime.now(UTC):%Y-%m-%d}")


def _split_identities(access_repo, access, payer="payer7", manager="manager9"):
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET manager_user_id = :m WHERE id = :id",
        m=manager,
        id=access["id"],
    )
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET payer_user_id = :p WHERE access_id = :id",
        p=payer,
        id=access["id"],
    )


def _access_notices(repo):
    return [n for n in repo.list_notices(limit=200) if n["kind"].startswith("access.")]


def test_low_balance_notice_goes_to_the_manager_and_still_to_wallet_grant_holders(
    repo, access_repo, world, account
):
    access, cred = _bought(repo, access_repo, account)
    _split_identities(access_repo, access)
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN)))
    [notice] = _notices(repo, "access.low_balance")
    assert notice["recipients"] == {"grant": "wallet", "user_id": "manager9"}
    assert all("payer7" not in str(n["recipients"]) for n in _access_notices(repo))


def test_expiring_notice_goes_to_the_manager_not_the_payer(repo, access_repo, world, account):
    access, _ = _bought(repo, access_repo, account)
    _split_identities(access_repo, access)
    soon = datetime.now(UTC) + timedelta(hours=24)
    _sql(access_repo._engine, "UPDATE purchased_access SET expires_at = :t WHERE id = :id", t=soon, id=access["id"])
    _reconcile()
    [notice] = _notices(repo, "access.expiring")
    assert notice["recipients"] == {"user_id": "manager9"}
    assert all("payer7" not in str(n["recipients"]) for n in _access_notices(repo))


def test_expired_notice_goes_to_the_manager_not_the_payer(repo, access_repo, world, account):
    access, _ = _bought(repo, access_repo, account)
    _split_identities(access_repo, access)
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=1),
        id=access["id"],
    )
    _reconcile()
    [notice] = _notices(repo, "access.expired")
    assert notice["recipients"] == {"user_id": "manager9"}
    assert all("payer7" not in str(n["recipients"]) for n in _access_notices(repo))


def test_balance_above_threshold_sends_no_notice(repo, access_repo, world, account):
    _, cred = _bought(repo, access_repo, account)
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN, balance_body=b'{"remainingBalanceUsd": 1}')))
    assert _notices(repo, "access.low_balance") == []


def test_low_balance_notice_resolves_when_the_balance_recovers(repo, access_repo, world, account):
    _, cred = _bought(repo, access_repo, account)
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN)))
    assert [n["resolved_at"] for n in _notices(repo, "access.low_balance")] == [None]
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN, balance_status=500)))
    assert [n["resolved_at"] for n in _notices(repo, "access.low_balance")] == [None]
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN, balance_body=b'{"remainingBalanceUsd": 3}')))
    [notice] = _notices(repo, "access.low_balance")
    assert notice["resolved_at"] is not None and notice["resolved_by"] is None
    assert notice["resolution_note"].startswith("Resolved automatically: ")
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN)))
    assert len(_notices(repo, "access.low_balance")) == 2


def test_low_balance_notice_resolves_when_the_access_is_revoked(repo, access_repo, world, account):
    access, cred = _bought(repo, access_repo, account)
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN)))
    [before] = _notices(repo, "access.low_balance")
    assert before["resolved_at"] is None
    access_repo.revoke(access["id"], "finance", "done")
    _reconcile(inner=_inner(BalanceApify(token=TOKEN)))
    [after] = _notices(repo, "access.low_balance")
    assert after["id"] == before["id"]
    assert after["resolved_at"] is not None and after["resolved_by"] is None
    assert after["resolution_note"].startswith("Resolved automatically")


def test_revoked_access_is_not_polled(repo, access_repo, world, account):
    access, cred = _bought(repo, access_repo, account)
    access_repo.revoke(access["id"], "finance", "done")
    _age_balance(access_repo, cred["id"])
    fake = BalanceApify(token=TOKEN)
    _reconcile(inner=_inner(fake))
    assert fake.balance_calls == 0


def test_cleanup_covers_active_revoked_failed_superseded_and_orphans(repo, access_repo, world, account):
    from src.repositories import system_secrets_repo
    from src.repositories.wallet_access_pg import recovery_secret_name

    active, active_name = _stored(access_repo, "active")
    revoked, revoked_name = _stored(access_repo, "active")
    assert access_repo.revoke(revoked["access_id"], "finance", "done")
    failed, failed_name = _stored(access_repo, "failed")
    superseded, superseded_name = _stored(
        access_repo, "superseded", scrub_until=datetime.now(UTC) - timedelta(seconds=1)
    )
    kept, kept_name = _stored(access_repo, "active", due=False)
    recovery = _open(access_repo)
    access_repo.store_recovery(recovery["id"], recovery["operation_token"], 201, b'{"token": "x"}')
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET recovery_expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=1),
        id=recovery["id"],
    )
    old_orphan = f"wallet_access/credential/{uuid.uuid4().hex}"
    old_recovery_orphan = f"wallet_access/recovery/{uuid.uuid4().hex}"
    fresh_orphan = f"wallet_access/credential/{uuid.uuid4().hex}"
    unrelated = "wallet/operating_key_old"
    for name in (old_orphan, old_recovery_orphan, fresh_orphan, unrelated):
        system_secrets_repo().upsert(name, "secret")
    for name in (old_orphan, old_recovery_orphan, unrelated):
        _sql(
            access_repo._engine,
            "UPDATE system_secrets SET created_at = :t, updated_at = :t WHERE name = :n",
            t=datetime.now(UTC) - timedelta(days=16),
            n=name,
        )
    report = _reconcile()
    for name in (active_name, revoked_name, failed_name, superseded_name, old_orphan, old_recovery_orphan):
        assert _vault(name) is None, name
    assert _vault(recovery_secret_name(recovery["id"])) is None
    assert access_repo.credential(recovery["id"])["recovery_status"] is None
    for name in (kept_name, fresh_orphan, unrelated):
        assert _vault(name) is not None, name
    for cred in (active, revoked, failed, superseded):
        assert access_repo.credential(cred["id"])["credential_cleaned_at"] is not None
    assert access_repo.credential(kept["id"])["credential_cleaned_at"] is None
    assert report.cleaned >= 7
    assert _reconcile().cleaned == 0


def test_cleanup_keeps_outranked_paid_recovery_until_retention(repos, access_repo):
    from src.repositories.wallet_access_pg import recovery_secret_name

    cred = _open(access_repo)
    access_repo.store_recovery(cred["id"], cred["operation_token"], 201, b'{"token": "x"}')
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET status = 'failed', failure_reason = 'operation_lost', cleanup_after = :t"
        " WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=1),
        id=cred["id"],
    )
    _reconcile()
    assert _vault(recovery_secret_name(cred["id"])) is not None
    assert access_repo.credential(cred["id"])["recovery_status"] == 201
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET recovery_expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=1),
        id=cred["id"],
    )
    _reconcile()
    assert _vault(recovery_secret_name(cred["id"])) is None


def test_cleanup_waits_for_scrub_window(repo, access_repo, world):
    cred, name = _stored(access_repo, "superseded", scrub_until=datetime.now(UTC) + timedelta(minutes=5))
    assert _reconcile().cleaned == 0
    assert _vault(name) is not None
    assert access_repo.credential(cred["id"])["credential_cleaned_at"] is None
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET scrub_until = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(seconds=1),
        id=cred["id"],
    )
    assert _reconcile().cleaned == 1
    assert _vault(name) is None


def test_access_reconcile_failure_does_not_block_wallet_reconcile(repos, monkeypatch):
    from app.worker.kinds_wallet_reconcile import run_wallet_reconcile
    from src.wallet.access_reconcile import AccessReconcileReport
    from src.wallet.reconcile import ReconcileReport

    calls: list[str] = []

    async def broken_access(now, *, inner=None):
        calls.append("access")
        raise RuntimeError("access down")

    def wallet_ok(now, chain_for):
        calls.append("wallet")
        return ReconcileReport(settled=2)

    monkeypatch.setattr("src.wallet.reconcile.reconcile_once", wallet_ok)
    monkeypatch.setattr("src.wallet.access_reconcile.reconcile_access", broken_access)
    result = run_wallet_reconcile({})
    assert calls == ["wallet", "access"]
    assert result["status"] == "ok" and result["settled"] == 2
    assert result["access"] == {"error": "RuntimeError"}

    def wallet_down(now, chain_for):
        calls.append("wallet")
        raise RuntimeError("chain down")

    async def access_ok(now, *, inner=None):
        calls.append("access")
        return AccessReconcileReport()

    calls.clear()
    monkeypatch.setattr("src.wallet.reconcile.reconcile_once", wallet_down)
    monkeypatch.setattr("src.wallet.access_reconcile.reconcile_access", access_ok)
    with pytest.raises(RuntimeError):
        run_wallet_reconcile({})
    assert calls == ["wallet", "access"]


def test_one_failing_step_does_not_stop_the_others(repo, access_repo, world, account, monkeypatch):
    access, _ = _bought(repo, access_repo, account)
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=1),
        id=access["id"],
    )

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(type(access_repo), "stale_operations", broken)
    report = _reconcile()
    assert report.expired == 1 and report.errors >= 1


def test_reconcile_logs_contain_no_token(repo, access_repo, world, account, caplog):
    caplog.set_level(logging.DEBUG)
    _, cred = _bought(repo, access_repo, account)
    caplog.clear()
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN, echo_token_header=True)))
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=BrokenTransport())
    _age_balance(access_repo, cred["id"])
    _reconcile(inner=_inner(BalanceApify(token=TOKEN, balance_body=json.dumps({"token": TOKEN}).encode())))
    assert caplog.records
    assert TOKEN not in caplog.text
    for record in caplog.records:
        assert TOKEN not in record.getMessage()
    assert _tables_containing(repo, TOKEN) == []


def _settings(monkeypatch, **overrides):
    from app.instance_config import get_value

    def patched(section, key, default=None):
        if section == "wallet" and key in overrides:
            return overrides[key]
        return get_value(section, key, default=default)

    monkeypatch.setattr("src.wallet.access_adapters.get_value", patched)


class SlowTransport(httpx2.AsyncBaseTransport):
    def __init__(self):
        self.calls = 0

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.calls += 1
        await asyncio.sleep(30)
        return httpx2.Response(200, content=b"{}")


def _activate_access(access_repo, cred, *, expires_in=timedelta(days=10), observed=None):
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET status = 'active', expires_at = :e WHERE id = :id",
        e=datetime.now(UTC) + expires_in,
        id=cred["access_id"],
    )
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET expires_at = :e, balance_observed_at = :o WHERE id = :id",
        e=datetime.now(UTC) + expires_in,
        o=observed,
        id=cred["id"],
    )


def test_access_budget_stops_slow_apify(repos, access_repo, monkeypatch):
    from app.worker.kinds_wallet_reconcile import run_wallet_reconcile
    from src.wallet import access_reconcile
    from src.wallet.reconcile import ReconcileReport

    _settings(monkeypatch, access_provision_timeout_seconds=1)
    creds = []
    for _ in range(5):
        cred, _name = _stored(access_repo, "active", due=False)
        _activate_access(access_repo, cred)
        creds.append(cred)
    slow = SlowTransport()
    order: list[str] = []
    original = access_reconcile.reconcile_access

    def wallet_ok(now, chain_for):
        order.append("wallet")
        return ReconcileReport(settled=1)

    async def access_with_slow(now, *, inner=None):
        order.append("access")
        return await original(now, inner=slow)

    monkeypatch.setattr("src.wallet.reconcile.reconcile_once", wallet_ok)
    monkeypatch.setattr("src.wallet.access_reconcile.reconcile_access", access_with_slow)
    started = time.monotonic()
    result = run_wallet_reconcile({})
    elapsed = time.monotonic() - started
    assert order == ["wallet", "access"]
    assert elapsed < 4
    assert result["status"] == "ok" and result["settled"] == 1
    assert result["access"]["errors"] >= 1
    assert slow.calls < 5
    statuses = [access_repo.credential(c["id"])["balance_status"] for c in creds]
    assert statuses.count("unknown") >= 1
    assert all(s in (None, "unknown") for s in statuses)


class ThreadBlockingTransport(httpx2.AsyncBaseTransport):
    def __init__(self):
        self.release = threading.Event()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        await asyncio.to_thread(self.release.wait, 20)
        return httpx2.Response(200, content=b"{}")


def test_access_budget_holds_when_a_thread_is_stuck(repos, access_repo, monkeypatch):
    from app.worker.kinds_wallet_reconcile import run_wallet_reconcile
    from src.wallet import access_reconcile
    from src.wallet.reconcile import ReconcileReport

    _settings(monkeypatch, access_provision_timeout_seconds=1)
    cred, _name = _stored(access_repo, "active", due=False)
    _activate_access(access_repo, cred)
    blocking = ThreadBlockingTransport()
    original = access_reconcile.reconcile_access

    async def access_with_blocking(now, *, inner=None):
        return await original(now, inner=blocking)

    monkeypatch.setattr("src.wallet.reconcile.reconcile_once", lambda now, chain_for: ReconcileReport())
    monkeypatch.setattr("src.wallet.access_reconcile.reconcile_access", access_with_blocking)
    started = time.monotonic()
    try:
        result = run_wallet_reconcile({})
        elapsed = time.monotonic() - started
    finally:
        blocking.release.set()
    assert elapsed < 4
    assert result["status"] == "ok"
    assert access_repo.credential(cred["id"])["balance_status"] == "unknown"


def test_repo_batches_are_limited(repos, access_repo):
    for _ in range(3):
        _stored(access_repo, "superseded")
    for _ in range(3):
        cred, _name = _stored(access_repo, "active", due=False)
        _activate_access(access_repo, cred)
    for _ in range(3):
        _expire_lease(access_repo, _open(access_repo)["id"])
    now = datetime.now(UTC)
    assert len(access_repo.balance_poll_due(now, limit=2)) == 2
    assert len(access_repo.cleanup_due(now, limit=2)) == 2
    assert len(access_repo.stale_operations(now, limit=2)) == 2
    assert len(access_repo.orphan_secret_names(now, limit=2)) <= 2


def test_expiry_notice_survives_projection_failure(repo, access_repo, world, account, monkeypatch):
    access, _ = _bought(repo, access_repo, account)
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(minutes=1),
        id=access["id"],
    )

    def broken(*args, **kwargs):
        raise RuntimeError("down")

    with monkeypatch.context() as patched:
        patched.setattr("src.wallet.access_reconcile.sync_projection", broken)
        patched.setattr("src.wallet.access_reconcile._notify", broken)
        _reconcile()
    assert access_repo.get_access(access["id"])["status"] == "expired"
    assert _notices(repo, "access.expired") == []
    _reconcile()
    _reconcile()
    notices = _notices(repo, "access.expired")
    assert len(notices) == 1
    assert notices[0]["payload"]["access_id"] == access["id"]
    assert _source(access)["enabled"] is False


def test_cleanup_refuses_unexpired_token(repos, access_repo):
    cred, name = _stored(access_repo, "active")
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET expires_at = :e WHERE id = :id",
        e=datetime.now(UTC) + timedelta(hours=1),
        id=cred["id"],
    )
    assert cred["id"] not in {item["credential_id"] for item in access_repo.cleanup_due(datetime.now(UTC))}
    assert access_repo.clean_credential(cred["id"], datetime.now(UTC)) is False
    assert _vault(name) is not None
    superseded, superseded_name = _stored(access_repo, "superseded")
    assert access_repo.clean_credential(superseded["id"], datetime.now(UTC)) is True
    assert access_repo.clean_credential(superseded["id"], datetime.now(UTC)) is False
    assert _vault(superseded_name) is None
    assert access_repo.credential(superseded["id"])["credential_cleaned_at"] is not None
    pending, pending_name = _stored(access_repo, "superseded", due=False)
    assert access_repo.clean_credential(pending["id"], datetime.now(UTC)) is False
    assert _vault(pending_name) is not None


def test_malformed_low_balance_threshold_uses_default(repo, access_repo, world, account, monkeypatch, caplog):
    _settings(monkeypatch, access_low_balance_usd="half a dollar")
    _, cred = _bought(repo, access_repo, account)
    _age_balance(access_repo, cred["id"])
    caplog.set_level(logging.WARNING)
    _reconcile(inner=_inner(BalanceApify(token=TOKEN)))
    notices = _notices(repo, "access.low_balance")
    assert len(notices) == 1 and notices[0]["payload"]["threshold_atomic"] == 500_000
    assert "access_low_balance_usd" in caplog.text
    assert "half a dollar" not in caplog.text


def test_two_reconcilers_at_once(repo, access_repo, world, account, monkeypatch):
    from src.repositories import system_secrets_repo
    from src.repositories.wallet_access_pg import recovery_secret_name
    from src.repositories.wallet_pg import WalletPgRepository
    from src.wallet.access_reconcile import reconcile_access

    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    monkeypatch.setattr("src.wallet.access_provision._service", lambda: service)
    restore = WalletPgRepository.record_send
    monkeypatch.setattr(WalletPgRepository, "record_send", _crash_after(WalletPgRepository, "record_send"))
    req = _request()
    with pytest.raises(Crash):
        _buy(service, req)
    monkeypatch.setattr(WalletPgRepository, "record_send", restore)
    stale = access_repo.credential_by_key("u1", req.idempotency_key)
    _expire_lease(access_repo, stale["id"])
    signatures = signer.calls
    now = datetime.now(UTC)
    expiring, _a = _stored(access_repo, "active", due=False)
    _activate_access(access_repo, expiring, expires_in=timedelta(hours=2), observed=now)
    expired, _b = _stored(access_repo, "active", due=False)
    _activate_access(access_repo, expired, expires_in=timedelta(days=10), observed=now)
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET expires_at = :t WHERE id = :id",
        t=now - timedelta(minutes=1),
        id=expired["access_id"],
    )
    low, _c = _stored(access_repo, "active", due=False)
    _activate_access(access_repo, low)
    _cleaned, cleaned_name = _stored(access_repo, "failed")
    recovery = _open(access_repo)
    access_repo.store_recovery(recovery["id"], recovery["operation_token"], 201, b'{"token": "x"}')
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET recovery_expires_at = :t WHERE id = :id",
        t=now - timedelta(minutes=1),
        id=recovery["id"],
    )
    orphan = f"wallet_access/credential/{uuid.uuid4().hex}"
    system_secrets_repo().upsert(orphan, "secret")
    _sql(
        access_repo._engine,
        "UPDATE system_secrets SET updated_at = :t WHERE name = :n",
        t=now - timedelta(days=16),
        n=orphan,
    )
    run_at = datetime.now(UTC)
    expected_cleaned = len(access_repo.cleanup_due(run_at)) + len(
        access_repo.orphan_secret_names(run_at - timedelta(days=15))
    )
    assert expected_cleaned >= 3
    fake = BalanceApify(token=f"tok-{low['id']}")
    barrier = threading.Barrier(2)
    reports = []
    errors = []

    def run():
        try:
            barrier.wait(10)
            reports.append(asyncio.run(asyncio.wait_for(reconcile_access(run_at, inner=_inner(fake)), 60)))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(90)
    assert errors == [] and len(reports) == 2
    assert signer.calls == signatures
    assert access_repo.credential(stale["id"])["status"] == "active"
    assert len(_notices(repo, "access.expiring")) == 1
    assert len(_notices(repo, "access.expired")) == 1
    assert len(_notices(repo, "access.low_balance")) == 1
    assert _vault(cleaned_name) is None
    assert _vault(recovery_secret_name(recovery["id"])) is None
    assert _vault(orphan) is None
    assert sum(r.cleaned for r in reports) == expected_cleaned
    assert sum(r.expired for r in reports) == 1
