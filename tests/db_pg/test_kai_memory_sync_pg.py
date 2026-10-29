from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import requests
import sqlalchemy as sa

from connectors.keboola.metastore_client import MetastoreApiError
from src.corporate_memory.withdrawal import RETIRE_REASON_CHANGED

pytestmark = pytest.mark.pg

KAI = "keboola_kai_memory"
CID = "conn1"
FIXTURE = json.loads((Path(__file__).parents[1] / "fixtures" / "metastore_kai_memory.json").read_text())
FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"
ARCHIVED = "44444444-4444-4444-8444-444444444444"
NO_CONTENT = "55555555-5555-4555-8555-555555555555"
MEMORY_ON = {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}


class FakeClient:
    def __init__(self, items=None, error=None):
        self.items = items
        self.error = error
        self.calls: list[str] = []

    def list_items(self, item_type):
        self.calls.append(item_type)
        if self.error is not None:
            raise self.error
        return self.items


@pytest.fixture
def env(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    import app.worker.kinds_corporate_memory as kinds
    from connectors.keboola import semantic_layer
    from src.corporate_memory import external_kb
    from src.repositories import memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    state = {"memory": MEMORY_ON, "credentials": ("https://connection.example.com", "tok"), "enqueues": 0}

    def credentials(config):
        assert config == {"connection_id": CID}
        if isinstance(state["credentials"], Exception):
            raise state["credentials"]
        return state["credentials"]

    def enqueue():
        state["enqueues"] += 1
        return True

    def no_preflight(config):
        raise AssertionError("the Kai read must not run the semantic preflight again")

    monkeypatch.setattr(semantic_layer, "semantic_source_credentials", credentials)
    monkeypatch.setattr(semantic_layer, "resolve_semantic_source_credentials", no_preflight)
    monkeypatch.setattr(kinds, "enqueue_direct_improvement", enqueue)
    monkeypatch.setattr(external_kb, "get_memory_config", lambda: state["memory"])
    state["engine"] = pg_engine_with_schema
    return state


def _sync(client, connection_id=CID):
    from src.corporate_memory.external_kb import sync_kai_memory

    return sync_kai_memory(connection_id, client_factory=lambda url, token: client)


def _without(*ids):
    return [item for item in FIXTURE["data"] if item["id"] not in ids]


def _rows(engine):
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text("SELECT * FROM memory_signals ORDER BY external_id"))]


def test_the_first_sync_creates_two_signals_and_queues_one_run(env):
    result = _sync(FakeClient(FIXTURE["data"]))
    assert result["status"] == "ok"
    assert result["approved"] == 2
    assert result["created"] == 2
    assert result["changed"] == 0
    assert result["unchanged"] == 0
    assert result["withdrawn"] == 0
    assert result["schema_missing"] is False
    assert env["enqueues"] == 1
    rows = _rows(env["engine"])
    assert [r["external_id"] for r in rows] == [FIRST, SECOND]
    first = rows[0]
    assert first["source"] == KAI
    assert first["source_ref"] == CID
    assert first["thread_id"] == f"{CID}/{FIRST}"
    assert first["statement"] == "Our fiscal year starts in July."
    assert first["approved_upstream"] is True
    assert first["conversation_end"] == datetime(2026, 9, 30, 12, 15, tzinfo=UTC)
    assert rows[1]["conversation_end"] is None


def test_a_note_with_contact_details_is_stored_redacted(env):
    item = {
        "type": "kai-memory",
        "id": FIRST,
        "attributes": {
            "content": "Ask   finance@example.com about the fiscal year.",
            "status": "approved",
            "chatId": "chat-x",
        },
    }
    _sync(FakeClient([item]))
    (row,) = _rows(env["engine"])
    assert "finance@example.com" not in row["statement"]
    assert "  " not in row["statement"]
    assert row["pii_findings"]


def test_re_reading_the_same_notes_creates_nothing_new(env):
    _sync(FakeClient(FIXTURE["data"]))
    result = _sync(FakeClient(FIXTURE["data"]))
    assert result["created"] == 0
    assert result["changed"] == 0
    assert result["unchanged"] == 2
    assert env["enqueues"] == 1
    assert len(_rows(env["engine"])) == 2


def test_an_empty_read_withdraws_nothing(env):
    _sync(FakeClient(FIXTURE["data"]))
    result = _sync(FakeClient([]))
    assert result["status"] == "ok"
    assert result["approved"] == 0
    assert result["withdrawn"] == 0
    assert all(r["withdrawn_at"] is None for r in _rows(env["engine"]))


def test_a_missing_schema_withdraws_nothing(env):
    _sync(FakeClient(FIXTURE["data"]))
    result = _sync(FakeClient(error=MetastoreApiError("not found", status=404)))
    assert result["status"] == "ok"
    assert result["schema_missing"] is True
    assert result["withdrawn"] == 0
    assert all(r["withdrawn_at"] is None for r in _rows(env["engine"]))


def test_a_read_error_withdraws_nothing(env):
    _sync(FakeClient(FIXTURE["data"]))
    result = _sync(FakeClient(error=MetastoreApiError("boom", status=500)))
    assert result["status"] == "error"
    assert "boom" in result["error"]
    assert result["withdrawn"] == 0
    assert all(r["withdrawn_at"] is None for r in _rows(env["engine"]))
    assert env["enqueues"] == 1


def test_a_transport_failure_is_an_error_named_by_its_type(env):
    _sync(FakeClient(FIXTURE["data"]))
    result = _sync(FakeClient(error=requests.ConnectionError("Our fiscal year starts in July.")))
    assert result["status"] == "error"
    assert result["error"] == "ConnectionError"
    assert result["withdrawn"] == 0
    assert all(r["withdrawn_at"] is None for r in _rows(env["engine"]))


def test_a_note_deleted_upstream_is_withdrawn_and_its_evidence_too(env, monkeypatch):
    from src.corporate_memory import external_kb

    seen: list[list[dict]] = []
    real = external_kb.withdraw_evidence

    def spy(signals):
        seen.append(list(signals))
        return real(signals)

    monkeypatch.setattr(external_kb, "withdraw_evidence", spy)
    _sync(FakeClient(FIXTURE["data"]))
    result = _sync(FakeClient(_without(SECOND)))
    assert result["withdrawn"] == 1
    assert result["unchanged"] == 1
    ((signal,),) = seen
    assert signal["source"] == KAI
    assert signal["thread_id"] == f"{CID}/{SECOND}"
    withdrawn = {r["external_id"]: r["withdrawn_at"] for r in _rows(env["engine"])}
    assert withdrawn[FIRST] is None
    assert withdrawn[SECOND] is not None
    again = _sync(FakeClient(_without(SECOND)))
    assert again["withdrawn"] == 0
    assert again["retire_proposals"] == 0
    assert [s["thread_id"] for s in seen[-1]] == [f"{CID}/{SECOND}"]


def test_deleting_the_last_approved_note_withdraws_it_when_other_objects_remain(env):
    approved = {
        "type": "kai-memory",
        "id": FIRST,
        "attributes": {"content": "A note.", "status": "approved", "chatId": "chat-x"},
    }
    pending = {
        "type": "kai-memory",
        "id": SECOND,
        "attributes": {"content": "Another.", "status": "pending", "chatId": "chat-y"},
    }
    _sync(FakeClient([approved]))
    result = _sync(FakeClient([pending]))
    assert result["approved"] == 0
    assert result["withdrawn"] == 1
    assert {r["external_id"]: r["withdrawn_at"] is not None for r in _rows(env["engine"])} == {FIRST: True}


def test_a_synced_note_that_becomes_unreadable_is_not_withdrawn(env):
    _sync(FakeClient(FIXTURE["data"]))
    broken = [
        {**item, "attributes": {**item["attributes"], "content": 7}} if item["id"] == FIRST else item
        for item in FIXTURE["data"]
    ]
    result = _sync(FakeClient(broken))
    assert result["withdrawn"] == 0
    assert FIRST in result["unreadable_ids"]
    assert all(r["withdrawn_at"] is None for r in _rows(env["engine"]))


def test_a_read_whose_entries_all_lack_an_id_withdraws_nothing(env):
    _sync(FakeClient(FIXTURE["data"]))
    idless = [{"type": "kai-memory", "attributes": {"content": "A note.", "status": "approved", "chatId": "c"}}]
    result = _sync(FakeClient(idless))
    assert result["withdrawn"] == 0
    assert all(r["withdrawn_at"] is None for r in _rows(env["engine"]))


def test_evidence_stranded_by_a_failed_withdrawal_is_withdrawn_on_the_next_sync(env, monkeypatch):
    from src.corporate_memory import external_kb
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    _sync(FakeClient(FIXTURE["data"]))
    item = _approve_with_kai_evidence(SECOND)
    real = external_kb.withdraw_evidence

    def boom(signals):
        raise RuntimeError("database went away")

    monkeypatch.setattr(external_kb, "withdraw_evidence", boom)
    with pytest.raises(RuntimeError):
        _sync(FakeClient(_without(SECOND)))
    assert {r["external_id"]: r["withdrawn_at"] is not None for r in _rows(env["engine"])}[SECOND] is True
    assert proposals.get(item["proposal_id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"] is None

    monkeypatch.setattr(external_kb, "withdraw_evidence", real)
    healed = _sync(FakeClient(_without(SECOND)))
    assert healed["withdrawn"] == 0
    assert healed["retire_proposals"] == 1
    assert (
        proposals.get(item["proposal_id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"]
        is not None
    )
    (retire,) = [p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["action"] == "retire"]
    assert retire["target_id"] == item["id"]


def _approve_with_kai_evidence(external_id):
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    statement = "An active customer has an order in the last 90 days."
    created = improvement_proposals_repo().create(
        action="create",
        subject="active customer",
        payload={
            "title": "active customer",
            "statement": statement,
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_finance"],
            "conflict_item_ids": [],
        },
        evidence=[
            {
                "evidence_kind": "signal",
                "source": KAI,
                "thread_id": f"{CID}/{external_id}",
                "user_id": None,
                "signal_kind": "user_taught",
                "statement": statement,
                "approved_upstream": True,
            }
        ],
    )
    item = decide(created["id"], decision="approve", actor_id="admin1")["item"]
    return {**item, "proposal_id": created["id"]}


def test_a_deleted_note_opens_a_retire_and_reading_it_again_restores_the_evidence_and_closes_the_retire(env):
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    _sync(FakeClient(FIXTURE["data"]))
    item = _approve_with_kai_evidence(SECOND)

    withdrawn = _sync(FakeClient(_without(SECOND)))
    assert withdrawn["withdrawn"] == 1
    assert withdrawn["retire_proposals"] == 1
    assert withdrawn["update_proposals"] == 0
    assert withdrawn["recheck_items"] == 0
    (retire,) = [p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["action"] == "retire"]
    assert retire["target_id"] == item["id"]
    assert (
        proposals.get(item["proposal_id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"]
        is not None
    )

    restored = _sync(FakeClient(FIXTURE["data"]))
    assert restored["created"] == 0
    assert restored["changed"] == 0
    assert restored["unchanged"] == 1
    assert restored["returned"] == 1
    assert restored["restored"] == 1
    assert restored["superseded"] == 1
    assert env["enqueues"] == 1
    assert proposals.get(item["proposal_id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"] is None
    closed = proposals.get(retire["id"], reader=MemoryReader.organisation())
    assert closed["status"] == "rejected"
    assert closed["decision_note"] == "the Kai note was read again; its evidence is restored"
    signal = {r["external_id"]: r for r in _rows(env["engine"])}[SECOND]
    assert signal["withdrawn_at"] is None


def test_a_returning_note_with_no_evidence_restores_and_supersedes_nothing(env):
    _sync(FakeClient(FIXTURE["data"]))
    _sync(FakeClient(_without(SECOND)))
    result = _sync(FakeClient(FIXTURE["data"]))
    assert result["returned"] == 1
    assert result["restored"] == 0
    assert result["superseded"] == 0


def _edited(external_id, content):
    return [
        {**i, "attributes": {**i["attributes"], "content": content}} if i["id"] == external_id else i
        for i in FIXTURE["data"]
    ]


def test_a_returning_note_with_new_text_is_changed_and_restores_nothing(env):
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    _sync(FakeClient(FIXTURE["data"]))
    item = _approve_with_kai_evidence(SECOND)
    _sync(FakeClient(_without(SECOND)))
    (retire,) = [p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["action"] == "retire"]
    result = _sync(FakeClient(_edited(SECOND, "An active customer ordered in the last 60 days.")))
    assert result["changed"] == 1
    assert result["returned"] == 1
    assert result["restored"] == 0
    assert result["superseded"] == 0
    assert env["enqueues"] == 2
    assert (
        proposals.get(item["proposal_id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"]
        is not None
    )
    assert proposals.get(retire["id"], reader=MemoryReader.organisation())["status"] == "drafted"


def test_an_edited_note_withdraws_its_old_text_and_opens_a_changed_upstream_retire(env):
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    _sync(FakeClient(FIXTURE["data"]))
    item = _approve_with_kai_evidence(SECOND)
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE memory_signals SET consumed_at = now(), consumed_by_proposal_id = :p WHERE external_id = :e"
            ),
            {"p": item["proposal_id"], "e": SECOND},
        )
    new_text = "An active customer ordered in the last 60 days."
    result = _sync(FakeClient(_edited(SECOND, new_text)))
    assert result["changed"] == 1
    assert result["withdrawn"] == 0
    assert result["retire_proposals"] == 1
    assert (
        proposals.get(item["proposal_id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"]
        is not None
    )
    (retire,) = [p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["action"] == "retire"]
    assert retire["target_id"] == item["id"]
    assert retire["payload"]["reason"] == RETIRE_REASON_CHANGED
    signal = {r["external_id"]: r for r in _rows(env["engine"])}[SECOND]
    assert signal["statement"] == new_text
    assert signal["consumed_at"] is None
    assert signal["withdrawn_at"] is None
    assert env["enqueues"] == 2


def test_a_note_edited_away_and_back_restores_its_evidence_and_closes_the_retire(env):
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    _sync(FakeClient(FIXTURE["data"]))
    item = _approve_with_kai_evidence(SECOND)
    _sync(FakeClient(_edited(SECOND, "An active customer ordered in the last 60 days.")))
    (retire,) = [p for p in proposals.list(limit=None, reader=MemoryReader.organisation()) if p["action"] == "retire"]
    back = _sync(FakeClient(FIXTURE["data"]))
    assert back["changed"] == 1
    assert back["restored"] == 1
    assert back["superseded"] == 1
    assert proposals.get(item["proposal_id"], reader=MemoryReader.organisation())["evidence"][0]["withdrawn_at"] is None
    assert proposals.get(retire["id"], reader=MemoryReader.organisation())["status"] == "rejected"


def test_a_changed_note_that_was_never_withdrawn_restores_nothing(env):
    _sync(FakeClient(FIXTURE["data"]))
    edited = [
        {**item, "attributes": {**item["attributes"], "content": "Our fiscal year starts in August."}}
        if item["id"] == FIRST
        else item
        for item in FIXTURE["data"]
    ]
    result = _sync(FakeClient(edited))
    assert result["changed"] == 1
    assert result["restored"] == 0
    assert env["enqueues"] == 2


def test_unreadable_objects_are_reported_and_never_stored(env):
    result = _sync(FakeClient(FIXTURE["data"]))
    assert result["unreadable_ids"] == [ARCHIVED, NO_CONTENT]
    stored = {r["external_id"] for r in _rows(env["engine"])}
    assert stored == {FIRST, SECOND}


def test_corporate_memory_off_is_absent_and_writes_nothing(env):
    env["memory"] = None
    client = FakeClient(FIXTURE["data"])
    result = _sync(client)
    assert result["status"] == "absent"
    assert client.calls == []
    assert _rows(env["engine"]) == []
    assert env["enqueues"] == 0


@pytest.mark.parametrize(
    "failure",
    [ValueError("config carries no connection_id"), RuntimeError("connection conn1 holds no master token")],
)
def test_a_connection_that_is_not_configured_is_absent_and_writes_nothing(env, failure):
    env["credentials"] = failure
    client = FakeClient(FIXTURE["data"])
    result = _sync(client)
    assert result["status"] == "absent"
    assert "error" not in result
    assert client.calls == []
    assert _rows(env["engine"]) == []


def test_a_credentials_lookup_that_fails_for_another_reason_is_an_error(env):
    env["credentials"] = OSError("vault unreachable")
    client = FakeClient(FIXTURE["data"])
    result = _sync(client)
    assert result["status"] == "error"
    assert result["error"] == "OSError"
    assert client.calls == []


def test_the_duckdb_backend_is_absent(env, monkeypatch):
    from src.corporate_memory import external_kb

    monkeypatch.setattr(external_kb, "use_pg", lambda: False)
    client = FakeClient(FIXTURE["data"])
    result = _sync(client)
    assert result["status"] == "absent"
    assert client.calls == []


def test_two_connections_keep_separate_signals_and_withdrawals(env, monkeypatch):
    from connectors.keboola import semantic_layer

    monkeypatch.setattr(semantic_layer, "semantic_source_credentials", lambda config: ("u", "t"))
    _sync(FakeClient(FIXTURE["data"]), connection_id="conn1")
    _sync(FakeClient(FIXTURE["data"]), connection_id="conn2")
    result = _sync(FakeClient(_without(SECOND)), connection_id="conn2")
    assert result["withdrawn"] == 1
    rows = _rows(env["engine"])
    live = sorted((r["source_ref"], r["external_id"]) for r in rows if r["withdrawn_at"] is None)
    assert live == [("conn1", FIRST), ("conn1", SECOND), ("conn2", FIRST)]


def test_kai_connection_id_reads_only_keboola_connection_rows():
    from src.corporate_memory.external_kb import kai_connection_id

    assert kai_connection_id({"adapter": "keboola_metastore", "config": {"connection_id": "conn-a"}}) == "conn-a"
    assert kai_connection_id({"adapter": "keboola_metastore", "config": '{"connection_id": "conn-b"}'}) == "conn-b"
    assert kai_connection_id({"adapter": "keboola_metastore", "config": {"legacy_credentials": True}}) is None
    assert kai_connection_id({"adapter": "native", "config": {"connection_id": "conn-a"}}) is None
    assert kai_connection_id({"adapter": "keboola_metastore", "config": None}) is None
    assert kai_connection_id({"adapter": "keboola_metastore", "config": "not json"}) is None
