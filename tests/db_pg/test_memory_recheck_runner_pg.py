from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from tests.db_pg._memory_check_util import CONFIG, DraftingExtractor, RecordedTurnExecutor, check_world, grant_everyone

pytestmark = pytest.mark.pg

BENCH = "BENCH-NEW Bench is the is_bench flag."
RIGHT = "Count the consultants where is_bench is true."
WRONG = "Anyone with zero billable hours is on bench."
EXPECT = {"must_contain": ["is_bench"], "must_not_contain": ["zero billable hours"]}


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    from src.corporate_memory import checks, recheck_runner

    w = check_world(pg_engine_with_schema, monkeypatch, tmp_path)
    for module in (checks, recheck_runner):
        monkeypatch.setattr(module, "get_memory_config", lambda: w.config)
    w.config.update(recheck_interval_days=14, stale_after_days=90)
    w.add_domain("md_company", "md_company", "md_company")
    grant_everyone("md_company")
    w.engine = pg_engine_with_schema
    return w


def _item(world, statement=BENCH, *, audience="all", checks=1, updated_days_ago=0):
    from src.repositories import memory_checks_repo

    item_id = world.approve(statement, domains=["md_company"], audience=audience)
    for n in range(checks):
        memory_checks_repo().create_check(
            question=f"How many consultants are on bench? ({n})",
            expectations=EXPECT,
            runs_per_check=2,
            created_by="admin1",
            item_id=item_id,
            origin="authored",
        )
    if updated_days_ago:
        with world.engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE memory_items SET updated_at = now() - make_interval(days => :d) WHERE id = :id"),
                {"d": updated_days_ago, "id": item_id},
            )
    return item_id


def _request(item_id):
    from src.repositories import memory_items_repo

    memory_items_repo().request_recheck([item_id])


def _executor(**kwargs):
    defaults = {"marker": "BENCH-NEW", "right": RIGHT, "wrong": WRONG}
    defaults.update(kwargs)
    return RecordedTurnExecutor(**defaults)


def _run(executor, deadline=None):
    from src.corporate_memory.recheck_runner import run_rechecks

    return run_rechecks(
        executor=executor, deadline=deadline or time.monotonic() + 3600, extractor=DraftingExtractor()
    )


def _open(item_id, action=None):
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    rows = improvement_proposals_repo().list(limit=50, reader=MemoryReader.organisation())
    return [
        p
        for p in rows
        if p["target_id"] == item_id and p["status"] in OPEN_STATUSES and (action is None or p["action"] == action)
    ]


def _get(item_id):
    from src.repositories import memory_items_repo

    return memory_items_repo().get(item_id, reader=MemoryReader.organisation())


def _due():
    from src.repositories import memory_items_repo

    return [r["id"] for r in memory_items_repo().due_for_recheck(interval_days=14, limit=5, now=datetime.now(UTC), reader=MemoryReader.organisation())]


def test_a_failing_check_opens_one_update_proposal_with_the_run_as_evidence(world):
    from src.repositories import improvement_proposals_repo

    item_id = _item(world, "Bench is anyone without hours.", updated_days_ago=15)
    stats = _run(_executor())
    assert (stats["failing"], stats["update_proposals"]) == (1, 1)
    [proposal] = _open(item_id)
    full = improvement_proposals_repo().get(proposal["id"], reader=MemoryReader.organisation())
    assert (full["action"], full["status"], full["payload"]["statement"]) == (
        "update",
        "unverified",
        "Bench is anyone without hours.",
    )
    assert [e["evidence_kind"] for e in full["evidence"]] == ["recheck"]
    assert full["evidence"][0]["evidence_quote"].startswith("0/2 passes")
    assert _get(item_id)["verification"] == "failing"
    _request(item_id)
    _run(_executor(prefix="t"))
    assert len(_open(item_id)) == 1


def test_a_passing_recheck_marks_the_item_verified_and_not_due(world):
    item_id = _item(world)
    _request(item_id)
    stats = _run(_executor())
    assert stats["passing"] == 1
    assert _get(item_id)["verification"] == "verified"
    assert _due() == []


def test_an_errored_recheck_opens_nothing_and_stays_due(world):
    item_id = _item(world, "Bench is anyone without hours.")
    _request(item_id)
    stats = _run(_executor(errors={n: "boom" for n in range(1, 5)}))
    assert stats["unverified"] == 1
    assert _open(item_id) == []
    assert _get(item_id)["verification"] != "failing"
    assert _get(item_id)["recheck_requested_at"] is not None
    assert _due() == [item_id]


def _group_knowledge_off(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name != "memory_group_scoped_knowledge" and real(name))


def test_a_group_item_is_never_rechecked_while_group_knowledge_is_off(world, monkeypatch):
    from src.repositories import memory_checks_repo

    _group_knowledge_off(monkeypatch)
    item_id = _item(world, audience=f"group:{world.add_group('Finance', [], [])}")
    _request(item_id)
    executor = _executor()
    assert _run(executor)["not_checkable"] == 1
    _request(item_id)
    _run(executor)
    assert executor.calls == 0
    assert memory_checks_repo().latest_recheck(item_id, reader=MemoryReader.organisation())["reason"] == "audience_not_checkable"
    with world.engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_check_evaluations")).scalar() == 1


def test_an_emptied_group_item_waits_without_failing_and_is_checked_once_its_group_refills(world, monkeypatch):
    from app import switches
    from src.repositories import memory_checks_repo, user_group_members_repo

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: (
            name == "memory_group_checks"
            or (name not in ("memory_group_scoped_knowledge", "memory_team_hint_scope") and real(name))
        ),
    )
    group_id = world.add_group("Finance", [], [])
    item_id = _item(world, "Bench is anyone without hours.", audience=f"group:{group_id}")
    _request(item_id)
    executor = _executor()
    assert _run(executor)["not_checkable"] == 1
    assert executor.calls == 0
    latest = memory_checks_repo().latest_recheck(item_id, reader=MemoryReader.organisation())
    assert latest["reason"] == "audience_group_unavailable"
    assert _get(item_id)["verification"] != "failing"
    assert _open(item_id) == []

    world.add_user("fin1")
    user_group_members_repo().add_member("fin1", group_id, "admin", "admin1")
    _request(item_id)
    stats = _run(_executor(prefix="t"))
    assert stats["failing"] == 1
    assert _get(item_id)["verification"] == "failing"


def test_a_zero_budget_runs_nothing(world):
    world.config.update(check_daily_budget_usd=0.0)
    item_id = _item(world)
    _request(item_id)
    executor = _executor()
    _run(executor)
    assert executor.calls == 0
    assert _due() == [item_id]


def test_a_paused_recheck_resumes_on_the_next_tick_without_rerunning_attempts(world, monkeypatch):
    from src.corporate_memory import recheck_runner

    item_id = _item(world)
    _request(item_id)
    room = iter([True, True, False])
    monkeypatch.setattr(recheck_runner, "_room_for_an_attempt", lambda deadline: next(room, False))
    first = _executor()
    assert _run(first)["paused"] == 1
    monkeypatch.setattr(recheck_runner, "_room_for_an_attempt", lambda deadline: True)
    second = _executor(prefix="t")
    assert _run(second)["passing"] == 1
    assert (first.calls, second.calls) == (1, CONFIG["check_runs_per_arm"] - 1)


def test_an_unused_unverified_item_is_proposed_for_retirement_once(world):
    item_id = _item(world, "old rule", checks=0, updated_days_ago=120)
    fresh = _item(world, "new rule", checks=0)
    assert _run(_executor())["stale_retire_proposals"] == 1
    _run(_executor())
    assert len(_open(item_id, "retire")) == 1
    assert _open(fresh, "retire") == []


def test_an_edited_approval_is_not_marked_verified_and_is_queued_for_a_recheck(world):
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    payload = {
        "title": "Bench",
        "statement": BENCH,
        "entities": [],
        "scope": "all",
        "domain_ids": ["md_company"],
        "conflict_item_ids": [],
    }
    plain = improvement_proposals_repo().create(action="create", subject="bench", payload=payload)
    edited = improvement_proposals_repo().create(action="create", subject="bench", payload=payload)
    for proposal in (plain, edited):
        with world.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin, "
                    "finished_at) VALUES (:id, :p, 'proposal', 'verified', 2, 0.5, now())"
                ),
                {"id": f"e_{proposal['id']}", "p": proposal["id"]},
            )
    as_is = decide(plain["id"], decision="approve", actor_id="admin1")["item"]
    changed = decide(
        edited["id"], decision="approve", actor_id="admin1", edits={"statement": "BENCH-NEW Bench is is_bench."}
    )["item"]
    assert (_get(as_is["id"])["verification"], _get(changed["id"])["verification"]) == ("verified", "unverified")
    assert (_get(as_is["id"])["recheck_requested_at"], _get(changed["id"])["recheck_requested_at"] is not None) == (
        None,
        True,
    )


def test_one_recheck_runs_every_check_the_item_has(world):
    from src.repositories import memory_checks_repo

    item_id = _item(world, checks=3)
    _request(item_id)
    _run(_executor())
    checks = memory_checks_repo().list_checks(item_id=item_id, reader=MemoryReader.organisation())
    assert len(checks) == 3 and all(memory_checks_repo().runs_for_check(c["id"], reader=MemoryReader.organisation()) for c in checks)


def test_a_verdict_never_lands_on_a_revision_approved_mid_run(world):
    from src.repositories import memory_items_repo

    item_id = _item(world)
    _request(item_id)

    def approve_an_edit(call, session_id):
        if call == CONFIG["check_runs_per_arm"]:
            current = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
            memory_items_repo().add_revision(
                item_id,
                title=current["title"],
                statement="Bench is anyone without hours.",
                entities=[],
                scope="all",
                domain_ids=current["domain_ids"],
                proposal_id=None,
                created_by="admin1",
            )

    _run(_executor(on_call=approve_an_edit))
    assert _get(item_id)["verification"] != "verified"


def _backfill_run(monkeypatch, extractor, *, on=True):
    from src.corporate_memory import recheck_runner
    from src.corporate_memory.check_runner import Catalog

    monkeypatch.setattr(recheck_runner, "backfill_on", lambda: on)
    return recheck_runner.run_rechecks(
        executor=_executor(),
        deadline=time.monotonic() + 3600,
        extractor=extractor,
        catalog=Catalog(tables=frozenset(), metrics=frozenset()),
    )


def _item_checks(item_id):
    from src.repositories import memory_checks_repo

    return memory_checks_repo().list_checks(item_id=item_id, reader=MemoryReader.organisation())


def test_an_item_without_checks_gets_checks_and_is_requested_for_a_recheck(world, monkeypatch):
    item_id = _item(world, checks=0)
    stats = _backfill_run(monkeypatch, DraftingExtractor())
    assert stats["checks_backfilled"] == 1
    [check] = _item_checks(item_id)
    assert (check["origin"], check["created_by"], check["proposal_id"]) == ("authored", "memory-check-backfill", None)
    assert check["expectations"]["expected_source"] == {"memory_item": item_id}
    assert _due() == [item_id]


def test_backfill_drafts_nothing_while_its_switch_is_off(world, monkeypatch):
    item_id = _item(world, checks=0)
    extractor = DraftingExtractor()
    stats = _backfill_run(monkeypatch, extractor, on=False)
    assert (stats["checks_backfilled"], extractor.calls) == (0, 0)
    assert _item_checks(item_id) == []


def _latest_reason(item_id):
    from src.repositories import memory_checks_repo

    latest = memory_checks_repo().latest_recheck(item_id, reader=MemoryReader.organisation())
    return latest["reason"] if latest else None


def test_backfill_takes_one_item_a_tick_and_does_not_retry_an_undrafted_one(world, monkeypatch):
    older = _item(world, checks=0, updated_days_ago=2)
    newer = _item(world, "Bench is the bench flag.", checks=0)
    extractor = DraftingExtractor(checks=[])
    assert _backfill_run(monkeypatch, extractor)["checks_not_drafted"] == 1
    assert (_latest_reason(older), _latest_reason(newer), extractor.calls) == ("checks_not_drafted", None, 1)
    _backfill_run(monkeypatch, extractor)
    assert (_latest_reason(newer), extractor.calls) == ("checks_not_drafted", 2)
    assert _backfill_run(monkeypatch, extractor)["checks_not_drafted"] == 0
    assert extractor.calls == 2


class _TimingOutExtractor:
    calls = 0

    def extract_json(self, **kwargs):
        from connectors.llm.exceptions import LLMTimeoutError

        self.calls += 1
        raise LLMTimeoutError("slow")


def test_a_drafting_error_records_nothing_and_a_later_tick_tries_again(world, monkeypatch):
    item_id = _item(world, checks=0)
    failing = _TimingOutExtractor()
    assert _backfill_run(monkeypatch, failing)["check_draft_errors"] == 1
    assert _latest_reason(item_id) is None
    assert _backfill_run(monkeypatch, DraftingExtractor())["checks_backfilled"] == 1


def test_backfill_pages_past_items_it_cannot_check(world, monkeypatch):
    from src.corporate_memory import recheck_runner

    monkeypatch.setattr(recheck_runner, "MAX_BACKFILL_PAGE", 1)
    _group_knowledge_off(monkeypatch)
    group_item = _item(world, audience=f"group:{world.add_group('Finance', [], [])}", checks=0, updated_days_ago=3)
    item_id = _item(world, "Bench is the bench flag.", checks=0)
    assert _backfill_run(monkeypatch, DraftingExtractor())["checks_backfilled"] == 1
    assert (len(_item_checks(item_id)), _item_checks(group_item), _latest_reason(group_item)) == (1, [], None)
