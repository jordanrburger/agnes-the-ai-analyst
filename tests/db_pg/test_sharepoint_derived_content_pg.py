from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from unittest.mock import patch

import pytest
import sqlalchemy as sa

from src.sharepoint_access import dependencies, read_model
from src.sharepoint_access.dependencies import FileSet, SubjectKind
from tests.db_pg._memory_check_util import DraftingExtractor
from tests.db_pg.test_graph_audience import (  # noqa: F401
    _admin_user,
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
    pg_env,
)
from tests.db_pg.test_memory_worked_example_pg import (  # noqa: F401
    TAUGHT,
    RecordedDecision,
    _check,
    _executor,
    _improve,
    _teach,
    _the_proposal,
    world,
)

pytestmark = pytest.mark.pg

SP_FILE = ("f_sp", "sha_sp")


def _document_mode(monkeypatch, on: bool = True) -> None:
    monkeypatch.setattr(read_model, "current", lambda: "document" if on else "collection")


def _sharepoint_corpus() -> None:
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_sp", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_sp", file_id="f_sp", sha256="sha_sp")
    _seed_corpus_file(corpus_id="col_sp", file_id="f_up", sha256="sha_up")
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = 'f_sp'"))


def _chat(session_id: str, user_email: str, turn_id: str | None) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("INSERT INTO chat_sessions (id, user_email, surface) VALUES (:id, :email, 'web')"),
            {"id": session_id, "email": user_email},
        )
        conn.execute(
            sa.text(
                "INSERT INTO chat_messages (id, session_id, role, content, turn_id) "
                "VALUES (:id, :sid, 'user', 'q', :turn)"
            ),
            {"id": f"m_{session_id}", "sid": session_id, "turn": turn_id},
        )


def _mark_turn(session_id: str, turn_id: str, files) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_messages SET turn_id = :turn WHERE session_id = :sid"),
            {"turn": turn_id, "sid": session_id},
        )
    dependencies.record(SubjectKind.CHAT_TURN, turn_id, files)


def test_any_unknown_row_makes_the_subject_unknown():
    rows = [
        {"record_kind": "none", "corpus_file_id": None, "sha256": None},
        {"record_kind": "file", "corpus_file_id": "f_sp", "sha256": "sha_sp"},
        {"record_kind": "unknown", "corpus_file_id": None, "sha256": None},
    ]
    assert dependencies._decode(rows) == dependencies.UNKNOWN
    assert dependencies._decode(rows[:2]) == FileSet(frozenset({SP_FILE}))


class _Extractor:
    _model = "fake"

    def __init__(self):
        self.prompts: list[str] = []

    def extract_json(self, prompt, **_kwargs):
        self.prompts.append(prompt)
        return {"markdown": f"digest {len(self.prompts)}"}


@pytest.mark.parametrize("mode", ["document", "collection"])
def test_a_digest_records_its_sharepoint_files_and_feeds_forward_only_as_the_mode_allows(pg_env, monkeypatch, mode):
    from src.knowledge_digests import run_digest_pass
    from src.repositories import knowledge_digests_repo
    from src.sharepoint_access.manifest import digest_subject_id

    _sharepoint_corpus()
    _document_mode(monkeypatch, mode == "document")
    chunks = {"col_sp": [{"id": "c1", "file_id": "f_sp", "text": "sp"}, {"id": "c2", "file_id": "f_up", "text": "up"}]}
    fingerprint = {"col_sp": "v1"}
    repo = knowledge_digests_repo()
    repo.create(slug="d", title="D", instructions="sum", source_corpus_ids=["col_sp"], created_by="uploader1")
    extractor = _Extractor()
    with (
        patch("src.knowledge_digests._list_chunks", lambda cid: list(chunks[cid])),
        patch("src.knowledge_digests._corpus_fingerprint", lambda cid: fingerprint[cid]),
        patch("src.knowledge_digests._make_extractor", lambda: extractor),
    ):
        run_digest_pass()
        [first] = repo.list()
        assert dependencies.files_for(SubjectKind.DIGEST_VERSION, [digest_subject_id(first)]).files == {SP_FILE}

        chunks["col_sp"] = [{"id": "c2", "file_id": "f_up", "text": "up"}]
        fingerprint["col_sp"] = "v2"
        run_digest_pass()
        [second] = repo.list()

    recorded = dependencies.files_for(SubjectKind.DIGEST_VERSION, [digest_subject_id(second)]).files
    if mode == "document":
        assert "Previous digest output" not in extractor.prompts[1]
        assert recorded == frozenset()
    else:
        assert "digest 1" in extractor.prompts[1]
        assert recorded == {SP_FILE}


def test_auto_apply_waits_for_the_chat_marks_and_the_item_carries_their_files(world, monkeypatch):
    from src.corporate_memory.review import auto_apply_if_allowed
    from src.repositories import improvement_proposals_repo, memory_items_repo
    from src.sharepoint_access.manifest import memory_revision_subject_id, readable_memory_items
    from src.sharepoint_access.scope import read_scope_for_user

    _sharepoint_corpus()
    _document_mode(monkeypatch)
    world.config["approval_policy"] = "auto"
    _chat("teach-1", "fin1@test.com", "t1")
    dependencies.record(SubjectKind.CHAT_TURN, "t1", [SP_FILE])
    _chat("teach-2", "fin2@test.com", None)
    decisions = RecordedDecision()
    _teach("teach-1", "fin1")
    _improve(decisions)
    _teach("teach-2", "fin2")
    _improve(decisions)
    _check(_executor(), DraftingExtractor())
    proposal = _the_proposal()
    assert proposal["status"] == "verified"

    _mark_turn("teach-2", "t2", [])
    assert auto_apply_if_allowed(proposal["id"]) is not None
    assert improvement_proposals_repo().get(proposal["id"], reader=MemoryReader.organisation())["status"] == "applied"
    [item] = [i for i in memory_items_repo().list_active_for_delivery(reader=MemoryReader.organisation()) if i.get("proposal_id") == proposal["id"]]
    assert item["statement"] == TAUGHT
    files = dependencies.files_for(SubjectKind.MEMORY_REVISION, [memory_revision_subject_id(item)])
    assert files == FileSet(frozenset({SP_FILE}))
    assert readable_memory_items(read_scope_for_user({"id": "fin1"}), [item]) == []


def test_collection_mode_auto_applies_as_today_with_unknown_marks(world, monkeypatch):
    from src.repositories import improvement_proposals_repo

    _document_mode(monkeypatch, False)
    world.config["approval_policy"] = "auto"
    _chat("teach-1", "fin1@test.com", None)
    _chat("teach-2", "fin2@test.com", None)
    decisions = RecordedDecision()
    _teach("teach-1", "fin1")
    _improve(decisions)
    _teach("teach-2", "fin2")
    _improve(decisions)
    _check(_executor(), DraftingExtractor())
    assert improvement_proposals_repo().get(_the_proposal()["id"], reader=MemoryReader.organisation())["status"] == "applied"


def test_an_agent_note_carries_its_session_files_and_the_owner_view_follows_them(pg_env, monkeypatch):
    from app.api.agent_memory import record_note_dependencies
    from src.sharepoint_access.manifest import readable_agent_memories
    from src.sharepoint_access.scope import read_scope_for_request

    _sharepoint_corpus()
    admin = _admin_user(pg_env)
    _chat("s_read", "admin@test.com", "t_read")
    dependencies.record(SubjectKind.CHAT_TURN, "t_read", [SP_FILE])
    _chat("s_untracked", "admin@test.com", None)
    record_note_dependencies("note_sp", "s_read")
    record_note_dependencies("note_unknown", "s_untracked")
    record_note_dependencies("note_from_a_laptop_agent", None)
    record_note_dependencies("note_from_a_deleted_chat", "s_without_messages")
    dependencies.record(SubjectKind.AGENT_MEMORY, "note_typed", [])
    notes = [
        {"id": "note_sp"},
        {"id": "note_unknown"},
        {"id": "note_from_a_laptop_agent"},
        {"id": "note_from_a_deleted_chat"},
        {"id": "note_typed"},
    ]
    _document_mode(monkeypatch)

    stack = read_scope_for_request({**admin, "credential_surface": "stack"})
    browser = read_scope_for_request({**admin, "credential_surface": "all"})
    assert readable_agent_memories([stack], notes) == [{"id": "note_from_a_laptop_agent"}, {"id": "note_typed"}]
    assert readable_agent_memories([browser], notes) == notes


def test_document_mode_packages_leave_sharepoint_chunks_out_and_older_builds_unservable(pg_env, monkeypatch):
    from src.duckdb_conn import _open_duckdb
    from src.knowledge_packaging import artifact_path, load_state, run_packaging_pass, servable
    from src.repositories import corpus_chunks_repo

    _sharepoint_corpus()
    corpus_chunks_repo().add_many(
        [
            {"id": "c_sp", "corpus_id": "col_sp", "file_id": "f_sp", "ordinal": 0, "text": "sharepoint text"},
            {"id": "c_up", "corpus_id": "col_sp", "file_id": "f_up", "ordinal": 0, "text": "upload text"},
        ]
    )
    _document_mode(monkeypatch, False)
    run_packaging_pass()
    collection_build = load_state()["col_sp"]
    assert servable(collection_build)

    _document_mode(monkeypatch)
    assert not servable(collection_build)
    assert run_packaging_pass()["built"] == ["col_sp"]
    assert servable(load_state()["col_sp"])
    _document_mode(monkeypatch, False)
    assert not servable(load_state()["col_sp"])
    _document_mode(monkeypatch)
    con = _open_duckdb(str(artifact_path("col_sp", True)), read_only=True)
    try:
        assert con.execute("SELECT file_id FROM chunks").fetchall() == [("f_up",)]
    finally:
        con.close()


def test_a_changed_sharepoint_file_stops_a_document_mode_digest_feeding_forward():
    from src.knowledge_digests import _digest_plan

    previous = FileSet(frozenset({("f_sp", "old")}))
    changed = frozenset({("f_sp", "new")})
    assert _digest_plan("text", previous, changed, True) == (False, FileSet(changed))
    assert _digest_plan("text", previous, changed, False) == (True, FileSet(changed))


def test_a_crawled_spreadsheet_is_stored_as_markdown_and_never_becomes_a_table(pg_env, tmp_path, monkeypatch):
    from connectors.sharepoint import crawler
    from src.ingest.convert import ConvertResult
    from src.repositories import corpus_files_repo, table_registry_repo

    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_sp", created_by="uploader1")
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id="conn-1",
        name="c",
        source_type="sharepoint",
        config={"scopes": [{"source_scope_id": "folder-a", "collection_id": "col_sp"}]},
    )
    monkeypatch.setattr(
        crawler,
        "convert_to_markdown",
        lambda path, mime, **_kw: ConvertResult(markdown="| a | b |\n|---|---|\n| 1 | 2 |", engine="markitdown"),
    )
    source = tmp_path / "budget.xlsx"
    source.write_bytes(b"xlsx bytes")
    prepared = crawler._prepare_document(
        source,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        path="A/budget.xlsx",
        name="budget.xlsx",
        anonymize=False,
        anonymization_key=None,
        detector=None,
    )
    assert prepared.outcome == "ok"
    file_id, _new = crawler._Ingestor().ingest(
        collection_id="col_sp",
        stable_id="graph:drive:item-budget",
        path=prepared.path,
        filename=prepared.filename,
        markdown=prepared.markdown,
        source_sha256=prepared.source_sha256,
    )

    row = corpus_files_repo().get(file_id)
    assert (row["filename"], row["file_type"], row["sp_origin"]) == ("budget.md", "md", "sharepoint")
    assert [t for t in table_registry_repo().list_all() if t.get("bucket") == "col_sp"] == []


def test_a_proposal_learned_from_a_laptop_session_is_delivered_as_today(pg_env):
    from src.corporate_memory.proposal_dependencies import proposal_files

    laptop = [{"evidence_kind": "signal", "source": "analyst", "thread_id": "laptop-1", "withdrawn_at": None}]
    assert proposal_files({"action": "create", "evidence": laptop}) == dependencies.KNOWN_EMPTY
    unrecognised = [{"evidence_kind": "signal", "source": "other", "thread_id": "x-1", "withdrawn_at": None}]
    assert proposal_files({"action": "create", "evidence": unrecognised}).unknown
    reviewer = [{"evidence_kind": "reviewer", "source": "review", "thread_id": "", "withdrawn_at": None}]
    assert proposal_files({"action": "create", "evidence": reviewer}) == dependencies.KNOWN_EMPTY
