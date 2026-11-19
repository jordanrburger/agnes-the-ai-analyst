from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from types import SimpleNamespace

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg
RUNNER = "memory-check-runner@system.local"


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    from app.auth.system_users import ensure_memory_check_runner_user

    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    ensure_memory_check_runner_user()
    w.add_domain("md_company", "md_company", "md_company")
    _grant_everyone("md_company")
    return w


def _grant_everyone(domain_id):
    from src.grant_scopes import EVERYONE, carrier_group_id
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(carrier_group_id(), "memory_domain", domain_id, assigned_by="admin1", scope=EVERYONE)


def _evaluating_update(world, statement="BENCH-NEW Bench is the is_bench flag."):
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    item_id = world.approve("BENCH-OLD Bench is anyone with zero billable hours.", domains=["md_company"])
    proposals = improvement_proposals_repo()
    proposal = proposals.create(
        action="update",
        subject="bench",
        target_id=item_id,
        payload={"title": "Bench", "statement": statement, "domain_ids": ["md_company"], "scope": "all"},
    )
    proposals.claim_for_evaluation(limit=10)
    checks = memory_checks_repo()
    check = checks.create_check(
        question="Who counts as on bench?",
        expectations={
            "must_contain": ["is_bench"],
            "must_not_contain": [],
            "tables": [],
            "metrics": [],
            "expected_source": {"memory_item": item_id},
        },
        runs_per_check=3,
        created_by="memory-check-runner",
        proposal_id=proposal["id"],
    )
    evaluation = checks.open_evaluation(
        proposal_id=proposal["id"],
        trigger="proposal",
        runs_per_arm=3,
        margin=0.5,
        leased_by="test",
        lease_seconds=420,
    )
    return proposal, check, evaluation


def _attempt(session_id, proposal, check, evaluation, arm, proposal_ids=None):
    from src.repositories import memory_checks_repo

    checks = memory_checks_repo()
    run = checks.ensure_run(
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm=arm,
        role="proposal",
        overlay=[proposal["id"]] if arm == "candidate" else None,
    )
    if proposal_ids is None:
        proposal_ids = [proposal["id"]] if arm == "candidate" else []
    return checks.add_attempt(
        session_id=session_id,
        run_id=run["id"],
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm=arm,
        ordinal=0,
        proposal_ids=proposal_ids,
    )


def _session(session_id, email=RUNNER):
    return SimpleNamespace(id=session_id, user_email=email, agent_id=None, is_co_session=False, started_at=None)


def test_a_candidate_session_gets_the_overlay_and_records_it(world):
    from app.chat.memory_rules import render_check_session_rules
    from src.repositories import memory_checks_repo

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-cand", proposal, check, evaluation, "candidate")
    files = render_check_session_rules(_session("s-cand"))
    assert "BENCH-NEW" in "\n".join(files.values())
    attempt = memory_checks_repo().attempt_for_session("s-cand", reader=MemoryReader.organisation())
    assert attempt["rules_fingerprint"] and attempt["overlay_fingerprint"]
    assert attempt["detail"]["delivered_ids"] == [proposal["target_id"]]


def test_a_baseline_session_gets_the_real_bundle_and_no_overlay(world):
    from app.chat.memory_rules import render_check_session_rules
    from src.repositories import memory_checks_repo

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-base", proposal, check, evaluation, "baseline")
    text = "\n".join(render_check_session_rules(_session("s-base")).values())
    assert "BENCH-OLD" in text and "BENCH-NEW" not in text
    assert memory_checks_repo().attempt_for_session("s-base", reader=MemoryReader.organisation())["overlay_fingerprint"] is None


def test_a_person_cannot_borrow_a_check_session_id(world):
    from app.chat.memory_rules import render_check_session_rules
    from src.corporate_memory.check_sessions import check_delivery_for_session
    from src.repositories import memory_checks_repo

    world.add_user("fin1")
    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-stolen", proposal, check, evaluation, "candidate")
    assert render_check_session_rules(_session("s-stolen", email="fin1@example.com")) is None
    assert check_delivery_for_session("s-stolen", "fin1@example.com") is None
    assert check_delivery_for_session("s-stolen", "semantic-drafter@system.local") is None
    assert memory_checks_repo().attempt_for_session("s-stolen", reader=MemoryReader.organisation())["rules_fingerprint"] is None


def test_no_overlay_once_the_proposal_is_decided(world):
    from app.chat.memory_rules import render_check_session_rules
    from src.corporate_memory.review import decide
    from src.repositories import memory_checks_repo

    proposal, check, evaluation = _evaluating_update(world)
    decide(proposal["id"], decision="reject", actor_id="admin1")
    _attempt("s-late", proposal, check, evaluation, "candidate")
    text = "\n".join((render_check_session_rules(_session("s-late")) or {}).values())
    assert "BENCH-NEW" not in text
    assert memory_checks_repo().attempt_for_session("s-late", reader=MemoryReader.organisation())["overlay_fingerprint"] is None


def test_a_repeated_proposal_id_still_builds_the_overlay(world):
    from app.chat.memory_rules import render_check_session_rules
    from src.repositories import memory_checks_repo

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-dup", proposal, check, evaluation, "candidate", proposal_ids=[proposal["id"], proposal["id"]])
    files = render_check_session_rules(_session("s-dup"))
    assert "BENCH-NEW" in "\n".join(files.values())
    assert memory_checks_repo().attempt_for_session("s-dup", reader=MemoryReader.organisation())["overlay_fingerprint"]


def test_no_check_delivery_on_the_legacy_memory_path(world, monkeypatch):
    from app.chat.memory_rules import render_check_session_rules
    from src.corporate_memory import check_sessions

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-legacy", proposal, check, evaluation, "candidate")
    monkeypatch.setattr(check_sessions, "delivery_enabled", lambda: False)
    assert check_sessions.check_delivery_for_session("s-legacy", RUNNER) is None
    assert render_check_session_rules(_session("s-legacy")) is None


def test_a_failed_render_records_no_materialisation(world, monkeypatch):
    import app.api.memory as memory_api
    from app.chat.memory_rules import render_check_session_rules
    from src.repositories import memory_checks_repo

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-fail", proposal, check, evaluation, "candidate")

    def _boom(*args, **kwargs):
        raise RuntimeError("bundle down")

    monkeypatch.setattr(memory_api, "build_agent_bundle", _boom)
    assert render_check_session_rules(_session("s-fail")) is None
    attempt = memory_checks_repo().attempt_for_session("s-fail", reader=MemoryReader.organisation())
    assert attempt["rules_fingerprint"] is None and attempt["overlay_fingerprint"] is None


def test_the_engine_tarball_carries_the_same_overlay(world):
    from app.api.kai import _session_memory_members

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-engine", proposal, check, evaluation, "candidate")
    members = _session_memory_members(_session("s-engine"), None, None)
    assert all(name.startswith(".claude/rules/") for name in members)
    text = b"\n".join(members.values()).decode()
    assert "BENCH-NEW" in text and "BENCH-OLD" not in text


def test_a_check_session_records_no_usage(world):
    from app.chat.memory_rules import record_session_memory_delivery
    from src.repositories import memory_item_usage_repo

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-usage", proposal, check, evaluation, "candidate")
    assert record_session_memory_delivery(_session("s-usage")) == 0
    assert memory_item_usage_repo().list_for_thread("chat", "s-usage", reader=MemoryReader.organisation()) == []


def test_knowledge_search_in_a_check_session_sees_the_overlay_and_records_nothing(world):
    from app.auth.access import mint_session_jwt
    from src.repositories import memory_item_usage_repo

    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-ks", proposal, check, evaluation, "candidate")
    headers = {"Authorization": f"Bearer {mint_session_jwt(RUNNER, 's-ks')}"}
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=headers)
    assert response.status_code == 200, response.text
    hits = [r for r in response.json()["results"] if r["type"] == "knowledge"]
    assert any("BENCH-NEW" in str(h) for h in hits)
    assert not any("BENCH-OLD" in str(h) for h in hits)
    assert memory_item_usage_repo().list_for_thread("chat", "s-ks", reader=MemoryReader.organisation()) == []


def test_a_person_searching_with_a_check_session_id_sees_only_the_real_library(world):
    from app.auth.access import mint_session_jwt

    world.add_user("fin1")
    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-ks-stolen", proposal, check, evaluation, "candidate")
    headers = {"Authorization": f"Bearer {mint_session_jwt('fin1@example.com', 's-ks-stolen')}"}
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=headers)
    assert response.status_code == 200, response.text
    hits = [r for r in response.json()["results"] if r["type"] == "knowledge"]
    assert not any("BENCH-NEW" in str(h) for h in hits)


def test_the_runner_reaches_the_everyone_scope_and_other_system_identities_do_not(world):
    from app.auth.access import _reaches_everyone_scope
    from app.auth.system_users import ensure_semantic_drafter_user
    from src.repositories import users_repo

    runner = users_repo().get_by_email(RUNNER)
    drafter = ensure_semantic_drafter_user()
    assert _reaches_everyone_scope(runner["id"]) is True
    assert _reaches_everyone_scope(drafter["id"]) is False
    assert _reaches_everyone_scope(world.add_user("fin1")["id"]) is True


def test_a_human_row_with_the_runner_address_does_not_widen(world):
    import sqlalchemy as sa

    from app.auth.access import _reaches_everyone_scope
    from src.db_pg import get_engine
    from src.repositories import users_repo

    runner = users_repo().get_by_email(RUNNER)
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE users SET kind = 'human' WHERE id = :id"), {"id": runner["id"]})
    assert _reaches_everyone_scope(runner["id"]) is False


def test_the_runner_is_a_system_identity_and_never_admin(world):
    from app.auth.access import is_user_admin
    from app.auth.system_users import ensure_memory_check_runner_user
    from src.service_accounts import is_person, is_system_identity

    runner = ensure_memory_check_runner_user()
    assert ensure_memory_check_runner_user()["id"] == runner["id"]
    assert is_system_identity(runner) and not is_person(runner)
    assert not is_user_admin(runner["id"])


def test_only_an_everyone_audience_is_checkable():
    from src.corporate_memory.check_sessions import check_audience

    granted = frozenset({"md_company"})
    assert check_audience({"scope": "group:g_finance"}, domain_ids=granted) is None
    everyone = check_audience({"scope": "all"}, domain_ids=granted)
    assert everyone.reader.group_ids == frozenset() and everyone.domain_ids == granted and not everyone.restricted


def test_a_group_check_reads_as_that_group_and_never_as_the_organisation(world, monkeypatch):
    from app import switches
    from src.corporate_memory.check_sessions import check_audience, not_checkable_reason, recheck_audience
    from src.repositories import user_groups_repo, users_repo

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: (
            name == "memory_group_checks"
            or (name not in ("memory_group_scoped_knowledge", "memory_team_hint_scope") and real(name))
        ),
    )
    granted = frozenset({"md_company"})
    finance = world.add_group("Finance", ["fin1"], [])
    sales = world.add_group("Sales", ["sales1"], [])
    empty = world.add_group("Empty", [], [])
    gone = world.add_group("Gone", [], [])
    user_groups_repo().delete(gone)
    left = world.add_group("Left", ["left1"], [])
    users_repo().update(id="left1", active=False)

    for audience in (
        check_audience({"scope": f"group:{finance}"}, domain_ids=granted),
        recheck_audience({"scope": f"group:{finance}", "domain_ids": ["md_company"]}, domain_ids=granted),
    ):
        reader = audience.reader
        assert reader.admits("all") and reader.admits(f"group:{finance}")
        assert not reader.admits(f"group:{sales}")
        assert not reader.admits("user:fin1")
        assert not reader.all_groups and not reader.is_organisation

    for group_id in (empty, gone, left):
        payload = {"scope": f"group:{group_id}", "domain_ids": ["md_company"]}
        assert check_audience(payload, domain_ids=granted) is None
        assert recheck_audience(payload, domain_ids=granted) is None
        assert not_checkable_reason(payload) == "audience_group_unavailable"


def test_a_check_sees_only_the_domains_everyone_reaches(world):
    from app.chat.memory_rules import render_check_session_rules
    from src.corporate_memory.check_sessions import check_delivery_for_session, runner_domain_ids

    world.add_domain("md_finance", "finance", "Finance")
    world.add_group("Finance", ["fin1"], ["md_finance"])
    world.approve("FIN-ONLY Margin excludes intercompany revenue.", domains=["md_finance"])
    proposal, check, evaluation = _evaluating_update(world)
    _attempt("s-scope", proposal, check, evaluation, "candidate")
    assert runner_domain_ids() == frozenset({"md_company"})
    assert check_delivery_for_session("s-scope", RUNNER).audience.domain_ids == frozenset({"md_company"})
    text = "\n".join(render_check_session_rules(_session("s-scope")).values())
    assert "BENCH-NEW" in text
    assert "FIN-ONLY" not in text


def test_a_domain_shared_with_the_everyone_group_reaches_the_runner(world):
    from app.auth.system_users import ensure_memory_check_runner_user
    from src.corporate_memory.check_sessions import runner_domain_ids
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    world.add_domain("md_shared", "shared", "Shared")
    resource_grants_repo().create(everyone["id"], "memory_domain", "md_shared", assigned_by="admin1")
    runner = ensure_memory_check_runner_user()
    user_group_members_repo().remove_member(runner["id"], everyone["id"])
    assert "md_shared" not in runner_domain_ids()
    ensure_memory_check_runner_user()
    assert "md_shared" in runner_domain_ids()


def test_without_a_runner_row_a_check_reaches_no_domain(world):
    from src.corporate_memory.check_sessions import runner_domain_ids
    from src.repositories import users_repo

    users_repo().delete(users_repo().get_by_email(RUNNER)["id"])
    assert runner_domain_ids() == frozenset()
