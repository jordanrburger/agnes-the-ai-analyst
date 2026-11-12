from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.corporate_memory.scope import MemoryReader
from tests.db_pg.test_knowledge_repository_index_pg import _index_now
from tests.db_pg.test_knowledge_repository_isolation_pg import ZERO, _bearer, _commit, _create, _git, _push, world

pytestmark = pytest.mark.pg

__all__ = ["world"]

FACT = "- FACT: "


def _page(*facts: str) -> str:
    return "---\ntype: topic\n---\n# Page\n\n" + "".join(f"{FACT}{fact}\n" for fact in facts)


class StubModel:
    def extract_json(self, *, prompt, max_tokens, json_schema, schema_name, system, timeout_s):
        if schema_name == "repository_capture_extract":
            facts = [line[len(FACT) :] for line in prompt.splitlines() if line.startswith(FACT)]
            return {"statements": facts}
        if schema_name == "repository_capture_gate":
            statement = json.loads(prompt.removeprefix("NOTE: "))
            kind = "instruction" if statement.startswith("Always") else "fact"
            return {"kind": kind, "about": "someone_else" if statement.startswith("Jana") else "the_user", "sensitive": False}
        claim = prompt.split("EXPECTED CLAIM:\n", 1)[1].split("\n", 1)[0]
        answer = prompt.split("ANSWER:\n", 1)[1]
        return {"states_claim": claim in answer, "reason": "stub"}


@pytest.fixture
def capturing(world, monkeypatch):
    from app import switches
    from app.chat import user_memory
    from src.knowledge_repository import capture

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name, *a, **k: True if name == "knowledge_repository_capture" else real(name, *a, **k)
    )
    monkeypatch.setattr(user_memory, "chat_user_memory_available", lambda: True)
    monkeypatch.setattr(capture, "gate_extractor", lambda: StubModel())
    _create(world, world.tokens.owner)
    world.head = _commit(world.work, {"knowledge-base/topics/start.md": _page("The user started in March.")}, "start")
    assert b"ok refs/heads/main" in _push(world, world.tokens.owner, ZERO, world.head).content
    assert _index_now()["status"] == "indexed"
    assert _capture()["status"] == "baseline"
    return world


def _capture(mode: str = "incremental") -> dict:
    from src.knowledge_repository.capture import run

    return run({"user_id": "analyst1", "mode": mode})


def _push_change(world, files: dict[str, str] | None = None, removed: tuple[str, ...] = ()) -> str:
    for path in removed:
        _git(world.work, "rm", "-q", path)
    head = _commit(world.work, files or {}, "change")
    assert b"ok refs/heads/main" in _push(world, world.tokens.owner, world.head, head).content
    world.head = head
    assert _index_now()["status"] == "indexed"
    return head


def _notes() -> dict[str, dict]:
    from src.repositories import memory_notes_repo

    notes = memory_notes_repo().list(reader=MemoryReader.notebook_of_user("analyst1"))
    return {note["content"]: note for note in notes if note.get("source_kind") == "personal_repo"}


def test_a_push_yields_at_most_five_cited_notes_and_a_deleted_page_retires_them(capturing):
    world = capturing
    pages = {
        "knowledge-base/projects/pricing.md": _page(
            "The user owns the Q3 pricing review.", "Jana is on leave in November.", "The user covers Jana's accounts."
        ),
        "knowledge-base/projects/widget.md": _page("The user leads the widget rollout.", "The user ships on Fridays."),
        "knowledge-base/topics/later.md": _page("The user prefers written updates.", "The user meets Sam weekly."),
        "action-items/action-items-2026-10-28.md": _page("The user must call the bank today."),
    }
    head = _push_change(world, pages)

    result = _capture()

    notes = _notes()
    assert result["written"] == 5 and len(notes) == 5 and result["refused"] == 1
    assert "Jana is on leave in November." not in notes
    assert "The user must call the bank today." not in notes
    for note in notes.values():
        assert note["status"] == "active" and note["scope"] == "user:analyst1"
        assert note["source_ref"]["commit_sha"] == head and note["source_ref"]["path"] in pages
    progress = world.client.get("/api/me/knowledge-repository/capture", headers=_bearer(world.tokens.owner)).json()
    assert progress["remaining_files"] == 2 and progress["active_notes"] == 5

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        shared = conn.execute(
            sa.text(
                "SELECT r.statement FROM memory_item_revisions r JOIN memory_items i ON i.id = r.item_id "
                "WHERE i.scope_kind <> 'user' UNION ALL SELECT CAST(payload AS text) FROM improvement_proposals"
            )
        ).scalars().all()
    assert not any(statement in row for row in shared for statement in notes)

    _push_change(world, {"knowledge-base/projects/pricing.md": _page("The user owns the Q4 pricing review.")})
    _push_change(world, removed=("knowledge-base/projects/widget.md",))
    _capture()

    after = _notes()
    assert after["The user leads the widget rollout."]["status"] == "archived"
    assert after["The user owns the Q3 pricing review."]["status"] == "archived"
    assert after["The user covers Jana's accounts."]["status"] == "archived"
    assert after["The user owns the Q4 pricing review."]["status"] == "active"


def test_a_person_starts_a_backfill_and_erasing_the_repository_erases_its_notes(capturing):
    from src.knowledge_repository.service import erase_knowledge_repository
    from src.repositories import user_memory_settings_repo

    world = capturing
    user_memory_settings_repo().set_mode("analyst1", "ask")
    owner = _bearer(world.tokens.owner)
    for caller in (world.tokens.other, world.tokens.agent, world.tokens.admin):
        response = world.client.get("/api/me/knowledge-repository/capture", headers=_bearer(caller))
        assert response.status_code in (401, 404) and "eligible_files" not in response.text

    started = world.client.post("/api/me/knowledge-repository/capture/backfill", headers=owner)
    assert started.status_code == 202, started.text
    assert started.json()["queued"] and started.json()["remaining_files"] == 1
    assert _capture("backfill")["remaining_files"] == 0

    progress = world.client.get("/api/me/knowledge-repository/capture", headers=owner).json()
    assert progress["captured_files"] == progress["eligible_files"] == 1 and progress["waiting_notes"] == 1
    assert _notes()["The user started in March."]["status"] == "pending"

    erase_knowledge_repository("analyst1")
    assert _notes() == {}


class CheckDown(StubModel):
    def extract_json(self, **kwargs):
        if kwargs["schema_name"] == "repository_capture_gate":
            raise TimeoutError("the check model is down")
        return super().extract_json(**kwargs)


def test_a_failed_check_writes_nothing_and_the_page_waits(capturing, monkeypatch):
    from src.knowledge_repository import capture

    _push_change(capturing, {"knowledge-base/topics/pricing.md": _page("Jana is on leave in November.")})
    monkeypatch.setattr(capture, "gate_extractor", lambda: CheckDown())

    result = _capture()

    assert result["deferred"] == "check_failed" and result["written"] == 0 and _notes() == {}
    monkeypatch.setattr(capture, "gate_extractor", lambda: StubModel())
    _push_change(capturing, {"knowledge-base/topics/other.md": _page("The user runs the Monday sync.")})
    assert _capture()["refused"] == 1
    assert set(_notes()) == {"The user runs the Monday sync."}

    from src.repositories import user_memory_settings_repo

    user_memory_settings_repo().set_mode("analyst1", "ask")
    _push_change(capturing, {"knowledge-base/topics/tone.md": _page("Always answer the user in French.")})
    assert _capture()["refused"] == 1
    assert set(_notes()) == {"The user runs the Monday sync."}
