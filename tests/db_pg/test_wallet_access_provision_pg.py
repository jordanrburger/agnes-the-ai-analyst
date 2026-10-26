from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa

from src.wallet.refusals import Refusal, WalletRefused
from tests._wait import wait_until
from tests.db_pg.test_wallet_access_purchase_pg import (
    TOKEN,
    USD,
    AccessMerchant,
    CountingSigner,
    _access_request,
    _reserve_access,
    _service,
    _spender,
    _tables_containing,
    account,
    repo,
    repos,
    world,
)
from tests.wallet.fake_apify import FakeApify

__all__ = ["account", "repo", "repos", "world"]

LIFETIME = timedelta(days=14)


@pytest.fixture
def access_repo(repos):
    return repos[1]


@dataclass
class MissingToolApify(FakeApify):
    def _result(self, method: str | None, params: dict[str, Any]) -> dict[str, Any]:
        result = super()._result(method, params)
        if method == "tools/list":
            result = {**result, "tools": [t for t in result["tools"] if t["name"] != "call-actor"]}
        return result


@dataclass
class NoRunToolApify(FakeApify):
    def _result(self, method: str | None, params: dict[str, Any]) -> dict[str, Any]:
        result = super()._result(method, params)
        if method == "tools/list":
            result = {**result, "tools": [t for t in result["tools"] if t["name"] != "get-actor-run"]}
        return result


@dataclass
class HookedApify(FakeApify):
    on_list: Any = None

    def _result(self, method: str | None, params: dict[str, Any]) -> dict[str, Any]:
        if method == "tools/list" and self.on_list is not None:
            self.on_list()
        return super()._result(method, params)


def _mcp(fake: FakeApify | None = None) -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=fake or FakeApify(token=TOKEN))


def _run(coro):
    return asyncio.run(asyncio.wait_for(coro, 30))


def _fingerprint(renew=None):
    from src.wallet.service import access_fingerprint

    return access_fingerprint(
        adapter="apify", amount_atomic=USD, renew_access_id=renew, share_everyone=False, group_ids=()
    )


def _open(access_repo, key=None, renew=None):
    cred, created = access_repo.open_operation(
        adapter="apify",
        buying_agent_id="a1",
        manager_user_id="u1",
        idempotency_key=key or uuid.uuid4().hex,
        fingerprint=_fingerprint(renew),
        amount_atomic=USD,
        share_everyone=False,
        group_ids=[],
        renew_access_id=renew,
        lease_s=120,
        lifetime=LIFETIME,
    )
    assert created
    return cred


def _buy(service, access_repo, *, renew=None):
    from src.wallet.access_provision import RecoveryCapture

    key = uuid.uuid4().hex
    cred = _open(access_repo, key, renew)
    capture = RecoveryCapture(cred["id"], cred["operation_token"])
    outcome = _run(service.purchase(_spender(), _access_request(cred, key), capture=capture))
    return outcome, cred


def _provision(cred, fake=None, token=None):
    from src.wallet.access_provision import provision

    return _run(provision(cred["id"], token or cred["operation_token"], inner=_mcp(fake)))


def _resume(cred, service=None, fake=None):
    from src.wallet.access_provision import resume

    return _run(resume(cred["id"], inner=_mcp(fake), service=service))


def _expire_lease(access_repo, credential_id):
    with access_repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE access_credentials SET operation_expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(seconds=1), "id": credential_id},
        )


def _lock_waiters(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        ).scalar_one()


def _sql(engine, statement, **params):
    with engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _recovery(credential_id):
    from src.repositories import system_secrets_repo
    from src.repositories.wallet_access_pg import recovery_secret_name

    raw = system_secrets_repo().get(recovery_secret_name(credential_id))
    return None if raw is None else json.loads(raw)


def _vault_token(credential_id):
    from src.repositories import system_secrets_repo
    from src.repositories.wallet_access_pg import credential_secret_name

    return system_secrets_repo().get(credential_secret_name(credential_id))


def _source(access):
    from src.repositories import mcp_sources_repo

    return mcp_sources_repo().get(access["mcp_source_id"])


def _notices(repo, kind):
    return [n for n in repo.list_notices(limit=200) if n["kind"] == kind]


def _replayable(monkeypatch):
    from src.wallet import access_adapters

    replayable = dataclasses.replace(access_adapters.APIFY, settled_replay=True)
    monkeypatch.setattr(access_adapters, "ADAPTERS", MappingProxyType({"apify": replayable}))


def _assert_active_and_projected(access_repo, cred):
    current = access_repo.credential(cred["id"])
    access = access_repo.get_access(cred["access_id"])
    assert current["status"] == "active" and access["status"] == "active"
    assert current["projection_done"] is True and access["projection_enabled"] is True
    assert current["recovery_status"] is None and _recovery(cred["id"]) is None
    assert _source(access)["enabled"] is True
    assert _vault_token(cred["id"]) == TOKEN


def test_provision_activates_and_projects(repo, access_repo, world, account):
    service = _service(repo, AccessMerchant(), account)
    _, cred = _buy(service, access_repo)
    assert _recovery(cred["id"])["status"] == 201
    fake = FakeApify(token=TOKEN)
    result = _provision(cred, fake)
    assert (result.status, result.reason) == ("active", None)
    _assert_active_and_projected(access_repo, cred)
    access = access_repo.get_access(cred["access_id"])
    source = _source(access)
    assert source["name"] == f"purchased-apify-{access['id']}"
    assert source["transport"] == "http" and source["auth_method"] == "bearer" and source["scope"] == "shared"
    from src.wallet.access_adapters import APIFY

    assert source["url"] == APIFY.mcp_endpoint
    assert "tools/list" in fake.rpc_methods()
    assert {r["headers"].get("authorization") for r in fake.requests} == {f"Bearer {TOKEN}"}
    purchase = repo.purchase_for_credential(cred["id"])
    current = access_repo.credential(cred["id"])
    assert current["expires_at"] <= purchase["reserved_at"] + LIFETIME


def test_provision_without_recovery_copy_waits(repo, access_repo, world, account):
    cred = _open(access_repo)
    result = _provision(cred)
    assert result.status == "waiting"
    assert access_repo.credential(cred["id"])["status"] == "pending"


def test_recovery_capture_keeps_first_success_and_refuses_lost_fence(repo, access_repo):
    from src.repositories.wallet_access_pg import OperationLost
    from src.wallet.access_provision import RecoveryCapture

    cred = _open(access_repo)
    capture = RecoveryCapture(cred["id"], cred["operation_token"])
    capture.capture("p1", None, None)
    assert _recovery(cred["id"]) is None
    capture.capture("p1", 201, b'{"token": "first"}')
    capture.capture("p1", 201, b'{"token": "second"}')
    capture.capture("p1", 500, b"late")
    assert _recovery(cred["id"]) == {"status": 201, "body_b64": "eyJ0b2tlbiI6ICJmaXJzdCJ9"}
    _expire_lease(access_repo, cred["id"])
    assert access_repo.claim_operation(cred["id"], from_statuses={"pending"})
    with pytest.raises(WalletRefused) as exc:
        capture.capture("p1", 201, b'{"token": "stale"}')
    assert exc.value.code is Refusal.access_operation_lost
    with pytest.raises(OperationLost):
        access_repo.store_recovery(cred["id"], cred["operation_token"], 201, b"stale")
    assert _recovery(cred["id"]) == {"status": 201, "body_b64": "eyJ0b2tlbiI6ICJmaXJzdCJ9"}


def _case_none(repo, access_repo, world, account, monkeypatch):
    return _open(access_repo), None


def _case_reserved(repo, access_repo, world, account, monkeypatch):
    cred = _open(access_repo)
    _reserve_access(repo, world, cred, token=cred["operation_token"])
    return cred, None


def _case_refused(repo, access_repo, world, account, monkeypatch):
    cred = _open(access_repo)
    row, _ = _reserve_access(repo, world, cred, token=cred["operation_token"])
    access_repo.store_recovery(cred["id"], cred["operation_token"], 502, b"bad gateway")
    assert repo.mark_refused(row["id"], Refusal.over_max_amount)
    return cred, None


def _case_released_unsigned(repo, access_repo, world, account, monkeypatch):
    cred = _open(access_repo)
    row, _ = _reserve_access(repo, world, cred, token=cred["operation_token"])
    assert repo.mark_released(row["id"], "stale_reservation")
    return cred, None


def _case_released_signed(repo, access_repo, world, account, monkeypatch):
    merchant = AccessMerchant(paid_script=["error500"] * 3)
    outcome, cred = _buy(_service(repo, merchant, account), access_repo)
    assert _recovery(cred["id"])["status"] == 500
    assert repo.mark_released(outcome.purchase_id, "authorization_expired")
    return cred, None


def _case_signed_2xx(repo, access_repo, world, account, monkeypatch):
    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    return cred, None


def _case_signed_undelivered(repo, access_repo, world, account, monkeypatch):
    merchant = AccessMerchant(paid_script=["timeout"] * 3)
    service = _service(repo, merchant, account)
    outcome, cred = _buy(service, access_repo)
    assert outcome.status is None and _recovery(cred["id"]) is None
    return cred, service


def _case_signed_expired(repo, access_repo, world, account, monkeypatch):
    merchant = AccessMerchant(paid_script=["error500"] * 3)
    service = _service(repo, merchant, account)
    outcome, cred = _buy(service, access_repo)
    _sql(
        repo._engine,
        "UPDATE wallet_purchases SET valid_before = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(seconds=5),
        id=outcome.purchase_id,
    )
    return cred, service


def _case_settled_2xx(repo, access_repo, world, account, monkeypatch):
    outcome, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    assert repo.mark_settled(outcome.purchase_id, uuid.uuid4().hex, "0x" + "ab" * 32, 100)
    return cred, None


def _settled_without_copy(repo, access_repo, account):
    merchant = AccessMerchant(paid_script=["timeout"] * 3)
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    outcome, cred = _buy(service, access_repo)
    assert repo.mark_settled(outcome.purchase_id, uuid.uuid4().hex, "0x" + "ab" * 32, 100)
    return cred, service, merchant, signer


def _case_settled_replay(repo, access_repo, world, account, monkeypatch):
    cred, service, _, _ = _settled_without_copy(repo, access_repo, account)
    _replayable(monkeypatch)
    return cred, service


def _case_settled_no_replay(repo, access_repo, world, account, monkeypatch):
    cred, service, _, _ = _settled_without_copy(repo, access_repo, account)
    return cred, service


def _case_failed_2xx(repo, access_repo, world, account, monkeypatch):
    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    assert access_repo.fail_credential(cred["id"], cred["operation_token"], "validation_failed")
    return cred, None


def _case_signed_non2xx(repo, access_repo, world, account, monkeypatch):
    merchant = AccessMerchant(paid_script=["error500"] * 3)
    service = _service(repo, merchant, account)
    _, cred = _buy(service, access_repo)
    assert _recovery(cred["id"])["status"] == 500
    return cred, service


def _case_settled_non2xx(repo, access_repo, world, account, monkeypatch):
    merchant = AccessMerchant(paid_script=["error500"] * 3)
    service = _service(repo, merchant, account)
    outcome, cred = _buy(service, access_repo)
    assert repo.mark_settled(outcome.purchase_id, uuid.uuid4().hex, "0x" + "ab" * 32, 100)
    return cred, service


def _case_refused_2xx(repo, access_repo, world, account, monkeypatch):
    cred = _open(access_repo)
    row, _ = _reserve_access(repo, world, cred, token=cred["operation_token"])
    access_repo.store_recovery(cred["id"], cred["operation_token"], 201, b'{"token": "never-paid"}')
    assert repo.mark_refused(row["id"], Refusal.over_max_amount)
    return cred, None


def _case_released_signed_2xx(repo, access_repo, world, account, monkeypatch):
    outcome, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    assert _recovery(cred["id"])["status"] == 201
    assert repo.mark_released(outcome.purchase_id, "authorization_expired")
    return cred, None


def _case_failed_2xx_settled(repo, access_repo, world, account, monkeypatch):
    outcome, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    assert repo.mark_settled(outcome.purchase_id, uuid.uuid4().hex, "0x" + "ab" * 32, 100)
    assert access_repo.fail_credential(cred["id"], cred["operation_token"], "validation_failed")
    return cred, None


TRANSITIONS = {
    "none": (_case_none, "failed", "abandoned", "failed", "failed"),
    "reserved": (_case_reserved, "waiting", None, "pending", "provisioning"),
    "refused": (_case_refused, "failed", "purchase_refused", "deleted", "failed"),
    "refused_2xx_copy": (_case_refused_2xx, "failed", "purchase_refused", "deleted", "failed"),
    "released_unsigned": (_case_released_unsigned, "failed", "purchase_refused", "deleted", "failed"),
    "released_signed": (_case_released_signed, "failed", "purchase_released", "deleted", "failed"),
    "released_signed_2xx_copy": (_case_released_signed_2xx, "failed", "purchase_released", "deleted", "failed"),
    "signed_2xx": (_case_signed_2xx, "active", None, "active", "active"),
    "signed_undelivered": (_case_signed_undelivered, "active", None, "active", "active"),
    "signed_non2xx_before_valid_before": (_case_signed_non2xx, "active", None, "active", "active"),
    "signed_after_valid_before": (_case_signed_expired, "waiting", None, "pending", "provisioning"),
    "settled_2xx": (_case_settled_2xx, "active", None, "active", "active"),
    "settled_replay": (_case_settled_replay, "active", None, "active", "active"),
    "settled_no_replay": (_case_settled_no_replay, "failed", "delivery_unrecoverable", "failed", "provisioning_failed"),
    "settled_non2xx_no_replay": (
        _case_settled_non2xx,
        "failed",
        "delivery_unrecoverable",
        "kept_500",
        "provisioning_failed",
    ),
    "failed_2xx": (_case_failed_2xx, "failed", "validation_failed", "kept_201", "provisioning_failed"),
    "failed_2xx_settled": (_case_failed_2xx_settled, "failed", "validation_failed", "kept_201", "provisioning_failed"),
}


@pytest.mark.parametrize("case", sorted(TRANSITIONS))
def test_recovery_transition_table(case, repo, access_repo, world, account, monkeypatch):
    build, status, reason, expect, access_status = TRANSITIONS[case]
    cred, service = build(repo, access_repo, world, account, monkeypatch)
    _expire_lease(access_repo, cred["id"])
    result = _resume(cred, service=service)
    assert result.status == status
    current = access_repo.credential(cred["id"])
    assert access_repo.get_access(cred["access_id"])["status"] == access_status
    if status == "failed":
        assert current["status"] == "failed" and current["failure_reason"] == reason
    if expect == "deleted":
        assert _recovery(cred["id"]) is None and current["recovery_status"] is None
    if expect == "pending":
        assert current["status"] == "pending"
    if expect == "active":
        _assert_active_and_projected(access_repo, cred)
    if expect.startswith("kept_"):
        assert _recovery(cred["id"])["status"] == int(expect[5:])


@pytest.mark.parametrize("replay", [True, False])
def test_settlement_before_capture(replay, repo, access_repo, world, account, monkeypatch):
    cred, service, merchant, signer = _settled_without_copy(repo, access_repo, account)
    if replay:
        _replayable(monkeypatch)
    paid_before = len(merchant.paid)
    _expire_lease(access_repo, cred["id"])
    result = _resume(cred, service=service)
    assert signer.calls == 1
    if replay:
        assert result.status == "active"
        assert len(merchant.paid) == paid_before + 1
        _assert_active_and_projected(access_repo, cred)
        return
    assert (result.status, result.reason) == ("failed", "delivery_unrecoverable")
    assert len(merchant.paid) == paid_before
    assert access_repo.get_access(cred["access_id"])["status"] == "provisioning_failed"
    notices = _notices(repo, "access.delivery_unrecoverable")
    assert len(notices) == 1 and notices[0]["recipients"] == {"grant": "wallet"}
    purchase = repo.purchase_for_credential(cred["id"])
    assert notices[0]["payload"]["purchase_id"] == purchase["id"]
    assert notices[0]["payload"]["tx_hash"] == purchase["tx_hash"] == "0x" + "ab" * 32
    from src.wallet.notices import render

    assert purchase["id"] in "".join(render(notices[0]["kind"], notices[0]["payload"]))
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred, service=service).status == "failed"
    assert len(_notices(repo, "access.delivery_unrecoverable")) == 1
    assert signer.calls == 1


def test_signed_undelivered_after_valid_before_waits_for_chain(repo, access_repo, world, account, monkeypatch):
    merchant = AccessMerchant(paid_script=["timeout"] * 3)
    signer = CountingSigner(account)
    service = _service(repo, merchant, account, signer=signer)
    outcome, cred = _buy(service, access_repo)
    _sql(
        repo._engine,
        "UPDATE wallet_purchases SET valid_before = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(seconds=5),
        id=outcome.purchase_id,
    )
    sent = len(merchant.requests)
    _expire_lease(access_repo, cred["id"])
    result = _resume(cred, service=service)
    assert result.status == "waiting"
    assert len(merchant.requests) == sent and signer.calls == 1
    assert access_repo.credential(cred["id"])["status"] == "pending"
    assert repo.get_purchase(outcome.purchase_id)["state"] == "signed"


def test_crash_after_capture_uses_purchase_reserved_at(repo, access_repo, world, account):
    outcome, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    reserved = datetime.now(UTC) - timedelta(days=5)
    _sql(
        repo._engine, "UPDATE wallet_purchases SET reserved_at = :t WHERE id = :id", t=reserved, id=outcome.purchase_id
    )
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred).status == "active"
    stored = repo.get_purchase(outcome.purchase_id)["reserved_at"]
    assert access_repo.credential(cred["id"])["expires_at"] == stored + LIFETIME


def test_resume_does_not_steal_live_lease(repo, access_repo, world, account):
    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    before = access_repo.credential(cred["id"])
    result = _resume(cred)
    assert result.status == "in_progress"
    after = access_repo.credential(cred["id"])
    assert after["status"] == "pending" and after["operation_token"] == before["operation_token"]
    assert _provision(cred).status == "active"


def test_revoke_racing_delayed_projection_stays_disabled(repo, access_repo, world, account, monkeypatch):
    from src.repositories.mcp_sources_pg import MCPSourcePgRepository
    from src.wallet.access_policy import finance_revoke
    from src.wallet.access_provision import sync_projection

    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    assert _provision(cred).status == "active"
    access_id = cred["access_id"]
    original = MCPSourcePgRepository.upsert
    entered = threading.Event()
    release = threading.Event()
    calls = {"n": 0}

    def paused_upsert(self, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            entered.set()
            assert release.wait(10)
        return original(self, **kwargs)

    monkeypatch.setattr(MCPSourcePgRepository, "upsert", paused_upsert)
    errors: list[BaseException] = []

    def run(fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    syncer = threading.Thread(target=run, args=(lambda: sync_projection(access_id),))
    syncer.start()
    assert entered.wait(10)
    revoker = threading.Thread(target=run, args=(lambda: finance_revoke(access_id, "fin", "test"),))
    revoker.start()
    wait_until(lambda: _lock_waiters(access_repo._engine) >= 1, timeout=10)
    assert access_repo.get_access(access_id)["status"] == "active"
    release.set()
    syncer.join(10)
    revoker.join(10)
    assert errors == []
    access = access_repo.get_access(access_id)
    assert access["status"] == "revoked" and access["projection_enabled"] is False
    assert _source(access)["enabled"] is False


def test_crash_between_source_upsert_and_state_still_classified_purchased(
    repo, access_repo, world, account, monkeypatch
):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.wallet.access_classify import is_purchased_source

    def crash(self, access_id, enabled, *, conn):
        raise RuntimeError("crash")

    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    restore = WalletAccessPgRepository.set_projection_enabled
    monkeypatch.setattr(WalletAccessPgRepository, "set_projection_enabled", crash)
    assert _provision(cred).status == "active"
    access = access_repo.get_access(cred["access_id"])
    assert _source(access)["enabled"] is True and access["projection_enabled"] is False
    assert is_purchased_source(access["mcp_source_id"]) is True
    assert access_repo.credential(cred["id"])["projection_done"] is False
    monkeypatch.setattr(WalletAccessPgRepository, "set_projection_enabled", restore)
    from src.wallet.access_provision import sync_projection

    sync_projection(cred["access_id"])
    _assert_active_and_projected(access_repo, cred)


def test_validation_requires_pinned_tools(repo, access_repo, world, account):
    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    result = _provision(cred, MissingToolApify(token=TOKEN))
    assert (result.status, result.reason) == ("failed", "validation_failed")
    current = access_repo.credential(cred["id"])
    assert current["status"] == "failed" and current["failure_reason"] == "validation_failed"
    assert access_repo.get_access(cred["access_id"])["status"] == "provisioning_failed"
    assert _recovery(cred["id"])["status"] == 201
    assert len(_notices(repo, "access.provisioning_failed")) == 1
    assert _source(access_repo.get_access(cred["access_id"])) is None


def test_extraction_failure_marks_failed_and_notifies_without_token(repo, access_repo, world, account, caplog):
    body = json.dumps({"token": TOKEN + " broken", "remainingBalanceUsd": 1}).encode()
    merchant = AccessMerchant(access_body=body)
    _, cred = _buy(_service(repo, merchant, account), access_repo)
    caplog.set_level(logging.DEBUG)
    result = _provision(cred)
    assert (result.status, result.reason) == ("failed", "extraction_failed")
    current = access_repo.credential(cred["id"])
    assert current["failure_reason"] == "extraction_failed" and current["credential_stored"] is False
    notices = _notices(repo, "access.provisioning_failed")
    assert len(notices) == 1 and notices[0]["recipients"] == {"grant": "wallet"}
    assert notices[0]["payload"]["purchase_id"] == repo.purchase_for_credential(cred["id"])["id"]
    assert TOKEN not in json.dumps(notices[0], default=str)
    assert _tables_containing(repo, TOKEN) == []
    assert TOKEN not in caplog.text
    assert _provision(cred).status == "lost_race"
    assert len(_notices(repo, "access.provisioning_failed")) == 1


def test_stale_completion_cannot_supersede_newer_generation(repo, access_repo, world, account):
    service = _service(repo, AccessMerchant(), account)
    _, gen1 = _buy(service, access_repo)
    assert _provision(gen1, MissingToolApify(token=TOKEN)).status == "failed"
    _, gen2 = _buy(service, access_repo, renew=gen1["access_id"])
    assert _provision(gen2).status == "active"
    token = access_repo.claim_operation(gen1["id"], from_statuses={"failed"})
    assert token is not None
    assert _provision(gen1, token=token).status == "lost_race"
    assert access_repo.active_credential(gen1["access_id"])["id"] == gen2["id"]
    assert access_repo.credential(gen1["id"])["status"] != "active"


def test_revoke_during_validation_prevents_activation(repo, access_repo, world, account):
    from src.wallet.access_policy import finance_revoke

    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    fake = HookedApify(token=TOKEN, on_list=lambda: finance_revoke(cred["access_id"], "fin", "test"))
    result = _provision(cred, fake)
    assert result.status == "lost_race"
    current = access_repo.credential(cred["id"])
    assert (current["status"], current["failure_reason"]) == ("failed", "operation_lost")
    access = access_repo.get_access(cred["access_id"])
    assert access["status"] == "revoked" and access["projection_enabled"] is False
    assert _source(access)["enabled"] is False


def test_projection_failure_after_activation_keeps_active(repo, access_repo, world, account, monkeypatch):
    from src.repositories.mcp_sources_pg import MCPSourcePgRepository
    from src.wallet.access_provision import sync_projection

    def broken(self, **kwargs):
        raise RuntimeError("mcp_sources unavailable")

    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    restore = MCPSourcePgRepository.upsert
    monkeypatch.setattr(MCPSourcePgRepository, "upsert", broken)
    assert _provision(cred).status == "active"
    current = access_repo.credential(cred["id"])
    assert current["status"] == "active" and current["projection_done"] is False
    assert _recovery(cred["id"])["status"] == 201
    assert [c["id"] for c in access_repo.projection_pending()] == [cred["id"]]
    monkeypatch.setattr(MCPSourcePgRepository, "upsert", restore)
    sync_projection(cred["access_id"])
    _assert_active_and_projected(access_repo, cred)


def test_source_enabled_derived_from_authoritative_state(repo, access_repo, world, account):
    from src.wallet.access_provision import sync_projection

    _, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    assert _provision(cred).status == "active"
    access_id = cred["access_id"]
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(seconds=1),
        id=access_id,
    )
    sync_projection(access_id)
    access = access_repo.get_access(access_id)
    assert access["projection_enabled"] is False and _source(access)["enabled"] is False
    _sql(
        access_repo._engine,
        "UPDATE purchased_access SET expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) + timedelta(days=1),
        id=access_id,
    )
    sync_projection(access_id)
    assert _source(access_repo.get_access(access_id))["enabled"] is True
    assert access_repo.revoke(access_id, "fin", "test")
    _sql(repo._engine, "UPDATE mcp_sources SET enabled = true WHERE id = :id", id=access["mcp_source_id"])
    sync_projection(access_id)
    access = access_repo.get_access(access_id)
    assert access["projection_enabled"] is False and _source(access)["enabled"] is False


def test_delayed_reprovision_does_not_extend_expiry(repo, access_repo, world, account):
    late = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    body = json.dumps({"token": TOKEN, "remainingBalanceUsd": 1, "expiresAt": late}).encode()
    outcome, cred = _buy(_service(repo, AccessMerchant(access_body=body), account), access_repo)
    assert _provision(cred, MissingToolApify(token=TOKEN)).status == "failed"
    reserved = datetime.now(UTC) - timedelta(days=3)
    _sql(
        repo._engine, "UPDATE wallet_purchases SET reserved_at = :t WHERE id = :id", t=reserved, id=outcome.purchase_id
    )
    token = access_repo.claim_operation(cred["id"], from_statuses={"failed"})
    assert _provision(cred, token=token).status == "active"
    stored = repo.get_purchase(outcome.purchase_id)["reserved_at"]
    assert access_repo.credential(cred["id"])["expires_at"] == stored + LIFETIME
    assert access_repo.get_access(cred["access_id"])["expires_at"] == stored + LIFETIME


def test_provision_logs_contain_no_token(repo, access_repo, world, account, caplog):
    caplog.set_level(logging.DEBUG)
    merchant = AccessMerchant(paid_script=["timeout"] * 3)
    service = _service(repo, merchant, account)
    _, cred = _buy(service, access_repo)
    _expire_lease(access_repo, cred["id"])
    fake = FakeApify(token=TOKEN, echo_token_header=True)
    assert _resume(cred, service=service, fake=fake).status == "active"
    _, failing = _buy(_service(repo, AccessMerchant(), account), access_repo, renew=cred["access_id"])
    assert _provision(failing, MissingToolApify(token=TOKEN, echo_token_header=True)).status == "failed"
    for record in caplog.records:
        assert TOKEN not in record.getMessage()
    assert TOKEN not in caplog.text


def _crash_after(cls, name):
    original = getattr(cls, name)

    def crashing(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise RuntimeError(f"crash after {name}")

    return crashing


@pytest.mark.parametrize(
    "boundary", ["store_recovery", "store_credential", "activate_credential", "mark_projection_done"]
)
def test_crash_at_each_provision_boundary_recovers(boundary, repo, access_repo, world, account, monkeypatch):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    signer = CountingSigner(account)
    service = _service(repo, AccessMerchant(), account, signer=signer)
    restore = getattr(WalletAccessPgRepository, boundary)
    monkeypatch.setattr(WalletAccessPgRepository, boundary, _crash_after(WalletAccessPgRepository, boundary))
    key = uuid.uuid4().hex
    cred = _open(access_repo, key)
    from src.wallet.access_provision import RecoveryCapture

    capture = RecoveryCapture(cred["id"], cred["operation_token"])
    crashed = False
    try:
        _run(service.purchase(_spender(), _access_request(cred, key), capture=capture))
        _provision(cred)
    except RuntimeError:
        crashed = True
    assert crashed or boundary == "mark_projection_done"
    monkeypatch.setattr(WalletAccessPgRepository, boundary, restore)
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred, service=service).status == "active"
    _assert_active_and_projected(access_repo, cred)
    assert signer.calls == 1


def test_lost_fence_still_keeps_first_paid_copy(repo, access_repo):
    from src.repositories.wallet_access_pg import OperationLost

    cred = _open(access_repo)
    _expire_lease(access_repo, cred["id"])
    assert access_repo.claim_operation(cred["id"], from_statuses={"pending"})
    with pytest.raises(OperationLost):
        access_repo.store_recovery(cred["id"], cred["operation_token"], 502, b"error")
    assert _recovery(cred["id"]) is None
    with pytest.raises(OperationLost):
        access_repo.store_recovery(cred["id"], cred["operation_token"], 201, b"paid")
    assert _recovery(cred["id"])["status"] == 201
    assert access_repo.credential(cred["id"])["recovery_expires_at"] is not None
    with pytest.raises(OperationLost):
        access_repo.store_recovery(cred["id"], cred["operation_token"], 201, b"second")
    assert _recovery(cred["id"])["body_b64"] == "cGFpZA=="


def test_fence_lost_mid_capture_keeps_token_and_resume_activates(repo, access_repo, world, account):
    from src.wallet.access_provision import RecoveryCapture

    class TakeoverCapture(RecoveryCapture):
        def capture(self, purchase_id, status, body):
            _expire_lease(access_repo, self.credential_id)
            assert access_repo.claim_operation(self.credential_id, from_statuses={"pending"})
            super().capture(purchase_id, status, body)

    signer = CountingSigner(account)
    service = _service(repo, AccessMerchant(), account, signer=signer)
    key = uuid.uuid4().hex
    cred = _open(access_repo, key)
    capture = TakeoverCapture(cred["id"], cred["operation_token"])
    with pytest.raises(WalletRefused) as exc:
        _run(service.purchase(_spender(), _access_request(cred, key), capture=capture))
    assert exc.value.code is Refusal.access_operation_lost
    assert _recovery(cred["id"])["status"] == 201
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred, service=service).status == "active"
    _assert_active_and_projected(access_repo, cred)
    assert signer.calls == 1
    assert _notices(repo, "access.delivery_unrecoverable") == []


def test_provision_refuses_a_released_purchase(repo, access_repo, world, account):
    outcome, cred = _buy(_service(repo, AccessMerchant(), account), access_repo)
    assert _provision(cred, MissingToolApify(token=TOKEN)).status == "failed"
    assert repo.mark_released(outcome.purchase_id, "authorization_expired")
    token = access_repo.claim_operation(cred["id"], from_statuses={"failed"})
    assert _provision(cred, token=token).status == "waiting"
    assert access_repo.credential(cred["id"])["status"] == "pending"
    assert access_repo.active_credential(cred["access_id"]) is None


def _wallet_service(repo, merchant, account, signer, *, spending):
    from src.wallet.service import WalletService
    from tests.wallet.fake_chain import FakeChain

    return WalletService(
        repo=repo,
        http_client_factory=merchant.client,
        chain=FakeChain(),
        signer=signer,
        manifest_fetcher=lambda origin: None,
        intent_check=lambda *a, **k: None,
        spending_enabled=lambda: spending,
        turn_reader=lambda session_id: None,
    )


def test_settled_replay_recovers_while_spending_halted(repo, access_repo, world, account, monkeypatch):
    cred, _, merchant, signer = _settled_without_copy(repo, access_repo, account)
    _replayable(monkeypatch)
    halted = _wallet_service(repo, merchant, account, signer, spending=False)
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred, service=halted).status == "active"
    assert signer.calls == 1
    assert _notices(repo, "access.delivery_unrecoverable") == []


def test_signed_redelivery_waits_while_spending_halted(repo, access_repo, world, account):
    merchant = AccessMerchant(paid_script=["timeout"] * 3)
    signer = CountingSigner(account)
    _, cred = _buy(_service(repo, merchant, account, signer=signer), access_repo)
    sent = len(merchant.requests)
    halted = _wallet_service(repo, merchant, account, signer, spending=False)
    _expire_lease(access_repo, cred["id"])
    result = _resume(cred, service=halted)
    assert (result.status, result.reason) == ("waiting", "wallet_disabled")
    assert len(merchant.requests) == sent
    assert access_repo.credential(cred["id"])["status"] == "pending"


def test_two_concurrent_resumes_one_claims(repo, access_repo, world, account):
    signer = CountingSigner(account)
    merchant = AccessMerchant(paid_script=["timeout"] * 3)
    service = _service(repo, merchant, account, signer=signer)
    _, cred = _buy(service, access_repo)
    _expire_lease(access_repo, cred["id"])
    second: list[str] = []
    redeliver = service.redeliver

    async def redeliver_after_a_competing_resume(*args, **kwargs):
        if not second:
            competitor = threading.Thread(target=lambda: second.append(_resume(cred, service=service).status))
            competitor.start()
            competitor.join(30)
        return await redeliver(*args, **kwargs)

    service.redeliver = redeliver_after_a_competing_resume
    first = _resume(cred, service=service).status
    assert (first, second) == ("active", ["in_progress"])
    assert signer.calls == 1
    _assert_active_and_projected(access_repo, cred)


def test_sync_marks_only_the_credential_seen_under_the_lock(repo, access_repo, world, account, monkeypatch):
    from src.repositories.mcp_sources_pg import MCPSourcePgRepository
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.wallet.access_provision import sync_projection

    cred = _open(access_repo)
    assert access_repo.store_credential(cred["id"], cred["operation_token"], TOKEN)
    upsert = MCPSourcePgRepository.upsert
    active_credential = WalletAccessPgRepository.active_credential
    activator: list[threading.Thread] = []

    def activate():
        access_repo.activate_credential(
            cred["id"], cred["operation_token"], datetime.now(UTC) + timedelta(days=1), None
        )

    def upsert_then_activate(self, **kwargs):
        upsert(self, **kwargs)
        if not activator:
            activator.append(threading.Thread(target=activate))
            activator[0].start()
            wait_until(lambda: _lock_waiters(access_repo._engine) >= 1, timeout=10)

    def joined_active_credential(self, access_id):
        for thread in activator:
            thread.join(10)
        return active_credential(self, access_id)

    monkeypatch.setattr(MCPSourcePgRepository, "upsert", upsert_then_activate)
    monkeypatch.setattr(WalletAccessPgRepository, "active_credential", joined_active_credential)
    sync_projection(cred["access_id"])
    for thread in activator:
        thread.join(10)
    current = access_repo.credential(cred["id"])
    assert current["status"] == "active" and current["projection_done"] is False
    assert _source(access_repo.get_access(cred["access_id"]))["enabled"] is False
    assert [c["id"] for c in access_repo.projection_pending()] == [cred["id"]]


def test_late_paid_copy_after_delivery_unrecoverable_recovers(repo, access_repo, world, account):
    from src.wallet.access_provision import RecoveryCapture
    from tests.db_pg.test_wallet_access_purchase_pg import _purchase_body

    cred, service, _, signer = _settled_without_copy(repo, access_repo, account)
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred, service=service).reason == "delivery_unrecoverable"
    unrecoverable = _notices(repo, "access.delivery_unrecoverable")
    assert len(unrecoverable) == 1 and unrecoverable[0]["resolved_at"] is None
    purchase = repo.purchase_for_credential(cred["id"])
    stale = RecoveryCapture(cred["id"], cred["operation_token"])
    with pytest.raises(WalletRefused):
        stale.capture(purchase["id"], 201, _purchase_body())
    assert _recovery(cred["id"])["status"] == 201
    assert _resume(cred, service=service).status == "active"
    _assert_active_and_projected(access_repo, cred)
    assert signer.calls == 1
    resolved = _notices(repo, "access.delivery_unrecoverable")[0]
    assert resolved["resolved_at"] is not None and resolved["resolved_by"] is None
    assert resolved["resolution_note"].startswith("Resolved automatically: ")
    recovered = _notices(repo, "access.delivery_recovered")
    assert len(recovered) == 1 and recovered[0]["recipients"] == {"grant": "wallet"}
    assert recovered[0]["payload"]["purchase_id"] == purchase["id"]
    assert _resume(cred, service=service).status == "active"
    assert len(_notices(repo, "access.delivery_recovered")) == 1


def test_failed_credential_without_paid_copy_stays_failed(repo, access_repo, world, account):
    cred, service, _, _ = _settled_without_copy(repo, access_repo, account)
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred, service=service).reason == "delivery_unrecoverable"
    result = _resume(cred, service=service)
    assert (result.status, result.reason) == ("failed", "delivery_unrecoverable")
    assert access_repo.credential(cred["id"])["status"] == "failed"


def _late_copy_after_unrecoverable(repo, access_repo, account):
    from src.wallet.access_provision import RecoveryCapture
    from tests.db_pg.test_wallet_access_purchase_pg import _purchase_body

    cred, service, _, _ = _settled_without_copy(repo, access_repo, account)
    _expire_lease(access_repo, cred["id"])
    assert _resume(cred, service=service).reason == "delivery_unrecoverable"
    purchase = repo.purchase_for_credential(cred["id"])
    with pytest.raises(WalletRefused):
        RecoveryCapture(cred["id"], cred["operation_token"]).capture(purchase["id"], 201, _purchase_body())
    return cred, service


def test_worker_recovers_late_delivery(repo, access_repo, world, account):
    from src.wallet.access_reconcile import reconcile_access

    cred, _ = _late_copy_after_unrecoverable(repo, access_repo, account)
    _run(reconcile_access(datetime.now(UTC), inner=_mcp()))
    _assert_active_and_projected(access_repo, cred)
    assert len(_notices(repo, "access.delivery_recovered")) == 1


def test_replay_recovers_late_delivery(repo, access_repo, world, account):
    from src.wallet.access import _replay
    from tests.db_pg.test_wallet_access_buy_pg import _caller

    cred, service = _late_copy_after_unrecoverable(repo, access_repo, account)
    view = _run(_replay(access_repo.credential(cred["id"]), _caller(), service, _mcp()))
    assert view.status == "active"
    _assert_active_and_projected(access_repo, cred)
    assert len(_notices(repo, "access.delivery_recovered")) == 1


def test_activation_does_not_need_the_optional_run_tool(repo, access_repo, world, account):
    service = _service(repo, AccessMerchant(), account)
    _, cred = _buy(service, access_repo)
    result = _provision(cred, NoRunToolApify(token=TOKEN))
    assert (result.status, result.reason) == ("active", None)
    _assert_active_and_projected(access_repo, cred)


def test_projection_name_cannot_collide_with_a_prefix_twin(repo, access_repo, world, account):
    from src.repositories import mcp_sources_repo

    service = _service(repo, AccessMerchant(), account)
    _, cred = _buy(service, access_repo)
    mcp_sources_repo().upsert(
        id="admin-made", name=f"purchased-apify-{cred['access_id'][:8]}", transport="http", url="https://example.com"
    )
    assert _provision(cred, FakeApify(token=TOKEN)).status == "active"
    _assert_active_and_projected(access_repo, cred)
