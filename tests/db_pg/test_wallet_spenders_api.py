from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from src.repositories import wallet_finance_repo, wallet_repo
from src.repositories.wallet_finance_pg import PurchaseFilter
from tests.db_pg.test_wallet_mandates import API, _allow, _body, enabled, env  # noqa: F401
from tests.db_pg.test_wallet_reservation_pg import SETTINGS, USD

SPENDER = {"type": "user", "id": "other@test.com"}


@pytest.fixture
def shared_agent(env):  # noqa: F811
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    resource_grants_repo().create(everyone, "agent", env["agent_id"], assigned_by="test")
    return env


def _create(env, **over) -> dict:  # noqa: F811
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, **over))
    assert r.status_code == 201, r.text
    return r.json()


def _patch(env, mandate, who="owner", **body):  # noqa: F811
    payload = {"expected_revision": mandate["revision"], **body}
    return env["client"].patch(f"{API}/mandates/{mandate['id']}", headers=env[who], json=payload)


def _code(r) -> str:
    return r.json()["detail"]["code"]


def test_owner_creates_a_mandate_with_spenders_and_sees_them(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    m = _create(env, spenders=[SPENDER])
    assert [(s["type"], s["id"], s["name"]) for s in m["spenders"]] == [("user", "other1", "Other")]
    listed = env["client"].get(f"{API}/mandates", headers=env["owner"]).json()
    assert listed[0]["spenders"][0]["id"] == "other1"


def test_a_spender_never_sees_the_owners_mandate_or_its_list(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    _create(env, spenders=[SPENDER])
    assert env["client"].get(f"{API}/mandates", headers=env["other"]).json() == []


def test_a_person_who_cannot_run_the_agent_cannot_be_listed(env, enabled):  # noqa: F811
    m = _create(env)
    r = _patch(env, m, spenders=[SPENDER])
    assert r.status_code == 422 and _code(r) == "spender_cannot_run_agent"


def test_an_unknown_person_or_group_is_a_validation_error(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    m = _create(env)
    unknown_person = _patch(env, m, spenders=[{"type": "user", "id": "nobody@test.com"}])
    assert unknown_person.status_code == 422 and _code(unknown_person) == "spender_not_found"
    unknown_group = _patch(env, m, spenders=[{"type": "group", "id": "nope"}])
    assert unknown_group.status_code == 422 and _code(unknown_group) == "spender_group_not_found"


def test_a_non_owner_gets_not_found_before_any_picker_identity_is_resolved(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    m = _create(env)
    r = _patch(env, m, who="other", spenders=[{"type": "user", "id": "nobody@test.com"}])
    assert r.status_code == 404 and _code(r) == "mandate_not_found"


def test_only_the_agent_owner_can_carry_spenders(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    _allow(env, user_id="other1")
    r = env["client"].post(
        f"{API}/mandates",
        headers=env["other"],
        json=_body(env, spenders=[{"type": "user", "id": "analyst1"}]),
    )
    assert r.status_code == 422 and _code(r) == "spenders_owner_only"


def test_validate_spenders_refuses_a_session_mandate_and_too_many_entries(shared_agent):  # noqa: F811
    from src.wallet.mandates import MandateRefused, validate_spenders

    env = shared_agent
    owner = {"id": "owner1"}
    with pytest.raises(MandateRefused) as session:
        validate_spenders(owner, env["agent_id"], "s1", [("user", "other1")])
    assert session.value.code == "spenders_owner_only"
    with pytest.raises(MandateRefused) as many:
        validate_spenders(owner, env["agent_id"], None, [("group", f"g{i}") for i in range(51)])
    assert many.value.code == "too_many_spenders"


def test_terms_and_spenders_in_one_patch_are_one_revision_and_one_audit_row(shared_agent, enabled):  # noqa: F811
    from src.repositories import audit_repo

    env = shared_agent
    m = _create(env)
    r = _patch(env, m, amount_usd="8", spenders=[SPENDER])
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == m["revision"] + 1
    rows = audit_repo().query(action_prefix="wallet.mandate.updated", limit=10)[0]
    assert len(rows) == 1


def test_an_unchanged_spender_list_alone_is_no_changes(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    m = _create(env, spenders=[SPENDER])
    r = _patch(env, m, spenders=[SPENDER])
    assert r.status_code == 422 and _code(r) == "no_changes"


def test_an_empty_list_removes_every_spender(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    m = _create(env, spenders=[SPENDER])
    r = _patch(env, m, spenders=[])
    assert r.status_code == 200 and r.json()["spenders"] == []


def test_funding_answers_own_shared_none_and_404(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    path = f"{API}/funding"
    none = env["client"].get(path, headers=env["other"], params={"agent_id": env["agent_id"]})
    assert none.status_code == 200 and none.json()["source"] == "none"
    m = _create(env, spenders=[SPENDER])
    shared = env["client"].get(path, headers=env["other"], params={"agent_id": env["agent_id"]}).json()
    assert shared["source"] == "shared" and shared["payer_name"] == "Owner" and shared["mandate_id"] is None
    own = env["client"].get(path, headers=env["owner"], params={"agent_id": env["agent_id"]}).json()
    assert own["source"] == "own" and own["mandate_id"] == m["id"]


def test_funding_for_an_agent_the_caller_cannot_run_is_not_found(env, enabled):  # noqa: F811
    unknown = env["client"].get(f"{API}/funding", headers=env["other"], params={"agent_id": "no-such-agent"})
    inaccessible = env["client"].get(f"{API}/funding", headers=env["other"], params={"agent_id": env["agent_id"]})
    assert unknown.status_code == inaccessible.status_code == 404
    assert unknown.json() == inaccessible.json() == {"error": "agent_not_found"}


def _purchase_as(env, mandate, spender_id, state_amount=USD):  # noqa: F811
    repo = wallet_repo()
    merchant, _ = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", env["agent_id"])
    row, _ = repo.reserve_purchase(
        wallet_id=mandate["wallet_id"],
        mandate_id=mandate["id"],
        merchant_id=merchant["id"],
        funding_user_id=mandate["funding_user_id"],
        spent_by_user_id=spender_id,
        idempotency_key=uuid.uuid4().hex,
        amount=state_amount,
        fields={
            "method": "GET",
            "url": "https://m.example/data",
            "request_sha256": uuid.uuid4().hex,
            "purpose": "test",
            "agent_id": env["agent_id"],
        },
        now=datetime.now(UTC),
        settings=SETTINGS,
        expected_mandate_revision=None,
    )
    return row


def test_history_shows_the_owner_every_purchase_and_a_spender_only_their_own(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    created = _create(env, spenders=[SPENDER])
    mandate = wallet_repo().get_mandate(created["id"])
    own = _purchase_as(env, mandate, "owner1")
    wallet_repo().mark_released(own["id"], "test")
    shared = _purchase_as(env, mandate, "other1")
    owner_page = env["client"].get(f"{API}/my/purchases", headers=env["owner"]).json()
    assert {p["purchase_id"] for p in owner_page["purchases"]} == {own["id"], shared["id"]}
    assert owner_page["totals"]["purchases"] == 2
    spender_page = env["client"].get(f"{API}/my/purchases", headers=env["other"]).json()
    assert [p["purchase_id"] for p in spender_page["purchases"]] == [shared["id"]]
    assert spender_page["totals"]["purchases"] == 1
    assert spender_page["purchases"][0]["payer"]["id"] == "owner1"
    assert spender_page["purchases"][0]["spent_by"]["id"] == "other1"
    third = env["client"].get(f"{API}/my/purchases", headers={**env["admin"]}).json()
    assert third["purchases"] == []


def test_finance_filter_stays_payer_only(shared_agent, enabled):  # noqa: F811
    env = shared_agent
    created = _create(env, spenders=[SPENDER])
    mandate = wallet_repo().get_mandate(created["id"])
    shared = _purchase_as(env, mandate, "other1")
    finance = wallet_finance_repo()
    payer_rows = finance.purchase_history(PurchaseFilter(user_id="owner1"), after=None, limit=10).rows
    assert [r["id"] for r in payer_rows] == [shared["id"]]
    spender_rows = finance.purchase_history(PurchaseFilter(user_id="other1"), after=None, limit=10).rows
    assert spender_rows == []
    party_rows = finance.purchase_history(PurchaseFilter(party_user_id="other1"), after=None, limit=10).rows
    assert [r["id"] for r in party_rows] == [shared["id"]]


def test_funding_is_not_found_without_the_chat_grant(shared_agent, enabled, monkeypatch):  # noqa: F811
    env = shared_agent
    _create(env)
    monkeypatch.setattr("app.auth.access.can_access", lambda *args, **kwargs: False)
    r = env["client"].get(f"{API}/funding", headers=env["owner"], params={"agent_id": env["agent_id"]})
    assert r.status_code == 404 and r.json() == {"error": "agent_not_found"}


def test_funding_works_with_a_stack_surface_token(shared_agent, enabled):  # noqa: F811
    from tests.db_pg.test_wallet_mandates import _pat

    env = shared_agent
    _create(env, spenders=[SPENDER])
    headers = _pat("other1", "other@test.com", surface="stack")
    r = env["client"].get(f"{API}/funding", headers=headers, params={"agent_id": env["agent_id"]})
    assert r.status_code == 200 and r.json()["source"] == "shared"


def test_a_service_account_cannot_be_listed(shared_agent, enabled):  # noqa: F811
    from src.repositories import users_repo

    env = shared_agent
    users_repo().create(id="svc1", email="svc@test.com", name="Svc")
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    user_group_members_repo().add_member("svc1", everyone, source="system_seed")
    with wallet_repo()._engine.begin() as conn:
        import sqlalchemy as sa

        conn.execute(sa.text("UPDATE users SET kind = 'service' WHERE id = 'svc1'"))
    m = _create(env)
    r = _patch(env, m, spenders=[{"type": "user", "id": "svc@test.com"}])
    assert r.status_code == 422 and _code(r) == "spender_not_a_person"
