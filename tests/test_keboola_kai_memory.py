from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from connectors.keboola.kai_memory import (
    KAI_MEMORY_TYPE,
    MAX_NOTE_CHARS,
    KaiNote,
    KaiRead,
    read_approved_notes,
)
from connectors.keboola.metastore_client import MetastoreApiError, MetastoreClient

FIXTURE = json.loads(Path("tests/fixtures/metastore_kai_memory.json").read_text())

FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"
ARCHIVED = "44444444-4444-4444-8444-444444444444"
NO_CONTENT = "55555555-5555-4555-8555-555555555555"


def _response(status: int, body) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status
    resp.json.return_value = body
    resp.text = json.dumps(body)
    return resp


def _client(status: int = 200, body=None) -> tuple[MetastoreClient, MagicMock]:
    session = MagicMock()
    session.get.return_value = _response(status, FIXTURE if body is None else body)
    client = MetastoreClient(url="https://connection.keboola.com", token="test-token", session=session)
    return client, session


def _approved(item_id: str, **attributes) -> dict:
    base = {"content": "A note.", "status": "approved", "chatId": "chat-x"}
    base.update(attributes)
    return {"type": KAI_MEMORY_TYPE, "id": item_id, "attributes": base}


def test_fixture_yields_two_notes_and_two_unreadable_ids():
    client, session = _client()
    result = read_approved_notes(client)
    assert isinstance(result, KaiRead)
    assert [n.uuid for n in result.notes] == [FIRST, SECOND]
    assert result.unreadable_ids == (ARCHIVED, NO_CONTENT)
    assert result.schema_missing is False
    assert result.listed == len(FIXTURE["data"])
    assert session.get.call_args.args[0].endswith(f"/repository/{KAI_MEMORY_TYPE}")


def test_pending_notes_are_not_returned_and_not_unreadable():
    client, _ = _client()
    result = read_approved_notes(client)
    assert "33333333-3333-4333-8333-333333333333" not in [n.uuid for n in result.notes]
    assert "33333333-3333-4333-8333-333333333333" not in result.unreadable_ids


def test_note_fields_are_parsed():
    client, _ = _client()
    first, second = read_approved_notes(client).notes
    assert first == KaiNote(
        uuid=FIRST,
        content="Our fiscal year starts in July.",
        created_by="analyst@example.com",
        project_id=1234,
        last_updated=datetime(2026, 9, 30, 12, 15, tzinfo=timezone.utc),
    )
    assert second.created_by is None
    assert second.project_id is None
    assert second.last_updated is None


def test_last_updated_is_timezone_aware():
    client, _ = _client()
    parsed = read_approved_notes(client).notes[0].last_updated
    assert parsed is not None
    assert parsed.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "stamp, expected_offset",
    [
        ("2026-09-30T12:15:00+02:00", timedelta(hours=2)),
        ("2026-09-30T12:15:00", timedelta(0)),
        ("2026-09-30T12:15:00.123Z", timedelta(0)),
    ],
)
def test_last_updated_variants_are_aware(stamp, expected_offset):
    item = _approved(FIRST)
    item["meta"] = {"lastUpdated": stamp}
    client, _ = _client(body={"data": [item]})
    parsed = read_approved_notes(client).notes[0].last_updated
    assert parsed is not None
    assert parsed.utcoffset() == expected_offset


def test_unparseable_last_updated_does_not_make_the_note_unreadable():
    item = _approved(FIRST)
    item["meta"] = {"lastUpdated": "yesterday"}
    client, _ = _client(body={"data": [item]})
    result = read_approved_notes(client)
    assert [n.uuid for n in result.notes] == [FIRST]
    assert result.notes[0].last_updated is None
    assert result.unreadable_ids == ()


def test_not_found_means_schema_missing():
    client, _ = _client(status=404, body={"error": "schema not found"})
    assert read_approved_notes(client) == KaiRead((), (), True, 0)


def test_server_error_is_raised():
    client, _ = _client(status=500, body={"error": "boom"})
    with pytest.raises(MetastoreApiError) as caught:
        read_approved_notes(client)
    assert caught.value.status == 500


def test_unauthorised_is_raised():
    client, _ = _client(status=401, body={"exception": "Failed to create project scope"})
    with pytest.raises(MetastoreApiError):
        read_approved_notes(client)


def test_empty_list_is_no_notes_and_not_schema_missing():
    client, _ = _client(body={"data": []})
    assert read_approved_notes(client) == KaiRead((), (), False, 0)


def test_note_over_the_cap_is_unreadable():
    over = _approved(FIRST, content="x" * (MAX_NOTE_CHARS + 1))
    at_cap = _approved(SECOND, content="x" * MAX_NOTE_CHARS)
    client, _ = _client(body={"data": [over, at_cap]})
    result = read_approved_notes(client)
    assert [n.uuid for n in result.notes] == [SECOND]
    assert result.unreadable_ids == (FIRST,)


@pytest.mark.parametrize(
    "attributes",
    [
        {"content": 5},
        {"content": None},
        {"chatId": 7},
        {"chatId": None},
        {"createdBy": 3},
        {"status": "Approved"},
        {"status": None},
    ],
)
def test_malformed_attributes_are_unreadable(attributes):
    client, _ = _client(body={"data": [_approved(FIRST, **attributes)]})
    result = read_approved_notes(client)
    assert result.notes == ()
    assert result.unreadable_ids == (FIRST,)


@pytest.mark.parametrize(
    "item",
    [
        {"type": KAI_MEMORY_TYPE, "id": FIRST},
        {"type": KAI_MEMORY_TYPE, "id": FIRST, "attributes": "text"},
        {"type": KAI_MEMORY_TYPE, "id": FIRST, "attributes": None},
    ],
)
def test_missing_or_non_object_attributes_are_unreadable(item):
    client, _ = _client(body={"data": [item]})
    assert read_approved_notes(client) == KaiRead((), (FIRST,), False, 1)


def test_non_object_entries_and_missing_ids_are_reported_with_the_sentinel():
    no_id = {"attributes": {"content": "x", "status": "approved", "chatId": "c"}}
    empty_id = _approved("")
    items = ["junk", no_id, empty_id, {"id": 5}, _approved(FIRST)]
    client, _ = _client(body={"data": items})
    result = read_approved_notes(client)
    assert [n.uuid for n in result.notes] == [FIRST]
    assert result.unreadable_ids == ("<no id>",) * 4


@pytest.mark.parametrize("body", [{"data": None}, {"data": {}}])
def test_non_list_data_field_raises(body):
    client, _ = _client(body=body)
    with pytest.raises(MetastoreApiError) as caught:
        read_approved_notes(client)
    assert caught.value.status == 200


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_blank_content_on_a_non_approved_note_is_not_unreadable(status):
    client, _ = _client(body={"data": [_approved(FIRST, status=status, content="")]})
    assert read_approved_notes(client) == KaiRead((), (), False, 1)


@pytest.mark.parametrize("content", ["", "   \n\t"])
def test_blank_content_on_an_approved_note_is_unreadable(content):
    client, _ = _client(body={"data": [_approved(FIRST, content=content)]})
    assert read_approved_notes(client) == KaiRead((), (FIRST,), False, 1)


def test_untrusted_ids_are_logged_with_repr(caplog):
    hostile = "abc\nFORGED LOG LINE"
    client, _ = _client(body={"data": [_approved(hostile, chatId=1)]})
    with caplog.at_level("DEBUG"):
        read_approved_notes(client)
    assert "\nFORGED" not in caplog.text
    assert repr(hostile) in caplog.text


def test_wrongly_typed_meta_leaves_the_note_readable():
    item = _approved(FIRST)
    item["meta"] = {"projectId": "1234", "lastUpdated": 12}
    client, _ = _client(body={"data": [item]})
    note = read_approved_notes(client).notes[0]
    assert note.project_id is None
    assert note.last_updated is None


def test_logs_carry_ids_and_field_but_never_note_content(caplog):
    secret = "Confidential pricing: 42 percent discount"
    items = [
        _approved(FIRST, content=secret, chatId=9),
        _approved(SECOND, content=secret + ("x" * MAX_NOTE_CHARS)),
    ]
    client, _ = _client(body={"data": items})
    with caplog.at_level("DEBUG"):
        read_approved_notes(client)
    assert FIRST in caplog.text
    assert SECOND in caplog.text
    assert "chatId" in caplog.text
    assert "Confidential" not in caplog.text
    assert "discount" not in caplog.text
