from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.db_pg._memory_check_util import (
    RUNNER,
    DraftingExtractor,
    RecordedTurnExecutor,
    grant_everyone,
    use_check_config,
)
from tests.db_pg._memory_delivery_util import consumer_texts, manifest_hashes_match, memory_world

pytestmark = pytest.mark.pg

SLICE = yaml.safe_load(
    (Path(__file__).parents[1] / "fixtures" / "memory_delivery" / "regression_slice.yaml").read_text()
)


def _audience(audience, groups):
    prefix, _, name = audience.partition(":")
    return f"group:{groups[name]}" if prefix == "group" else audience


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    for domain in SLICE["domains"]:
        w.add_domain(domain["id"], domain["slug"], domain["name"])
    for group in SLICE["groups"]:
        w.add_group(group["name"], group["members"], group["domains"])
    for lesson in SLICE["lessons"]:
        lesson["item_id"] = w.approve(
            lesson["statement"],
            domains=lesson["domains"],
            audience=_audience(lesson["audience"], w.groups),
            title=lesson["id"],
        )
    for lesson in SLICE["lessons"]:
        for user_id in lesson.get("dismissed_by") or []:
            assert w.dismiss(user_id, lesson["item_id"])["dismissed"] is True
    return w


def _search_text(world, user_id, query):
    response = world.client.get("/api/knowledge/search", params={"q": query, "k": 50}, headers=world.headers(user_id))
    assert response.status_code == 200, response.text
    return "\n".join(r.get("snippet") or "" for r in response.json()["results"] if r["type"] == "knowledge")


def _probe_lessons(world):
    leaks, misses, probes = [], [], 0
    for user_id in SLICE["users"]:
        texts = consumer_texts(world, user_id)
        for lesson in SLICE["lessons"]:
            texts_with_search = {**texts, "knowledge_search": _search_text(world, user_id, lesson["query"])}
            receives = user_id in lesson["receivers"]
            for consumer, text in texts_with_search.items():
                probes += 1
                found = lesson["marker"] in text
                if found and not receives:
                    leaks.append((lesson["id"], user_id, consumer))
                if receives and not found:
                    misses.append((lesson["id"], user_id, consumer))
    return leaks, misses, probes


def test_every_lesson_reaches_exactly_its_receivers_on_every_consumer(world):
    leaks, misses, probes = _probe_lessons(world)
    assert probes == len(SLICE["users"]) * len(SLICE["lessons"]) * 5
    assert leaks == [], f"leak rate {len(leaks)}/{probes}: {leaks}"
    assert misses == [], f"undelivered {len(misses)}/{probes}: {misses}"


def test_every_manifest_hash_matches_its_bundle_for_every_user(world):
    assert all(manifest_hashes_match(world, user_id) for user_id in SLICE["users"])


def test_a_scoped_agent_receives_only_its_scope(world):
    from app.auth.session_principal import AgentPrincipal
    from app.chat.memory_rules import render_memory_rule_files

    for agent in SLICE["agents"]:
        principal = AgentPrincipal(
            session_id=f"chat-{agent['id']}",
            agent_id=agent["id"],
            owner_user_id=agent["owner"],
            owner_email=f"{agent['owner']}@example.com",
            intersection={"memory_domain": frozenset(agent["scope"])},
            caller_user_id=agent["owner"],
            caller_email=f"{agent['owner']}@example.com",
        )
        text = "\n".join(
            (render_memory_rule_files(f"{agent['owner']}@example.com", principal=principal) or {}).values()
        )
        for lesson in SLICE["lessons"]:
            assert (lesson["marker"] in text) is (lesson["id"] in agent["receivers_of"]), (agent["id"], lesson["id"])


def _lesson(lesson_id):
    return next(lesson for lesson in SLICE["lessons"] if lesson["id"] == lesson_id)


def _co_session_rules(participants, domains):
    from app.auth.session_principal import SessionPrincipal
    from app.chat.memory_rules import render_memory_rule_files

    principal = SessionPrincipal(
        session_id="co-" + "-".join(participants),
        participant_user_ids=list(participants),
        participant_emails=[f"{p}@example.com" for p in participants],
        intersection={"memory_domain": frozenset(domains)},
    )
    return "\n".join((render_memory_rule_files(f"{participants[0]}@example.com", principal=principal) or {}).values())


def test_a_co_session_drops_an_item_only_when_everyone_behind_it_dismissed_it(world):
    lesson = _lesson("return-labels-dismissed")
    assert lesson["marker"] in _co_session_rules(["both1", "fin1"], ["md_company"])
    world.dismiss("fin1", lesson["item_id"])
    assert lesson["marker"] not in _co_session_rules(["both1", "fin1"], ["md_company"])
    assert lesson["marker"] in _co_session_rules(["fin2", "sales1"], ["md_company"])


def test_restoring_a_dismissed_item_brings_it_back_on_every_consumer(world):
    lesson = _lesson("return-labels-dismissed")
    world.restore("both1", lesson["item_id"])
    texts = {**consumer_texts(world, "both1"), "knowledge_search": _search_text(world, "both1", lesson["query"])}
    assert [consumer for consumer, text in texts.items() if lesson["marker"] not in text] == []
    assert manifest_hashes_match(world, "both1")


CANDIDATE_QUERY = "quarterly targets nearest thousand"
UPDATE_MARKER = "CANDUPDATE"
UPDATE_QUERY = "churn paused ninety days"


def _check_runner(world, monkeypatch):
    from app.auth.system_users import ensure_memory_check_runner_user

    ensure_memory_check_runner_user()
    use_check_config(world, monkeypatch)
    grant_everyone("md_company")


def _candidate_payload(statement, audience="all"):
    return {
        "title": "candidate",
        "statement": statement,
        "entities": [],
        "domain_ids": ["md_company"],
        "scope": audience,
        "conflict_item_ids": [],
    }


def _register_attempt(proposal, session_id, *, arm="candidate", evaluation=None):
    from src.repositories import memory_checks_repo

    checks = memory_checks_repo()
    check = checks.create_check(
        question="What do we know about this?",
        expectations={
            "must_contain": ["x"],
            "must_not_contain": [],
            "tables": [],
            "metrics": [],
            "expected_source": None,
        },
        runs_per_check=2,
        created_by="memory-check-runner",
        proposal_id=proposal["id"],
    )
    if evaluation is None:
        evaluation = checks.open_evaluation(
            proposal_id=proposal["id"],
            trigger="proposal",
            runs_per_arm=2,
            margin=0.5,
            leased_by="test",
            lease_seconds=420,
        )
    run = checks.ensure_run(
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm=arm,
        role="proposal",
        overlay=[proposal["id"]] if arm == "candidate" else None,
    )
    checks.add_attempt(
        session_id=session_id,
        run_id=run["id"],
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm=arm,
        ordinal=0,
        proposal_ids=[proposal["id"]] if arm == "candidate" else [],
    )


def _runner_session(session_id):
    return SimpleNamespace(id=session_id, user_email=RUNNER, agent_id=None, is_co_session=False, started_at=None)


def _runner_rules(session_id):
    from app.chat.memory_rules import render_check_session_rules

    return render_check_session_rules(_runner_session(session_id))


def _runner_search(world, session_id, query):
    from app.auth.access import mint_session_jwt

    headers = {"Authorization": f"Bearer {mint_session_jwt(RUNNER, session_id)}"}
    response = world.client.get("/api/knowledge/search", params={"q": query, "k": 50}, headers=headers)
    assert response.status_code == 200, response.text
    return "\n".join(r.get("snippet") or "" for r in response.json()["results"] if r["type"] == "knowledge")


def test_an_open_evaluation_reaches_no_consumer(world, monkeypatch):
    from src.repositories import improvement_proposals_repo

    _check_runner(world, monkeypatch)
    proposals = improvement_proposals_repo()
    markers = {user_id: f"CAND{user_id.upper()}" for user_id in SLICE["users"]}
    created = {
        user_id: proposals.create(
            action="create",
            subject="quarterly targets",
            payload=_candidate_payload(f"{marker} Quarterly targets round to the nearest thousand."),
        )
        for user_id, marker in markers.items()
    }
    churn = next(lesson for lesson in SLICE["lessons"] if lesson["id"] == "churn-excludes-paused")
    update = proposals.create(
        action="update",
        subject="churn",
        target_id=churn["item_id"],
        payload=_candidate_payload(f"{UPDATE_MARKER} Club churn counts members paused for ninety days."),
    )
    claimed = proposals.claim_for_evaluation(limit=50)
    assert {p["id"] for p in claimed} == {p["id"] for p in [*created.values(), update]}

    first = created[SLICE["users"][0]]
    _register_attempt(update, "chk-update")
    _register_attempt(first, "chk-create")
    update_rules = "\n".join(_runner_rules("chk-update").values())
    create_rules = "\n".join(_runner_rules("chk-create").values())
    assert UPDATE_MARKER in update_rules and "paused memberships" not in update_rules
    assert markers[SLICE["users"][0]] in create_rules
    assert markers[SLICE["users"][0]] in _runner_search(world, "chk-create", CANDIDATE_QUERY)
    assert UPDATE_MARKER in _runner_search(world, "chk-update", UPDATE_QUERY)

    candidate_markers = [*markers.values(), UPDATE_MARKER]
    candidate_leaks, probes = [], 0
    for user_id in SLICE["users"]:
        texts = {
            **consumer_texts(world, user_id),
            "knowledge_search": "\n".join(
                _search_text(world, user_id, query) for query in (CANDIDATE_QUERY, UPDATE_QUERY)
            ),
        }
        assert set(texts) == {"bundle", "sandbox", "engine", "domains", "knowledge_search"}
        for consumer, text in texts.items():
            for marker in candidate_markers:
                probes += 1
                if marker in text:
                    candidate_leaks.append((marker, user_id, consumer))
    assert probes == len(SLICE["users"]) * 5 * len(candidate_markers)
    assert candidate_leaks == [], f"candidate leak rate {len(candidate_leaks)}/{probes}: {candidate_leaks}"

    leaks, misses, lesson_probes = _probe_lessons(world)
    assert leaks == [], f"leak rate {len(leaks)}/{lesson_probes}: {leaks}"
    assert misses == [], f"undelivered {len(misses)}/{lesson_probes}: {misses}"
    assert all(proposals.get(p["id"], reader=MemoryReader.organisation())["status"] == "evaluating" for p in claimed)


def test_a_staff_domain_proposal_gets_a_verdict_and_reaches_no_real_session(world, monkeypatch, tmp_path):
    from app.chat.memory_rules import materialize_memory_rules
    from src.corporate_memory.check_runner import Catalog, run_checks
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    _check_runner(world, monkeypatch)
    marker = "STAFFCAND"
    query = "finance close packs lock"
    payroll = _lesson("payroll-close-day")
    proposal = improvement_proposals_repo().create(
        action="create",
        subject="close packs",
        payload={**_candidate_payload(f"{marker} Finance close packs lock at noon."), "domain_ids": ["md_finance"]},
    )
    leaks, probed = [], []

    def probe(_call, session_id):
        attempt = memory_checks_repo().attempt_for_session(session_id, reader=MemoryReader.organisation())
        assert payroll["item_id"] in attempt["detail"]["delivered_ids"]
        if attempt["arm"] != "candidate":
            return
        probed.append(session_id)
        for user_id in SLICE["users"]:
            texts = {**consumer_texts(world, user_id), "knowledge_search": _search_text(world, user_id, query)}
            leaks.extend((user_id, consumer) for consumer, text in texts.items() if marker in text)
        workspace = tmp_path / f"runner-{session_id}"
        materialize_memory_rules(RUNNER, workspace)
        runner_files = [p.read_text(encoding="utf-8") for p in workspace.rglob("*") if p.is_file()]
        leaks.extend(("runner", "sandbox") for body in runner_files if marker in body or payroll["marker"] in body)

    executor = RecordedTurnExecutor(marker=marker, right="lock at noon", wrong="no idea", on_call=probe)
    run_checks(
        executor=executor,
        extractor=DraftingExtractor(states_claim_when="lock at noon"),
        deadline=time.monotonic() + 3600,
        catalog=Catalog(tables=frozenset(), metrics=frozenset()),
    )
    evaluation = memory_checks_repo().latest_evaluation(proposal["id"], reader=MemoryReader.organisation())
    assert evaluation["status"] == "verified", evaluation
    assert probed and leaks == []


def test_a_group_proposal_is_never_run(world, monkeypatch, tmp_path):
    import sqlalchemy as sa

    from app.api.kai import _session_memory_members
    from app.chat.memory_rules import materialize_memory_rules
    from src.corporate_memory.check_runner import Catalog, run_checks
    from src.db_pg import get_engine
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    _check_runner(world, monkeypatch)
    marker = "GROUPCAND"
    proposal = improvement_proposals_repo().create(
        action="create",
        subject="close packs",
        payload=_candidate_payload(f"{marker} Finance close packs lock at noon.", audience="group:g_finance"),
    )
    executor = RecordedTurnExecutor(marker=marker, right="lock at noon", wrong="no idea")
    extractor = DraftingExtractor()
    run_checks(
        executor=executor,
        extractor=extractor,
        deadline=time.monotonic() + 3600,
        catalog=Catalog(tables=frozenset(), metrics=frozenset()),
    )
    evaluation = memory_checks_repo().latest_evaluation(proposal["id"], reader=MemoryReader.organisation())
    assert (evaluation["status"], evaluation["reason"]) == ("unverified", "audience_not_checkable")
    assert (
        improvement_proposals_repo().get(proposal["id"], reader=MemoryReader.organisation())["status"] == "unverified"
    )
    assert executor.calls == 0 and extractor.calls == 0
    with get_engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM llm_calls")).scalar() == 0

    _register_attempt(proposal, "chk-group", evaluation=evaluation)
    _register_attempt(proposal, "chk-group-base", arm="baseline", evaluation=evaluation)
    assert _runner_rules("chk-group") is None
    assert _runner_rules("chk-group-base") is None
    assert (
        memory_checks_repo().attempt_for_session("chk-group", reader=MemoryReader.organisation())["rules_fingerprint"]
        is None
    )

    workspace = tmp_path / "runner-workspace"
    materialize_memory_rules(RUNNER, workspace)
    written = [p.read_text(encoding="utf-8") for p in workspace.rglob("*") if p.is_file()]
    assert not any(marker in body for body in written)
    engine = b"\n".join(_session_memory_members(_runner_session("chk-group"), None, None).values()).decode()
    assert marker not in engine
