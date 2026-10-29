from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def stores(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo, memory_checks_repo, memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    return improvement_proposals_repo(), memory_items_repo(), memory_checks_repo()


@pytest.fixture
def checks(stores):
    return stores[2]


@pytest.fixture
def proposal_id(stores):
    proposals, _, _ = stores
    return proposals.create(
        action="create", subject="bench", payload={"statement": "Bench means is_bench.", "domain_ids": ["md_finance"]}
    )["id"]


@pytest.fixture
def item_id(stores):
    _, items, _ = stores
    return _make_item(items, "mem_1")["id"]


def _make_item(items, item_id):
    return items.create_item(
        item_id=item_id,
        title="bench",
        statement="Bench means the is_bench flag.",
        entities=[],
        scope="all",
        domain_ids=["md_finance"],
        provenance="proposal",
        proposal_id=None,
        created_by="u1",
    )


def _expectations(**overrides):
    base = {"must_contain": ["is_bench"], "must_not_contain": [], "tables": [], "metrics": [], "expected_source": None}
    base.update(overrides)
    return base


def _check(checks, **kwargs):
    defaults = {
        "question": "Who counts as on bench?",
        "expectations": _expectations(),
        "runs_per_check": 3,
        "created_by": "memory-check-runner",
    }
    defaults.update(kwargs)
    return checks.create_check(**defaults)


def _open(checks, proposal_id, **kwargs):
    defaults = {
        "proposal_id": proposal_id,
        "trigger": "proposal",
        "runs_per_arm": 3,
        "margin": 0.2,
        "leased_by": "worker-a",
        "lease_seconds": 600,
    }
    defaults.update(kwargs)
    return checks.open_evaluation(**defaults)


def _set_lease(engine, evaluation_id, *, owner, expires_in_seconds):
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_check_evaluations SET leased_by = :o, lease_expires_at = :e WHERE id = :i"),
            {"o": owner, "e": datetime.now(UTC) + timedelta(seconds=expires_in_seconds), "i": evaluation_id},
        )


def _backdate(engine, evaluation_id, *, hours):
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_check_evaluations SET started_at = :s WHERE id = :i"),
            {"s": datetime.now(UTC) - timedelta(hours=hours), "i": evaluation_id},
        )


@pytest.fixture
def run(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    check = _check(checks, proposal_id=proposal_id)
    return checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=None
    )


def test_create_and_list_checks_for_a_proposal(checks, proposal_id):
    first = _check(checks, proposal_id=proposal_id, title="first")
    _check(checks, question="Unrelated?", proposal_id=None)
    assert first["status"] == "active"
    assert first["origin"] == "from_proposal"
    assert first["runs_per_check"] == 3
    assert checks.get_check(first["id"], reader=MemoryReader.organisation())["expectations"] == _expectations()
    assert [c["id"] for c in checks.list_checks(proposal_id=proposal_id, reader=MemoryReader.organisation())] == [
        first["id"]
    ]
    assert checks.get_check("mchk_missing", reader=MemoryReader.organisation()) is None


def test_list_checks_filters_by_status_and_item(checks, proposal_id, item_id):
    kept = _check(checks, item_id=item_id, origin="authored")
    gone = _check(checks, item_id=item_id, question="Another?", origin="authored")
    checks.retire_checks(item_id=item_id)
    assert checks.list_checks(item_id=item_id, reader=MemoryReader.organisation()) == []
    assert {c["id"] for c in checks.list_checks(item_id=item_id, status=None, reader=MemoryReader.organisation())} == {
        kept["id"],
        gone["id"],
    }
    assert {
        c["id"] for c in checks.list_checks(item_id=item_id, status="retired", reader=MemoryReader.organisation())
    } == {kept["id"], gone["id"]}


def test_active_checks_for_items_caps_each_item(stores, checks):
    _, items, _ = stores
    _make_item(items, "mem_a")
    _make_item(items, "mem_b")
    for n in range(3):
        _check(checks, item_id="mem_a", question=f"A{n}?", origin="authored")
    _check(checks, item_id="mem_b", question="B?", origin="authored")
    retired = _check(checks, item_id="mem_b", question="B retired?", origin="authored")
    checks.retire_checks(item_id="mem_b")
    rows = checks.active_checks_for_items(["mem_a", "mem_b"], limit=2, reader=MemoryReader.organisation())
    by_item = {}
    for row in rows:
        by_item.setdefault(row["item_id"], []).append(row["id"])
    assert len(by_item["mem_a"]) == 2
    assert by_item.get("mem_b", []) == []
    assert retired["id"] not in {r["id"] for r in rows}
    assert checks.active_checks_for_items([], limit=5, reader=MemoryReader.organisation()) == []


def test_adopting_moves_checks_to_the_item_and_supersedes_the_old_ones(stores, checks, proposal_id, item_id):
    _, items, _ = stores
    old = _check(checks, item_id=item_id, question="Old?", origin="authored")
    fresh = _check(checks, proposal_id=proposal_id)
    with items.transaction() as conn:
        assert checks.adopt_for_item(proposal_id=proposal_id, item_id=item_id, supersede_existing=True, conn=conn) == 1
    assert checks.get_check(old["id"], reader=MemoryReader.organisation())["status"] == "superseded"
    adopted = checks.get_check(fresh["id"], reader=MemoryReader.organisation())
    assert adopted["item_id"] == item_id
    assert adopted["status"] == "active"
    assert [c["id"] for c in checks.list_checks(item_id=item_id, reader=MemoryReader.organisation())] == [fresh["id"]]


def test_adopting_without_superseding_keeps_the_existing_checks_active(stores, checks, proposal_id, item_id):
    _, items, _ = stores
    old = _check(checks, item_id=item_id, question="Old?", origin="authored")
    _check(checks, proposal_id=proposal_id)
    with items.transaction() as conn:
        checks.adopt_for_item(proposal_id=proposal_id, item_id=item_id, supersede_existing=False, conn=conn)
    assert checks.get_check(old["id"], reader=MemoryReader.organisation())["status"] == "active"
    assert len(checks.list_checks(item_id=item_id, reader=MemoryReader.organisation())) == 2


def test_adopting_rewrites_the_candidate_placeholder_to_the_item_id(checks, proposal_id, item_id):
    from src.corporate_memory.candidates import candidate_item_id
    from src.repositories import memory_items_repo

    check = checks.create_check(
        question="Who counts as on bench?",
        expectations={
            "must_contain": ["is_bench"],
            "must_not_contain": [],
            "tables": [],
            "metrics": [],
            "expected_source": {"memory_item": candidate_item_id(proposal_id)},
        },
        runs_per_check=3,
        created_by="memory-check-runner",
        proposal_id=proposal_id,
    )
    with memory_items_repo().transaction() as conn:
        assert checks.adopt_for_item(proposal_id=proposal_id, item_id=item_id, supersede_existing=False, conn=conn) == 1
    adopted = checks.get_check(check["id"], reader=MemoryReader.organisation())
    assert adopted["item_id"] == item_id
    assert adopted["expectations"]["expected_source"] == {"memory_item": item_id}


def test_adopting_leaves_a_foreign_expected_source_alone(stores, checks, proposal_id, item_id):
    _, items, _ = stores
    check = _check(
        checks, proposal_id=proposal_id, expectations=_expectations(expected_source={"memory_item": "mem_other"})
    )
    with items.transaction() as conn:
        checks.adopt_for_item(proposal_id=proposal_id, item_id=item_id, supersede_existing=False, conn=conn)
    assert checks.get_check(check["id"], reader=MemoryReader.organisation())["expectations"]["expected_source"] == {
        "memory_item": "mem_other"
    }


def test_retire_checks_needs_a_scope_and_retires_only_active_ones(checks, proposal_id):
    _check(checks, proposal_id=proposal_id)
    with pytest.raises(ValueError):
        checks.retire_checks()
    assert checks.retire_checks(proposal_id=proposal_id) == 1
    assert checks.retire_checks(proposal_id=proposal_id) == 0


def test_open_evaluation_is_leased_and_refuses_a_second_running_one(checks, proposal_id):
    first = _open(checks, proposal_id)
    assert first["status"] == "running"
    assert first["leased_by"] == "worker-a"
    assert first["lease_expires_at"] > datetime.now(UTC)
    assert first["attempt_count"] == 1
    assert checks.running_evaluation(proposal_id, reader=MemoryReader.organisation())["id"] == first["id"]
    with pytest.raises(sa.exc.IntegrityError):
        _open(checks, proposal_id, leased_by="worker-b")


def test_get_evaluation_round_trips_and_misses_cleanly(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    assert checks.get_evaluation(evaluation["id"], reader=MemoryReader.organisation()) == evaluation
    assert checks.get_evaluation("meval_missing", reader=MemoryReader.organisation()) is None


def test_close_evaluation_only_closes_a_running_one(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    assert (
        checks.close_evaluation(
            evaluation["id"], status="verified", reason="ok", baseline_rate=0.2, candidate_rate=0.9, cost_usd=0.3
        )
        is True
    )
    assert (
        checks.close_evaluation(
            evaluation["id"], status="unverified", reason="late", baseline_rate=None, candidate_rate=None, cost_usd=9
        )
        is False
    )
    closed = checks.latest_evaluation(proposal_id, reader=MemoryReader.organisation())
    assert (closed["status"], closed["reason"], closed["cost_usd"]) == ("verified", "ok", 0.3)
    assert (closed["baseline_rate"], closed["candidate_rate"]) == (0.2, 0.9)
    assert closed["leased_by"] is None and closed["lease_expires_at"] is None
    assert closed["finished_at"] is not None
    assert checks.running_evaluation(proposal_id, reader=MemoryReader.organisation()) is None


def test_close_evaluation_refuses_a_status_that_is_not_a_closing_one(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    with pytest.raises(ValueError):
        checks.close_evaluation(
            evaluation["id"], status="running", reason="x", baseline_rate=None, candidate_rate=None, cost_usd=0
        )


def test_a_closed_evaluation_lets_the_next_one_open_and_counts_them(checks, proposal_id):
    first = _open(checks, proposal_id)
    checks.close_evaluation(
        first["id"], status="abandoned", reason="stuck", baseline_rate=None, candidate_rate=None, cost_usd=0
    )
    second = _open(checks, proposal_id, attempt_count=2)
    assert checks.evaluation_count(proposal_id, reader=MemoryReader.organisation()) == 2
    assert checks.latest_evaluation(proposal_id, reader=MemoryReader.organisation())["id"] == second["id"]
    assert checks.latest_evaluation("prop_missing", reader=MemoryReader.organisation()) is None
    assert checks.evaluation_count("prop_missing", reader=MemoryReader.organisation()) == 0


def test_set_regression_checks_is_stored(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    checks.set_regression_checks(evaluation["id"], ["mchk_1", "mchk_2"])
    assert checks.running_evaluation(proposal_id, reader=MemoryReader.organisation())["regression_check_ids"] == [
        "mchk_1",
        "mchk_2",
    ]


def test_runs_are_ensured_once_per_check_and_arm_and_closed_with_their_result(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    check = _check(checks, proposal_id=proposal_id)
    first = checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=["proposal:x"]
    )
    again = checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=["proposal:x"]
    )
    baseline = checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="baseline", role="proposal", overlay=None
    )
    assert again["id"] == first["id"]
    assert baseline["id"] != first["id"]
    assert first["overlay"] == ["proposal:x"]
    assert baseline["overlay"] is None
    checks.close_run(
        first["id"],
        verdict="pass",
        passes=3,
        attempts=3,
        detail={"why": "all"},
        retrieval_set=[{"id": "mem_1"}],
        attempts_detail=[{"ordinal": 1}],
        knowledge_fingerprint="fp",
        cost_usd=0.12,
    )
    closed = {r["id"]: r for r in checks.runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation())}
    assert len(closed) == 2
    assert closed[first["id"]]["verdict"] == "pass"
    assert closed[first["id"]]["retrieval_set"] == [{"id": "mem_1"}]
    assert closed[first["id"]]["knowledge_fingerprint"] == "fp"
    assert closed[first["id"]]["closed_at"] is not None
    assert closed[baseline["id"]]["verdict"] is None


def _add(checks, run, session_id, ordinal=1):
    return checks.add_attempt(
        session_id=session_id,
        run_id=run["id"],
        evaluation_id=run["evaluation_id"],
        check_id=run["check_id"],
        arm=run["arm"],
        ordinal=ordinal,
        proposal_ids=["prop_x"],
    )


def test_attempts_round_trip_and_mark_materialised(checks, run):
    attempt = _add(checks, run, "sess_1")
    assert attempt["status"] == "running"
    assert attempt["proposal_ids"] == ["prop_x"]
    assert checks.attempt_for_session("sess_1", reader=MemoryReader.organisation())["run_id"] == run["id"]
    assert checks.attempt_for_session("sess_missing", reader=MemoryReader.organisation()) is None
    checks.mark_materialised("sess_1", rules_fingerprint="rf", overlay_fingerprint="of", delivered_ids=["mem_1"])
    checks.mark_materialised("sess_1", rules_fingerprint="rf", overlay_fingerprint="of", delivered_ids=["mem_1"])
    materialised = checks.attempt_for_session("sess_1", reader=MemoryReader.organisation())
    assert (materialised["rules_fingerprint"], materialised["overlay_fingerprint"]) == ("rf", "of")
    assert materialised["detail"]["delivered_ids"] == ["mem_1"]
    checks.finish_attempt("sess_1", status="passed", detail={"verdict": "pass"}, cost_usd=0.05)
    finished = checks.attempt_for_session("sess_1", reader=MemoryReader.organisation())
    assert finished["status"] == "passed"
    assert finished["cost_usd"] == pytest.approx(0.05)
    assert finished["finished_at"] is not None
    assert [a["session_id"] for a in checks.attempts_for_run(run["id"], reader=MemoryReader.organisation())] == [
        "sess_1"
    ]


def test_the_first_materialisation_is_kept_and_a_differing_one_is_flagged(checks, run):
    _add(checks, run, "sess_m")
    checks.mark_materialised("sess_m", rules_fingerprint="rf1", overlay_fingerprint="of1", delivered_ids=["mem_1"])
    first = checks.attempt_for_session("sess_m", reader=MemoryReader.organisation())
    assert (first["rules_fingerprint"], first["overlay_fingerprint"]) == ("rf1", "of1")
    assert first["detail"] == {"delivered_ids": ["mem_1"]}

    checks.mark_materialised("sess_m", rules_fingerprint="rf1", overlay_fingerprint="of1", delivered_ids=["mem_1"])
    assert checks.attempt_for_session("sess_m", reader=MemoryReader.organisation()) == first

    checks.mark_materialised("sess_m", rules_fingerprint="rf2", overlay_fingerprint=None, delivered_ids=["mem_2"])
    changed = checks.attempt_for_session("sess_m", reader=MemoryReader.organisation())
    assert (changed["rules_fingerprint"], changed["overlay_fingerprint"]) == ("rf1", "of1")
    assert changed["detail"] == {"delivered_ids": ["mem_1"], "rematerialised_mismatch": True}


def test_materialising_an_unknown_session_does_nothing(checks):
    checks.mark_materialised("sess_none", rules_fingerprint="rf", overlay_fingerprint=None, delivered_ids=[])
    assert checks.attempt_for_session("sess_none", reader=MemoryReader.organisation()) is None


def test_attempts_for_a_run_come_back_in_ordinal_order(checks, run):
    _add(checks, run, "sess_b", ordinal=2)
    _add(checks, run, "sess_a", ordinal=1)
    assert [a["session_id"] for a in checks.attempts_for_run(run["id"], reader=MemoryReader.organisation())] == [
        "sess_a",
        "sess_b",
    ]


def test_finish_attempt_refuses_a_status_that_is_not_a_result(checks, run):
    _add(checks, run, "sess_1")
    with pytest.raises(ValueError):
        checks.finish_attempt("sess_1", status="running", detail={}, cost_usd=0)


def test_finish_attempt_keeps_what_materialisation_recorded(checks, run):
    _add(checks, run, "sess_keep")
    checks.mark_materialised("sess_keep", rules_fingerprint="rf1", overlay_fingerprint="of1", delivered_ids=["mem_1"])
    checks.mark_materialised("sess_keep", rules_fingerprint="rf2", overlay_fingerprint=None, delivered_ids=["mem_2"])
    checks.finish_attempt("sess_keep", status="failed", detail={"missed": {"must_contain": ["x"]}}, cost_usd=0.02)
    assert checks.attempt_for_session("sess_keep", reader=MemoryReader.organisation())["detail"] == {
        "delivered_ids": ["mem_1"],
        "rematerialised_mismatch": True,
        "missed": {"must_contain": ["x"]},
    }


def test_finish_attempt_never_overwrites_a_takeovers_lease_lost_row(checks, run):
    _add(checks, run, "sess_late")
    checks.mark_materialised("sess_late", rules_fingerprint="rf1", overlay_fingerprint="of1", delivered_ids=["mem_1"])
    checks.abandon_running_attempts(run["evaluation_id"])
    checks.finish_attempt("sess_late", status="passed", detail={"matched": {}}, cost_usd=0.5)
    late = checks.attempt_for_session("sess_late", reader=MemoryReader.organisation())
    assert late["status"] == "error"
    assert late["detail"] == {"delivered_ids": ["mem_1"], "reason": "lease_lost"}
    assert late["cost_usd"] == 0


def _backdate_proposal(engine, proposal_id, *, hours):
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE improvement_proposals SET updated_at = :u WHERE id = :i"),
            {"u": datetime.now(UTC) - timedelta(hours=hours), "i": proposal_id},
        )


def test_requeue_orphaned_evaluations_takes_only_old_evaluating_proposals_without_a_running_evaluation(
    stores, checks, pg_engine_with_schema
):
    proposals = stores[0]

    def evaluating(subject):
        proposal_id = proposals.create(action="create", subject=subject, payload={"statement": subject})["id"]
        proposals.claim_for_evaluation(limit=10)
        return proposal_id

    orphan = evaluating("orphan")
    _backdate_proposal(pg_engine_with_schema, orphan, hours=3)
    fresh = evaluating("fresh orphan")
    running = evaluating("running")
    _open(checks, running)
    _backdate_proposal(pg_engine_with_schema, running, hours=3)
    cutoff = datetime.now(UTC) - timedelta(hours=2)
    assert proposals.requeue_orphaned_evaluations(updated_before=cutoff) == [orphan]
    assert [proposals.get(p, reader=MemoryReader.organisation())["status"] for p in (orphan, fresh, running)] == [
        "drafted",
        "evaluating",
        "evaluating",
    ]
    assert proposals.requeue_orphaned_evaluations(updated_before=cutoff) == []


def test_stale_evaluations_lists_only_running_ones_idle_since_the_cutoff(
    checks, proposal_id, stores, pg_engine_with_schema
):
    proposals, _, _ = stores
    other = proposals.create(action="create", subject="other", payload={"statement": "Other.", "domain_ids": []})["id"]
    idle = _open(checks, proposal_id)
    progressing = _open(checks, other)
    for evaluation in (idle, progressing):
        _backdate(pg_engine_with_schema, evaluation["id"], hours=5)
    _set_lease(pg_engine_with_schema, idle["id"], owner="worker-a", expires_in_seconds=-2 * 3600)
    _set_lease(pg_engine_with_schema, progressing["id"], owner="worker-a", expires_in_seconds=-300)
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    assert [e["id"] for e in checks.stale_evaluations(idle_before=cutoff, reader=MemoryReader.organisation())] == [
        idle["id"]
    ]
    checks.close_evaluation(
        idle["id"], status="abandoned", reason="x", baseline_rate=None, candidate_rate=None, cost_usd=0
    )
    assert checks.stale_evaluations(idle_before=cutoff, reader=MemoryReader.organisation()) == []


def test_a_released_evaluation_records_when_it_last_progressed(checks, proposal_id, pg_engine_with_schema):
    evaluation = _open(checks, proposal_id)
    _backdate(pg_engine_with_schema, evaluation["id"], hours=5)
    checks.release_evaluation(evaluation["id"], owner="worker-a")
    released = checks.get_evaluation(evaluation["id"], reader=MemoryReader.organisation())
    assert released["leased_by"] is None
    assert released["lease_expires_at"] > datetime.now(UTC) - timedelta(minutes=1)
    assert (
        checks.stale_evaluations(idle_before=datetime.now(UTC) - timedelta(hours=1), reader=MemoryReader.organisation())
        == []
    )
    assert [e["id"] for e in checks.leasable_evaluations(limit=5, reader=MemoryReader.organisation())] == [
        evaluation["id"]
    ]
    assert checks.lease_evaluation(evaluation["id"], owner="worker-b", seconds=60) is True
    checks.release_evaluation(evaluation["id"], owner="worker-b", progressed=False)
    assert checks.get_evaluation(evaluation["id"], reader=MemoryReader.organisation())["lease_expires_at"] is None
    assert [
        e["id"]
        for e in checks.stale_evaluations(
            idle_before=datetime.now(UTC) - timedelta(hours=1), reader=MemoryReader.organisation()
        )
    ] == [evaluation["id"]]


def test_only_one_holder_of_an_exclusive_lock_at_a_time(checks):
    with checks.exclusive("memory-check-test") as first:
        with checks.exclusive("memory-check-test") as second:
            assert (first, second) == (True, False)
        with checks.exclusive("another-lock") as other:
            assert other is True
    with checks.exclusive("memory-check-test") as again:
        assert again is True


def test_a_running_but_leased_evaluation_is_never_stale(checks, proposal_id, pg_engine_with_schema):
    evaluation = _open(checks, proposal_id)
    _backdate(pg_engine_with_schema, evaluation["id"], hours=5)
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    _set_lease(pg_engine_with_schema, evaluation["id"], owner="worker-a", expires_in_seconds=600)
    assert checks.stale_evaluations(idle_before=cutoff, reader=MemoryReader.organisation()) == []
    _set_lease(pg_engine_with_schema, evaluation["id"], owner="worker-a", expires_in_seconds=-2 * 3600)
    assert [e["id"] for e in checks.stale_evaluations(idle_before=cutoff, reader=MemoryReader.organisation())] == [
        evaluation["id"]
    ]


def test_a_held_lease_cannot_be_taken_and_an_expired_one_can(checks, proposal_id, pg_engine_with_schema):
    evaluation = _open(checks, proposal_id)
    assert checks.lease_evaluation(evaluation["id"], owner="worker-b", seconds=60) is False
    assert checks.lease_evaluation(evaluation["id"], owner="worker-a", seconds=60) is True
    _set_lease(pg_engine_with_schema, evaluation["id"], owner="worker-a", expires_in_seconds=-5)
    assert checks.lease_evaluation(evaluation["id"], owner="worker-b", seconds=60) is True
    held = checks.running_evaluation(proposal_id, reader=MemoryReader.organisation())
    assert held["leased_by"] == "worker-b"
    assert held["lease_expires_at"] > datetime.now(UTC)
    assert checks.lease_evaluation(evaluation["id"], owner="worker-a", seconds=60) is False


def test_a_lease_can_not_be_taken_on_a_closed_evaluation(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    checks.close_evaluation(
        evaluation["id"], status="verified", reason="ok", baseline_rate=None, candidate_rate=None, cost_usd=0
    )
    assert checks.lease_evaluation(evaluation["id"], owner="worker-a", seconds=60) is False


def test_release_clears_the_lease_only_for_its_owner(checks, proposal_id):
    evaluation = _open(checks, proposal_id)
    checks.release_evaluation(evaluation["id"], owner="worker-b")
    assert checks.running_evaluation(proposal_id, reader=MemoryReader.organisation())["leased_by"] == "worker-a"
    checks.release_evaluation(evaluation["id"], owner="worker-a")
    released = checks.running_evaluation(proposal_id, reader=MemoryReader.organisation())
    assert released["leased_by"] is None and released["lease_expires_at"] <= datetime.now(UTC)
    assert checks.lease_evaluation(evaluation["id"], owner="worker-b", seconds=60) is True


def test_leasable_evaluations_are_the_running_ones_with_a_free_lease_oldest_first(
    checks, proposal_id, stores, pg_engine_with_schema
):
    proposals, _, _ = stores
    second = proposals.create(action="create", subject="b", payload={"statement": "B.", "domain_ids": []})["id"]
    third = proposals.create(action="create", subject="c", payload={"statement": "C.", "domain_ids": []})["id"]
    held = _open(checks, proposal_id)
    expired = _open(checks, second)
    free = _open(checks, third)
    _set_lease(pg_engine_with_schema, expired["id"], owner="worker-a", expires_in_seconds=-60)
    checks.release_evaluation(free["id"], owner="worker-a")
    _backdate(pg_engine_with_schema, expired["id"], hours=3)
    _backdate(pg_engine_with_schema, free["id"], hours=2)
    got = [e["id"] for e in checks.leasable_evaluations(limit=10, reader=MemoryReader.organisation())]
    assert got == [expired["id"], free["id"]]
    assert held["id"] not in got
    assert [e["id"] for e in checks.leasable_evaluations(limit=1, reader=MemoryReader.organisation())] == [
        expired["id"]
    ]


def test_abandoning_marks_only_the_running_attempts_as_lease_lost(checks, run):
    _add(checks, run, "sess_running", ordinal=1)
    _add(checks, run, "sess_done", ordinal=2)
    checks.finish_attempt("sess_done", status="passed", detail={"verdict": "pass"}, cost_usd=0.1)
    assert checks.abandon_running_attempts(run["evaluation_id"]) == 1
    running = checks.attempt_for_session("sess_running", reader=MemoryReader.organisation())
    assert running["status"] == "error"
    assert running["detail"] == {"reason": "lease_lost"}
    assert checks.attempt_for_session("sess_done", reader=MemoryReader.organisation())["status"] == "passed"
    assert checks.abandon_running_attempts(run["evaluation_id"]) == 0


def test_closing_on_a_shared_connection_rolls_back_with_it(stores, checks, proposal_id):
    proposals, items, _ = stores
    proposals.claim_for_evaluation(limit=1)
    evaluation = _open(checks, proposal_id)

    class Abort(Exception):
        pass

    with pytest.raises(Abort), items.transaction() as conn:
        assert (
            checks.close_evaluation(
                evaluation["id"],
                status="verified",
                reason="ok",
                baseline_rate=None,
                candidate_rate=None,
                cost_usd=0,
                conn=conn,
            )
            is True
        )
        assert proposals.finish_evaluation(proposal_id, status="verified", conn=conn) is True
        raise Abort()
    assert checks.running_evaluation(proposal_id, reader=MemoryReader.organisation())["id"] == evaluation["id"]
    assert proposals.get(proposal_id, reader=MemoryReader.organisation())["status"] == "evaluating"

    with items.transaction() as conn:
        checks.close_evaluation(
            evaluation["id"],
            status="verified",
            reason="ok",
            baseline_rate=None,
            candidate_rate=None,
            cost_usd=0,
            conn=conn,
        )
        proposals.finish_evaluation(proposal_id, status="verified", conn=conn)
    assert checks.running_evaluation(proposal_id, reader=MemoryReader.organisation()) is None
    assert proposals.get(proposal_id, reader=MemoryReader.organisation())["status"] == "verified"


def _backdate_run(engine, run_id, *, hours):
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_check_runs SET created_at = :s WHERE id = :i"),
            {"s": datetime.now(UTC) - timedelta(hours=hours), "i": run_id},
        )


def test_runs_for_check_lists_one_checks_runs_newest_first_across_evaluations(
    checks, proposal_id, pg_engine_with_schema
):
    check = _check(checks, proposal_id=proposal_id)
    other = _check(checks, proposal_id=proposal_id, question="Other?")
    first = _open(checks, proposal_id)
    old = checks.ensure_run(
        evaluation_id=first["id"], check_id=check["id"], arm="baseline", role="proposal", overlay=None
    )
    checks.ensure_run(evaluation_id=first["id"], check_id=other["id"], arm="baseline", role="proposal", overlay=None)
    _backdate_run(pg_engine_with_schema, old["id"], hours=2)
    checks.close_evaluation(
        first["id"], status="unverified", reason="no_lift", baseline_rate=0.5, candidate_rate=0.5, cost_usd=0.0
    )
    second = _open(checks, proposal_id)
    new = checks.ensure_run(
        evaluation_id=second["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=None
    )
    assert [r["id"] for r in checks.runs_for_check(check["id"], reader=MemoryReader.organisation())] == [
        new["id"],
        old["id"],
    ]
    assert [r["id"] for r in checks.runs_for_check(check["id"], limit=1, reader=MemoryReader.organisation())] == [
        new["id"]
    ]
    assert checks.runs_for_check("mchk_missing", reader=MemoryReader.organisation()) == []


def test_list_checks_in_domains_keeps_checks_whose_every_source_is_in_one(stores, checks):
    proposals, items, _ = stores
    from src.repositories import memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    finance_proposal = proposals.create(
        action="create", subject="a", payload={"statement": "A.", "domain_ids": ["md_finance"]}
    )["id"]
    data_proposal = proposals.create(
        action="create", subject="b", payload={"statement": "B.", "domain_ids": ["md_data"]}
    )["id"]
    unassigned_proposal = proposals.create(action="create", subject="c", payload={"statement": "C."})["id"]
    finance_item = _make_item(items, "mem_fin")["id"]
    data_item = items.create_item(
        item_id="mem_data",
        title="data",
        statement="Data.",
        entities=[],
        scope="all",
        domain_ids=["md_data"],
        provenance="proposal",
        proposal_id=None,
        created_by="u1",
    )["id"]
    on_finance_proposal = _check(checks, proposal_id=finance_proposal)
    on_finance_item = _check(checks, item_id=finance_item, origin="authored")
    on_data_proposal_and_finance_item = _check(checks, proposal_id=data_proposal, item_id=finance_item)
    _check(checks, proposal_id=data_proposal)
    _check(checks, item_id=data_item, origin="authored")
    _check(checks, proposal_id=unassigned_proposal)
    orphan = _check(checks, question="Orphan?")
    visible = {c["id"] for c in checks.list_checks(domain_ids=["md_finance"], reader=MemoryReader.organisation())}
    assert visible == {on_finance_proposal["id"], on_finance_item["id"]}
    both = {
        c["id"] for c in checks.list_checks(domain_ids=["md_finance", "md_data"], reader=MemoryReader.organisation())
    }
    assert on_data_proposal_and_finance_item["id"] in both
    assert checks.list_checks(domain_ids=[], reader=MemoryReader.organisation()) == []
    everything = {c["id"] for c in checks.list_checks(domain_ids=None, reader=MemoryReader.organisation())}
    assert len(everything) == 6 and orphan["id"] not in everything
