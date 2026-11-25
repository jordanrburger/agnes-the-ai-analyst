import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.pg_only


def test_pilot_query_cli_and_mcp_reach_the_reader_scoped_http_route(
    seeded_app_both, cli_client_both, monkeypatch, tmp_path
):
    import src.repositories as repos
    from app.api.mcp import foundation_tools
    from cli.mcp.server import collections_exhaustive_query
    from mcp.server.mcpserver import MCPServer
    from src.ingest.document_preparation import preparation_with_table_evidence, prepare_document
    from tests.db_pg.test_exhaustive_snapshot_pg import _add

    user = "admin1"
    collection_id = repos.file_corpora_repo().create(
        name="Test pilot", slug="query-pilot", description=None, created_by=user
    )
    repos.source_connections_repo().create(id="query-source", name="Source", source_type="test", config={})
    access = repos.document_reader_access_repo()
    assert access.reserve_collection("query-source", collection_id)
    file_id, blob = _add(repos, collection_id, "sample")
    source = tmp_path / "sample.md"
    source.write_bytes(Path(blob.storage_path).read_bytes())
    evidence = preparation_with_table_evidence(prepare_document)(source, "text/markdown").table_evidence
    assert evidence is not None and evidence.source_sha256 == blob.sha256
    access.set_workbook_evidence("query-source", file_id, blob.sha256, evidence.model_dump_json())
    source_url = "https://drive.google.com/open?id=sample-source"
    repos.corpus_file_sources_repo().upsert(
        corpus_file_id=file_id, corpus_id=collection_id, source_stable_id="example", source_url=source_url
    )
    assert access.bind("query-source", user, collection_id, "subject")
    refresh = access.begin_refresh("query-source", user, "subject")
    assert access.publish(
        refresh, {file_id: blob.sha256}, "cursor", verified_at=datetime.now(UTC), lifetime=timedelta(minutes=5)
    )

    params = {
        "operation": "list",
        "table": "records",
        "key": "key",
        "field": "name",
        "where_field": "key",
        "where_values": ["sample"],
    }
    client = seeded_app_both["client"]
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    path = f"/api/collections/{collection_id}/exhaustive-query"
    canonical = client.post(path, headers=headers, json={"query": params})
    assert canonical.status_code == 200, canonical.text
    expected = canonical.json()
    assert expected["status"] == "complete" and expected["items"][0]["values"] == ["sample"]
    assert expected["items"][0]["citations"][0]["file_id"] == file_id
    assert expected["items"][0]["citations"][0]["filename"] == "sample.md"
    assert expected["items"][0]["citations"][0]["source_url"] == source_url
    incomplete = client.post(path, headers=headers, json={"query": {**params, "where_values": ["sample", "absent"]}})
    assert incomplete.status_code == 200
    assert incomplete.json()["reason"] == "missing_evidence_filter_value"
    assert incomplete.json()["items"] == []

    invoked = cli_client_both["invoke"](
        [
            "collections",
            "exhaustive-query",
            collection_id,
            "list",
            "--table",
            "records",
            "--key",
            "key",
            "--field",
            "name",
            "--where-field",
            "key",
            "--where-value",
            "sample",
            "--json",
        ]
    )
    assert invoked.exit_code == 0, invoked.output
    stdio = collections_exhaustive_query(collection_id, **params)
    server = MCPServer("test")
    foundation_tools.register_foundation_tools(server, base_url="http://testserver", headers_fn=lambda: headers)
    monkeypatch.setattr(
        foundation_tools, "_self_call_client", lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app))
    )
    foundation = server._tool_manager.get_tool("collections_exhaustive_query").fn
    remote = asyncio.run(foundation(collection_id, **params))
    for payload in (json.loads(invoked.stdout), stdio, remote):
        assert payload["untrusted"] is True
        assert payload["status"] == expected["status"]
        (item,) = payload["items"]
        assert item["values"][0].splitlines()[1:-1] == ["sample"]
        (citation,) = item["citations"]
        assert citation["file_id"] == file_id and citation["revision"] == blob.sha256
        assert citation["filename"].splitlines()[1:-1] == ["sample.md"]
        assert citation["quote"].splitlines()[1:-1] == [expected["items"][0]["citations"][0]["quote"]]

    from app.auth.access import mint_session_jwt
    from app.chat.persistence import ChatRepository
    from app.chat.session_export import chat_transcript_exportable
    from app.chat.types import Surface
    from src.sharepoint_access import dependencies, turn_marks
    from src.sharepoint_access.manifest import manifest_readable
    from src.sharepoint_access.scope import read_scope_for_user
    from src.source_access.principal import with_read_actor
    from src.source_access.session_audience import hidden_ids_under_view_as
    from tests.db_pg.test_sharepoint_turn_marks_pg import _open_turn

    person = repos.users_repo().get_by_id(user)
    sessions = repos.chat_session_repo()
    protected = sessions.create_session(user_email=person["email"], surface=Surface.WEB)
    ordinary = sessions.create_session(user_email=person["email"], surface=Surface.WEB)
    monkeypatch.setitem(client.app.state._state, "chat_repo", ChatRepository(None))
    chat_token = mint_session_jwt(person["email"], ordinary.id)
    blocked = client.post(path, headers={"Authorization": f"Bearer {chat_token}"}, json={"query": params})
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["status"] == "incomplete" and blocked.json()["items"] == []
    local_card = collections_exhaustive_query(collection_id, **params, private_card=True)
    assert local_card == asyncio.run(foundation("missing", **params, private_card=True))
    assert local_card["render"] == "private_document_query" and "sample" not in json.dumps(local_card)
    invalid = {**params, "where_values": []}
    with pytest.raises(ValueError, match="invalid evidence filter values"):
        collections_exhaustive_query(collection_id, **invalid, private_card=True)
    with pytest.raises(ValueError, match="invalid evidence filter values"):
        asyncio.run(foundation(collection_id, **invalid, private_card=True))
    card_headers = {**headers, "X-Agnes-Private-Chat": ordinary.id}
    revealed = client.post(path, headers=card_headers, json={"query": params})
    assert revealed.status_code == 200, revealed.text
    assert revealed.json() == expected
    assert revealed.headers["Cache-Control"] == "private, no-store"
    assert sessions.get_session(ordinary.id).private_since is not None
    assert not repos.chat_message_repo().list_messages(ordinary.id)
    denied_card = client.post(
        path,
        headers={"Authorization": f"Bearer {chat_token}", "X-Agnes-Private-Chat": ordinary.id},
        json={"query": params},
    )
    assert denied_card.status_code == 403
    assert (
        client.post(
            path, headers={**card_headers, "X-Agnes-Private-Chat": "missing"}, json={"query": params}
        ).status_code
        == 404
    )
    _open_turn(protected.id, "managed-turn")
    repos.chat_message_repo().append_message(
        session_id=protected.id, role="user", content="find records", turn_id="managed-turn"
    )
    repos.chat_message_repo().append_message(
        session_id=protected.id, role="assistant", content="protected result", turn_id="managed-turn"
    )
    with turn_marks.collecting(session_id=protected.id) as collector:
        turn_marks.note_managed_file_revisions([(file_id, blob.sha256)])
        with pytest.raises(turn_marks.ManagedDocumentChatUnavailable):
            turn_marks.flush(collector)
    assert dependencies.file_rows(dependencies.SubjectKind.CHAT_TURN, ["managed-turn"]) == [(file_id, blob.sha256)]
    assert dependencies.managed_session_files([protected.id, ordinary.id])[protected.id].files == {
        (file_id, blob.sha256)
    }
    assert not chat_transcript_exportable(protected, person)
    transcript = f"/api/chat/sessions/{protected.id}/messages"
    assert client.get(transcript, headers=headers).status_code == 200
    assert not hidden_ids_under_view_as([protected, ordinary], person)
    impersonating = with_read_actor(person, actor_user_id="operator", via="view_as")
    assert hidden_ids_under_view_as([protected], impersonating) == {protected.id}
    access.revoke("query-source", user)
    assert client.get(transcript, headers=headers).status_code == 404
    assert client.get(f"/api/chat/sessions/{ordinary.id}/messages", headers=headers).status_code == 200
    assert hidden_ids_under_view_as([protected, ordinary], person) == {protected.id}
    assert manifest_readable(read_scope_for_user(person), dependencies.SubjectKind.CHAT_TURN, ["managed-turn"]) == set()
    withdrawn = client.post(path, headers=card_headers, json={"query": params})
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "incomplete" and "sample" not in withdrawn.text
    assert not repos.chat_message_repo().list_messages(ordinary.id)
    withheld = client.post(path, headers=headers, json={"query": params})
    assert withheld.status_code == 200, withheld.text
    assert withheld.json()["status"] == "incomplete" and withheld.json()["items"] == []
