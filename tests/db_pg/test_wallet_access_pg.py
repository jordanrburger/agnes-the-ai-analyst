from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
LIFETIME = timedelta(days=14)
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"


@pytest.fixture
def repo(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories._pg_engine", lambda: pg_engine)

    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    return WalletAccessPgRepository(pg_engine)


def _open(
    repo, key="k1", *, fingerprint="f1", renew=None, user="u1", agent="a1", lease_s=120, groups=(), everyone=False
):
    return repo.open_operation(
        adapter="apify",
        buying_agent_id=agent,
        manager_user_id=user,
        idempotency_key=key,
        fingerprint=fingerprint,
        amount_atomic=1_000_000,
        share_everyone=everyone,
        group_ids=list(groups),
        renew_access_id=renew,
        lease_s=lease_s,
        lifetime=LIFETIME,
    )


def _expire_lease(repo, credential_id):
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE access_credentials SET operation_expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(seconds=1), "id": credential_id},
        )


def _activate(repo, cred, expires_in=timedelta(days=10)):
    assert repo.store_credential(cred["id"], cred["operation_token"], f"tok-{cred['id']}")
    assert repo.activate_credential(cred["id"], cred["operation_token"], datetime.now(UTC) + expires_in, 900_000)


def _vault(repo, name):
    from app.secrets_vault import decrypt_optional

    with repo._engine.connect() as conn:
        row = conn.execute(sa.text("SELECT secret_value_enc FROM system_secrets WHERE name = :n"), {"n": name}).first()
    return None if row is None else decrypt_optional(row[0], context="t", hint="t")


def test_open_operation_creates_access_and_pending_generation(repo):
    cred, created = _open(repo, groups=["g1"])
    assert created is True
    assert cred["status"] == "pending" and cred["generation"] == 1
    assert cred["operation_token"] and cred["operation_expires_at"] > datetime.now(UTC)
    assert cred["cleanup_after"] > datetime.now(UTC) + LIFETIME
    access = repo.get_access(cred["access_id"])
    assert access["status"] == "provisioning"
    assert access["group_ids"] == ["g1"]
    assert access["buying_agent_id"] == "a1" and access["manager_user_id"] == "u1"


def test_open_operation_same_key_returns_existing(repo):
    first, _ = _open(repo)
    again, created = _open(repo)
    assert created is False
    assert again["id"] == first["id"]
    assert repo.credential_by_key("u1", "k1")["id"] == first["id"]


def test_open_operation_conflicting_fingerprint(repo):
    from src.repositories.wallet_access_pg import OperationConflict

    _open(repo)
    with pytest.raises(OperationConflict):
        _open(repo, fingerprint="other")


def test_second_renewal_hits_pending_slot_before_any_purchase(repo):
    from src.repositories.wallet_access_pg import RenewalInFlight

    cred, _ = _open(repo)
    _activate(repo, cred)
    renewal, _ = _open(repo, "k2", renew=cred["access_id"])
    assert renewal["generation"] == 2 and renewal["status"] == "pending"
    with pytest.raises(RenewalInFlight):
        _open(repo, "k3", renew=cred["access_id"])


def test_activate_requires_current_token_and_newer_generation(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    gen2, _ = _open(repo, "k2", renew=cred["access_id"])
    _activate(repo, gen2)
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE access_credentials SET status = 'pending', operation_token = 'late' WHERE id = :id"),
            {"id": cred["id"]},
        )
    assert not repo.activate_credential(cred["id"], "late", datetime.now(UTC) + timedelta(days=3), None)
    assert repo.active_credential(cred["access_id"])["id"] == gen2["id"]
    assert not repo.activate_credential(gen2["id"], "wrong", datetime.now(UTC) + timedelta(days=3), None)


def test_duplicate_completion_loses(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    assert not repo.activate_credential(
        cred["id"], cred["operation_token"], datetime.now(UTC) + timedelta(days=3), None
    )


def test_activate_refused_after_revoke(repo):
    cred, _ = _open(repo)
    assert repo.store_credential(cred["id"], cred["operation_token"], "tok")
    assert repo.revoke(cred["access_id"], "fin", "policy")
    assert not repo.activate_credential(
        cred["id"], cred["operation_token"], datetime.now(UTC) + timedelta(days=3), None
    )
    assert repo.get_access(cred["access_id"])["status"] == "revoked"


def test_fail_after_activation_is_refused(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    assert not repo.fail_credential(cred["id"], cred["operation_token"], "validation_failed")
    assert repo.credential(cred["id"])["status"] == "active"


def test_fail_marks_access_failed_without_active_generation(repo):
    cred, _ = _open(repo)
    assert repo.fail_credential(cred["id"], cred["operation_token"], "extraction_failed")
    assert repo.credential(cred["id"])["failure_reason"] == "extraction_failed"
    assert repo.get_access(cred["access_id"])["status"] == "provisioning_failed"


def test_reprovision_claim_respects_pending_slot(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    gen2, _ = _open(repo, "k2", renew=cred["access_id"])
    assert repo.fail_credential(gen2["id"], gen2["operation_token"], "extraction_failed")
    assert repo.get_access(cred["access_id"])["status"] == "active"
    gen3, _ = _open(repo, "k3", renew=cred["access_id"])
    assert repo.claim_operation(gen2["id"], from_statuses={"failed"}) is None
    assert repo.fail_credential(gen3["id"], gen3["operation_token"], "abandoned")
    token = repo.claim_operation(gen2["id"], from_statuses={"failed"})
    assert token and token != gen2["operation_token"]
    row = repo.credential(gen2["id"])
    assert row["status"] == "pending" and row["failure_reason"] is None


def test_claim_never_steals_live_lease(repo):
    cred, _ = _open(repo)
    assert repo.claim_operation(cred["id"], from_statuses={"pending"}) is None
    _expire_lease(repo, cred["id"])
    token = repo.claim_operation(cred["id"], from_statuses={"pending"})
    assert token and token != cred["operation_token"]
    assert repo.claim_operation(cred["id"], from_statuses={"pending"}) is None


def test_claim_refused_on_revoked_access(repo):
    cred, _ = _open(repo)
    _expire_lease(repo, cred["id"])
    repo.revoke(cred["access_id"], "fin", "policy")
    assert repo.claim_operation(cred["id"], from_statuses={"pending"}) is None


def test_renew_lease_requires_current_token(repo):
    cred, _ = _open(repo, lease_s=5)
    assert repo.renew_lease(cred["id"], cred["operation_token"], 300)
    assert repo.credential(cred["id"])["operation_expires_at"] > datetime.now(UTC) + timedelta(seconds=200)
    assert not repo.renew_lease(cred["id"], "stale", 300)
    _expire_lease(repo, cred["id"])
    assert not repo.renew_lease(cred["id"], cred["operation_token"], 300)


def test_mcp_source_id_assigned_at_open(repo):
    cred, _ = _open(repo)
    access = repo.get_access(cred["access_id"])
    assert access["mcp_source_id"] == f"purchased-{cred['access_id']}"
    assert repo.access_for_source(access["mcp_source_id"])["id"] == access["id"]
    assert repo.purchased_source_ids() == frozenset({access["mcp_source_id"]})
    assert repo.is_source_purchased(access["mcp_source_id"]) is True
    assert repo.is_source_purchased("ordinary-src") is False


def test_competing_2xx_captures_first_wins(repo):
    cred, _ = _open(repo)
    barrier = threading.Barrier(2)
    results: dict[str, bool] = {}

    def capture(body: bytes) -> None:
        barrier.wait()
        results[body.decode()] = repo.store_recovery(cred["id"], cred["operation_token"], 200, body)

    threads = [threading.Thread(target=capture, args=(b,)) for b in (b"first", b"second")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results.values()) == [False, True]
    winner = next(k for k, v in results.items() if v)
    kept = json.loads(_vault(repo, f"wallet_access/recovery/{cred['id']}"))
    assert kept["status"] == 200
    import base64

    assert base64.b64decode(kept["body_b64"]).decode() == winner
    assert repo.credential(cred["id"])["recovery_status"] == 200


def test_recovery_2xx_replaces_kept_error(repo):
    cred, _ = _open(repo)
    assert repo.store_recovery(cred["id"], cred["operation_token"], 502, b"err")
    assert not repo.store_recovery(cred["id"], cred["operation_token"], 500, b"err2")
    assert repo.store_recovery(cred["id"], cred["operation_token"], 200, b"ok")
    assert not repo.store_recovery(cred["id"], cred["operation_token"], 200, b"ok2")
    assert repo.credential(cred["id"])["recovery_expires_at"] > datetime.now(UTC)
    _activate(repo, cred)
    assert repo.clear_recovery(cred["id"])
    assert _vault(repo, f"wallet_access/recovery/{cred['id']}") is None
    assert repo.credential(cred["id"])["recovery_status"] is None


def test_delayed_stale_writer_cannot_overwrite(repo):
    cred, _ = _open(repo)
    _expire_lease(repo, cred["id"])
    token = repo.claim_operation(cred["id"], from_statuses={"pending"})
    assert repo.store_recovery(cred["id"], token, 200, b"current")
    from src.repositories.wallet_access_pg import OperationLost

    with pytest.raises(OperationLost):
        repo.store_recovery(cred["id"], cred["operation_token"], 200, b"stale")
    assert not repo.store_credential(cred["id"], cred["operation_token"], "tok-stale")
    assert json.loads(_vault(repo, f"wallet_access/recovery/{cred['id']}"))["body_b64"] == "Y3VycmVudA=="
    assert _vault(repo, f"wallet_access/credential/{cred['id']}") is None


def test_store_credential_is_immutable(repo):
    cred, _ = _open(repo)
    assert repo.store_credential(cred["id"], cred["operation_token"], "tok-1")
    assert not repo.store_credential(cred["id"], cred["operation_token"], "tok-2")
    assert _vault(repo, f"wallet_access/credential/{cred['id']}") == "tok-1"
    assert repo.credential(cred["id"])["credential_stored"] is True


def _final_set(repo, access_id):
    access = repo.get_access(access_id)
    return access["share_everyone"], frozenset(access["group_ids"]), access["sharing_locked_by"]


def _race_once(repo, key):
    cred, _ = _open(repo, key, groups=["g1", "g2"])
    access_id = cred["access_id"]
    barrier = threading.Barrier(2)
    out = {}

    def finance():
        barrier.wait()
        out["finance"] = repo.apply_sharing(
            access_id,
            spec_everyone=False,
            spec_group_ids=["g1"],
            by="fin",
            actor="finance",
            lock=True,
            reach_group_ids=None,
        )

    def agent():
        barrier.wait()
        out["agent"] = repo.apply_sharing(
            access_id,
            spec_everyone=True,
            spec_group_ids=["g1", "g2", "g3"],
            by="a1",
            actor="manager",
            lock=False,
            reach_group_ids=frozenset({"g1", "g2", "g3"}),
        )

    threads = [threading.Thread(target=finance), threading.Thread(target=agent)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return access_id, out


def test_finance_narrow_lock_races_agent_widen(repo):
    for i in range(5):
        access_id, out = _race_once(repo, f"race-{i}")
        assert out["finance"].ok
        everyone, groups, locked_by = _final_set(repo, access_id)
        assert locked_by == "fin"
        assert everyone is False and groups <= {"g1"}


def test_manager_may_narrow_while_locked(repo):
    cred, _ = _open(repo, groups=["g1", "g2"])
    access_id = cred["access_id"]
    assert repo.apply_sharing(
        access_id,
        spec_everyone=False,
        spec_group_ids=["g1", "g2"],
        by="fin",
        actor="finance",
        lock=True,
        reach_group_ids=None,
    ).ok
    widen = repo.apply_sharing(
        access_id,
        spec_everyone=False,
        spec_group_ids=["g1", "g2", "g3"],
        by="a1",
        actor="manager",
        lock=False,
        reach_group_ids=frozenset({"g1", "g2", "g3"}),
    )
    assert not widen.ok and widen.refusal == "sharing_locked"
    narrow = repo.apply_sharing(
        access_id,
        spec_everyone=False,
        spec_group_ids=["g2"],
        by="a1",
        actor="manager",
        lock=False,
        reach_group_ids=frozenset({"g1", "g2"}),
    )
    assert narrow.ok and narrow.group_ids == frozenset({"g2"}) and narrow.locked
    assert repo.unlock_sharing(access_id)
    assert repo.get_access(access_id)["sharing_locked_by"] is None


def test_manager_group_outside_reach_refused(repo):
    cred, _ = _open(repo)
    result = repo.apply_sharing(
        cred["access_id"],
        spec_everyone=False,
        spec_group_ids=["g9"],
        by="a1",
        actor="manager",
        lock=False,
        reach_group_ids=frozenset({"g1"}),
    )
    assert not result.ok and result.refusal == "sharing_beyond_reach"


def test_finance_cannot_widen(repo):
    cred, _ = _open(repo, groups=["g1"])
    result = repo.apply_sharing(
        cred["access_id"],
        spec_everyone=False,
        spec_group_ids=["g1", "g2"],
        by="fin",
        actor="finance",
        lock=False,
        reach_group_ids=None,
    )
    assert not result.ok and result.refusal == "finance_can_only_narrow"
    result = repo.apply_sharing(
        cred["access_id"],
        spec_everyone=True,
        spec_group_ids=[],
        by="fin",
        actor="finance",
        lock=False,
        reach_group_ids=None,
    )
    assert not result.ok and result.refusal == "finance_can_only_narrow"


def test_narrowing_from_everyone_to_groups(repo):
    cred, _ = _open(repo, everyone=True)
    result = repo.apply_sharing(
        cred["access_id"],
        spec_everyone=False,
        spec_group_ids=["g5"],
        by="fin",
        actor="finance",
        lock=True,
        reach_group_ids=None,
    )
    assert result.ok
    assert _final_set(repo, cred["access_id"]) == (False, frozenset({"g5"}), "fin")


def test_adding_groups_while_keeping_everyone_is_widening(repo):
    cred, _ = _open(repo, everyone=True)
    access_id = cred["access_id"]
    assert repo.apply_sharing(
        access_id,
        spec_everyone=True,
        spec_group_ids=[],
        by="fin",
        actor="finance",
        lock=True,
        reach_group_ids=None,
    ).ok
    locked = repo.apply_sharing(
        access_id,
        spec_everyone=True,
        spec_group_ids=["g3"],
        by="a1",
        actor="manager",
        lock=False,
        reach_group_ids=frozenset({"g3"}),
    )
    assert not locked.ok and locked.refusal == "sharing_locked"
    finance = repo.apply_sharing(
        access_id,
        spec_everyone=True,
        spec_group_ids=["g3"],
        by="fin",
        actor="finance",
        lock=True,
        reach_group_ids=None,
    )
    assert not finance.ok and finance.refusal == "finance_can_only_narrow"
    assert _final_set(repo, access_id) == (True, frozenset(), "fin")


def test_revoke_is_sticky(repo):
    from src.repositories.wallet_access_pg import AccessRevokedError

    cred, _ = _open(repo)
    _activate(repo, cred)
    access_id = cred["access_id"]
    with repo.access_lock(access_id) as conn:
        assert repo.projection_state(access_id, conn=conn) is True
    assert repo.revoke(access_id, "fin", "policy")
    assert not repo.revoke(access_id, "fin2", "other")
    access = repo.get_access(access_id)
    assert access["revoked_by"] == "fin" and access["revoked_reason"] == "policy"
    with repo.access_lock(access_id) as conn:
        assert repo.projection_state(access_id, conn=conn) is False
    result = repo.apply_sharing(
        access_id,
        spec_everyone=False,
        spec_group_ids=[],
        by="a1",
        actor="manager",
        lock=False,
        reach_group_ids=frozenset(),
    )
    assert not result.ok and result.refusal == "access_revoked"
    with pytest.raises(AccessRevokedError):
        _open(repo, "k9", renew=access_id)


def test_projection_enabled_written_under_lock(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    with repo.access_lock(cred["access_id"]) as conn:
        repo.set_projection_enabled(cred["access_id"], True, conn=conn)
    assert repo.get_access(cred["access_id"])["projection_enabled"] is True
    assert [c["id"] for c in repo.projection_pending()] == [cred["id"]]
    repo.mark_projection_done(cred["id"])
    assert repo.projection_pending() == []


def test_usage_finish_conditional_and_stale_unknown(repo):
    fields = {
        "access_id": "acc",
        "credential_id": "c",
        "purchase_id": "p",
        "mcp_source_id": "purchased-acc",
        "tool": "apify_search_actors",
        "caller_user_id": "u1",
        "agent_id": "a1",
        "funding_user_id": "u1",
        "session_id": "s",
        "turn_id": None,
        "credential_kind": "agent_session",
        "reported_transport": None,
        "authorization_basis": {"kind": "owner", "group_ids": []},
    }
    first = repo.start_usage(**fields)
    now = datetime.now(UTC)
    assert repo.finish_usage(first, "ok", None, now)
    assert not repo.finish_usage(first, "timeout", "late", now)
    stale = repo.start_usage(**fields)
    denied = repo.record_denied(**fields, error_code="sharing_beyond_reach")
    assert repo.mark_stale_usage_unknown(datetime.now(UTC) + timedelta(seconds=1)) == 1
    rows = {r["key"]: r for r in repo.usage_summary(group_by="user")}
    assert rows["u1"]["ok"] == 1 and rows["u1"]["unknown"] == 1 and rows["u1"]["denied"] == 1
    assert stale and denied


def test_usage_summary_group_overlap(repo):
    base = {
        "access_id": "acc",
        "credential_id": "c",
        "purchase_id": "p",
        "mcp_source_id": "purchased-acc",
        "tool": "apify_call_actor",
        "agent_id": "a1",
        "funding_user_id": "u1",
        "session_id": None,
        "turn_id": None,
        "credential_kind": "person_session",
        "reported_transport": "web",
    }
    one = repo.start_usage(
        **base, caller_user_id="u2", authorization_basis={"kind": "groups", "group_ids": ["g1", "g2"]}
    )
    two = repo.start_usage(**base, caller_user_id="u3", authorization_basis={"kind": "groups", "group_ids": ["g2"]})
    repo.finish_usage(one, "ok", None, datetime.now(UTC))
    repo.finish_usage(two, "upstream_error", "upstream_error", datetime.now(UTC))
    rows = {r["key"]: r for r in repo.usage_summary(access_id="acc", group_by="group")}
    assert rows["g1"]["ok"] == 1 and rows["g1"]["total"] == 1
    assert rows["g2"]["ok"] == 1 and rows["g2"]["upstream_error"] == 1 and rows["g2"]["total"] == 2
    by_tool = repo.usage_summary(group_by="tool", since=datetime.now(UTC) + timedelta(hours=1))
    assert by_tool == []


def test_record_balance_unknown_keeps_last_value(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    observed = datetime.now(UTC)
    repo.record_balance(cred["id"], 400_000, observed)
    repo.record_balance(cred["id"], None, observed + timedelta(minutes=5))
    row = repo.credential(cred["id"])
    assert row["balance_atomic"] == 400_000 and row["balance_status"] == "unknown"
    assert row["balance_observed_at"] == observed + timedelta(minutes=5)


def test_cleanup_due_covers_active_revoked_failed_and_recovery(repo):
    active, _ = _open(repo, "k-active")
    _activate(repo, active)
    revoked, _ = _open(repo, "k-revoked")
    _activate(repo, revoked)
    repo.revoke(revoked["access_id"], "fin", "policy")
    failed, _ = _open(repo, "k-failed")
    repo.fail_credential(failed["id"], failed["operation_token"], "purchase_refused")
    held, _ = _open(repo, "k-recovery")
    repo.store_recovery(held["id"], held["operation_token"], 200, b"body")
    later = datetime.now(UTC) + LIFETIME + timedelta(days=2)
    due = repo.cleanup_due(later)
    credential_ids = {d["credential_id"] for d in due if d["kind"] == "credential"}
    assert {active["id"], revoked["id"], failed["id"]} <= credential_ids
    recovery = [d for d in due if d["kind"] == "recovery"]
    assert [d["name"] for d in recovery] == [f"wallet_access/recovery/{held['id']}"]
    assert repo.cleanup_due(datetime.now(UTC)) == []
    assert repo.mark_credential_cleaned(active["id"])
    assert not repo.mark_credential_cleaned(active["id"])
    remaining = {d["credential_id"] for d in repo.cleanup_due(later) if d["kind"] == "credential"}
    assert active["id"] not in remaining and revoked["id"] in remaining


def test_expire_and_reconciler_queries(repo):
    cred, _ = _open(repo)
    _activate(repo, cred, expires_in=timedelta(hours=1))
    now = datetime.now(UTC)
    assert [a["id"] for a in repo.expiring_between(now, now + timedelta(hours=2))] == [cred["access_id"]]
    pending, _ = _open(repo, "k-stale")
    _expire_lease(repo, pending["id"])
    assert [c["id"] for c in repo.stale_operations(datetime.now(UTC))] == [pending["id"]]
    expired = repo.expire_due(now + timedelta(hours=2))
    assert [a["id"] for a in expired] == [cred["access_id"]]
    assert repo.get_access(cred["access_id"])["status"] == "expired"
    assert repo.expire_due(now + timedelta(hours=2)) == []


def test_scrub_set_includes_recent_superseded(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    gen2, _ = _open(repo, "k2", renew=cred["access_id"])
    _activate(repo, gen2)
    gen3, _ = _open(repo, "k3", renew=cred["access_id"])
    names = set(repo.scrub_set(cred["access_id"], datetime.now(UTC)))
    assert names == {f"wallet_access/credential/{c['id']}" for c in (cred, gen2, gen3)}
    later = set(repo.scrub_set(cred["access_id"], datetime.now(UTC) + timedelta(hours=1)))
    assert later == {f"wallet_access/credential/{c['id']}" for c in (gen2, gen3)}
    assert repo.credential(cred["id"])["status"] == "superseded"


def test_list_accesses_filters(repo):
    one, _ = _open(repo, "k1")
    _open(repo, "k2", user="u2")
    assert [a["id"] for a in repo.list_accesses(funding_user_id="u1")] == [one["access_id"]]
    assert len(repo.list_accesses(adapter="apify", statuses={"provisioning"})) == 2
    assert [c["id"] for c in repo.credentials(one["access_id"])] == [one["id"]]


def test_purchase_kind_defaults_to_fetch(repo):
    from src.repositories.wallet_pg import WalletPgRepository

    wallet_repo = WalletPgRepository(repo._engine)
    wallet = wallet_repo.create_wallet(ADDR, "base-sepolia", ASSET)
    mandate = wallet_repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id=None,
        task="t",
        amount_atomic=5_000_000,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, funding_user_id, spent_by_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic)"
                " VALUES ('p1', :w, :m, 'u1', 'u1', 'a1', 'i1', 'GET', 'https://x', 'sha', 1)"
            ),
            {"w": wallet["id"], "m": mandate["id"]},
        )
        row = conn.execute(
            sa.text("SELECT kind, access_credential_id, response_size FROM wallet_purchases WHERE id = 'p1'")
        ).one()
        assert (row.kind, row.access_credential_id, row.response_size) == ("fetch", None, None)
        with pytest.raises(sa.exc.IntegrityError), conn.begin_nested():
            conn.execute(sa.text("UPDATE wallet_purchases SET kind = 'other' WHERE id = 'p1'"))
        with pytest.raises(sa.exc.IntegrityError), conn.begin_nested():
            conn.execute(sa.text("UPDATE wallet_purchases SET kind = 'access' WHERE id = 'p1'"))
        with pytest.raises(sa.exc.IntegrityError), conn.begin_nested():
            conn.execute(sa.text("UPDATE wallet_purchases SET access_credential_id = 'c1' WHERE id = 'p1'"))
        conn.execute(
            sa.text("UPDATE wallet_purchases SET kind = 'access', access_credential_id = 'c1' WHERE id = 'p1'")
        )


def test_registered_pg_only():
    from src.repositories import _REGISTRY, PG

    assert set(_REGISTRY["wallet_access"]) == {PG}


def test_same_key_retry_gets_no_token(repo):
    first, _ = _open(repo)
    again, created = _open(repo)
    assert created is False and "operation_token" not in again
    assert first["operation_token"]


def test_activate_requires_stored_credential(repo):
    cred, _ = _open(repo)
    assert not repo.activate_credential(
        cred["id"], cred["operation_token"], datetime.now(UTC) + timedelta(days=3), None
    )
    assert repo.credential(cred["id"])["status"] == "pending"


def test_clear_recovery_on_pending_credential_is_noop(repo):
    cred, _ = _open(repo)
    assert repo.store_recovery(cred["id"], cred["operation_token"], 200, b"fresh")
    assert not repo.clear_recovery(cred["id"])
    assert _vault(repo, f"wallet_access/recovery/{cred['id']}") is not None
    assert repo.credential(cred["id"])["recovery_status"] == 200
    assert not repo.store_recovery(cred["id"], cred["operation_token"], 502, b"late error")


def test_clear_recovery_on_pending_after_retention(repo):
    cred, _ = _open(repo)
    assert repo.store_recovery(cred["id"], cred["operation_token"], 200, b"old")
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE access_credentials SET recovery_expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(seconds=1), "id": cred["id"]},
        )
    assert repo.clear_recovery(cred["id"])
    assert _vault(repo, f"wallet_access/recovery/{cred['id']}") is None


def _race_same_key_renewal(repo, access_id, key):
    from src.repositories.wallet_access_pg import OperationConflict, RenewalInFlight

    barrier = threading.Barrier(2)
    out: list = []

    def renew():
        barrier.wait()
        try:
            out.append(_open(repo, key, renew=access_id))
        except (RenewalInFlight, OperationConflict) as exc:
            out.append(exc)

    threads = [threading.Thread(target=renew) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_concurrent_same_key_renewal_replays(repo):
    cred, _ = _open(repo)
    _activate(repo, cred)
    for i in range(3):
        out = _race_same_key_renewal(repo, cred["access_id"], f"renew-{i}")
        assert all(isinstance(o, tuple) for o in out), out
        assert sorted(created for _, created in out) == [False, True]
        assert len({row["id"] for row, _ in out}) == 1
        pending = next(row for row, created in out if created)
        assert repo.fail_credential(pending["id"], pending["operation_token"], "abandoned")


def test_renewal_checks_owner(repo):
    from src.repositories.wallet_access_pg import AccessNotFound

    cred, _ = _open(repo)
    _activate(repo, cred)
    with pytest.raises(AccessNotFound):
        _open(repo, "k-other", renew=cred["access_id"], user="u2")
    with pytest.raises(AccessNotFound):
        repo.open_operation(
            adapter="other",
            buying_agent_id="a1",
            manager_user_id="u1",
            idempotency_key="k-adapter",
            fingerprint="f",
            amount_atomic=1,
            share_everyone=False,
            group_ids=[],
            renew_access_id=cred["access_id"],
            lease_s=60,
            lifetime=LIFETIME,
        )


def test_manager_cannot_set_finance_lock(repo):
    cred, _ = _open(repo)
    with pytest.raises(ValueError):
        repo.apply_sharing(
            cred["access_id"],
            spec_everyone=False,
            spec_group_ids=[],
            by="a1",
            actor="manager",
            lock=True,
            reach_group_ids=frozenset(),
        )
    assert repo.get_access(cred["access_id"])["sharing_locked_by"] is None


def test_usage_summary_group_keeps_owner_and_everyone_rows(repo):
    base = {
        "access_id": "acc",
        "tool": "apify_search_actors",
        "caller_user_id": "u1",
        "credential_kind": "agent_session",
    }
    repo.start_usage(**base, authorization_basis={"kind": "owner", "group_ids": []})
    repo.start_usage(**base, authorization_basis={"kind": "groups", "group_ids": ["g1"]})
    rows = {r["key"]: r["total"] for r in repo.usage_summary(group_by="group")}
    assert rows == {None: 1, "g1": 1}


def test_bookkeeping_writes_ignore_pending_credentials(repo):
    cred, _ = _open(repo)
    repo.record_balance(cred["id"], 5, datetime.now(UTC))
    repo.mark_projection_done(cred["id"])
    row = repo.credential(cred["id"])
    assert row["balance_status"] is None and row["balance_atomic"] is None
    assert row["projection_done"] is False


def test_recovery_cleanup_index_exists(repo):
    with repo._engine.connect() as conn:
        definition = conn.execute(
            sa.text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_access_credentials_recovery_expiry'")
        ).scalar()
    assert definition and "recovery_status IS NOT NULL" in definition


def test_clear_recovery_on_failed_credential_within_retention_is_noop(repo):
    cred, _ = _open(repo)
    assert repo.store_recovery(cred["id"], cred["operation_token"], 200, b"needed for reprovision")
    assert repo.fail_credential(cred["id"], cred["operation_token"], "extraction_failed")
    assert not repo.clear_recovery(cred["id"])
    assert _vault(repo, f"wallet_access/recovery/{cred['id']}") is not None
    assert repo.credential(cred["id"])["recovery_status"] == 200
