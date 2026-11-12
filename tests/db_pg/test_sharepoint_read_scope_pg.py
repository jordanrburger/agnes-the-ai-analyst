from __future__ import annotations

import hashlib
import json
import uuid
from types import SimpleNamespace

import pytest
import yaml

pytestmark = pytest.mark.pg_only

SP_MARKERS = ("spcanary", "spmixed", "spnameleg")

UP_EXPECTED = {
    "collections_search_up": "upcanary",
    "collections_search_up_name": "upnameleg",
    "knowledge_search_up": "upcanary",
    "files_list": "upcanary-in.md",
    "graph_search": "upcanary-client",
    "graph_claims_up": "upinclaim",
    "graph_neighbors": "upcanary_edge",
    "graph_edges_up": "upcanary_edge",
    "graph_facets": "upcanary-client",
    "graph_type_map": '"client"',
}

READERS = ("collection_reader", "stack_admin", "session_admin")
ALL_READERS = ("collection_reader", "file_grantee", "stack_admin", "session_admin")


def _set_read_model(tmp_path, value: str) -> None:
    import app.instance_config as ic

    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text(
        yaml.safe_dump(
            {
                "sharepoint": {"read_model": value},
                "corporate_memory_v2": {"enabled": True},
            }
        )
    )
    ic.reset_cache()


def _pat(user_id: str, email: str, surface: str) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return token


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")

    from app.auth.jwt import create_access_token
    from app.resource_types import ResourceType
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import (
        corpus_chunks_repo,
        corpus_files_repo,
        file_corpora_repo,
        graph_repo,
        knowledge_digests_repo,
        memory_items_repo,
        memory_notes_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )
    from src.sharepoint_access import dependencies
    from src.sharepoint_access.dependencies import SubjectKind

    users_repo().create(id="uploader1", email="uploader@test.com", name="Uploader")
    users_repo().create(id="analyst2", email="analyst2@test.com", name="Grantee")

    corpora = file_corpora_repo()
    col_sp = corpora.create(name="Sharepoint Col", slug="sharepoint-col", description=None, created_by="uploader1")
    col_other = corpora.create(name="Other Col", slug="other-col", description=None, created_by="uploader1")

    files = corpus_files_repo()
    chunks = corpus_chunks_repo()

    def add_file(corpus_id, filename, *, sp, text=None, parent=None):
        file_id = files.add(
            corpus_id=corpus_id,
            filename=filename,
            sha256=f"sha-{filename}",
            file_type=filename.rsplit(".", 1)[-1],
            size_bytes=10,
            storage_path=None,
            parent_file_id=parent,
            sp_origin="sharepoint" if sp else None,
        )
        if text:
            chunks.add_many([{"corpus_id": corpus_id, "file_id": file_id, "ordinal": 0, "text": text}])
        return file_id

    f = SimpleNamespace()
    f.sp1 = add_file(col_sp, "spcanary-report.md", sp=True, text="SPCANARY quarterly figures alpha")
    f.arch = add_file(col_sp, "spcanary-archive.zip", sp=True)
    f.child = add_file(col_sp, "spcanary-child.md", sp=True, text="SPCANARY child inner text", parent=f.arch)
    f.spname = add_file(col_sp, "spnameleg-doc.md", sp=True, text="dolor sit amet filler")
    f.up_in = add_file(col_sp, "upcanary-in.md", sp=False, text="UPCANARY inside the sharepoint collection")
    f.up_other = add_file(col_other, "upcanary-other.md", sp=False, text="UPCANARY other collection text")
    f.upname = add_file(col_other, "upnameleg-doc.md", sp=False, text="dolor sit amet filler")

    graph = graph_repo()
    s_sp = graph.create_node(type="spcanary_client", natural_key="spcanary-client", corpus_id=col_sp)
    s_rev = graph.create_node(type="spcanary_client", natural_key="spcanary-revealed", corpus_id=col_sp)
    s_up = graph.create_node(type="client", natural_key="upcanary-client", corpus_id=col_other)
    s_up2 = graph.create_node(type="client", natural_key="upcanary-partner", corpus_id=col_other)

    def claim(file_id, corpus_id, quote, **target):
        graph.add_claim(
            corpus_file_id=file_id, corpus_id=corpus_id, file_sha256=files.get(file_id)["sha256"], quote=quote, **target
        )

    claim(f.sp1, col_sp, "SPCANARY quarterly figures alpha", fact_id=s_sp)
    claim(f.sp1, col_sp, "SPCANARY revealed statement", fact_id=s_rev)
    claim(f.up_other, col_other, "UPCANARY other collection text", fact_id=s_up)
    claim(f.up_in, col_sp, "UPINCLAIM inside the sharepoint collection", fact_id=s_up)
    claim(f.sp1, col_sp, "SPMIXED figure from the sharepoint file", fact_id=s_up)
    claim(f.up_other, col_other, "UPCANARY partner statement", fact_id=s_up2)
    e_sp = graph.create_edge(src=s_sp, type="spcanary_edge", dst=s_up)
    e_up = graph.create_edge(src=s_up, type="upcanary_edge", dst=s_up2)
    claim(f.sp1, col_sp, "SPCANARY edge evidence", edge_id=e_sp)
    claim(f.up_other, col_other, "UPCANARY edge evidence", edge_id=e_up)
    graph.upsert_correction(
        subject_kind="fact",
        subject_id=s_rev,
        natural_keys={"aliases": []},
        verdict="revealed",
        reason="announced",
        decided_by="admin1",
    )

    digests = knowledge_digests_repo()
    digest = SimpleNamespace()

    def add_digest(slug, record):
        digest_id = digests.create(
            slug=slug, title=slug, instructions="x", source_corpus_ids=[col_sp], created_by="admin1"
        )
        digests.set_generated(digest_id, output_md=f"# {slug}", source_fingerprint="fp1", model=None)
        if record is not None:
            dependencies.record(SubjectKind.DIGEST_VERSION, f"{digest_id}@fp1", record)
        return digest_id

    digest.norec = add_digest("digest-norec", None)
    digest.none = add_digest("digest-none", [])
    digest.sp = add_digest("digest-sp", [(f.sp1, files.get(f.sp1)["sha256"])])
    digest.up = add_digest("digest-up", [(f.up_in, files.get(f.up_in)["sha256"])])

    items = memory_items_repo()
    memory = SimpleNamespace(norec="mem_sp_norec", none="mem_sp_none")
    for item_id in (memory.norec, memory.none):
        items.create_item(
            item_id=item_id,
            title=item_id,
            statement=f"{item_id} statement",
            entities=[],
            scope="all",
            domain_ids=[],
            provenance="proposal",
            proposal_id=None,
            created_by="admin1",
        )
    dependencies.record(SubjectKind.MEMORY_REVISION, f"{memory.none}:1", [])

    notes = SimpleNamespace(norec="am_sp_norec", none="am_sp_none")
    for note_id in (notes.norec, notes.none):
        memory_notes_repo().create(
            id=note_id,
            scope="agent:ag_sp/user:admin1",
            content=f"{note_id} content",
            status="active",
            created_by="admin1",
            reader=MemoryReader.notebook_of_agent("ag_sp"),
        )
    dependencies.record(SubjectKind.AGENT_MEMORY, notes.none, [])

    groups = user_groups_repo()
    readers_group = groups.create(name="sp-readers", description="t", created_by="test")["id"]
    for member in ("analyst1", "admin1"):
        user_group_members_repo().add_member(member, readers_group, source="admin")
    grants = resource_grants_repo()
    for resource_type, resource_id in (
        (ResourceType.COLLECTION.value, col_sp),
        (ResourceType.COLLECTION.value, col_other),
        *((ResourceType.KNOWLEDGE_DIGEST.value, d) for d in (digest.norec, digest.none, digest.sp, digest.up)),
    ):
        grants.ensure_grant(readers_group, resource_type, resource_id, assigned_by="admin1")
    grantee_group = groups.create(name="sp-file-grantees", description="t", created_by="test")["id"]
    user_group_members_repo().add_member("analyst2", grantee_group, source="admin")
    for file_id in (f.up_in, f.sp1):
        grants.ensure_grant(grantee_group, ResourceType.CORPUS_FILE.value, file_id, assigned_by="admin1")

    tokens = {
        "collection_reader": create_access_token("analyst1", "analyst@test.com"),
        "file_grantee": create_access_token("analyst2", "analyst2@test.com"),
        "stack_admin": _pat("admin1", "admin@test.com", "stack"),
        "session_admin": seeded_app_both["admin_token"],
    }
    users = {
        "collection_reader": {"id": "analyst1", "email": "analyst@test.com"},
        "file_grantee": {"id": "analyst2", "email": "analyst2@test.com"},
        "stack_admin": {"id": "admin1", "email": "admin@test.com"},
        "session_admin": {"id": "admin1", "email": "admin@test.com"},
    }
    return SimpleNamespace(
        client=seeded_app_both["client"],
        tmp_path=tmp_path,
        tokens=tokens,
        users=users,
        col_sp=col_sp,
        col_other=col_other,
        files=f,
        subjects=SimpleNamespace(sp=s_sp, rev=s_rev, up=s_up, up2=s_up2),
        digest=digest,
        memory=memory,
        notes=notes,
    )


def _call(w, reader, method, path, body=None):
    resp = w.client.request(method, path, json=body, headers={"Authorization": f"Bearer {w.tokens[reader]}"})
    try:
        payload = resp.json()
    except ValueError:
        payload = resp.text
    return resp.status_code, payload


def _without_echo(payload):
    if not isinstance(payload, dict):
        return payload
    if "facets" in payload:
        return list(payload["facets"].values())
    return {key: value for key, value in payload.items() if key != "query"}


def _observe(w, reader):
    s = w.subjects
    graph_all = {"limit": 100, "include_claims": 3}
    requests = {
        "collections_search_sp": ("GET", "/api/collections/search?q=spcanary&k=50", None),
        "collections_search_sp_name": ("GET", "/api/collections/search?q=spnameleg&k=50", None),
        "collections_search_up": ("GET", "/api/collections/search?q=upcanary&k=50", None),
        "collections_search_up_name": ("GET", "/api/collections/search?q=upnameleg&k=50", None),
        "knowledge_search_sp": ("GET", "/api/knowledge/search?q=spcanary&k=50", None),
        "knowledge_search_up": ("GET", "/api/knowledge/search?q=upcanary&k=50", None),
        "files_list": ("GET", f"/api/collections/{w.col_sp}/files?limit=100", None),
        "collection_detail": ("GET", f"/api/collections/{w.col_sp}", None),
        "library": ("GET", "/api/library?limit=200", None),
        "graph_search": ("POST", "/api/graph/search", graph_all),
        "graph_search_revealed": ("POST", "/api/graph/search", {"q": "spcanary-revealed"}),
        "graph_claims_up": ("GET", f"/api/graph/{s.up}/claims", None),
        "graph_claims_sp": ("GET", f"/api/graph/{s.sp}/claims", None),
        "graph_claims_revealed": ("GET", f"/api/graph/{s.rev}/claims", None),
        "graph_neighbors": ("POST", "/api/graph/neighbors", {"subject_id": s.up, "include_claims": 3}),
        "graph_edges_sp": ("POST", "/api/graph/edges", {"edge_type": "spcanary_edge", "include_claims": 3}),
        "graph_edges_up": ("POST", "/api/graph/edges", {"edge_type": "upcanary_edge", "include_claims": 3}),
        "graph_facets": ("GET", "/api/graph/facets?types=client,spcanary_client", None),
        "graph_type_map": ("GET", "/api/graph/type-map", None),
    }
    out = {}
    for name, (method, path, body) in requests.items():
        status, payload = _call(w, reader, method, path, body)
        out[name] = SimpleNamespace(status=status, text=json.dumps(_without_echo(payload)).lower())
    return out


def _digest_ids(w, reader):
    status, payload = _call(w, reader, "GET", "/api/knowledge/digests")
    assert status == 200, payload
    by_slug = {d["slug"]: d["id"] for d in payload["digests"]}
    return {slug for slug in by_slug}


def _digest_content_statuses(w, reader):
    return {
        name: _call(w, reader, "GET", f"/api/knowledge/digests/{getattr(w.digest, name)}/content")[0]
        for name in ("norec", "none", "sp", "up")
    }


def _bundle_ids(w, reader):
    status, payload = _call(w, reader, "GET", "/api/memory/bundle")
    assert status == 200, payload
    return {item["id"] for item in payload["approved"]}


@pytest.mark.parametrize("reader", READERS)
def test_document_mode_hides_sharepoint_on_every_read_surface(world, reader):
    _set_read_model(world.tmp_path, "document")
    sees_sharepoint = reader == "session_admin"

    observed = _observe(world, reader)

    leaks = {
        name: [obs.text[max(0, obs.text.find(m) - 80) : obs.text.find(m) + 120] for m in SP_MARKERS if m in obs.text]
        for name, obs in observed.items()
        if not sees_sharepoint and any(m in obs.text for m in SP_MARKERS)
    }
    assert not leaks, leaks

    for name, obs in observed.items():
        assert obs.status in (200, 404), (name, obs.status, obs.text[:300])
    for name, marker in UP_EXPECTED.items():
        assert marker in observed[name].text, (name, observed[name].text[:400])

    assert observed["graph_claims_up"].status == 200
    assert "spmixed" not in observed["graph_claims_up"].text or sees_sharepoint
    expected_status = 200 if sees_sharepoint else 404
    assert observed["graph_claims_sp"].status == expected_status
    assert observed["graph_claims_revealed"].status == expected_status

    if sees_sharepoint:
        for name, marker in {
            "collections_search_sp": "spcanary",
            "collections_search_sp_name": "spnameleg",
            "knowledge_search_sp": "spcanary",
            "files_list": "spcanary-report.md",
            "graph_search": "spcanary-client",
            "graph_search_revealed": "spcanary-revealed",
            "graph_claims_up": "spmixed",
            "graph_edges_sp": "spcanary_edge",
            "graph_facets": "spcanary-client",
            "graph_type_map": "spcanary_client",
        }.items():
            assert marker in observed[name].text, (name, observed[name].text[:400])


@pytest.mark.parametrize("reader", READERS)
def test_document_mode_type_first_edges_reads_the_same_edges(world, reader, monkeypatch):
    import app.switches

    _set_read_model(world.tmp_path, "document")
    reads = {
        "sp": {"edge_type": "spcanary_edge", "include_claims": 3},
        "up": {"edge_type": "upcanary_edge", "include_claims": 3},
        "up_by_client": {"edge_type": "upcanary_edge", "src_type": "client", "limit": 1},
        "up_extended": {"edge_type": "upcanary_edge", "extend_edge_type": "spcanary_edge", "extend_from": "dst"},
    }
    before = {name: _call(world, reader, "POST", "/api/graph/edges", body) for name, body in reads.items()}
    switch_value = app.switches.switch_value
    monkeypatch.setattr(
        app.switches,
        "switch_value",
        lambda name, *a, **k: True if name == "graph_type_first_edges" else switch_value(name, *a, **k),
    )

    after = {name: _call(world, reader, "POST", "/api/graph/edges", body) for name, body in reads.items()}

    assert after == before
    assert "upcanary_edge" in json.dumps(after["up"][1])


def _collection_summary(w, reader):
    status, payload = _call(w, reader, "GET", f"/api/collections/{w.col_sp}")
    assert status == 200, payload
    return payload["files_total"], {row["filename"] for row in payload["files"]}


@pytest.mark.parametrize("reader", READERS)
def test_document_mode_counts_cover_only_readable_files(world, reader):
    _set_read_model(world.tmp_path, "document")

    status, listing = _call(world, reader, "GET", f"/api/collections/{world.col_sp}/files?limit=100")
    assert status == 200
    names = {row["filename"] for row in listing["files"]}
    if reader == "session_admin":
        assert listing["total"] == 5
        assert "spcanary-report.md" in names
    else:
        assert listing["total"] == 1
        assert names == {"upcanary-in.md"}

    total, summary_names = _collection_summary(world, reader)
    assert (total, summary_names) == (len(names), names)


@pytest.mark.parametrize("reader", ALL_READERS)
def test_document_mode_preview_gate_and_file_grants(world, reader):
    _set_read_model(world.tmp_path, "document")
    sees_sharepoint = reader == "session_admin"
    f = world.files

    def preview(file_id):
        return _call(world, reader, "GET", f"/api/collections/{world.col_sp}/files/{file_id}/preview")[0]

    assert preview(f.sp1) == (200 if sees_sharepoint else 404)
    assert preview(f.child) == (200 if sees_sharepoint else 404)
    assert preview(f.up_in) == 200


@pytest.mark.parametrize("reader", ("collection_reader", "stack_admin"))
def test_document_mode_file_actions_refuse_an_unreadable_file(world, reader):
    _set_read_model(world.tmp_path, "document")
    unreadable = f"/api/collections/{world.col_sp}/files/{world.files.sp1}"
    from src.repositories import resource_grants_repo

    refusals = [
        _call(world, reader, "DELETE", f"/api/collections/{world.col_sp}/files/{file_id}")
        for file_id in (world.files.sp1, world.files.up_in, "cf_does_not_exist")
    ]
    assert all(refusal == refusals[0] for refusal in refusals)
    assert refusals[0][0] == 403
    assert refusals[0][1]["detail"]["reason"] == "collection_edit_required"

    grants = resource_grants_repo()
    for grant in grants.list_all(resource_type="collection"):
        if grant["resource_id"] in (world.col_sp, world.col_other):
            grants.update_access_level(grant["id"], "edit")

    assert _call(world, reader, "POST", f"{unreadable}/reingest")[0] == 404
    assert _call(world, reader, "POST", f"{unreadable}/move", {"target_collection_id": world.col_other})[0] == 404
    assert _call(world, reader, "DELETE", unreadable)[0] == 404
    assert _collection_summary(world, "session_admin")[0] == 5

    from src.repositories import corpus_files_repo

    corpus_files_repo().update_path(world.files.sp1, path="Docs/spcanary-report.md", filename="spcanary-report.md")
    sha_before = corpus_files_repo().get(world.files.sp1)["sha256"]
    upload = world.client.post(
        f"/api/collections/{world.col_sp}/files",
        files=[("files", ("spcanary-report.md", b"overwritten", "text/markdown"))],
        data={"paths": ["Docs/spcanary-report.md"]},
        headers={"Authorization": f"Bearer {world.tokens[reader]}"},
    )
    assert upload.status_code == 404
    assert corpus_files_repo().get(world.files.sp1)["sha256"] == sha_before

    readable = f"/api/collections/{world.col_sp}/files/{world.files.up_in}"
    assert _call(world, reader, "DELETE", readable)[0] == 204


def test_document_mode_file_grantee_reaches_only_the_upload(world):
    _set_read_model(world.tmp_path, "document")
    observed = _observe(world, "file_grantee")
    for name, obs in observed.items():
        assert not any(m in obs.text for m in SP_MARKERS), name
        assert "upcanary" not in obs.text, name


@pytest.mark.parametrize("reader", ("collection_reader", "stack_admin", "session_admin"))
def test_document_mode_digests_and_memory_need_a_dependency_record(world, reader):
    _set_read_model(world.tmp_path, "document")
    everything = reader == "session_admin"

    assert _digest_ids(world, reader) == (
        {"digest-norec", "digest-none", "digest-sp", "digest-up"} if everything else {"digest-none", "digest-up"}
    )
    statuses = _digest_content_statuses(world, reader)
    assert statuses == {
        "norec": 200 if everything else 404,
        "none": 200,
        "sp": 200 if everything else 404,
        "up": 200,
    }
    assert _bundle_ids(world, reader) == (
        {world.memory.norec, world.memory.none} if everything else {world.memory.none}
    )


def test_document_mode_internal_paths_never_carry_the_admin_bypass(world):
    from app.chat.agent_profile import active_memories_for_readers
    from app.chat.document_links import resolve_document_matches

    _set_read_model(world.tmp_path, "document")
    admin = world.users["session_admin"]
    grantee = world.users["file_grantee"]

    assert resolve_document_matches("spcanary-report.md", admin) == []
    assert resolve_document_matches("spcanary-child.md", admin) == []
    assert [m["file"]["id"] for m in resolve_document_matches("upcanary-in.md", admin)] == [world.files.up_in]
    assert resolve_document_matches("spcanary-report.md", grantee) == []
    assert [m["file"]["id"] for m in resolve_document_matches("upcanary-in.md", grantee)] == [world.files.up_in]

    agent = {"id": "ag_sp", "owner_user_id": "admin1"}
    assert {m["id"] for m in active_memories_for_readers(agent, ["admin1"])} == {world.notes.none}


def test_collection_mode_keeps_todays_reads(world):
    from app.chat.agent_profile import active_memories_for_readers
    from app.chat.document_links import resolve_document_matches

    _set_read_model(world.tmp_path, "collection")

    observed = _observe(world, "collection_reader")
    for name, marker in {
        "collections_search_sp": "spcanary",
        "collections_search_sp_name": "spnameleg",
        "knowledge_search_sp": "spcanary",
        "files_list": "spcanary-report.md",
        "graph_search": "spcanary-client",
        "graph_search_revealed": "spcanary-revealed",
        "graph_claims_up": "spmixed",
        "graph_edges_sp": "spcanary_edge",
        "graph_type_map": "spcanary_client",
    }.items():
        assert marker in observed[name].text, (name, observed[name].text[:400])
    assert observed["graph_claims_sp"].status == 200
    assert _collection_summary(world, "collection_reader")[0] == 5

    for file_id in (world.files.sp1, world.files.up_in):
        status, _ = _call(world, "file_grantee", "GET", f"/api/collections/{world.col_sp}/files/{file_id}/preview")
        assert status == 200
    grantee = world.users["file_grantee"]
    assert [m["file"]["id"] for m in resolve_document_matches("spcanary-report.md", grantee)] == [world.files.sp1]

    revealed_status, _ = _call(world, "file_grantee", "GET", f"/api/graph/{world.subjects.rev}/claims")
    assert revealed_status == 200

    assert _digest_ids(world, "collection_reader") == {"digest-norec", "digest-none", "digest-sp", "digest-up"}
    assert _bundle_ids(world, "collection_reader") == {world.memory.norec, world.memory.none}
    agent = {"id": "ag_sp", "owner_user_id": "admin1"}
    assert {m["id"] for m in active_memories_for_readers(agent, ["admin1"])} == {
        world.notes.norec,
        world.notes.none,
    }
