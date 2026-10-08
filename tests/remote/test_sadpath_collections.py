from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from src.sql_ident import quote_ident
from tests.remote import _content_collections as cc
from tests.remote import _corpus_broken as broken
from tests.remote import _sadpath as sadpath
from tests.remote._client import brief, json_or_none
from tests.remote._config import get_config
from tests.remote._seed import GROUP_A, GROUP_B

pytestmark = pytest.mark.remote

ZIP_MEMBERS = 5
BAD_MEMBER = 2
CRC_SEED = 7401
CRYPT_SEED = 7501
RACE_TEXT_BYTES = 8 * 1024 * 1024
RACE_CSV_BYTES = 8 * 1024 * 1024
RACE_BATCH = 5
REFUSED_STATUSES = (400, 403, 404, 409, 410, 422)
DENIED_STATUSES = (403, 404)
PROCESSING = "processing"
REPORT_PATH = "docs/report.md"
MOVE_TEST_PREFIX = "test_sp_coll_"
MOVE_CASE_LEN = 3


def _collection(admin, seeder, remote_config, suffix: str) -> str:
    collection_id = cc.create_collection(admin, seeder, remote_config, suffix, cleanup=admin)
    sadpath.track_tables(admin, seeder, collection_id)
    return collection_id


def _registry_rows(admin) -> list[dict]:
    response = admin.get("/api/admin/registry")
    assert response.status_code == 200, f"admin registry listing; {brief(response)}"
    body = json_or_none(response) or {}
    tables = body.get("tables") if isinstance(body, dict) else body
    return [t for t in tables or [] if isinstance(t, dict)]


def _file_suffix(file_id: str) -> str:
    return file_id.replace("cf_", "")[:8]


def _tables_for_file(admin, file_id: str) -> list[dict]:
    suffix = _file_suffix(file_id)
    return [t for t in _registry_rows(admin) if str(t.get("id") or "").endswith(suffix)]


def _tables_in_bucket(admin, collection_id: str) -> list[str]:
    return [str(t.get("id")) for t in _registry_rows(admin) if t.get("bucket") == collection_id]


def _settled_file(client, collection_id: str, name: str, data: bytes, path: str | None = None) -> dict:
    response = cc.upload(client, collection_id, [(name, data)], paths=[path] if path else None)
    assert response.status_code == 201, f"setup: upload {name}; {brief(response)}"
    file_id = cc.upload_rows(response)[0]["file_id"]
    row = cc.wait_settled(client, collection_id, [file_id]).get(file_id)
    assert row and row["processing_status"] == "indexed", f"setup: {name} must be indexed; {cc.status_line(row)}"
    return row


def _token_file_ids(client, token: str, collection_id: str) -> set[str]:
    response = cc.search(client, token, corpus_id=collection_id)
    assert response.status_code == 200, f"collection search must answer; {brief(response)}"
    return {str(r.get("file_id")) for r in cc.hits(response) if token in str(r.get("text") or "")}


def _orders_csv(token: str, rows: int = 40) -> bytes:
    lines = ["order_id,region,amount"] + [f"{i},{token},{i * 10}" for i in range(1, rows + 1)]
    return ("\n".join(lines) + "\n").encode()


def _wait_processing(client, collection_id: str, file_ids: list[str], sp: str) -> dict:
    interval = cc.client_interval()
    deadline = time.monotonic() + get_config().ingest_timeout_s
    while True:
        rows = {r.get("file_id"): r for r in cc.list_files(client, collection_id) if r.get("file_id") in file_ids}
        seen = {i: str((rows.get(i) or {}).get("processing_status") or "missing") for i in file_ids}
        processing = next((rows[i] for i in file_ids if seen[i] == PROCESSING), None)
        if processing is not None:
            return processing
        if all(i not in rows or cc.is_settled(rows[i]) for i in file_ids):
            pytest.skip(f"{sp}: no file was ever seen {PROCESSING!r} before it settled or vanished ({seen})")
        if time.monotonic() > deadline:
            pytest.skip(f"{sp}: no file reached {PROCESSING!r} within {get_config().ingest_timeout_s}s ({seen})")
        time.sleep(interval)


def _control_settled(admin, seeder, remote_config, suffix: str, files: list[tuple[str, bytes]]) -> None:
    control = _collection(admin, seeder, remote_config, suffix)
    response = cc.upload(admin, control, files)
    assert response.status_code == 201, f"setup: control upload for the race; {brief(response)}"
    ids = [r["file_id"] for r in cc.upload_rows(response)]
    settled = cc.wait_settled(admin, control, ids)
    stuck = [cc.status_line(settled.get(i)) for i in ids if not cc.is_settled(settled.get(i) or {})]
    assert not stuck, f"setup: the control files of the same size never settled, so the race cannot be judged: {stuck}"


@pytest.mark.sadpath
def test_sp_coll_022_identical_retry_without_paths_does_not_duplicate(admin, seeder, remote_config):
    collection_id = _collection(admin, seeder, remote_config, "sp022")
    token = "SPCOLL-022-RETRY"
    data = cc.text_doc("Retry", token, "A retried upload.")
    _settled_file(admin, collection_id, "ok.md", data)
    retry = cc.upload(admin, collection_id, [("ok.md", data)])
    assert retry.status_code < 500, f"SP-COLL-022: a retried identical upload must not answer 5xx; {brief(retry)}"
    retry_ids = [r["file_id"] for r in cc.upload_rows(retry)]
    cc.wait_settled(admin, collection_id, retry_ids)
    files = cc.list_files(admin, collection_id)
    assert len(files) == 1, (
        f"SP-COLL-022: re-sending the identical file without paths must not create a duplicate row; "
        f"the collection holds {len(files)} rows ({[f.get('file_id') for f in files]})"
    )
    owners = _token_file_ids(admin, token, collection_id)
    assert len(owners) <= 1, f"SP-COLL-022: search must return the token from one file, got {sorted(owners)}"


@pytest.mark.sadpath
def test_sp_coll_026_unsupported_replace_keeps_the_indexed_document(admin, seeder, remote_config):
    collection_id = _collection(admin, seeder, remote_config, "sp026")
    token = "SPCOLL-026-KEEP"
    original = _settled_file(
        admin, collection_id, "report.md", cc.text_doc("Report", token, "The indexed report."), REPORT_PATH
    )
    assert cc.wait_searchable(admin, token, collection_id, present=True), "setup: the report token must be searchable"
    response = cc.upload(admin, collection_id, [("report.exe", b"MZ\x90\x00not a document")], paths=[REPORT_PATH])
    assert response.status_code < 500, f"SP-COLL-026: an unsupported replacement must not answer 5xx; {brief(response)}"
    rows = {r["file_id"]: r for r in cc.list_files(admin, collection_id)}
    kept = rows.get(original["file_id"])
    assert kept and kept.get("filename") == "report.md" and kept.get("processing_status") == "indexed", (
        "SP-COLL-026: replacing an indexed file at the same path with an unsupported type must be refused the way "
        f"empty and oversize replacements are, leaving report.md indexed; the row is now {kept and kept.get('filename')} "
        f"{cc.status_line(kept)}"
    )
    found, _ = cc.token_searchable(admin, token, collection_id)
    assert found, "SP-COLL-026: the indexed document's token must stay searchable after the refused replacement"


def _bundle_case(admin, seeder, remote_config, suffix: str, variant: broken.ZipVariant, sp: str) -> None:
    collection_id = _collection(admin, seeder, remote_config, suffix)
    response = cc.upload(admin, collection_id, [(f"{suffix}.zip", variant.data)])
    assert response.status_code == 201, f"{sp}: the bundle upload must be accepted; {brief(response)}"
    parent_id = cc.upload_rows(response)[0]["file_id"]
    parent = cc.wait_settled(admin, collection_id, [parent_id]).get(parent_id)
    assert parent and cc.is_settled(parent), f"{sp}: the archive must reach a terminal status; {cc.status_line(parent)}"
    children = {r["filename"]: r for r in cc.list_files(admin, collection_id) if r.get("parent_file_id") == parent_id}
    settled = cc.wait_settled(admin, collection_id, [c["file_id"] for c in children.values()])
    bad_name = variant.members[BAD_MEMBER]
    good = [n for n in variant.members if n != bad_name]
    assert sorted(children) == sorted(variant.members), (
        f"{sp}: one unreadable member must not stop the bundle; every member needs a child row, expected "
        f"{list(variant.members)}, got {sorted(children)}; archive {cc.status_line(parent)}"
    )
    bad = settled.get(children[bad_name]["file_id"])
    assert bad and bad["processing_status"] == "rejected", (
        f"{sp}: the unreadable member {bad_name} must be rejected with a reason; {cc.status_line(bad)}"
    )
    not_indexed = {
        n: cc.status_line(settled.get(children[n]["file_id"]))
        for n in good
        if (settled.get(children[n]["file_id"]) or {}).get("processing_status") != "indexed"
    }
    assert not not_indexed, f"{sp}: the readable members before and after {bad_name} must be indexed: {not_indexed}"
    missing = [variant.tokens[n] for n in good if not cc.token_searchable(admin, variant.tokens[n], collection_id)[0]]
    assert not missing, f"{sp}: the readable members' tokens must be searchable, missing {missing}"
    assert parent["processing_status"] != "rejected", (
        f"{sp}: the archive must not be rejected as a whole for one bad member; {cc.status_line(parent)}"
    )


@pytest.mark.sadpath
def test_sp_coll_074_crc_corrupt_member_does_not_stop_the_bundle(admin, seeder, remote_config):
    variant = broken.zip_crc_corrupt(ZIP_MEMBERS, BAD_MEMBER, seed=CRC_SEED)
    _bundle_case(admin, seeder, remote_config, "sp074", variant, "SP-COLL-074")


@pytest.mark.sadpath
def test_sp_coll_075_encrypted_member_does_not_stop_the_bundle(admin, seeder, remote_config):
    variant = broken.zip_encrypted_member(ZIP_MEMBERS, BAD_MEMBER, seed=CRYPT_SEED)
    _bundle_case(admin, seeder, remote_config, "sp075", variant, "SP-COLL-075")


def _upload_processing(admin, collection_id: str, name: str, data: bytes, sp: str) -> str:
    response = cc.upload(admin, collection_id, [(name, data)])
    assert response.status_code == 201, f"{sp}: setup upload of {name}; {brief(response)}"
    file_id = cc.upload_rows(response)[0]["file_id"]
    _wait_processing(admin, collection_id, [file_id], sp)
    return file_id


@pytest.mark.sadpath
def test_sp_coll_086_delete_text_while_ingesting_leaves_no_chunks(admin, seeder, remote_config):
    collection_id = _collection(admin, seeder, remote_config, "sp086")
    token = "SPCOLL-086-RACE"
    data = broken.exact_bytes("txt", RACE_TEXT_BYTES, token)
    file_id = _upload_processing(admin, collection_id, "race.txt", data, "SP-COLL-086")
    deleted = admin.delete(f"/api/collections/{collection_id}/files/{file_id}")
    assert deleted.status_code == 204, (
        f"SP-COLL-086: deleting a file seen {PROCESSING!r} must answer 204; {brief(deleted)}"
    )
    _control_settled(
        admin,
        seeder,
        remote_config,
        "sp086-control",
        [("control.txt", broken.exact_bytes("txt", RACE_TEXT_BYTES, "SPCOLL-086-CONTROL"))],
    )
    assert not cc.list_files(admin, collection_id), "SP-COLL-086: the deleted file must not come back in the listing"
    found, response = cc.token_searchable(admin, token, collection_id)
    assert response.status_code == 200, f"SP-COLL-086: collection search must answer; {brief(response)}"
    assert not found, f"SP-COLL-086: a file deleted while it was {PROCESSING!r} must leave no orphan chunks in search"


@pytest.mark.sadpath
def test_sp_coll_087_delete_tabular_while_ingesting_leaves_no_table(admin, seeder, remote_config):
    collection_id = _collection(admin, seeder, remote_config, "sp087")
    data = broken.exact_bytes("csv", RACE_CSV_BYTES, "SPCOLL-087-RACE")
    file_id = _upload_processing(admin, collection_id, "race.csv", data, "SP-COLL-087")
    deleted = admin.delete(f"/api/collections/{collection_id}/files/{file_id}")
    assert deleted.status_code == 204, (
        f"SP-COLL-087: deleting a csv seen {PROCESSING!r} must answer 204; {brief(deleted)}"
    )
    _control_settled(
        admin,
        seeder,
        remote_config,
        "sp087-control",
        [("control.csv", broken.exact_bytes("csv", RACE_CSV_BYTES, "SPCOLL-087-CONTROL"))],
    )
    leftover = [t.get("id") for t in _tables_for_file(admin, file_id) if t.get("bucket") == collection_id]
    assert not leftover, (
        f"SP-COLL-087: a csv deleted while it was {PROCESSING!r} must not register a table later: {leftover}"
    )


@pytest.mark.sadpath
def test_sp_coll_088_delete_collection_while_ingesting_leaves_no_table(admin, seeder, remote_config):
    collection_id = _collection(admin, seeder, remote_config, "sp088")
    token = "SPCOLL-088-RACE"
    files = [
        ("race.csv", broken.exact_bytes("csv", RACE_CSV_BYTES, f"{token}-CSV")),
        ("race.txt", broken.exact_bytes("txt", RACE_TEXT_BYTES, token)),
    ]
    response = cc.upload(admin, collection_id, files)
    assert response.status_code == 201, f"SP-COLL-088: setup upload; {brief(response)}"
    ids = [r["file_id"] for r in cc.upload_rows(response)]
    racing = _wait_processing(admin, collection_id, ids, "SP-COLL-088")
    deleted = admin.delete(f"/api/collections/{collection_id}")
    assert deleted.status_code == 204, (
        f"SP-COLL-088: deleting a collection while {racing.get('filename')} is {PROCESSING!r} must answer 204; "
        f"{brief(deleted)}"
    )
    _control_settled(
        admin,
        seeder,
        remote_config,
        "sp088-control",
        [
            ("control.csv", broken.exact_bytes("csv", RACE_CSV_BYTES, "SPCOLL-088-CONTROL-CSV")),
            ("control.txt", broken.exact_bytes("txt", RACE_TEXT_BYTES, "SPCOLL-088-CONTROL")),
        ],
    )
    leftover = _tables_in_bucket(admin, collection_id)
    assert not leftover, (
        f"SP-COLL-088: no table may stay registered under a collection deleted while {racing.get('filename')} "
        f"was {PROCESSING!r}: {leftover}"
    )


@pytest.fixture
def move_pair(request, admin, seeder, remote_config, personas):
    case = request.node.originalname.removeprefix(MOVE_TEST_PREFIX)[:MOVE_CASE_LEN]
    source = _collection(admin, seeder, remote_config, f"mv{case}-a")
    target = _collection(admin, seeder, remote_config, f"mv{case}-b")
    cc.grant(admin, seeder, seeder.group_id(GROUP_A), "collection", source)
    cc.grant(admin, seeder, seeder.group_id(GROUP_B), "collection", target)
    return source, target


def _move(admin, source: str, target: str, file_id: str, sp: str) -> dict:
    response = admin.post(f"/api/collections/{source}/files/{file_id}/move", json={"target_collection_id": target})
    assert response.status_code == 200, f"{sp}: the move must succeed; {brief(response)}"
    return json_or_none(response) or {}


def _csv_with_table(admin, collection_id: str, token: str) -> tuple[dict, str]:
    row = _settled_file(admin, collection_id, "orders.csv", _orders_csv(token))
    table_id = cc.detail(row).get(cc.DERIVED_TABLE_KEY)
    assert table_id, f"setup: the csv must produce a derived table; {cc.status_line(row)}"
    return row, table_id


@pytest.mark.sadpath
def test_sp_coll_090_moved_csv_takes_its_table_along(admin, move_pair, persona_clients):
    source, target = move_pair
    row, table_id = _csv_with_table(admin, source, "SPCOLL-090")
    _settled_file(admin, source, "stays.md", cc.text_doc("Stays", "SPCOLL-090-STAY", "Keeps the source alive."))
    grantee = persona_clients["analyst_a"]
    before = cc.wait_query(grantee, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
    assert before.status_code == 200, (
        f"setup: a grantee of the source collection must query its table before the move; {brief(before)}"
    )
    _move(admin, source, target, row["file_id"], "SP-COLL-090")
    buckets = {t.get("id"): t.get("bucket") for t in _tables_for_file(admin, row["file_id"])}
    assert buckets and all(b == target for b in buckets.values()), (
        f"SP-COLL-090: the derived table must follow the moved file into the target collection; registry {buckets}"
    )
    after = cc.query(grantee, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
    assert after.status_code in DENIED_STATUSES, (
        f"SP-COLL-090: a grantee of only the source collection, who could query the table before the move, must "
        f"be refused ({DENIED_STATUSES}) after it; {brief(after)}"
    )


@pytest.mark.sadpath
def test_sp_coll_091_delete_after_move_removes_the_table(admin, move_pair):
    source, target = move_pair
    row, table_id = _csv_with_table(admin, source, "SPCOLL-091")
    _settled_file(admin, source, "stays.md", cc.text_doc("Stays", "SPCOLL-091-STAY", "Keeps the source alive."))
    _move(admin, source, target, row["file_id"], "SP-COLL-091")
    deleted = admin.delete(f"/api/collections/{target}/files/{row['file_id']}")
    assert deleted.status_code == 204, f"SP-COLL-091: deleting the moved file in the target; {brief(deleted)}"
    assert cc.wait_table_gone(admin, table_id), (
        f"SP-COLL-091: deleting a moved csv must remove its table {table_id} from the registry, not orphan it"
    )
    after = cc.query(admin, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
    assert after.status_code != 200, f"SP-COLL-091: the orphan table must not answer queries; {brief(after)}"


@pytest.mark.sadpath
def test_sp_coll_092_moved_zip_takes_its_members_along(admin, move_pair):
    source, target = move_pair
    variant = broken.zip_members(3, seed=9201)
    response = cc.upload(admin, source, [("bundle.zip", variant.data)])
    assert response.status_code == 201, f"setup: zip upload; {brief(response)}"
    parent_id = cc.upload_rows(response)[0]["file_id"]
    parent = cc.wait_settled(admin, source, [parent_id]).get(parent_id)
    assert parent and parent["processing_status"] == "indexed", f"setup: zip must be indexed; {cc.status_line(parent)}"
    _move(admin, source, target, parent_id, "SP-COLL-092")
    left = [r["filename"] for r in cc.list_files(admin, source) if r.get("parent_file_id") == parent_id]
    arrived = [r["filename"] for r in cc.list_files(admin, target) if r.get("parent_file_id") == parent_id]
    assert not left and sorted(arrived) == sorted(variant.members), (
        f"SP-COLL-092: the zip members must move with their archive; left in source {left}, in target {arrived}"
    )
    stranded = [t for t in variant.tokens.values() if cc.token_searchable(admin, t, source)[0]]
    missing = [t for t in variant.tokens.values() if not cc.token_searchable(admin, t, target)[0]]
    assert not stranded, f"SP-COLL-092: member tokens must leave the source collection: {stranded}"
    assert not missing, f"SP-COLL-092: member tokens must be searchable in the target collection: {missing}"


@pytest.mark.sadpath
def test_sp_coll_093_moving_the_last_file_keeps_its_table_live(admin, move_pair):
    source, target = move_pair
    row, table_id = _csv_with_table(admin, source, "SPCOLL-093")
    body = _move(admin, source, target, row["file_id"], "SP-COLL-093")
    assert body.get("source_emptied") is True, f"SP-COLL-093: moving the only file must empty the source; {body}"
    buckets = {t.get("id"): t.get("bucket") for t in _tables_for_file(admin, row["file_id"])}
    assert buckets and all(b == target for b in buckets.values()), (
        f"SP-COLL-093: the table must not stay filed under the soft-deleted source; registry {buckets}"
    )
    counted = cc.wait_query(admin, f"SELECT COUNT(*) FROM {quote_ident(table_id)}")
    assert counted.status_code == 200, f"SP-COLL-093: the moved table must stay queryable; {brief(counted)}"


@pytest.mark.sadpath
def test_sp_coll_096_reingest_in_a_deleted_collection_is_refused(admin, seeder, remote_config, persona_clients):
    collection_id = _collection(admin, seeder, remote_config, "sp096")
    cc.grant(admin, seeder, seeder.group_id(GROUP_A), "collection", collection_id)
    row, table_id = _csv_with_table(admin, collection_id, "SPCOLL-096")
    deleted = admin.delete(f"/api/collections/{collection_id}")
    assert deleted.status_code == 204, f"setup: collection delete; {brief(deleted)}"
    assert cc.wait_table_gone(admin, table_id), "setup: the derived table must leave the registry with the collection"
    response = persona_clients["analyst_a"].post(f"/api/collections/{collection_id}/files/{row['file_id']}/reingest")
    assert response.status_code in REFUSED_STATUSES, (
        "SP-COLL-096: reingesting a file of a soft-deleted collection must be refused, not scheduled "
        f"(it would register the table again under the deleted collection); {brief(response)}"
    )


def _timed(call, *args) -> tuple:
    started = time.monotonic()
    response = call(*args)
    return response, (started, time.monotonic())


def _overlapped(first: tuple[float, float], second: tuple[float, float]) -> bool:
    return first[0] < second[1] and second[0] < first[1]


@pytest.mark.sadpath
def test_sp_coll_105_upload_racing_a_collection_delete_leaves_no_tables(admin, seeder, remote_config):
    collection_id = _collection(admin, seeder, remote_config, "sp105")
    files = [(f"race-{i}.csv", _orders_csv(f"SPCOLL-105-{i}", rows=2000)) for i in range(RACE_BATCH)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        uploading = pool.submit(_timed, cc.upload, admin, collection_id, files)
        deleting = pool.submit(_timed, admin.delete, f"/api/collections/{collection_id}")
        (uploaded, upload_span), (deleted, delete_span) = uploading.result(), deleting.result()
    assert uploaded.status_code < 500, f"SP-COLL-105: the racing upload must not answer 5xx; {brief(uploaded)}"
    assert deleted.status_code == 204, f"SP-COLL-105: the racing delete must answer 204; {brief(deleted)}"
    if uploaded.status_code != 201:
        pytest.skip(f"SP-COLL-105: the delete won before the upload was stored; upload {brief(uploaded)}")
    if not _overlapped(upload_span, delete_span):
        pytest.skip(
            f"SP-COLL-105: the upload and the delete did not overlap (upload {upload_span}, delete {delete_span}), "
            "so the ingest was not racing the delete"
        )
    pending = sorted(str(r.get("processing_status")) for r in cc.upload_rows(uploaded))
    _control_settled(
        admin,
        seeder,
        remote_config,
        "sp105-control",
        [(f"control-{i}.csv", _orders_csv(f"SPCOLL-105-C{i}", rows=2000)) for i in range(RACE_BATCH)],
    )
    leftover = _tables_in_bucket(admin, collection_id)
    assert not leftover, (
        f"SP-COLL-105: an upload stored (201, rows {pending}) while the collection delete was in flight must not "
        f"leave tables under it: {leftover}"
    )
