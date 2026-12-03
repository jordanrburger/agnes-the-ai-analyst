import asyncio
import hashlib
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
    from app import instance_config
    from app.api.mcp import foundation_tools
    from cli.mcp.server import (
        collection_get,
        collections_document_counts,
        collections_exhaustive_query,
        collections_list,
        collections_prepare_calculation,
    )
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
    count_route = f"/api/collections/{collection_id}/document-counts"
    selectors = {"name": "sample", "word": "Sample"}
    canonical_counts = client.post(count_route, headers=headers, json=selectors)
    assert canonical_counts.status_code == 200, canonical_counts.text
    count_result = canonical_counts.json()
    assert count_result["inventory_files"] == count_result["matched_files"] == count_result["distinct_contents"] == 1
    assert count_result["files_with_word"] == 1 and count_result["total_occurrences"] == 2
    assert count_result["files"][0]["source_url"] == source_url
    counts_command = cli_client_both["invoke"](
        ["collections", "document-counts", collection_id, "sample", "--word", "Sample", "--json"]
    )
    assert counts_command.exit_code == 0, counts_command.output
    counts_tool = server._tool_manager.get_tool("collections_document_counts").fn
    for result in (
        json.loads(counts_command.stdout),
        collections_document_counts(collection_id, **selectors),
        asyncio.run(counts_tool(collection_id, **selectors)),
    ):
        assert result["total_occurrences"] == 2 and result["files"][0]["sha256"] == blob.sha256
        assert result["untrusted"] and result["files"][0]["filename"].splitlines()[1:-1] == ["sample.md"]
    every = cli_client_both["invoke"](["collections", "document-counts", collection_id, "--word", "Sample", "--json"])
    assert every.exit_code == 0, every.output
    for result in (
        json.loads(every.stdout),
        client.post(count_route, headers=headers, json={"word": "Sample"}).json(),
        asyncio.run(counts_tool(collection_id, word="Sample")),
        collections_document_counts(collection_id, word="Sample"),
    ):
        assert result["matched_files"] == 1 and result["total_occurrences"] == 2
    for invalid in (
        {"date_from": "2026-02-02", "date_to": "2026-02-01"},
        {"name": " "},
        {"word": "two words"},
        {"date_until": "2026-02-01"},
    ):
        assert client.post(count_route, headers=headers, json={**selectors, **invalid}).status_code == 422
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
    detail_path = f"/api/collections/{collection_id}"
    assert "document_query_schema" not in client.get(detail_path, headers=headers).json()
    manifest = json.dumps(
        {
            "version": 1,
            "connection_id": "query-source",
            "collection_id": collection_id,
            "tables": {"records": {"columns": ["key", "name"]}, "unpublished": {"columns": ["key"]}},
            "documents": {blob.sha256: {"records": []}},
            "calculations": {
                "named_records": {
                    "title": "Listed records from all the documents",
                    "selection": "Record names",
                    "query": {key: value for key, value in params.items() if key != "where_values"},
                }
            },
            "planning": {
                "records": {
                    "title": "Listed records",
                    "key": "key",
                    "columns": {"key": "Record ID", "name": "Display name"},
                }
            },
        }
    ).encode()
    digest = hashlib.sha256(manifest).hexdigest()
    staging = Path(seeded_app_both["data_dir"]) / "document-evidence"
    staging.mkdir()
    (staging / f"{digest}.json").write_bytes(manifest)
    approvals = {"query-source": digest}
    read_config = instance_config.get_value

    def live_config(*path, **kwargs):
        if path == ("document_sources", "reviewed_manifests"):
            return approvals
        return read_config(*path, **kwargs)

    monkeypatch.setattr(instance_config, "get_value", live_config)
    planned = client.get(detail_path, headers={"Authorization": f"Bearer {chat_token}"})
    assert planned.status_code == 200 and planned.json()["files"] == []
    schema = planned.json()["document_query_schema"]
    assert schema == {
        "records": {
            "title": "Listed records",
            "key": "key",
            "columns": [
                {"name": "key", "description": "Record ID", "numeric": False},
                {"name": "name", "description": "Display name", "numeric": False},
            ],
        }
    }
    assert (
        client.get(detail_path, headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}).status_code
        == 403
    )
    rest_calculation = planned.json()["document_calculations"]["named_records"]
    revision = rest_calculation["revision"]
    assert rest_calculation == {
        "title": "Listed records from all the documents",
        "selection": "Record names",
        "operation": "list",
        "revision": revision,
    }
    remote_detail = server._tool_manager.get_tool("collection_get").fn
    for detail in (collection_get(collection_id), asyncio.run(remote_detail(collection_id))):
        assert detail["untrusted"] is True
        published = detail["document_query_schema"]["records"]
        assert published["key"] == "key" and published["title"].splitlines()[1] == "Listed records"
        assert [column["name"] for column in published["columns"]] == ["key", "name"]
        assert published["columns"][1]["description"].splitlines()[1] == "Display name"
        calculation = detail["document_calculations"]["named_records"]
        assert set(calculation) == {*rest_calculation, "calculation_id"}
        assert calculation["calculation_id"] == "named_records" and calculation["revision"] == revision
        assert calculation["selection"].splitlines()[1:-1] == [rest_calculation["selection"]]
    remote_list = server._tool_manager.get_tool("collections_list").fn
    filtered = {"document_calculations_operation": "list"}
    (local_discovery,) = collections_list(**filtered)["items"]
    ((calculation_id, advertised),) = local_discovery["document_calculations"].items()
    prepare_remote = server._tool_manager.get_tool("collections_prepare_calculation").fn
    assert calculation_id == advertised["calculation_id"] == "named_records"
    selection = (advertised["calculation_id"], advertised["revision"], ["sample"])
    prepared = collections_prepare_calculation(local_discovery["id"], *selection)
    assert prepared == asyncio.run(prepare_remote(local_discovery["id"], *selection))
    assert prepared["status"] == "awaiting_reader" and prepared["render"] == "private_approved_document_calculation"
    assert set(prepared) == {"status", "render", "hint"}
    assert all(value not in json.dumps(prepared) for value in ("sample", file_id, digest, revision))
    mistyped = collection_id[:-1]
    unavailable = collections_prepare_calculation(mistyped, *selection)
    assert unavailable == asyncio.run(prepare_remote(mistyped, *selection))
    assert unavailable["status"] == "unavailable" and "render" not in unavailable
    assert "collections_list" in unavailable["hint"]
    incomplete = collections_prepare_calculation(collection_id, *selection[:2])
    assert incomplete == asyncio.run(prepare_remote(collection_id, *selection[:2]))
    assert incomplete["status"] == "unavailable" and "render" not in incomplete
    assert "where_values" in incomplete["hint"]
    for listing in (collections_list(), asyncio.run(remote_list())):
        assert listing["untrusted"] is True
        assert listing["document_calculations_next_after"] is None
        (row,) = [item for item in listing["items"] if item["id"] == collection_id]
        calculation = row["document_calculations"]["named_records"]
        assert set(calculation) == {*rest_calculation, "calculation_id"}
        assert calculation["calculation_id"] == "named_records"
        assert calculation["revision"] == revision and calculation["operation"] == "list"
        assert calculation["title"].splitlines()[1:-1] == ["Listed records from all the documents"]
        assert calculation["selection"].splitlines()[1:-1] == ["Record names"]
        assert "document_query_schema" not in row and "files" not in row
        assert digest not in json.dumps(listing) and file_id not in json.dumps(listing)
    for listing in (collections_list(**filtered), asyncio.run(remote_list(**filtered))):
        assert listing["untrusted"] is True
        assert listing["document_calculations_next_after"] is None
        (row,) = listing["items"]
        assert set(row) == {"id", "name", "document_calculations"}
        assert row["id"] == collection_id
        calculation = row["document_calculations"]["named_records"]
        assert set(calculation) == {*rest_calculation, "calculation_id"}
        assert calculation["calculation_id"] == "named_records"
        assert calculation["revision"] == revision
        assert all("UNTRUSTED_ARTIFACT_CONTENT" in calculation[field] for field in ("title", "selection"))
        assert digest not in json.dumps(listing) and file_id not in json.dumps(listing)
    empty = {"document_calculations_operation": "sum"}
    assert (
        collections_list(**empty)
        == asyncio.run(remote_list(**empty))
        == {
            "items": [],
            "document_calculations_next_after": None,
        }
    )
    with pytest.raises(ValueError, match="null cursor ends discovery"):
        collections_list(None, "sum")
    with pytest.raises(ValueError, match="null cursor ends discovery"):
        asyncio.run(remote_list(None, "sum"))
    for plain_listing in (collections_list(None), asyncio.run(remote_list(None))):
        assert "document_calculations_next_after" not in plain_listing
        assert all("document_calculations" not in item for item in plain_listing["items"])
    from src.mcp_tooling import MCPOutputTooLarge, wire_size

    plain_id = repos.file_corpora_repo().create(
        name="A plain Collection", slug="plain-collection", description="x" * 1_800, created_by=user
    )
    with monkeypatch.context() as patch:
        patch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "1500")
        for listing in (collections_list(), asyncio.run(remote_list())):
            assert wire_size(listing) <= 1_500
            assert listing["truncated"] is True and listing["document_calculations_next_after"] is None
            (row,) = listing["items"]
            assert row["id"] == collection_id
            assert row["document_calculations"]["named_records"]["revision"] == revision
        patch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "100")
        with pytest.raises(MCPOutputTooLarge, match="Use collection_get"):
            collections_list()
        with pytest.raises(MCPOutputTooLarge, match="Use collection_get"):
            asyncio.run(remote_list())
    approvals.clear()
    assert "document_query_schema" not in client.get(detail_path, headers=headers).json()
    assert collections_list() == collections_list(None)
    assert asyncio.run(remote_list()) == asyncio.run(remote_list(None))
    blocked = client.post(path, headers={"Authorization": f"Bearer {chat_token}"}, json={"query": params})
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["status"] == "incomplete" and blocked.json()["items"] == []
    chat_headers = {"Authorization": f"Bearer {chat_token}"}
    managed_counts = client.post(count_route, headers=chat_headers, json=selectors)
    assert managed_counts.status_code == 200
    assert managed_counts.json()["status"] == "incomplete" and managed_counts.json()["files"] == []
    plain_file, _ = _add(repos, plain_id, "sample")
    plain_counts = client.post(f"/api/collections/{plain_id}/document-counts", headers=chat_headers, json=selectors)
    assert plain_counts.status_code == 200, plain_counts.text
    assert plain_counts.json()["total_occurrences"] == 2 and plain_counts.json()["files"][0]["file_id"] == plain_file
    local_card = collections_exhaustive_query(collection_id, **params, private_card=True)
    assert local_card == asyncio.run(foundation("missing", **params, private_card=True))
    assert local_card["render"] == "private_document_query" and "sample" not in json.dumps(local_card)
    for changes, message in (
        ({"where_values": []}, "invalid evidence filter values"),
        ({"table": "Invalid table"}, "invalid evidence table or column name"),
        ({"operation": "sum"}, "sum requires an explicit unit"),
        ({"operation": "join"}, "join requires join_table"),
        ({"additional_collection_ids": ["other"] * 8}, "select between one and 8 Collections"),
    ):
        invalid = {**params, **changes}
        with pytest.raises(ValueError, match=message):
            collections_exhaustive_query(collection_id, **invalid, private_card=True)
        with pytest.raises(ValueError, match=message):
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
    withdrawn_counts = client.post(count_route, headers=headers, json=selectors)
    assert withdrawn_counts.status_code == 200 and withdrawn_counts.json()["status"] == "incomplete"
    assert withdrawn_counts.json()["matched_files"] is None and not withdrawn_counts.json()["files"]
    withheld_cli = cli_client_both["invoke"](["collections", "document-counts", collection_id, "sample"])
    assert withheld_cli.exit_code == 0 and withheld_cli.stdout.endswith("source: server\n")


def test_approved_calculation_requires_its_full_approved_scope_and_private_reader(seeded_app_both, monkeypatch):
    import src.repositories as repos
    from app import instance_config
    from app.api import document_queries
    from app.api.mcp import foundation_tools
    from app.auth.access import mint_session_jwt
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import ChannelPrincipal
    from app.chat.types import Surface
    from mcp.server.mcpserver import MCPServer
    from src.ingest import reviewed_text_evidence as reviewed_evidence
    from src.ingest.document_preparation import preparation_with_table_evidence, prepare_document
    from src.ingest.reviewed_text_evidence import load_review_manifest, reviewed_text_evidence
    from tests.db_pg.test_exhaustive_snapshot_pg import _add

    world = seeded_app_both
    client = world["client"]
    data_dir = Path(world["data_dir"])
    staging = data_dir / "document-evidence"
    staging.mkdir(exist_ok=True)
    admin, analyst = "admin1", "analyst1"
    access = repos.document_reader_access_repo()

    collection_ids = iter(
        sorted(
            repos.file_corpora_repo().create(
                name=f"Managed Collection {index}",
                slug=f"managed-collection-{index}",
                description=None,
                created_by=admin,
            )
            for index in range(15)
        )
    )

    def reserve_managed_collection(slug):
        cid = next(collection_ids)
        repos.source_connections_repo().create(id=slug, name=slug, source_type="test", config={})
        assert access.reserve_collection(slug, cid)
        return cid

    def add_managed_collection(slug):
        cid = reserve_managed_collection(slug)
        file_id, blob = _add(repos, cid, slug)
        reader = preparation_with_table_evidence(prepare_document)
        evidence = reader(Path(blob.storage_path), "text/markdown").table_evidence
        assert evidence is not None
        access.set_workbook_evidence(slug, file_id, blob.sha256, evidence.model_dump_json())
        for user_id in (admin, analyst):
            subject = f"{slug}-{user_id}"
            assert access.bind(slug, user_id, cid, subject)
            refresh = access.begin_refresh(slug, user_id, subject)
            assert access.publish(
                refresh, {file_id: blob.sha256}, "cursor", verified_at=datetime.now(UTC), lifetime=timedelta(minutes=5)
            )
        return cid, file_id, blob, evidence

    unapproved = [reserve_managed_collection(f"calculation-unapproved-{index}") for index in range(2)]
    member, member_file, member_blob, member_native_evidence = add_managed_collection("calculation-member")
    evidence_only = {
        slug: reserve_managed_collection(slug) for slug in (f"calculation-evidence-only-{index}" for index in range(9))
    }
    primary, _, primary_blob, _ = add_managed_collection("calculation-primary")
    decoy, _, decoy_blob, _ = add_managed_collection("calculation-decoy")
    third, _, third_blob, _ = add_managed_collection("calculation-third")
    group = repos.user_groups_repo().create("Calculation analysts")["id"]
    repos.user_group_members_repo().add_member(analyst, group, source="manual")
    grants = repos.resource_grants_repo()
    for collection_id in (*unapproved, *evidence_only.values(), primary, decoy, third):
        grants.create(group, "collection", collection_id)

    body = {
        "version": 1,
        "connection_id": "calculation-primary",
        "collection_id": primary,
        "tables": {"records": {"columns": ["key", "name"]}},
        "documents": {primary_blob.sha256: {"records": []}},
        "calculations": {
            "names": {
                "title": "Approved names",
                "additional_collection_ids": [member],
                "query": {"operation": "list", "table": "records", "key": "key", "field": "name"},
            }
        },
    }
    approvals = {}
    get_value = instance_config.get_value

    def config(*path, **kwargs):
        if path == ("document_sources", "reviewed_manifests"):
            return approvals
        return get_value(*path, **kwargs)

    def approve(manifest=body):
        raw = json.dumps(manifest).encode()
        digest = hashlib.sha256(raw).hexdigest()
        (staging / f"{digest}.json").write_bytes(raw)
        approvals[manifest["connection_id"]] = digest
        return digest

    monkeypatch.setattr(instance_config, "get_value", config)
    original_digest = approve()
    hidden_digest = approve(
        {
            **body,
            "connection_id": "calculation-member",
            "collection_id": member,
            "documents": {member_blob.sha256: {"records": []}},
            "calculations": {
                "hidden_name": {
                    "title": "Hidden calculation",
                    "query": {"operation": "list", "table": "records", "key": "key", "field": "name"},
                }
            },
        }
    )
    approve(
        {
            **body,
            "connection_id": "calculation-decoy",
            "collection_id": decoy,
            "documents": {decoy_blob.sha256: {"records": []}},
            "calculations": {
                "related_names": {
                    "title": "Related records",
                    "query": {
                        "operation": "join",
                        "table": "records",
                        "key": "key",
                        "field": "key",
                        "join_table": "records",
                        "join_key": "key",
                        "join_field": "name",
                    },
                },
            },
        }
    )

    approve(
        {
            **body,
            "connection_id": "calculation-third",
            "collection_id": third,
            "documents": {third_blob.sha256: {"records": []}},
        }
    )
    approvals["not-a-reservation"] = original_digest

    def approve_evidence(only):
        for connection_id, collection_id in only:
            approve(
                {
                    **body,
                    "connection_id": connection_id,
                    "collection_id": collection_id,
                    "calculations": {},
                }
            )

    evidence_sources = list(evidence_only.items())
    approve_evidence(evidence_sources[:2])

    sessions = repos.chat_session_repo()
    admin_chat = sessions.create_session(user_email="admin@test.com", surface=Surface.WEB)
    analyst_chat = sessions.create_session(user_email="analyst@test.com", surface=Surface.WEB)
    direct_admin = {"Authorization": f"Bearer {world['admin_token']}"}
    direct_analyst = {"Authorization": f"Bearer {world['analyst_token']}"}
    admin_private = {**direct_admin, "X-Agnes-Private-Chat": admin_chat.id}
    analyst_private = {**direct_analyst, "X-Agnes-Private-Chat": analyst_chat.id}

    detail_path = f"/api/collections/{primary}"
    path = f"{detail_path}/exhaustive-query"
    detail = client.get(detail_path, headers=direct_analyst)
    assert detail.status_code == 200, detail.text
    advertised = detail.json()["document_calculations"]
    published_revision = advertised["names"]["revision"]
    assert advertised == {
        "names": {"title": "Approved names", "selection": None, "revision": published_revision, "operation": "list"}
    }
    assert member not in json.dumps(advertised) and original_digest not in json.dumps(advertised)
    list_path = "/api/collections"
    plain_response = client.get(list_path, headers=direct_analyst)
    assert plain_response.status_code == 200
    plain = plain_response.json()
    assert "document_calculations_next_after" not in plain
    assert all("document_calculations" not in row for row in plain["items"])
    assert {*unapproved, primary, decoy, third} <= {row["id"] for row in plain["items"]}
    assert member not in plain_response.text

    loaded = []

    def track_load(data_dir, digest, connection_id, collection_id):
        loaded.append(collection_id)
        return load_review_manifest(data_dir, digest, connection_id, collection_id)

    with monkeypatch.context() as patch:
        patch.setattr(reviewed_evidence, "load_review_manifest", track_load)
        first = client.get(list_path, params={"document_calculations_after": ""}, headers=direct_analyst)
        assert first.status_code == 200 and first.headers["Cache-Control"] == "private, no-store"
        first_page = first.json()
        collection_order = [primary, decoy, third]
        first_evidence = list(evidence_only.values())[:2]
        assert loaded == [*first_evidence, *collection_order[:2]]
        cursor = first_page["document_calculations_next_after"]
        assert cursor == decoy
        second = client.get(list_path, params={"document_calculations_after": cursor}, headers=direct_analyst)
        assert second.status_code == 200
        second_page = second.json()
        assert second_page["document_calculations_next_after"] is None
        assert loaded == [*first_evidence, *collection_order]
    for response, page, ids in ((first, first_page, collection_order[:2]), (second, second_page, collection_order[2:])):
        assert [row["id"] for row in page["items"]] == [row["id"] for row in plain["items"]]
        published = {row["id"]: row["document_calculations"] for row in page["items"] if "document_calculations" in row}
        assert published == {
            collection_id: client.get(f"{list_path}/{collection_id}", headers=direct_analyst).json()[
                "document_calculations"
            ]
            for collection_id in ids
        }
        assert not any(value in response.text for value in (member, hidden_digest, member_file, "hidden_name"))
        assert "document_query_schema" not in response.text
    with monkeypatch.context() as patch:
        patch.setattr(reviewed_evidence, "load_review_manifest", track_load)
        loaded.clear()
        published_approvals = approvals.copy()
        approvals.pop("calculation-decoy")
        approvals.pop("calculation-third")
        sole = client.get(list_path, params={"document_calculations_after": ""}, headers=direct_analyst)
        assert sole.json()["document_calculations_next_after"] is None
        assert {row["id"] for row in sole.json()["items"] if "document_calculations" in row} == {primary}
        assert loaded == [*first_evidence, primary]
        approvals.update(published_approvals)

        approve_evidence(evidence_sources[2:])
        loaded.clear()
        bounded = client.get(list_path, params={"document_calculations_after": ""}, headers=direct_analyst)
        evidence_ids = list(evidence_only.values())
        assert bounded.json() == {**plain, "document_calculations_next_after": evidence_ids[7]}
        assert loaded == evidence_ids[:8]
        resumed = client.get(list_path, params={"document_calculations_after": evidence_ids[7]}, headers=direct_analyst)
        assert resumed.json()["document_calculations_next_after"] == decoy
        assert {row["id"] for row in resumed.json()["items"] if "document_calculations" in row} == {primary, decoy}
        assert loaded == [*evidence_ids, primary, decoy]
        loaded.clear()
        by_operation = {"document_calculations_operation": "join"}
        filtered_page = client.get(list_path, params=by_operation, headers=direct_analyst)
        assert filtered_page.headers["Cache-Control"] == "private, no-store"
        assert filtered_page.json() == {"items": [], "document_calculations_next_after": evidence_ids[7]}
        assert loaded == evidence_ids[:8]
        filtered_resumed = client.get(
            list_path, params={**by_operation, "document_calculations_after": evidence_ids[7]}, headers=direct_analyst
        )
        assert filtered_resumed.status_code == 200
        assert filtered_resumed.json()["document_calculations_next_after"] is None
        (matched,) = filtered_resumed.json()["items"]
        assert matched["id"] == decoy
        assert set(matched["document_calculations"]) == {"related_names"}
        assert loaded == [*evidence_ids, *collection_order]
        assert not any(value in filtered_resumed.text for value in (member, hidden_digest, member_file, "hidden_name"))

    beyond = client.get(list_path, params={"document_calculations_after": "unknown"}, headers=direct_analyst)
    assert beyond.json() == {**plain, "document_calculations_next_after": None}

    approvals["not-a-reservation"] = "invalid digest"
    invalid_config = client.get(list_path, params={"document_calculations_after": ""}, headers=direct_analyst)
    assert invalid_config.json() == {**plain, "document_calculations_next_after": None}
    del approvals["not-a-reservation"]

    channel = ChannelPrincipal(
        session_id="collection-list-channel-session",
        channel_id="collection-list-channel",
        thread_id="collection-list-thread",
        agent_id="collection-list-agent",
        member_user_ids=(analyst,),
        turn_id="collection-list-turn",
        attempt=1,
        actor_user_id=analyst,
        intersection={"collection": frozenset({primary})},
    )
    with monkeypatch.context() as patch:
        patch.setitem(client.app.dependency_overrides, get_current_user, lambda: channel)
        channel_list = client.get(list_path, params={"document_calculations_after": ""})
    assert channel_list.json() == {"items": [row for row in plain["items"] if row["id"] == primary]}
    from cli.lib.document_query import compact_collection_listing

    unavailable_discovery = compact_collection_listing(channel_list.json(), operation="list")
    assert unavailable_discovery["status"] == "unavailable"
    assert unavailable_discovery["items"] == []
    assert unavailable_discovery["document_calculations_next_after"] is None

    select = {"calculation_id": "names", "calculation_revision": published_revision}
    server = MCPServer("test")
    analyst_token = mint_session_jwt("analyst@test.com", analyst_chat.id)
    foundation_tools.register_foundation_tools(
        server, base_url="http://testserver", headers_fn=lambda: {"Authorization": f"Bearer {analyst_token}"}
    )
    monkeypatch.setattr(
        foundation_tools, "_self_call_client", lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app))
    )
    discover = server._tool_manager.get_tool("collections_list").fn
    first_discovery = asyncio.run(discover(document_calculations_operation="list"))
    assert first_discovery["items"] == [] and first_discovery["document_calculations_next_after"] == evidence_ids[7]
    discovery = asyncio.run(discover(first_discovery["document_calculations_next_after"], "list"))
    (entry,) = [row for row in discovery["items"] if row["id"] == primary]
    names = entry["document_calculations"]["names"]
    assert set(names) == {*advertised["names"], "calculation_id"}
    assert names["calculation_id"] == select["calculation_id"] and names["revision"] == published_revision
    assert names["selection"] is None
    assert not any(value in json.dumps(discovery) for value in (member, "hidden_name", "Hidden calculation"))
    prepare = server._tool_manager.get_tool("collections_prepare_calculation").fn
    assert asyncio.run(prepare(primary, **select))["status"] == "awaiting_reader"
    refused = asyncio.run(prepare(primary[:-1], **select))
    member_detail = client.get(f"/api/collections/{member}", headers=direct_admin).json()
    hidden_revision = member_detail["document_calculations"]["hidden_name"]["revision"]
    assert asyncio.run(prepare(member, "hidden_name", hidden_revision)) == refused
    assert asyncio.run(prepare(primary, "missing", published_revision)) == refused
    assert refused["status"] == "unavailable" and "render" not in refused
    assert set(refused) == {"status", "hint"}
    unexpected_names = asyncio.run(prepare(primary, **select, where_values=["calculation-primary"]))
    assert unexpected_names["status"] == "unavailable" and "render" not in unexpected_names
    assert "where_values" in unexpected_names["hint"]
    assert sessions.get_session(analyst_chat.id).private_since is None

    assert client.post(path, headers=direct_admin, json=select).status_code == 403
    chat_token = mint_session_jwt("admin@test.com", admin_chat.id)
    assert (
        client.post(path, headers={**admin_private, "Authorization": f"Bearer {chat_token}"}, json=select).status_code
        == 403
    )
    assert (
        client.post(path, headers={**direct_analyst, "X-Agnes-Private-Chat": admin_chat.id}, json=select).status_code
        == 404
    )
    assert (
        client.post(path, headers=admin_private, json={**select, "additional_collection_ids": [decoy]}).status_code
        == 422
    )

    completed = client.post(path, headers=admin_private, json=select)
    assert completed.status_code == 200 and completed.json()["status"] == "complete", completed.text
    assert completed.headers["Cache-Control"] == "private, no-store"
    assert {tuple(item["values"]) for item in completed.json()["items"]} == {
        ("calculation-primary",),
        ("calculation-member",),
    }
    assert sessions.get_session(admin_chat.id).private_since is not None

    denied = client.post(path, headers=analyst_private, json=select)
    unknown = client.post(path, headers=analyst_private, json={**select, "calculation_id": "missing"})
    assert denied.status_code == unknown.status_code == 200
    assert denied.json() == unknown.json()
    assert denied.json()["reason"] == "scope_unavailable" and denied.json()["items"] == []
    assert member not in denied.text and "calculation-member" not in denied.text

    grants.create(group, "collection", member)
    assert client.post(path, headers=analyst_private, json=select).json() == completed.json()
    access.revoke("calculation-member", analyst)
    assert client.post(path, headers=analyst_private, json=select).json() == denied.json()

    member_source = "calculation-member"
    source_text = Path(member_blob.storage_path).read_text()
    row = source_text.splitlines()[4]
    left = row.index(member_source)
    right = row.index(member_source, left + len(member_source))
    member_manifest = json.dumps(
        {
            "version": 1,
            "connection_id": member_source,
            "collection_id": member,
            "tables": {"records": {"columns": ["key", "name"], "key": ["key", "name"]}},
            "documents": {
                member_blob.sha256: {
                    "records": [[[5, left, left + len(member_source)], [5, right, right + len(member_source)]]]
                }
            },
        }
    ).encode()
    member_digest = hashlib.sha256(member_manifest).hexdigest()
    (staging / f"{member_digest}.json").write_bytes(member_manifest)
    approvals[member_source] = member_digest
    member_review = load_review_manifest(data_dir, member_digest, member_source, member)
    drifted = reviewed_text_evidence(member_review, member_blob.sha256, source_text)
    assert drifted is not None
    access.set_workbook_evidence(member_source, member_file, member_blob.sha256, drifted.model_dump_json())
    incompatible = client.post(path, headers=admin_private, json=select)
    assert incompatible.status_code == 200 and incompatible.json()["reason"] == "incompatible_evidence"
    assert incompatible.json()["items"] == []
    approvals.pop(member_source)
    access.set_workbook_evidence(
        member_source, member_file, member_blob.sha256, member_native_evidence.model_dump_json()
    )

    real_run = document_queries.run_exhaustive_for_collections

    def replace_during_query(*args, **kwargs):
        outcome = real_run(*args, **kwargs)
        assert outcome.status == "complete"
        body["calculations"]["names"]["additional_collection_ids"] = [decoy]
        approve()
        return outcome

    with monkeypatch.context() as patch:
        patch.setattr(document_queries, "run_exhaustive_for_collections", replace_during_query)
        assert client.post(path, headers=admin_private, json=select).json() == denied.json()
    updated_revision = client.get(detail_path, headers=direct_admin).json()["document_calculations"]["names"][
        "revision"
    ]
    assert updated_revision != published_revision
    assert asyncio.run(prepare(primary, **select)) == refused
    assert asyncio.run(prepare(primary, "names", updated_revision))["status"] == "awaiting_reader"
    assert client.post(path, headers=admin_private, json=select).json() == denied.json()
    approvals.clear()
    assert "document_calculations" not in client.get(detail_path, headers=direct_admin).json()
    revoked_list = client.get(list_path, params={"document_calculations_after": ""}, headers=direct_analyst)
    assert all("document_calculations" not in row for row in revoked_list.json()["items"])
    assert revoked_list.json()["document_calculations_next_after"] is None
    assert client.post(path, headers=admin_private, json=select).json() == denied.json()
