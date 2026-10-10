from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

from connectors.keboola.metastore_client import MetastoreApiError

pytestmark = pytest.mark.pg

KAI = "keboola_kai_memory"
CID = "conn1"
FIXTURE = json.loads(Path("tests/fixtures/metastore_kai_memory.json").read_text())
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

    monkeypatch.setattr(semantic_layer, "resolve_semantic_source_credentials", credentials)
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


def test_a_deleted_note_that_was_an_items_only_evidence_opens_a_retire_and_a_re_read_restores_it(env):
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    _sync(FakeClient(FIXTURE["data"]))
    created = proposals.create(
        action="create",
        subject="active customer",
        payload={
            "title": "active customer",
            "statement": "An active customer has an order in the last 90 days.",
            "entities": [],
            "audience": "all",
            "domain_ids": ["md_finance"],
            "conflict_item_ids": [],
        },
        evidence=[
            {
                "evidence_kind": "signal",
                "source": KAI,
                "thread_id": f"{CID}/{SECOND}",
                "user_id": None,
                "signal_kind": "user_taught",
                "statement": "An active customer has an order in the last 90 days.",
                "approved_upstream": True,
            }
        ],
    )
    item = decide(created["id"], decision="approve", actor_id="admin1")["item"]

    withdrawn = _sync(FakeClient(_without(SECOND)))
    assert withdrawn["withdrawn"] == 1
    assert withdrawn["retire_proposals"] == 1
    assert withdrawn["update_proposals"] == 0
    assert withdrawn["recheck_items"] == 0
    (retire,) = [p for p in proposals.list(limit=None) if p["action"] == "retire"]
    assert retire["target_id"] == item["id"]
    assert proposals.get(created["id"])["evidence"][0]["withdrawn_at"] is not None

    restored = _sync(FakeClient(FIXTURE["data"]))
    assert restored["changed"] == 1
    assert restored["unchanged"] == 1
    assert restored["restored"] == 1
    assert proposals.get(created["id"])["evidence"][0]["withdrawn_at"] is None
    assert proposals.get(retire["id"])["status"] in ("unverified", "verified")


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


def test_credentials_that_do_not_resolve_are_absent_and_write_nothing(env):
    env["credentials"] = ValueError("connection conn1 holds no master token")
    client = FakeClient(FIXTURE["data"])
    result = _sync(client)
    assert result["status"] == "absent"
    assert "error" not in result
    assert client.calls == []
    assert _rows(env["engine"]) == []


def test_the_duckdb_backend_is_absent(env, monkeypatch):
    from src.corporate_memory import external_kb

    monkeypatch.setattr(external_kb, "use_pg", lambda: False)
    client = FakeClient(FIXTURE["data"])
    result = _sync(client)
    assert result["status"] == "absent"
    assert client.calls == []


def test_two_connections_keep_separate_signals_and_withdrawals(env, monkeypatch):
    from connectors.keboola import semantic_layer

    monkeypatch.setattr(semantic_layer, "resolve_semantic_source_credentials", lambda config: ("u", "t"))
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
