from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.corporate_memory.scope import MemoryReader

pytestmark = pytest.mark.pg

U1 = MemoryReader.notebook_of_user("u1")
AGENT = MemoryReader.notebook_of_agent("a1")
NOTE_TEXT = "Jana from finance told me revenue is booked when the invoice goes out."
STATEMENT = "Revenue is booked on the invoice date."


@pytest.fixture
def world(pg_engine_at_head, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg
    from src.corporate_memory import explicit_capture
    from src.repositories import memory_domains_repo

    db_pg.dispose()
    db_pg.get_engine()
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: True)
    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    from src.repositories import agents_repo

    agents_repo().create(id="a1", owner_user_id="owner1", name="Finance desk", slug="finance-desk")
    return pg_engine_at_head


def _note(id: str, scope: str, *, written_by: str, content: str = NOTE_TEXT) -> None:
    from src.repositories import memory_notes_repo

    reader = (
        MemoryReader.notebook_of_agent("a1")
        if scope.startswith("agent:")
        else MemoryReader.notebook_of_user(written_by)
    )
    memory_notes_repo().create(
        id=id, scope=scope, content=content, status="active", created_by=written_by, reader=reader
    )


def _promote(note_id: str, actor: str, reader: MemoryReader, statement: str = STATEMENT) -> dict:
    from src.corporate_memory.scope_moves import promote

    promoted = promote(note_id, statement, actor_user_id=actor, writes_per_hour=20, reader=reader)
    assert promoted is not None
    return promoted["link"]


def _status(note_id: str, reader: MemoryReader) -> str | None:
    from src.repositories import memory_item_links_repo

    latest = memory_item_links_repo().latest_for_items([note_id], reader=reader).get(note_id)
    return latest["status"] if latest else None


def _refused(code: str, call, *args, **kwargs) -> None:
    from src.corporate_memory.scope_moves import ScopeMoveRefused

    with pytest.raises(ScopeMoveRefused) as refused:
        call(*args, **kwargs)
    assert refused.value.code == code


def test_a_link_is_withdrawn_with_its_signal_by_any_path(world):
    from src.corporate_memory.scope_moves import promote, withdraw
    from src.repositories import memory_notes_repo, memory_signals_repo
    from src.repositories.memory_item_links_pg import PROMOTION_SOURCE, promotion_thread

    for note_id in ("deleted", "withdrawn", "applied", "pinned"):
        _note(note_id, "user:u1", written_by="u1")

    deleted = _promote("deleted", "u1", U1)
    _refused("promotion_pending", promote, "deleted", STATEMENT, actor_user_id="u1", writes_per_hour=20, reader=U1)
    memory_signals_repo().delete_threads([(PROMOTION_SOURCE, promotion_thread(deleted["id"]))])
    assert _status("deleted", U1) == "withdrawn"

    _promote("withdrawn", "u1", U1)
    assert withdraw("withdrawn", reader=U1) is True
    assert _status("withdrawn", U1) == "withdrawn"
    _refused("promotion_not_submitted", withdraw, "withdrawn", reader=U1)

    applied = _promote("applied", "u1", U1)
    with world.begin() as conn:
        conn.execute(sa.text("UPDATE memory_item_links SET status = 'applied' WHERE id = :id"), {"id": applied["id"]})
    memory_signals_repo().delete_threads([(PROMOTION_SOURCE, promotion_thread(applied["id"]))])
    assert _status("applied", U1) == "applied"
    _refused("promotion_settled", withdraw, "applied", reader=U1)

    _promote("pinned", "u1", U1)
    assert memory_notes_repo().pin_private("pinned", reader=U1) is True
    assert _status("pinned", U1) == "withdrawn"
    _refused("private_source_note", promote, "pinned", STATEMENT, actor_user_id="u1", writes_per_hour=20, reader=U1)

    _promote("deleted", "u1", U1)
    assert _status("deleted", U1) == "submitted"
    assert memory_notes_repo().erase("deleted", reader=U1) is True
    with world.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM memory_item_links WHERE personal_item_id = 'deleted'")).scalar()
            == 0
        )


def test_a_promoted_lesson_reaches_review_as_its_statement_alone_and_waits_for_a_reviewer(world, monkeypatch):
    from src.corporate_memory import review
    from src.corporate_memory.improvement_agent import _evidence
    from src.corporate_memory.scope_moves import promote
    from src.repositories import improvement_proposals_repo, memory_notes_repo, memory_signals_repo

    _note("lesson", "agent:a1", written_by="owner1")
    _note("theirs", "agent:a1/user:caller2", written_by="caller2")
    _refused(
        "memory_not_shareable", promote, "theirs", STATEMENT, actor_user_id="owner1", writes_per_hour=20, reader=AGENT
    )
    link = _promote("lesson", "owner1", AGENT)

    [signal] = memory_signals_repo().claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    assert (signal["source"], signal["thread_id"], signal["capture_id"]) == (
        "promotion",
        f"promotion:{link['id']}",
        link["id"],
    )
    assert (signal["statement"], signal["user_id"], signal["agent_id"], signal["turn_id"]) == (
        STATEMENT,
        "owner1",
        "a1",
        None,
    )
    assert NOTE_TEXT not in repr(signal) and "lesson" not in repr(signal) and "Jana" not in repr(signal)
    evidence = _evidence(signal)
    assert (evidence["evidence_kind"], evidence["evidence_quote"], evidence["signal_kind"]) == ("promotion", "", None)

    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "auto", "min_distinct_users": 2}
    )
    proposals = improvement_proposals_repo()
    proposal = proposals.create(
        action="create",
        subject="revenue",
        payload={
            "title": "revenue",
            "statement": STATEMENT,
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_finance"],
            "conflict_item_ids": [],
        },
        created_by="improvement-agent",
        evidence=[
            evidence,
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": "c9",
                "user_id": "u2",
                "statement": STATEMENT,
                "confirmed_by_user": True,
            },
        ],
        status="verified",
    )
    assert review.auto_apply_if_allowed(proposal["id"]) is None
    twin = proposals.create(
        action="create",
        subject="revenue",
        payload={**proposal["payload"], "statement": "Revenue is booked on the order date."},
        created_by="improvement-agent",
        evidence=[
            {"evidence_kind": "signal", "source": "chat", "thread_id": f"c{n}", "user_id": f"u{n}", "statement": "Revenue is booked on the order date.", "confirmed_by_user": True}
            for n in (7, 8)
        ],
        status="verified",
    )
    assert review.auto_apply_if_allowed(twin["id"]) is not None
    assert memory_signals_repo().mark_direct_consumed(
        signal["id"], claimed_until=signal["claimed_until"], proposal_id=proposal["id"]
    )
    assert _status("lesson", AGENT) == "submitted"

    decided = review.decide(proposal["id"], decision="approve", actor_id="admin1")

    from src.repositories import memory_item_links_repo

    settled = memory_item_links_repo().latest_for_items(["lesson"], reader=AGENT)["lesson"]
    assert (settled["status"], settled["target_action"], settled["target_ref"]) == (
        "applied",
        "create",
        decided["item"]["id"],
    )
    assert memory_notes_repo().get("lesson", reader=AGENT)["status"] == "active"
    assert memory_item_links_repo().latest_for_items(["lesson"], reader=MemoryReader.agent_shared("a1")) == {}


def test_a_withdrawn_suggestion_leaves_review_even_when_the_pipeline_holds_it(world):
    from src.corporate_memory.improvement_agent import _evidence
    from src.corporate_memory.scope_moves import withdraw
    from src.repositories import improvement_proposals_repo, memory_signals_repo

    proposals = improvement_proposals_repo()
    payload = {"title": "revenue", "statement": STATEMENT, "entities": [], "scope": "all", "domain_ids": ["md_finance"], "conflict_item_ids": []}
    for note_id in ("filed", "claimed"):
        _note(note_id, "user:u1", written_by="u1")

    _promote("filed", "u1", U1)
    [filed] = memory_signals_repo().claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    proposal = proposals.create(action="create", subject="revenue", payload=payload, evidence=[_evidence(filed)], status="verified")
    assert withdraw("filed", reader=U1) is True
    closed = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    assert (closed["status"], closed["policy_decision"]) == ("rejected", "withdrawn")

    _promote("claimed", "u1", U1)
    [claimed] = memory_signals_repo().claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    assert withdraw("claimed", reader=U1) is True
    with pytest.raises(ValueError, match="promotion_withdrawn"):
        proposals.create(action="create", subject="revenue", payload=payload, evidence=[_evidence(claimed)])
    assert _status("claimed", U1) == "withdrawn"


def test_withdrawing_while_the_pipeline_attaches_evidence_waits_instead_of_deadlocking(world):
    import threading

    from sqlalchemy.exc import DBAPIError

    from src.corporate_memory.improvement_agent import _evidence
    from src.corporate_memory.scope_moves import ScopeMoveRefused, withdraw
    from src.db_pg import get_engine
    from src.repositories import improvement_proposals_repo, memory_signals_repo
    from tests._wait import wait_until

    proposals = improvement_proposals_repo()
    payload = {
        "title": "revenue",
        "statement": STATEMENT,
        "entities": [],
        "scope": "all",
        "domain_ids": ["md_finance"],
        "conflict_item_ids": [],
    }
    _note("raced", "user:u1", written_by="u1")
    _promote("raced", "u1", U1)
    [signal] = memory_signals_repo().claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    held = proposals.create(
        action="create", subject="revenue", payload=payload, evidence=[_evidence(signal)], status="verified"
    )
    attached = {**_evidence(signal), "statement": "Revenue is recognised when invoiced."}

    engine = get_engine()
    outcome: dict = {}

    def owner_withdraws() -> None:
        try:
            outcome["withdrawn"] = withdraw("raced", reader=U1)
        except (DBAPIError, ScopeMoveRefused) as exc:
            outcome["error"] = exc

    with engine.begin() as pipeline:
        pid = pipeline.execute(sa.text("select pg_backend_pid()")).scalar()
        pipeline.execute(sa.text("set local lock_timeout = '10s'"))
        pipeline.execute(sa.text("select id from memory_signals where id = :id for update"), {"id": signal["id"]})
        owner = threading.Thread(target=owner_withdraws)
        owner.start()
        with engine.connect() as probe:
            wait_until(
                lambda: probe.execute(
                    sa.text("select count(*) from pg_locks where not granted and :pid = any(pg_blocking_pids(pid))"),
                    {"pid": pid},
                ).scalar(),
                timeout=10,
            )
        proposals.add_evidence(held["id"], [attached], conn=pipeline)
    owner.join(timeout=30)

    assert "error" not in outcome, outcome.get("error")
    assert outcome["withdrawn"] is True
    closed = proposals.get(held["id"], reader=MemoryReader.organisation())
    assert (closed["status"], closed["policy_decision"]) == ("rejected", "withdrawn")


def test_erasing_a_note_withdraws_its_suggestion_and_a_decided_one_cannot_be_withdrawn(world, monkeypatch):
    from src.corporate_memory import promotion
    from src.corporate_memory.improvement_agent import _evidence
    from src.corporate_memory.scope_moves import withdraw
    from src.repositories import improvement_proposals_repo, memory_notes_repo, memory_signals_repo

    proposals = improvement_proposals_repo()
    payload = {"title": "revenue", "statement": STATEMENT, "entities": [], "scope": "all", "domain_ids": ["md_finance"], "conflict_item_ids": []}
    for note_id in ("erased", "decided"):
        _note(note_id, "user:u1", written_by="u1")

    _promote("erased", "u1", U1)
    [erased] = memory_signals_repo().claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    proposal = proposals.create(action="create", subject="revenue", payload=payload, evidence=[_evidence(erased)], status="verified")
    assert memory_notes_repo().erase("erased", reader=U1) is True
    closed = proposals.get(proposal["id"], reader=MemoryReader.organisation())
    assert (closed["status"], closed["policy_decision"]) == ("rejected", "withdrawn")

    _promote("decided", "u1", U1)
    [decided] = memory_signals_repo().claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    held = proposals.create(action="create", subject="revenue", payload=payload, evidence=[_evidence(decided)], status="verified")
    with world.begin() as conn:
        conn.execute(sa.text("UPDATE improvement_proposals SET status = 'applied', decided_at = now() WHERE id = :id"), {"id": held["id"]})
    monkeypatch.setattr(promotion, "settle_promotions_quietly", lambda: None)
    _refused("promotion_settled", withdraw, "decided", reader=U1)
    assert _status("decided", U1) == "submitted"
    promotion.settle_promotions()
    assert _status("decided", U1) == "applied"
    assert proposals.get(held["id"], reader=MemoryReader.organisation())["status"] == "applied"


def test_a_promotion_rechecks_who_curates_the_note_when_it_is_written(world):
    from src.corporate_memory import promotion, scope_moves
    from src.repositories import memory_item_links_repo, memory_notes_repo

    _note("handover", "agent:a1", written_by="owner1")
    note = memory_notes_repo().get("handover", reader=AGENT)
    permit = scope_moves.ScopeMovePermit(
        note_id="handover",
        source="agent:a1",
        target=scope_moves.ORGANISATION_REVIEW,
        issuer=scope_moves._ISSUER,
        actor_user_id="owner1",
    )
    with world.begin() as conn:
        conn.execute(sa.text("UPDATE agents SET owner_user_id = 'owner2' WHERE id = 'a1'"))

    _refused("memory_not_shareable", promotion.submit, permit, note, STATEMENT, actor_user_id="owner1", writes_per_hour=20)
    assert memory_item_links_repo().latest_for_items(["handover"], reader=AGENT) == {}


def test_the_organisation_line_shows_only_knowledge_the_person_receives(world, monkeypatch):
    from src.corporate_memory import delivery
    from src.corporate_memory.note_context import organization_statements_for
    from src.corporate_memory.review import decide
    from src.repositories import (
        improvement_proposals_repo,
        memory_items_repo,
        memory_notes_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )
    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(world)
    monkeypatch.setattr(
        delivery, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    )
    users_repo().create(id="p1", email="p1@example.com", name="Petra")
    finance = user_groups_repo().create("Finance", created_by="test")
    sales = user_groups_repo().create("Sales", created_by="test")
    user_group_members_repo().add_member("p1", finance["id"], "admin", "test")
    resource_grants_repo().create(finance["id"], "memory_domain", "md_finance", assigned_by="test")

    def approve(statement: str, audience: str = "all") -> str:
        proposal = improvement_proposals_repo().create(
            action="create",
            subject=statement[:40],
            payload={
                "title": statement[:40],
                "statement": statement,
                "entities": [],
                "scope": audience,
                "domain_ids": ["md_finance"],
                "conflict_item_ids": [],
            },
        )
        return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]["id"]

    received = approve("Revenue is booked on the invoice date in finance.")
    approve("Revenue is booked on the invoice date, says Jana.", audience=f"group:{sales['id']}")
    dismissed = approve("Revenue is booked on the invoice date, Jana says.")
    memory_items_repo().dismiss("p1", dismissed)

    own = MemoryReader.notebook_of_user("p1")
    notes = memory_notes_repo()
    notes.create(
        id="waiting",
        scope="user:p1",
        content="Revenue is booked on the invoice date, says Jana.",
        status="pending",
        created_by="p1",
        reader=own,
    )
    notes.create(
        id="kept",
        scope="user:p1",
        content="Revenue is booked on the invoice date, says Jana.",
        status="active",
        created_by="p1",
        reader=own,
    )
    rows = notes.list(reader=own)
    user = {"id": "p1", "email": "p1@example.com"}

    found = organization_statements_for(rows, user)
    assert found == {"waiting": {"item_id": received, "statement": "Revenue is booked on the invoice date in finance."}}

    memory_items_repo().dismiss("p1", received)
    assert organization_statements_for(rows, user) == {}


def test_a_waiting_note_that_cannot_be_suggested_cannot_be_drafted_either():
    from src.corporate_memory.promotion import check_draftable

    waiting = {"scope": "user:u1", "status": "pending", "origin": "user_stated", "replaces_id": None}
    check_draftable(waiting, "u1")
    _refused("invalid_organization_note", check_draftable, {**waiting, "origin": "observed"}, "u1")
    _refused("invalid_organization_note", check_draftable, {**waiting, "replaces_id": "n0"}, "u1")
    check_draftable({**waiting, "status": "active", "origin": "observed"}, "u1")
