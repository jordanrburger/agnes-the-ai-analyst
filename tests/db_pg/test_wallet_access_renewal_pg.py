from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa

from src.wallet.networks import BASE
from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg.test_wallet_access_buy_pg import (
    _caller,
    _request,
    _threads,
    access_repo,
    world,
)
from tests.db_pg.test_wallet_access_purchase_pg import (
    TOKEN,
    AccessMerchant,
    CountingSigner,
    _purchase_body,
    account,
    repo,
    repos,
)
from tests.wallet.fake_apify import FakeApify
from tests.wallet.fake_chain import FakeChain

__all__ = ["access_repo", "account", "repo", "repos", "world"]

TOKEN2 = "apify_api_" + "Rn3vBc8Hs1" * 3 + "Yt52e9"


@dataclass
class ScriptedApify(FakeApify):
    on_list: Any = None
    missing_tool: bool = False
    call_text: str | None = None

    def _result(self, method: str | None, params: dict[str, Any]) -> dict[str, Any]:
        if method == "tools/list" and self.on_list is not None:
            self.on_list()
        result = super()._result(method, params)
        if method == "tools/list" and self.missing_tool:
            result = {**result, "tools": [t for t in result["tools"] if t["name"] != "call-actor"]}
        if method == "tools/call" and self.call_text is not None:
            result = {"content": [{"type": "text", "text": self.call_text}], "isError": False}
        return result

    def lists(self) -> int:
        return self.rpc_methods().count("tools/list")


def _service(repo, account, *, token=TOKEN, signer=None, intent_check=None):
    from src.wallet.service import WalletService

    merchant = AccessMerchant(
        asset=BASE.usdc, network=BASE.caip2, chain_id=BASE.chain_id, access_body=_purchase_body(token)
    )
    return WalletService(
        repo=repo,
        http_client_factory=merchant.client,
        chain=FakeChain(chain_id_value=BASE.chain_id),
        signer=signer or CountingSigner(account),
        manifest_fetcher=lambda origin: None,
        intent_check=intent_check or (lambda *a, **k: None),
        spending_enabled=lambda: True,
        turn_reader=lambda session_id: None,
    )


def _run(coro):
    return asyncio.run(asyncio.wait_for(coro, 60))


def _buy(service, req=None, *, fake=None, caller=None):
    from src.wallet.access import buy_access

    inner = httpx2.ASGITransport(app=fake or ScriptedApify(token=TOKEN))
    return _run(buy_access(caller or _caller(), req or _request(), service=service, inner=inner))


def _finance():
    return _caller(agent_id=None, user_id="fin", funding=None, human=True)


def _reprovision(access_id, fake=None):
    from src.wallet.access import reprovision

    inner = httpx2.ASGITransport(app=fake or ScriptedApify(token=TOKEN))
    return _run(reprovision(access_id, _finance(), inner=inner))


def _refused(fn) -> Refusal:
    with pytest.raises(WalletRefused) as exc:
        fn()
    return exc.value.code


def _sql(engine, statement, **params):
    with engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _vault(name):
    from src.repositories import system_secrets_repo

    return system_secrets_repo().get(name)


def _source_enabled(access_repo, access_id):
    from src.repositories import mcp_sources_repo

    return mcp_sources_repo().get(access_repo.get_access(access_id)["mcp_source_id"])["enabled"]


def _statuses(access_repo, access_id):
    return [c["status"] for c in access_repo.credentials(access_id)]


def _notices(repo, kind):
    return [n for n in repo.list_notices(limit=200) if n["kind"] == kind]


def _failed_first(repo, access_repo, account, signer=None, amount="1"):
    signer = signer or CountingSigner(account)
    service = _service(repo, account, signer=signer)
    view, created = _buy(service, _request(amount=amount), fake=ScriptedApify(token=TOKEN, missing_tool=True))
    assert created and view.status == "provisioning_failed"
    return view, service, signer


def _gate(monkeypatch, *names):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    before = threading.Barrier(len(names), timeout=30)
    after = threading.Barrier(len(names), timeout=30)
    for name in set(names):
        original = getattr(WalletAccessPgRepository, name)

        def gated(self, *args, _original=original, **kwargs):
            before.wait()
            try:
                return _original(self, *args, **kwargs)
            finally:
                after.wait()

        monkeypatch.setattr(WalletAccessPgRepository, name, gated)


def test_renewal_activates_new_generation_after_validation(repo, access_repo, world, account):
    first, _ = _buy(_service(repo, account), _request(sharing=["everyone"]))
    seen: dict = {}

    def during_validation():
        creds = access_repo.credentials(first.access_id)
        seen["statuses"] = [c["status"] for c in creds]
        seen["active"] = access_repo.active_credential(first.access_id)["generation"]
        seen["enabled"] = _source_enabled(access_repo, first.access_id)

    renewed, created = _buy(
        _service(repo, account, token=TOKEN2),
        _request(renew=first.access_id, amount="2"),
        fake=ScriptedApify(token=TOKEN2, on_list=during_validation),
    )
    assert seen == {"statuses": ["active", "pending"], "active": 1, "enabled": True}
    assert created and renewed.access_id == first.access_id and renewed.status == "active"
    assert renewed.purchase_id != first.purchase_id and renewed.sharing.everyone is True
    gen1, gen2 = access_repo.credentials(first.access_id)
    assert (gen1["status"], gen2["status"], gen2["generation"]) == ("superseded", "active", 2)
    assert gen1["scrub_until"] is not None
    assert access_repo.get_access(first.access_id)["expires_at"] == gen2["expires_at"]
    from src.repositories.wallet_access_pg import credential_secret_name

    assert _vault(credential_secret_name(gen1["id"])) == TOKEN
    assert _vault(credential_secret_name(gen2["id"])) == TOKEN2
    assert _source_enabled(access_repo, first.access_id) is True


def test_failed_renewal_keeps_previous_active(repo, access_repo, world, account):
    service = _service(repo, account)
    first, _ = _buy(service)
    renewed, created = _buy(
        service, _request(renew=first.access_id, amount="2"), fake=ScriptedApify(token=TOKEN, missing_tool=True)
    )
    assert created and renewed.status == "active"
    gen1, gen2 = access_repo.credentials(first.access_id)
    assert (gen1["status"], gen2["status"], gen2["failure_reason"]) == ("active", "failed", "validation_failed")
    assert access_repo.active_credential(first.access_id)["id"] == gen1["id"]
    assert _source_enabled(access_repo, first.access_id) is True
    assert len(_notices(repo, "access.provisioning_failed")) == 1
    _, created = _buy(service, _request(renew=first.access_id, amount="3"))
    assert created and _statuses(access_repo, first.access_id) == ["superseded", "failed", "active"]


def test_reprovision_recovers_failed_generation(repo, access_repo, world, account):
    from src.repositories.wallet_access_pg import recovery_secret_name

    view, _, signer = _failed_first(repo, access_repo, account)
    cred = access_repo.credentials(view.access_id)[0]
    assert cred["failure_reason"] == "validation_failed" and cred["recovery_status"] == 201
    fixed = _reprovision(view.access_id)
    assert fixed.status == "active" and fixed.access_id == view.access_id and fixed.is_manager is False
    current = access_repo.credential(cred["id"])
    assert current["status"] == "active" and current["projection_done"] is True
    assert current["recovery_status"] is None and _vault(recovery_secret_name(cred["id"])) is None
    assert _source_enabled(access_repo, view.access_id) is True
    assert signer.calls == 1


def test_failed_reprovision_is_reported_as_failed(repo, access_repo, world, account):
    from src.wallet.access import ReprovisionFailed

    view, _, signer = _failed_first(repo, access_repo, account)
    with pytest.raises(ReprovisionFailed) as exc:
        _reprovision(view.access_id, ScriptedApify(token=TOKEN, missing_tool=True))
    assert exc.value.reason == "validation_failed"
    cred = access_repo.credentials(view.access_id)[0]
    assert (cred["status"], cred["failure_reason"]) == ("failed", "validation_failed")
    assert signer.calls == 1


def test_failed_renewal_reprovision_is_not_reported_active(repo, access_repo, world, account):
    from src.wallet.access import ReprovisionFailed

    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer)
    first, _ = _buy(service, _request())
    renewal, _ = _buy(
        service, _request(renew=first.access_id, amount="2"), fake=ScriptedApify(token=TOKEN, missing_tool=True)
    )
    assert renewal.status == "active"
    with pytest.raises(ReprovisionFailed):
        _reprovision(first.access_id, ScriptedApify(token=TOKEN, missing_tool=True))
    gen1, gen2 = access_repo.credentials(first.access_id)
    assert (gen1["status"], gen2["status"]) == ("active", "failed")


def test_reprovision_allowed_while_wallet_halted(repo, access_repo, world, account):
    view, _, signer = _failed_first(repo, access_repo, account)
    _sql(repo._engine, "UPDATE wallets SET scan_halted_reason = 'test', status = 'frozen'")
    assert _reprovision(view.access_id).status == "active"
    assert signer.calls == 1


def test_reprovision_and_renewal_overlap_one_wins(repo, access_repo, world, account, monkeypatch):
    signer = CountingSigner(account)
    view, service, _ = _failed_first(repo, access_repo, account, signer)
    _gate(monkeypatch, "claim_operation", "open_operation")
    results = _threads(
        lambda: _reprovision(view.access_id),
        lambda: _buy(service, _request(renew=view.access_id, amount="2")),
    )
    refused = [r for r in results if isinstance(r, WalletRefused)]
    assert len(refused) == 1, results
    assert refused[0].code is Refusal.renewal_in_flight
    creds = access_repo.credentials(view.access_id)
    assert [c["status"] for c in creds].count("active") == 1
    assert "pending" not in [c["status"] for c in creds]
    if isinstance(results[0], WalletRefused):
        assert [c["status"] for c in creds] == ["failed", "active"] and signer.calls == 2
    else:
        assert [c["status"] for c in creds] == ["active"] and signer.calls == 1
    assert access_repo.get_access(view.access_id)["status"] == "active"


def test_duplicate_reprovision_completes_once(repo, access_repo, world, account, monkeypatch):
    view, _, signer = _failed_first(repo, access_repo, account)
    fake = ScriptedApify(token=TOKEN)
    _gate(monkeypatch, "claim_operation", "claim_operation")
    results = _threads(lambda: _reprovision(view.access_id, fake), lambda: _reprovision(view.access_id, fake))
    refused = [r for r in results if isinstance(r, WalletRefused)]
    done = [r for r in results if not isinstance(r, BaseException)]
    assert len(refused) == 1 and refused[0].code is Refusal.renewal_in_flight, results
    assert len(done) == 1 and done[0].status == "active"
    assert fake.lists() == 1 and signer.calls == 1
    assert _statuses(access_repo, view.access_id) == ["active"]


def test_late_reprovision_of_old_generation_cannot_supersede(repo, access_repo, world, account):
    view, service, signer = _failed_first(repo, access_repo, account)
    renewed, _ = _buy(service, _request(renew=view.access_id, amount="2"))
    assert renewed.status == "active"
    fake = ScriptedApify(token=TOKEN)
    assert _refused(lambda: _reprovision(view.access_id, fake)) is Refusal.nothing_to_reprovision
    gen1, gen2 = access_repo.credentials(view.access_id)
    assert (gen1["status"], gen1["failure_reason"], gen2["status"]) == ("failed", "validation_failed", "active")
    assert fake.lists() == 0 and signer.calls == 2


def test_reprovision_racing_completed_renewal_restores_failure(repo, access_repo, world, account, monkeypatch):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    view, service, _ = _failed_first(repo, access_repo, account)
    original = WalletAccessPgRepository.claim_operation
    raced: dict = {}

    def renew_first(self, credential_id, *, from_statuses, audit=None):
        if not raced:
            worker = threading.Thread(
                target=lambda: raced.update(result=_buy(service, _request(renew=view.access_id, amount="2")))
            )
            worker.start()
            worker.join(60)
        return original(self, credential_id, from_statuses=from_statuses, audit=audit)

    monkeypatch.setattr(WalletAccessPgRepository, "claim_operation", renew_first)
    fake = ScriptedApify(token=TOKEN)
    assert _refused(lambda: _reprovision(view.access_id, fake)) is Refusal.nothing_to_reprovision
    assert raced["result"][0].status == "active"
    gen1, gen2 = access_repo.credentials(view.access_id)
    assert (gen1["status"], gen1["failure_reason"], gen2["status"]) == ("failed", "validation_failed", "active")
    assert fake.lists() == 0
    monkeypatch.setattr(WalletAccessPgRepository, "claim_operation", original)
    third, created = _buy(service, _request(renew=view.access_id, amount="3"))
    assert created and third.status == "active"


def test_stale_generation_completion_frees_the_slot(repo, access_repo, world, account):
    from src.repositories.wallet_access_pg import credential_secret_name, recovery_secret_name
    from src.wallet.access_provision import provision, resume

    view, service, _ = _failed_first(repo, access_repo, account)
    _buy(service, _request(renew=view.access_id, amount="2"))
    gen1 = access_repo.credentials(view.access_id)[0]
    token = access_repo.claim_operation(gen1["id"], from_statuses={"failed"})
    inner = httpx2.ASGITransport(app=ScriptedApify(token=TOKEN))
    assert _run(provision(gen1["id"], token, inner=inner)).status == "lost_race"
    assert _statuses(access_repo, view.access_id) == ["failed", "active"]
    assert access_repo.credential(gen1["id"])["failure_reason"] == "operation_lost"
    assert _vault(recovery_secret_name(gen1["id"])) is not None
    assert _vault(credential_secret_name(gen1["id"])) == TOKEN
    again = ScriptedApify(token=TOKEN)
    assert _run(resume(gen1["id"], inner=httpx2.ASGITransport(app=again))).status == "failed"
    assert again.lists() == 0
    assert access_repo.get_access(view.access_id)["status"] == "active"
    _, created = _buy(service, _request(renew=view.access_id, amount="3"))
    assert created and _statuses(access_repo, view.access_id) == ["failed", "superseded", "active"]


def test_reprovision_without_recovery_copy_refused(repo, access_repo, world, account):
    from src.repositories.wallet_access_pg import recovery_secret_name

    view, _, _ = _failed_first(repo, access_repo, account)
    cred = access_repo.credentials(view.access_id)[0]
    fake = ScriptedApify(token=TOKEN)
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET recovery_expires_at = :t WHERE id = :id",
        t=datetime.now(UTC) - timedelta(seconds=1),
        id=cred["id"],
    )
    assert _refused(lambda: _reprovision(view.access_id, fake)) is Refusal.nothing_to_reprovision
    _sql(access_repo._engine, "DELETE FROM system_secrets WHERE name = :n", n=recovery_secret_name(cred["id"]))
    _sql(
        access_repo._engine,
        "UPDATE access_credentials SET recovery_status = NULL, recovery_expires_at = NULL WHERE id = :id",
        id=cred["id"],
    )
    assert _refused(lambda: _reprovision(view.access_id, fake)) is Refusal.nothing_to_reprovision
    current = access_repo.credential(cred["id"])
    assert (current["status"], current["failure_reason"]) == ("failed", "validation_failed")
    assert access_repo.get_access(view.access_id)["status"] == "provisioning_failed"
    assert _refused(lambda: _reprovision("missing", fake)) is Refusal.access_not_found
    assert fake.lists() == 0


def test_reprovision_refuses_unpaid_failure(repo, access_repo, world, account):
    from src.wallet.refusals import WalletRefused as Refused

    def reject(*args, **kwargs):
        raise Refused(Refusal.intent_rejected)

    signer = CountingSigner(account)
    service = _service(repo, account, signer=signer, intent_check=reject)
    assert _refused(lambda: _buy(service)) is Refusal.intent_rejected
    access_id = access_repo.list_accesses()[0]["id"]
    assert access_repo.get_access(access_id)["status"] == "failed"
    fake = ScriptedApify(token=TOKEN)
    assert _refused(lambda: _reprovision(access_id, fake)) is Refusal.nothing_to_reprovision
    assert access_repo.credentials(access_id)[0]["failure_reason"] == "purchase_refused"
    assert fake.lists() == 0 and signer.calls == 0


def test_reprovision_of_active_or_revoked_access_refused(repo, access_repo, world, account):
    from src.wallet.access_policy import finance_revoke

    view, _ = _buy(_service(repo, account))
    assert _refused(lambda: _reprovision(view.access_id)) is Refusal.nothing_to_reprovision
    failed, _, _ = _failed_first(repo, access_repo, account, amount="2")
    assert finance_revoke(failed.access_id, "fin", "test")
    assert _refused(lambda: _reprovision(failed.access_id)) is Refusal.access_revoked


def test_revoke_during_reprovision_validation_prevents_activation(repo, access_repo, world, account):
    from src.wallet.access_policy import finance_revoke

    view, _, _ = _failed_first(repo, access_repo, account)
    fake = ScriptedApify(token=TOKEN, on_list=lambda: finance_revoke(view.access_id, "fin", "test"))
    assert _refused(lambda: _reprovision(view.access_id, fake)) is Refusal.access_revoked
    assert "active" not in _statuses(access_repo, view.access_id)
    assert access_repo.get_access(view.access_id)["projection_enabled"] is False
    assert _source_enabled(access_repo, view.access_id) is False


def test_failure_after_activation_cannot_demote(repo, access_repo, world, account, monkeypatch):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.wallet.access_provision import provision

    service = _service(repo, account)
    first, _ = _buy(service)
    original = WalletAccessPgRepository.open_operation
    held: dict = {}

    def remember(self, **kwargs):
        cred, created = original(self, **kwargs)
        held.update(id=cred["id"], token=cred.get("operation_token"))
        return cred, created

    monkeypatch.setattr(WalletAccessPgRepository, "open_operation", remember)
    renewed, _ = _buy(service, _request(renew=first.access_id, amount="2"))
    assert renewed.status == "active"
    assert access_repo.fail_credential(held["id"], held["token"], "validation_failed") is False
    inner = httpx2.ASGITransport(app=ScriptedApify(token=TOKEN))
    assert _run(provision(held["id"], held["token"], inner=inner)).status == "waiting"
    assert access_repo.credential(held["id"])["status"] == "active"
    assert _statuses(access_repo, first.access_id) == ["superseded", "active"]
    assert _refused(lambda: _reprovision(first.access_id)) is Refusal.nothing_to_reprovision
    assert access_repo.get_access(first.access_id)["status"] == "active"


def test_superseded_token_still_scrubbed_within_scrub_window(repo, access_repo, world, account, monkeypatch):
    from src.repositories.wallet_access_pg import credential_secret_name
    from src.wallet.access_executor import execute

    monkeypatch.setattr("src.wallet.access_policy._user_active", lambda user_id: True)

    first, _ = _buy(_service(repo, account))
    _buy(
        _service(repo, account, token=TOKEN2),
        _request(renew=first.access_id, amount="2"),
        fake=ScriptedApify(token=TOKEN2),
    )
    gen1, gen2 = access_repo.credentials(first.access_id)
    assert set(access_repo.scrub_set(first.access_id, datetime.now(UTC))) == {
        credential_secret_name(gen1["id"]),
        credential_secret_name(gen2["id"]),
    }
    fake = ScriptedApify(token=TOKEN2, call_text=f"old {TOKEN} new {TOKEN2}")
    result = _run(
        execute(
            "apify_search_actors",
            {"keywords": "web scraper", "limit": 3},
            _caller(),
            inner=httpx2.ASGITransport(app=fake),
        )
    )
    assert result.ok, result
    dumped = json.dumps({"text": result.text, "data": result.data}, default=str)
    assert TOKEN not in dumped and TOKEN2 not in dumped
    bearers = {r["headers"].get("authorization") for r in fake.requests if r["rpc_method"] == "tools/call"}
    assert bearers == {f"Bearer {TOKEN2}"}
    later = gen1["scrub_until"] + timedelta(seconds=1)
    assert access_repo.scrub_set(first.access_id, later) == [credential_secret_name(gen2["id"])]
    assert _vault(credential_secret_name(gen1["id"])) == TOKEN
