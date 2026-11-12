from __future__ import annotations

import json
import mimetypes
import time

import pytest

from src.corpus_allowlist import LIBRARY_REFUSAL_REASONS
from src.sql_ident import quote_ident
from tests.remote import _content_collections as cc
from tests.remote import _corpus
from tests.remote import _corpus_agnes_data as data
from tests.remote._admin import delete_action
from tests.remote._client import brief, error_code, json_or_none
from tests.remote._config import get_config
from tests.remote._content_chat import CHAT_ONLY_CASES, new_chat
from tests.remote._content_chat import upload as chat_upload
from tests.remote._mcp import open_session, unfence
from tests.remote._seed import GROUP_A
from tests.remote.test_cli import AgnesCli

pytestmark = pytest.mark.remote

DOCUMENTS = cc.collection_documents()
ALL_ENTRIES = cc.all_collection_entries()
TEXT_ENTRIES = cc.by_format(DOCUMENTS, cc.TEXT_FORMATS)
TABULAR_ENTRIES = cc.by_format(ALL_ENTRIES, cc.TABULAR_FORMATS)
TABULAR_PLANTED = [e for e in TABULAR_ENTRIES if e.get("planted")]
RAW_ENTRIES = cc.by_format(DOCUMENTS, cc.RAW_FORMATS)
IMAGE_PLANTED = [e for e in cc.by_format(DOCUMENTS, cc.IMAGE_FORMATS) if e.get("planted")]
ZIP_ENTRIES = cc.by_format(DOCUMENTS, cc.BUNDLE_FORMATS)
ORIGINAL_ENTRIES = cc.by_format(ALL_ENTRIES, cc.ORIGINAL_DOWNLOAD_FORMATS)
TEXT_PAIRS = cc.planted_pairs(TEXT_ENTRIES)
TABULAR_PAIRS = cc.planted_pairs(TABULAR_PLANTED)
RTF_ENTRIES = cc.by_format(DOCUMENTS, ("rtf",))
CHAT_ONLY = cc.chat_only_documents()
CLI_FORMATS = ("md", "docx", "pdf")
VISIBILITY_FORMATS = ("md", "docx", "pdf")
PERSONA_ROLES = ("owner", "grantee", "admin", "ungranted")
RTF_MARKERS = ("\\par", "{\\rtf", "\\fs", "\\b0")
REPLACE_PATH = "notes/replace-me.md"
ATTACHMENT_WHERE = "attachment"
LIBRARY_COPY_KINDS = ("image", "document")
BULK_SEED = 4101
BULK_ZIP_SEED = 4202
BULK_DELETE_SEED = 4303
SIZED_SEED = 4404
VOLUMES = [cc.VOLUME_STANDARD, pytest.param(cc.VOLUME_HEAVY, marks=pytest.mark.heavy)]
ORDERS_ENTRY = next(e for e in cc.collection_tabular() if e["path"] == "tabular/orders_2k.csv")


@pytest.fixture(scope="module")
def corpus(admin, seeder, remote_config) -> cc.UploadedCorpus:
    collection_id = cc.create_collection(admin, seeder, remote_config, "corpus", cleanup=admin)
    return cc.upload_corpus(admin, collection_id, ALL_ENTRIES, serialize=cc.TABLE_PRODUCING_FORMATS)


def _settled_row(corpus: cc.UploadedCorpus, entry: dict) -> dict:
    status = corpus.upload_status.get(entry["path"])
    assert status == 201, f"{cc.entry_id(entry)}: the multipart upload must answer 201, got {status}"
    row = corpus.row(entry)
    assert row is not None, f"{cc.entry_id(entry)}: the uploaded file is missing from the listing"
    return row


@pytest.mark.parametrize("entry", ALL_ENTRIES, ids=cc.entry_id)
def test_corpus_file_is_processed(corpus, entry):
    row = _settled_row(corpus, entry)
    if entry["format"] in cc.IMAGE_FORMATS:
        cc.skip_if_vision_rate_limited(cc.entry_id(entry), row)
        assert row["processing_status"] == "indexed" or cc.awaiting_vision(row), (
            f"{cc.entry_id(entry)}: an image must end indexed or awaiting vision; {cc.status_line(row)}"
        )
        return
    assert row["processing_status"] == "indexed", (
        f"{cc.entry_id(entry)} ({entry['format']}): must end indexed; {cc.status_line(row)}"
    )


def _attachment_skip_disclosed(corpus: cc.UploadedCorpus, entry: dict, planted: dict) -> bool:
    return planted.get("where") == ATTACHMENT_WHERE and cc.attachments_skip_disclosed(corpus.row(entry), entry)


@pytest.mark.parametrize("pair", TEXT_PAIRS, ids=cc.pair_id)
def test_planted_token_is_searchable(corpus, admin, pair):
    entry, planted = pair
    _settled_row(corpus, entry)
    found, response = cc.token_searchable(admin, planted["token"], corpus.collection_id)
    assert response.status_code == 200, f"collection search must answer; {brief(response)}"
    assert found or _attachment_skip_disclosed(corpus, entry, planted), (
        f"{cc.entry_id(entry)}: planted token {planted['token']} (where={planted.get('where')}) "
        f"must be found by /api/collections/search; {cc.status_line(corpus.row(entry))}"
    )


@pytest.mark.parametrize("pair", TEXT_PAIRS, ids=cc.pair_id)
def test_planted_token_is_in_preview(corpus, admin, pair):
    entry, planted = pair
    _settled_row(corpus, entry)
    text, first = corpus.preview(admin, entry)
    assert planted["token"] in text or _attachment_skip_disclosed(corpus, entry, planted), (
        f"{cc.entry_id(entry)}: planted token {planted['token']} (where={planted.get('where')}) must be in the "
        f"preview text; kind={first.get('kind')!r} source={first.get('source')!r} chars={len(text)}"
    )


@pytest.mark.parametrize("entry", TABULAR_ENTRIES, ids=cc.entry_id)
def test_tabular_file_becomes_a_queryable_table(corpus, admin, entry):
    row = _settled_row(corpus, entry)
    table_id = cc.detail(row).get(cc.DERIVED_TABLE_KEY)
    assert table_id, f"{cc.entry_id(entry)}: a tabular upload must record a derived_table_id; {cc.status_line(row)}"
    mismatches = []
    for check in entry.get("checks") or []:
        response = cc.wait_query(admin, cc.check_sql(check, table_id))
        assert response.status_code == 200, f"{cc.entry_id(entry)}: owner query must answer; {brief(response)}"
        value = cc.scalar(response)
        if value != str(check["expect"]):
            mismatches.append(f"{check['sql']} -> {value} (expected {check['expect']})")
    assert not mismatches, f"{cc.entry_id(entry)}: manifest checks differ: {mismatches}"


def test_back_to_back_tabular_uploads_all_become_tables(admin, seeder, remote_config):
    collection_id = cc.create_collection(admin, seeder, remote_config, "tabular-burst", cleanup=admin)
    entries = cc.collection_tabular()
    corpus = cc.upload_corpus(admin, collection_id, entries)
    failed = {
        cc.entry_id(e): cc.status_line(corpus.row(e))
        for e in entries
        if (corpus.row(e) or {}).get("processing_status") != "indexed"
        or not cc.detail(corpus.row(e) or {}).get(cc.DERIVED_TABLE_KEY)
    }
    assert not failed, (
        f"{len(failed)} of {len(entries)} tabular files uploaded back to back into one collection did not become "
        f"tables: {failed}"
    )


@pytest.mark.parametrize("pair", TABULAR_PAIRS, ids=cc.pair_id)
def test_tabular_planted_token_is_searchable(corpus, admin, pair):
    entry, planted = pair
    row = _settled_row(corpus, entry)
    found, response = cc.token_searchable(admin, planted["token"], corpus.collection_id)
    assert response.status_code == 200, f"collection search must answer; {brief(response)}"
    assert found or cc.TABULAR_NOT_SEARCHED_NOTE in cc.disclosure(row), (
        f"{cc.entry_id(entry)}: planted token {planted['token']} (where={planted.get('where')}) in a tabular "
        f"upload must be searchable, or the upload must say its text is not indexed (N01); {cc.status_line(row)}"
    )


@pytest.mark.parametrize("entry", RAW_ENTRIES, ids=cc.entry_id)
def test_raw_returns_the_exact_bytes(corpus, admin, entry):
    _settled_row(corpus, entry)
    response = cc.raw(admin, corpus.collection_id, corpus.file_id(entry))
    assert response.status_code == 200, f"{cc.entry_id(entry)}: /raw must serve the file; {brief(response)}"
    assert _corpus.sha256(response.content) == entry["sha256"], (
        f"{cc.entry_id(entry)}: /raw bytes differ from the uploaded file ({len(response.content)} bytes)"
    )


@pytest.mark.parametrize("entry", ORIGINAL_ENTRIES, ids=cc.entry_id)
def test_original_bytes_can_be_downloaded(corpus, admin, entry):
    _settled_row(corpus, entry)
    response = cc.raw(admin, corpus.collection_id, corpus.file_id(entry))
    assert response.status_code == 200, (
        f"{cc.entry_id(entry)}: the original upload must be downloadable (N04); {brief(response)}"
    )
    assert _corpus.sha256(response.content) == entry["sha256"], f"{cc.entry_id(entry)}: downloaded bytes differ"


@pytest.mark.parametrize("entry", ZIP_ENTRIES, ids=cc.entry_id)
def test_zip_members_become_child_rows(corpus, admin, entry):
    row = _settled_row(corpus, entry)
    assert row["processing_status"] == "indexed", f"{cc.entry_id(entry)}: bundle must be indexed; {cc.status_line(row)}"
    children = {c["filename"]: c for c in corpus.children[entry["path"]]}
    members = entry.get("members") or []
    assert sorted(children) == sorted(members), (
        f"{cc.entry_id(entry)}: one child row per member expected ({len(members)}), got {len(children)}"
    )
    not_indexed = {name: cc.status_line(c) for name, c in children.items() if c["processing_status"] != "indexed"}
    assert not not_indexed, f"{cc.entry_id(entry)}: every member must be indexed: {not_indexed}"
    missing = []
    for planted in entry.get("planted") or []:
        member = str(planted.get("where") or "").removeprefix("member:")
        child = next((c for name, c in children.items() if name.endswith("/" + member) or name == member), None)
        found, _ = cc.token_searchable(admin, planted["token"], corpus.collection_id)
        text = cc.preview_text(admin, corpus.collection_id, child["file_id"])[0] if child else ""
        if not found or planted["token"] not in text:
            missing.append(f"{planted['token']} in {member}: search={found} preview={planted['token'] in text}")
    assert not missing, f"{cc.entry_id(entry)}: member tokens must be searchable and previewable: {missing}"


@pytest.mark.parametrize("entry", IMAGE_PLANTED, ids=cc.entry_id)
def test_image_text_is_transcribed_when_vision_is_on(corpus, admin, entry):
    row = _settled_row(corpus, entry)
    cc.skip_if_vision_rate_limited(cc.entry_id(entry), row)
    if cc.awaiting_vision(row):
        pytest.skip(
            f"vision transcription unavailable on this instance: {cc.entry_id(entry)} stayed pending with "
            f"note {cc.detail(row).get('note')!r} (no vision model or key configured, or the vision call failed)"
        )
    assert row["processing_status"] == "indexed", (
        f"{cc.entry_id(entry)}: with vision on, the image must be indexed; {cc.status_line(row)}"
    )
    text, _ = corpus.preview(admin, entry)
    missing = [p["token"] for p in entry["planted"] if p["token"] not in text]
    assert not missing, f"{cc.entry_id(entry)}: vision transcript must carry the planted text; missing {missing}"


@pytest.mark.parametrize("entry", RTF_ENTRIES, ids=cc.entry_id)
def test_rtf_markup_is_not_indexed(corpus, admin, entry):
    _settled_row(corpus, entry)
    token = entry["planted"][0]["token"]
    response = cc.search(admin, token, corpus_id=corpus.collection_id)
    hit = cc.token_hit(cc.hits(response), token, corpus_id=corpus.collection_id)
    assert hit, f"{cc.entry_id(entry)}: the RTF memo must be searchable; {brief(response)}"
    leaked = [m for m in RTF_MARKERS if m in str(hit.get("text"))]
    assert not leaked, f"{cc.entry_id(entry)}: RTF control words are indexed as text (N01): {leaked}"


@pytest.mark.parametrize("entry", CHAT_ONLY, ids=cc.entry_id)
def test_chat_only_format_is_refused_by_collections(admin, seeder, remote_config, entry):
    collection_id = cc.create_collection(admin, seeder, remote_config, f"chatfmt-{entry['format']}", cleanup=admin)
    response = cc.upload_paths(admin, collection_id, [_corpus.corpus_path(entry["path"])])
    rows = cc.upload_rows(response)
    row = rows[0] if rows else {}
    assert response.status_code == 422 and row.get("processing_status") == "rejected", (
        f"{cc.entry_id(entry)}: collections refuse .{entry['format']} on purpose (N02); {brief(response)} "
        f"{cc.status_line(row)}"
    )
    assert cc.detail(row).get("reason") == cc.UNSUPPORTED_TYPE, (
        f"{cc.entry_id(entry)}: the refused row must name the reason {cc.UNSUPPORTED_TYPE!r}; {cc.status_line(row)}"
    )
    reason = LIBRARY_REFUSAL_REASONS[entry["format"]]
    chat_id = new_chat(seeder, admin)
    for case in (c for c in CHAT_ONLY_CASES if c.fmt == entry["format"]):
        name = case.upload_name(remote_config.prefix)
        chat = chat_upload(admin, chat_id, name, case.data, case.kind, content_type=_chat_content_type(name))
        assert chat.status_code == 200, f"{case.id}: chat must still accept .{case.fmt}; {brief(chat)}"
        body = json_or_none(chat) or {}
        if case.kind in LIBRARY_COPY_KINDS:
            assert reason in str(body.get("delivery_warning") or ""), (
                f"{case.id}: the chat upload must tell the user the Library refused it: {reason!r}; "
                f"delivery_warning={body.get('delivery_warning')!r}"
            )


def _chat_content_type(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _one_file(client, collection_id: str, name: str, data: bytes, path: str | None = None) -> dict:
    response = cc.upload(client, collection_id, [(name, data)], paths=[path] if path else None)
    assert response.status_code == 201, f"upload {name}; {brief(response)}"
    file_id = cc.upload_rows(response)[0]["file_id"]
    row = cc.wait_settled(client, collection_id, [file_id]).get(file_id)
    assert row and row["processing_status"] == "indexed", f"{name} must be indexed; {cc.status_line(row)}"
    return row


def test_replace_by_path_keeps_the_id_and_swaps_the_content(admin, seeder, remote_config):
    collection_id = cc.create_collection(admin, seeder, remote_config, "replace", cleanup=admin)
    old_token, new_token = "REPLACE-51001", "REPLACE-51002"
    first = _one_file(
        admin, collection_id, "replace-me.md", cc.text_doc("Replace v1", old_token, "Version one."), REPLACE_PATH
    )
    assert cc.wait_searchable(admin, old_token, collection_id, present=True), "v1 token must be searchable"
    response = cc.upload(
        admin,
        collection_id,
        [("replace-me.md", cc.text_doc("Replace v2", new_token, "Version two."))],
        paths=[REPLACE_PATH],
    )
    assert response.status_code == 201, f"replace upload; {brief(response)}"
    second = cc.upload_rows(response)[0]
    assert second["file_id"] == first["file_id"], "a re-upload to the same path must keep the file id"
    row = cc.wait_file(
        admin,
        collection_id,
        first["file_id"],
        lambda r: r["processing_status"] == "indexed" and r["sha256"] != first["sha256"],
    )
    assert row and row["sha256"] == second["sha256"], f"the replaced file must be re-indexed; {cc.status_line(row)}"
    files = cc.list_files(admin, collection_id)
    assert len(files) == 1, f"the collection must still hold one file after a path replace, got {len(files)}"
    assert cc.wait_searchable(admin, new_token, collection_id, present=True), "v2 token must become searchable"
    assert not cc.wait_searchable(admin, old_token, collection_id, present=False), "v1 token must disappear"


def test_reingest_rebuilds_and_keeps_content(admin, seeder, remote_config):
    collection_id = cc.create_collection(admin, seeder, remote_config, "reingest", cleanup=admin)
    token = "REINGEST-52001"
    row = _one_file(admin, collection_id, "reingest.md", cc.text_doc("Reingest", token, "Reingest me."))
    response = admin.post(f"/api/collections/{collection_id}/files/{row['file_id']}/reingest")
    assert response.status_code == 202, f"reingest must be accepted; {brief(response)}"
    settled = cc.wait_settled(admin, collection_id, [row["file_id"]]).get(row["file_id"])
    assert settled and settled["processing_status"] == "indexed", (
        f"reingest must end indexed; {cc.status_line(settled)}"
    )
    assert cc.wait_searchable(admin, token, collection_id, present=True), "the token must stay searchable"


def test_move_file_to_a_second_collection(admin, seeder, remote_config):
    source = cc.create_collection(admin, seeder, remote_config, "move-src", cleanup=admin)
    target = cc.create_collection(admin, seeder, remote_config, "move-dst", cleanup=admin)
    token, keep = "MOVE-53001", "MOVE-53002"
    row = _one_file(admin, source, "moving.md", cc.text_doc("Moving", token, "This file moves."))
    _one_file(admin, source, "staying.md", cc.text_doc("Staying", keep, "This file stays."))
    response = admin.post(
        f"/api/collections/{source}/files/{row['file_id']}/move", json={"target_collection_id": target}
    )
    assert response.status_code == 200, f"move must succeed; {brief(response)}"
    body = json_or_none(response) or {}
    assert body.get("collection_id") == target and body.get("source_emptied") is False, "move response is wrong"
    assert [r["file_id"] for r in cc.list_files(admin, target)] == [row["file_id"]], "the file must be in the target"
    assert row["file_id"] not in {r["file_id"] for r in cc.list_files(admin, source)}, "the file must leave the source"
    assert cc.wait_searchable(admin, token, target, present=True), "the token must be searchable in the target"
    assert not cc.wait_searchable(admin, token, source, present=False), "the token must leave the source"
    assert cc.wait_searchable(admin, keep, source, present=True), "the other file must stay searchable in the source"


def test_rename_collection(admin, seeder, remote_config):
    collection_id = cc.create_collection(admin, seeder, remote_config, "rename", cleanup=admin)
    new_name = f"{remote_config.prefix}renamed"
    response = admin.patch(
        f"/api/collections/{collection_id}", json={"name": new_name, "description": "renamed by the corpus lane"}
    )
    assert response.status_code == 200, f"PATCH must succeed; {brief(response)}"
    fetched = admin.get(f"/api/collections/{collection_id}")
    assert fetched.status_code == 200, f"GET after rename; {brief(fetched)}"
    body = json_or_none(fetched) or {}
    assert body.get("name") == new_name, "the new name must be returned"
    assert body.get("description") == "renamed by the corpus lane", "the new description must be returned"
    listed = {
        i.get("id"): i.get("name") for i in (json_or_none(admin.get("/api/collections")) or {}).get("items") or []
    }
    assert listed.get(collection_id) == new_name, "the collection list must show the new name"


def test_delete_text_file_removes_its_token(admin, seeder, remote_config):
    collection_id = cc.create_collection(admin, seeder, remote_config, "del-text", cleanup=admin)
    token = "DELETE-54001"
    row = _one_file(admin, collection_id, "delete-me.md", cc.text_doc("Delete", token, "Delete me."))
    assert cc.wait_searchable(admin, token, collection_id, present=True), "token must be searchable before delete"
    response = admin.delete(f"/api/collections/{collection_id}/files/{row['file_id']}")
    assert response.status_code == 204, f"file delete; {brief(response)}"
    assert not cc.list_files(admin, collection_id), "the collection must be empty after the delete"
    assert not cc.wait_searchable(admin, token, collection_id, present=False), "the token must disappear"
    gone = cc.preview(admin, collection_id, row["file_id"])
    assert gone.status_code == 404, f"the deleted file preview must be 404; {brief(gone)}"


def test_delete_tabular_file_removes_its_derived_table(admin, seeder, remote_config):
    collection_id = cc.create_collection(admin, seeder, remote_config, "del-table", cleanup=admin)
    local = _corpus.corpus_path(ORDERS_ENTRY["path"])
    row = _one_file(admin, collection_id, local.name, local.read_bytes())
    table_id = cc.detail(row).get(cc.DERIVED_TABLE_KEY)
    assert table_id, "the CSV must produce a derived table"
    counted = cc.wait_query(admin, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
    assert cc.scalar(counted) == str(ORDERS_ENTRY["rows"]), f"derived table row count; {brief(counted)}"
    response = admin.delete(f"/api/collections/{collection_id}/files/{row['file_id']}")
    assert response.status_code == 204, f"file delete; {brief(response)}"
    assert cc.wait_table_gone(admin, table_id), "the derived table must leave the registry after the file delete"
    after = cc.query(admin, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
    assert after.status_code != 200, f"the derived table must no longer answer queries; {brief(after)}"


def test_delete_collection_hides_files_and_tables(admin, seeder, remote_config):
    collection_id = cc.create_collection(admin, seeder, remote_config, "del-col", cleanup=admin)
    token = "DELCOL-55001"
    text_row = _one_file(admin, collection_id, "gone.md", cc.text_doc("Gone", token, "The collection goes."))
    local = _corpus.corpus_path(ORDERS_ENTRY["path"])
    table_id = cc.detail(_one_file(admin, collection_id, local.name, local.read_bytes())).get(cc.DERIVED_TABLE_KEY)
    response = admin.delete(f"/api/collections/{collection_id}")
    assert response.status_code == 204, f"collection delete; {brief(response)}"
    fetched = admin.get(f"/api/collections/{collection_id}")
    assert fetched.status_code in (403, 404), f"a deleted collection must not be readable; {brief(fetched)}"
    listed = {i.get("id") for i in (json_or_none(admin.get("/api/collections")) or {}).get("items") or []}
    assert collection_id not in listed, "a deleted collection must leave the list"
    found, _ = cc.token_searchable(admin, token, collection_id)
    assert not found, "a deleted collection's text must not be searchable"
    preview = cc.preview(admin, collection_id, text_row["file_id"])
    assert preview.status_code == 404, f"a deleted collection's file preview must be 404; {brief(preview)}"
    assert cc.wait_table_gone(admin, table_id), "the derived table must leave the registry with the collection"


def _accepted_upload(admin, collection_id: str, paths) -> list[dict]:
    response = cc.upload_paths(admin, collection_id, paths)
    assert response.status_code == 201, f"one multipart request with {len(paths)} files; {brief(response)}"
    rows = cc.upload_rows(response)
    assert len(rows) == len(paths), f"the response must list every file: {len(rows)} of {len(paths)}"
    return rows


def _bulk_upload(admin, collection_id: str, paths) -> dict[str, dict]:
    started = time.monotonic()
    rows = _accepted_upload(admin, collection_id, paths)
    settled = cc.wait_settled(admin, collection_id, [r["file_id"] for r in rows])
    not_indexed = [cc.status_line(r) for r in settled.values() if r["processing_status"] != "indexed"]
    assert len(settled) == len(paths) and not not_indexed, (
        f"all {len(paths)} files must be indexed within {get_config().ingest_timeout_s}s "
        f"({time.monotonic() - started:.0f}s): {len(settled)} listed, not indexed {not_indexed[:3]}"
    )
    return {r["filename"]: r for r in settled.values()}


@pytest.mark.parametrize("volume", VOLUMES)
def test_bulk_documents_in_one_request(admin, seeder, remote_config, tmp_path, volume):
    count = cc.VOLUME_PROFILES[volume]["bulk_documents"]
    collection_id = cc.create_collection(admin, seeder, remote_config, f"bulk-{volume}", cleanup=admin)
    paths = _corpus.bulk_documents(tmp_path, count, seed=BULK_SEED)
    _bulk_upload(admin, collection_id, paths)
    tokens = _corpus.bulk_tokens(paths[0].parent)
    missing = [t for t in tokens if not cc.token_searchable(admin, t, collection_id)[0]]
    assert not missing, f"{len(missing)} of {len(tokens)} bulk tokens are not searchable, e.g. {missing[:3]}"


@pytest.mark.parametrize("volume", VOLUMES)
def test_bulk_zip_members(admin, seeder, remote_config, tmp_path, volume):
    count = cc.VOLUME_PROFILES[volume]["bulk_zip"]
    collection_id = cc.create_collection(admin, seeder, remote_config, f"bulkzip-{volume}", cleanup=admin)
    bundle = _corpus.bulk_zip(tmp_path, count, seed=BULK_ZIP_SEED)
    rows = _bulk_upload(admin, collection_id, [bundle])
    parent = rows[bundle.name]
    children = {
        r["filename"]: r for r in cc.list_files(admin, collection_id) if r.get("parent_file_id") == parent["file_id"]
    }
    tokens = _corpus.bulk_tokens(bundle)
    expected = {meta["file"] for meta in tokens.values()}
    assert set(children) == expected, f"one child per member: {len(children)} of {len(expected)}"
    retried = cc.retry_rate_limited_vision(admin, collection_id, {c["file_id"]: c for c in children.values()})
    children = {r["filename"]: r for r in retried.values()}
    wrong, missing, limited = [], [], []
    for token, meta in tokens.items():
        child = children[meta["file"]]
        if meta["format"] in cc.IMAGE_FORMATS:
            if cc.vision_rate_limited(child):
                limited.append(child)
            elif not (child["processing_status"] == "indexed" or cc.awaiting_vision(child)):
                wrong.append(f"{meta['file']}: {cc.status_line(child)}")
            continue
        if child["processing_status"] != "indexed":
            wrong.append(f"{meta['file']}: {cc.status_line(child)}")
            continue
        if meta["format"] in cc.TABULAR_FORMATS:
            if not cc.detail(child).get(cc.DERIVED_TABLE_KEY):
                wrong.append(f"{meta['file']}: no derived table")
            continue
        if not cc.token_searchable(admin, token, collection_id)[0]:
            missing.append(meta["file"])
    assert not wrong, f"bundle members ended in the wrong state: {wrong[:5]}"
    assert not missing, f"{len(missing)} text members are not searchable, e.g. {missing[:3]}"
    if limited:
        cc.skip_if_vision_rate_limited(f"{len(limited)} image members, e.g. {limited[0]['filename']}", limited[0])


@pytest.mark.parametrize("volume", VOLUMES)
def test_bulk_delete_file_by_file_empties_the_collection(admin, seeder, remote_config, tmp_path, volume):
    collection_id = cc.create_collection(admin, seeder, remote_config, f"bulkdel-{volume}", cleanup=admin)
    paths = _corpus.bulk_documents(tmp_path, cc.VOLUME_PROFILES[volume]["bulk_documents"], seed=BULK_DELETE_SEED)
    rows = _bulk_upload(admin, collection_id, paths)
    failed = []
    for row in rows.values():
        response = admin.delete(f"/api/collections/{collection_id}/files/{row['file_id']}")
        if response.status_code != 204:
            failed.append(brief(response))
    assert not failed, f"{len(failed)} file deletes failed, e.g. {failed[:2]}"
    listing = admin.get(f"/api/collections/{collection_id}/files")
    assert listing.status_code == 200 and (json_or_none(listing) or {}).get("total") == 0, (
        f"the collection must be empty after deleting every file; {brief(listing)}"
    )
    sample = next(iter(_corpus.bulk_tokens(paths[0].parent)))
    assert not cc.token_searchable(admin, sample, collection_id)[0], "a deleted bulk token must not be searchable"


@pytest.mark.parametrize("volume", VOLUMES)
def test_sample_tables_load_with_expected_row_counts(admin, seeder, remote_config, tmp_path_factory, volume):
    size = cc.VOLUME_PROFILES[volume]["sample_size"]
    loaded = data.load_sample(admin, seeder, remote_config, tmp_path_factory.mktemp("collections_sample"), size)
    not_indexed = data.missing_tables(loaded, loaded.tables)
    assert not not_indexed, f"sample size {size}: tables not indexed into a derived table: {not_indexed}"
    wrong = []
    for name, table in loaded.tables.items():
        response = cc.wait_query(admin, f"SELECT COUNT(*) FROM {quote_ident(table.table_id)}")
        expected = str(_corpus.expected_rows(size, name))
        if cc.scalar(response) != expected:
            wrong.append(f"{name}: {cc.scalar(response)} != {expected} ({brief(response)})")
    assert not wrong, f"sample size {size}: row counts differ: {wrong}"


@pytest.mark.heavy
@pytest.mark.parametrize("ext", cc.NEAR_LIMIT_FORMATS)
def test_near_limit_file_is_processed(admin, seeder, remote_config, tmp_path, ext):
    nbytes = int(cc.UPLOAD_LIMIT_BYTES * cc.NEAR_LIMIT_FRACTION)
    local = _corpus.sized_file(tmp_path, ext, nbytes, seed=SIZED_SEED)
    collection_id = cc.create_collection(admin, seeder, remote_config, f"sized-{ext}", cleanup=admin)
    try:
        _check_near_limit_upload(admin, collection_id, local, ext)
    finally:
        delete_action(admin, f"/api/collections/{collection_id}")()


def _check_near_limit_upload(admin, collection_id: str, local, ext: str) -> None:
    if ext in cc.NEAR_LIMIT_ACCEPT_ONLY_FORMATS:
        row = _accepted_upload(admin, collection_id, [local])[0]
        listed = {r.get("file_id"): r.get("filename") for r in cc.list_files(admin, collection_id)}
        assert listed.get(row["file_id"]) == local.name, (
            f"the accepted near-limit {ext} must be listed; listed={listed}"
        )
    else:
        row = _bulk_upload(admin, collection_id, [local])[local.name]
    if ext in cc.RAW_FORMATS:
        response = cc.raw(admin, collection_id, row["file_id"])
        assert response.status_code == 200, f"/raw of a near-limit {ext}; {brief(response)}"
        assert _corpus.sha256(response.content) == _corpus.sha256(local.read_bytes()), f"near-limit {ext} bytes differ"
    if ext == "csv":
        expected = str(local.read_bytes().count(b"\n") - 1)
        table_id = cc.detail(row).get(cc.DERIVED_TABLE_KEY)
        response = cc.wait_query(admin, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
        assert cc.scalar(response) == expected, f"near-limit csv row count; {brief(response)}"


@pytest.fixture(scope="module")
def shared(admin, seeder, remote_config, personas, persona_clients):
    owner = persona_clients["analyst_b"]
    collection_id = cc.create_collection(owner, seeder, remote_config, "shared", cleanup=admin)
    cc.grant(admin, seeder, seeder.group_id(GROUP_A), "collection", collection_id)
    entries = cc.representative(VISIBILITY_FORMATS)
    corpus = cc.upload_corpus(owner, collection_id, entries)
    clients = {
        "owner": owner,
        "grantee": persona_clients["analyst_a"],
        "admin": admin,
        "ungranted": persona_clients["viewer"],
    }
    return corpus, entries, clients


def test_shared_collection_is_processed(shared):
    corpus, entries, _ = shared
    bad = {
        cc.entry_id(e): cc.status_line(corpus.row(e))
        for e in entries
        if (corpus.row(e) or {}).get("processing_status") != "indexed"
    }
    assert not bad, f"owner uploads must be indexed: {bad}"


@pytest.mark.parametrize("role", PERSONA_ROLES)
def test_search_visibility_per_persona(shared, role):
    corpus, entries, clients = shared
    visible = role != "ungranted"
    outcomes = {}
    for entry in entries:
        token = entry["planted"][0]["token"]
        found, response = cc.token_searchable(clients[role], token, corpus.collection_id)
        outcomes[token] = (found, response.status_code)
    wrong = {t: o for t, o in outcomes.items() if o[0] is not visible}
    assert not wrong, f"{role}: search must {'find' if visible else 'not find'} the shared tokens: {wrong}"


@pytest.mark.parametrize("role", PERSONA_ROLES)
def test_read_visibility_per_persona(shared, role):
    corpus, entries, clients = shared
    client = clients[role]
    entry = entries[0]
    detail = client.get(f"/api/collections/{corpus.collection_id}")
    listing = client.get(f"/api/collections/{corpus.collection_id}/files")
    preview = cc.preview(client, corpus.collection_id, corpus.file_id(entry))
    listed = {i.get("id") for i in (json_or_none(client.get("/api/collections")) or {}).get("items") or []}
    if role == "ungranted":
        assert detail.status_code == 403, f"ungranted GET collection must be 403; {brief(detail)}"
        assert listing.status_code == 403, f"ungranted file list must be 403; {brief(listing)}"
        assert preview.status_code == 404, f"ungranted preview must be 404; {brief(preview)}"
        assert corpus.collection_id not in listed, "ungranted persona must not see the collection in the list"
        return
    assert detail.status_code == 200, f"{role}: GET collection; {brief(detail)}"
    assert listing.status_code == 200, f"{role}: file list; {brief(listing)}"
    assert corpus.collection_id in listed, f"{role}: the collection must be listed"
    text = str((json_or_none(preview) or {}).get("text") or "")
    assert preview.status_code == 200 and entry["planted"][0]["token"] in text, f"{role}: preview; {brief(preview)}"


def test_reader_grantee_cannot_change_files(admin, seeder, remote_config, personas, persona_clients):
    owner = persona_clients["analyst_b"]
    grantee = persona_clients["analyst_a"]
    collection_id = cc.create_collection(owner, seeder, remote_config, "reader-grant", cleanup=admin)
    cc.grant(admin, seeder, seeder.group_id(GROUP_A), "collection", collection_id)
    file_id = _one_file(owner, collection_id, "owner-note.md", b"# owner\n")["file_id"]
    uploaded = cc.upload(grantee, collection_id, [("reader-note.md", b"# reader\n")])
    reingest = grantee.post(f"/api/collections/{collection_id}/files/{file_id}/reingest")
    deleted = grantee.delete(f"/api/collections/{collection_id}/files/{file_id}")
    for action, response in (("upload", uploaded), ("reingest", reingest), ("file delete", deleted)):
        assert response.status_code == 403 and error_code(response) == "collection_edit_required", (
            f"reader {action} must be refused; {brief(response)}"
        )


def test_editor_grantee_can_upload_reingest_and_delete(admin, seeder, remote_config, personas, persona_clients):
    owner = persona_clients["analyst_b"]
    grantee = persona_clients["analyst_a"]
    collection_id = cc.create_collection(owner, seeder, remote_config, "editor-grant", cleanup=admin)
    cc.grant(admin, seeder, seeder.group_id(GROUP_A), "collection", collection_id, access_level="edit")
    token = "EDIT-56001"
    row = _one_file(grantee, collection_id, "editor-note.md", cc.text_doc("Editor", token, "Editor upload."))
    assert cc.wait_searchable(owner, token, collection_id, present=True), "the owner must find the editor's upload"
    reingest = grantee.post(f"/api/collections/{collection_id}/files/{row['file_id']}/reingest")
    assert reingest.status_code == 202, f"editor reingest; {brief(reingest)}"
    settled = cc.wait_settled(grantee, collection_id, [row["file_id"]]).get(row["file_id"])
    assert settled and settled["processing_status"] == "indexed", (
        f"editor reingest must end indexed; {cc.status_line(settled)}"
    )
    deleted = grantee.delete(f"/api/collections/{collection_id}/files/{row['file_id']}")
    assert deleted.status_code == 204, f"editor file delete; {brief(deleted)}"
    cc.wait_searchable(owner, token, collection_id, present=False)
    found, searched = cc.token_searchable(owner, token, collection_id)
    assert searched.status_code == 200 and not found, f"the deleted editor file must leave search; {brief(searched)}"


def test_grantee_cannot_rename_or_delete_the_collection(shared):
    corpus, _, clients = shared
    grantee = clients["grantee"]
    renamed = grantee.patch(f"/api/collections/{corpus.collection_id}", json={"name": "grantee rename"})
    deleted = grantee.delete(f"/api/collections/{corpus.collection_id}")
    assert renamed.status_code == 403, f"grantee rename must be refused; {brief(renamed)}"
    assert deleted.status_code == 403, f"grantee collection delete must be refused; {brief(deleted)}"


def test_ungranted_persona_cannot_write(admin, seeder, remote_config, personas, persona_clients):
    owner = persona_clients["analyst_b"]
    outsider = persona_clients["viewer"]
    collection_id = cc.create_collection(owner, seeder, remote_config, "outsider", cleanup=admin)
    file_id = _one_file(owner, collection_id, "owner-note.md", b"# owner\n")["file_id"]
    original = owner.get(f"/api/collections/{collection_id}")
    assert original.status_code == 200, f"owner read before the attempts; {brief(original)}"
    uploaded = cc.upload(outsider, collection_id, [("outsider.md", b"# outsider\n")])
    deleted = outsider.delete(f"/api/collections/{collection_id}/files/{file_id}")
    renamed = outsider.patch(f"/api/collections/{collection_id}", json={"name": "outsider"})
    assert uploaded.status_code == 403, f"ungranted upload must be refused; {brief(uploaded)}"
    assert deleted.status_code == 403, f"ungranted file delete must be refused; {brief(deleted)}"
    assert renamed.status_code == 404, f"ungranted rename must answer as for a missing collection; {brief(renamed)}"
    current = owner.get(f"/api/collections/{collection_id}")
    assert current.status_code == 200, f"owner read after the attempts; {brief(current)}"
    assert current.json()["name"] == original.json()["name"], "the ungranted rename must not change the name"


def test_non_admin_owner_can_query_own_tabular_upload(shared):
    corpus, _, clients = shared
    owner = clients["owner"]
    local = _corpus.corpus_path(ORDERS_ENTRY["path"])
    row = _one_file(owner, corpus.collection_id, local.name, local.read_bytes())
    table_id = cc.detail(row).get(cc.DERIVED_TABLE_KEY)
    assert table_id, "the owner's CSV must produce a derived table"
    response = cc.wait_query(owner, f"SELECT COUNT(*) FROM {table_id}")
    assert response.status_code == 200, f"the owner must be able to query their own upload (C2-F1); {brief(response)}"
    assert cc.scalar(response) == str(ORDERS_ENTRY["rows"]), "owner query row count differs from the manifest"


@pytest.fixture
def cli(tmp_path, remote_config, personas) -> AgnesCli:
    runner = AgnesCli(tmp_path, remote_config.base_url)
    runner.sign_in(personas["analyst_a"].pat)
    return runner


def _cli_json(result) -> dict:
    assert result.code == 0, f"CLI must succeed; {result.summary()}"
    return json.loads(result.stdout)


def test_cli_collections_round_trip(cli, analyst_a, admin, seeder, remote_config):
    collection_id = cc.create_collection(analyst_a, seeder, remote_config, "cli", cleanup=admin)
    entries = cc.representative(CLI_FORMATS)
    for entry in entries:
        result = cli.run("collections", "upload", collection_id, str(_corpus.corpus_path(entry["path"])))
        assert result.code == 0, f"CLI upload {cc.entry_id(entry)}; {result.summary()}"
    rows = {r["filename"]: r for r in cc.list_files(analyst_a, collection_id)}
    settled = cc.wait_settled(analyst_a, collection_id, [r["file_id"] for r in rows.values()])
    assert all(r["processing_status"] == "indexed" for r in settled.values()), "CLI uploads must be indexed"
    listed = {i.get("id") for i in _cli_json(cli.run("collections", "list", "--json")).get("items") or []}
    assert collection_id in listed, "agnes collections list must show the collection"
    for entry in entries:
        token = entry["planted"][0]["token"]
        body = _cli_json(cli.run("collections", "search", token, "--collection", collection_id, "--json"))
        assert cc.token_hit(body.get("results") or [], token), f"agnes collections search must find {token}"
        file_id = rows[_corpus.corpus_path(entry["path"]).name]["file_id"]
        cat = cli.run("collections", "cat", collection_id, file_id)
        assert cat.code == 0 and token in cat.stdout, f"agnes collections cat must print {token}; {cat.summary()}"
    victim = rows[_corpus.corpus_path(entries[0]["path"]).name]["file_id"]
    removed = cli.run("collections", "rm-file", collection_id, victim, "--yes")
    assert removed.code == 0, f"agnes collections rm-file; {removed.summary()}"
    assert victim not in {r["file_id"] for r in cc.list_files(analyst_a, collection_id)}, "rm-file must delete it"


def test_cli_library_upload(cli, analyst_a, admin, seeder, remote_config):
    entry = cc.representative(("docx",))[0]
    name = f"{remote_config.prefix}library"
    result = cli.run("library", "upload", str(_corpus.corpus_path(entry["path"])), "--as", name, "--json")
    body = _cli_json(result)
    collection_id = (body.get("row") or {}).get("id")
    assert collection_id, "agnes library upload must return the new row id"
    seeder.register_cleanup(
        f"library collection ({collection_id})", delete_action(admin, f"/api/collections/{collection_id}")
    )
    files = cc.list_files(analyst_a, collection_id)
    settled = cc.wait_settled(analyst_a, collection_id, [r["file_id"] for r in files])
    assert [r["processing_status"] for r in settled.values()] == ["indexed"], "the library upload must be indexed"
    token = entry["planted"][0]["token"]
    assert cc.wait_searchable(analyst_a, token, collection_id, present=True), "the library upload must be searchable"


def fenced_read_mismatches(payload: dict, rest: dict, token: str) -> list[str]:
    text = unfence(payload.get("text"))
    problems = []
    if payload.get("untrusted") is not True or not payload.get("notice"):
        problems.append("not marked untrusted with a notice")
    if text is None:
        return [*problems, "text is not inside one untrusted-content fence"]
    if token not in text:
        problems.append("planted token missing from the fenced text")
    unfenced = {k: v for k, v in payload.items() if k not in ("untrusted", "notice")} | {"text": text}
    differing = sorted(
        k for k in unfenced.keys() | rest.keys() if k not in unfenced or k not in rest or unfenced[k] != rest[k]
    )
    if differing:
        problems.append(f"differs from REST preview in {differing}")
    return problems


def test_mcp_search_and_read_match_rest(shared):
    corpus, entries, clients = shared
    grantee = clients["grantee"]
    session = open_session(grantee)
    wrong = {}
    for entry in entries:
        token = entry["planted"][0]["token"]
        searched = session.call("collections_search", {"query": token, "collection_id": corpus.collection_id})
        found = searched.payload if isinstance(searched.payload, dict) else {}
        if searched.is_error or not any(r.get("file_id") == corpus.file_id(entry) for r in found.get("results") or []):
            wrong[f"collections_search {cc.entry_id(entry)}"] = searched.text[:200]
        elif found.get("untrusted") is not True:
            wrong[f"collections_search {cc.entry_id(entry)}"] = "not marked untrusted"
        read = session.call(
            "collection_file_read", {"collection_id": corpus.collection_id, "file_id": corpus.file_id(entry)}
        )
        rest = json_or_none(cc.preview(grantee, corpus.collection_id, corpus.file_id(entry))) or {}
        payload = read.payload if isinstance(read.payload, dict) else {}
        problems = [read.text[:200]] if read.is_error else fenced_read_mismatches(payload, rest, token)
        if problems:
            wrong[f"collection_file_read {cc.entry_id(entry)}"] = problems
    assert not wrong, f"MCP must match REST for the shared files, with the text fenced as untrusted: {wrong}"


def test_cli_offers_collection_move_and_publish(cli):
    missing = [c for c in ("move", "publish") if cli.run("collections", c, "--help").code != 0]
    assert not missing, f"agnes collections lacks {missing}, which REST offers (N07)"


def test_mcp_offers_collection_move_and_publish(analyst_a):
    names = open_session(analyst_a).tool_names()
    missing = [op for op in ("move", "publish") if not any("collection" in n and op in n for n in names)]
    assert not missing, f"MCP has no collection {missing} tool, which REST offers (N07)"
