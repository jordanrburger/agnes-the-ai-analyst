from __future__ import annotations

import asyncio

import pytest
import sqlalchemy as sa

from tests.db_pg.test_graph_audience import (  # noqa: F401
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
    pg_env,
)

CONN, TENANT = "conn1", "tenant-1"
SITE, OTHER_SITE, UNKNOWN_SITE, RESTRICTED_SITE = "host,site,web", "host,site2,web", "host,site3,web", "host,site4,web"
FRESH, STALE = "now() - interval '1 hour'", "now() - interval '30 hours'"

DRIVES = {
    "d_ok": (SITE, FRESH, "ok"),
    "d_walking": (SITE, FRESH, "running"),
    "d_failed": (SITE, FRESH, "failed"),
    "d_stale": (SITE, STALE, "ok"),
    "d_never": (SITE, None, "never"),
    "d_other_site": (OTHER_SITE, FRESH, "ok"),
    "d_unknown_site": (UNKNOWN_SITE, FRESH, "ok"),
    "d_restricted_site": (RESTRICTED_SITE, FRESH, "ok"),
}

SETS = {
    1: ("d_ok", "ok", FRESH, [("entra_user", "oid-direct")]),
    2: ("d_ok", "ok", FRESH, [("entra_group", "g-proj")]),
    3: ("d_ok", "ok", FRESH, [("sp_site_group", f"{SITE}|7")]),
    4: ("d_ok", "ok", FRESH, [("tenant_members", TENANT)]),
    5: ("d_ok", "partial", FRESH, [("entra_group", "g-proj")]),
    6: ("d_ok", "ok", STALE, [("entra_group", "g-proj")]),
    7: ("d_walking", "ok", FRESH, [("entra_group", "g-proj")]),
    8: ("d_failed", "ok", FRESH, [("entra_group", "g-proj")]),
    9: ("d_stale", "ok", FRESH, [("entra_group", "g-proj")]),
    10: ("d_never", "ok", FRESH, [("entra_group", "g-proj")]),
    11: ("d_other_site", "ok", FRESH, [("sp_site_group", f"{OTHER_SITE}|8")]),
    12: ("d_unknown_site", "ok", FRESH, [("entra_group", "g-proj")]),
    13: ("d_restricted_site", "ok", FRESH, [("tenant_members", TENANT), ("entra_user", "oid-guest")]),
}

FILES = {
    "f_direct": (1, "verified"),
    "f_group": (2, "verified"),
    "f_site_group": (3, "verified"),
    "f_tenant": (4, "verified"),
    "f_partial": (5, "verified"),
    "f_stale_set": (6, "verified"),
    "f_walking": (7, "verified"),
    "f_failed": (8, "verified"),
    "f_stale_drive": (9, "verified"),
    "f_never_walked": (10, "verified"),
    "f_stale_site_group": (11, "verified"),
    "f_unknown_site": (12, "verified"),
    "f_restricted_site": (13, "verified"),
    "f_unverified": (2, "unverified"),
}

USERS = {
    "u_direct": ("oid-direct", "Member", True, FRESH, [("entra_user", "oid-direct")]),
    "u_member": (
        "oid-member",
        "Member",
        True,
        FRESH,
        [
            ("entra_user", "oid-member"),
            ("entra_group", "g-proj"),
            ("tenant_members", TENANT),
            ("tenant_all", TENANT),
        ],
    ),
    "u_guest": ("oid-guest", "Guest", True, FRESH, [("entra_user", "oid-guest")]),
    "u_disabled": ("oid-disabled", "Member", False, FRESH, []),
    "u_stale": ("oid-stale", "Member", True, STALE, [("entra_group", "g-proj")]),
    "u_never": ("oid-never", "Member", True, None, []),
    "u_unlinked": ("oid-unlinked", "Member", True, FRESH, [("entra_group", "g-proj")]),
}

SITE_GROUPS = [
    (SITE, "7", FRESH, [("entra_group", "g-proj"), ("entra_user", "oid-guest")]),
    (OTHER_SITE, "8", STALE, [("entra_group", "g-proj")]),
]


def _exec(sql: str, **params) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text(sql), params)


def _seed() -> None:
    from app.auth import sso_presets
    from src.repositories import users_repo

    provider_type = sso_presets.provider_type_of(sso_presets.ENTRA)
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_a", created_by="uploader1")
    for drive_id, (site, synced, status) in DRIVES.items():
        _exec(
            "INSERT INTO sp_drives (connection_id, drive_id, site_id, web_url, delta_status, delta_synced_at) "
            f"VALUES (:c, :d, :s, 'https://x', :st, {synced or 'NULL'})",
            c=CONN,
            d=drive_id,
            s=site,
            st=status,
        )
    for site in (SITE, OTHER_SITE):
        _exec(
            "INSERT INTO sp_site_policies (connection_id, site_id, web_url, restricted_access, restricted_discovery, "
            f"status, fetched_at) VALUES (:c, :s, 'https://x', FALSE, FALSE, 'ok', {FRESH})",
            c=CONN,
            s=site,
        )
    _exec(
        "INSERT INTO sp_site_policies (connection_id, site_id, web_url, status, fetched_at) "
        f"VALUES (:c, :s, 'https://x', 'unknown', {FRESH})",
        c=CONN,
        s=UNKNOWN_SITE,
    )
    _exec(
        "INSERT INTO sp_site_policies (connection_id, site_id, web_url, restricted_access, restricted_discovery, "
        f"status, fetched_at) VALUES (:c, :s, 'https://x', TRUE, FALSE, 'ok', {FRESH})",
        c=CONN,
        s=RESTRICTED_SITE,
    )
    _exec(
        "INSERT INTO sp_site_policy_principals (connection_id, site_id, list, principal_kind, principal_ref) "
        "VALUES (:c, :s, 'access_allowed', 'entra_group', 'g-proj')",
        c=CONN,
        s=RESTRICTED_SITE,
    )
    for set_id, (drive_id, status, fetched, principals) in SETS.items():
        _exec(
            "INSERT INTO sp_acl_sets (id, connection_id, drive_id, root_item_id, version, principals_hash, status, "
            f"fetched_at) OVERRIDING SYSTEM VALUE VALUES (:id, :c, :d, :root, 1, 'h', :st, {fetched})",
            id=set_id,
            c=CONN,
            d=drive_id,
            root=f"root-{set_id}",
            st=status,
        )
        for kind, ref in principals:
            _exec(
                "INSERT INTO sp_acl_set_principals (acl_set_id, version, principal_kind, principal_ref) "
                "VALUES (:id, 1, :k, :r)",
                id=set_id,
                k=kind,
                r=ref,
            )
    _seed_collection(collection_id="col_b", created_by="uploader1")
    _seed_collection(collection_id="col_empty", created_by="uploader1")
    _seed_collection(collection_id="col_up", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_up", file_id="f_upload")
    for file_id, (set_id, state) in FILES.items():
        corpus_id = "col_b" if file_id == "f_group" else "col_a"
        _seed_corpus_file(corpus_id=corpus_id, file_id=file_id)
        _exec("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = :f", f=file_id)
        _exec(
            "INSERT INTO sp_file_bindings (corpus_file_id, corpus_id, connection_id, site_id, drive_id, item_id, "
            "acl_set_id, binding_state, binding_version, bound_at) "
            "VALUES (:f, :corpus, :c, :s, :d, :f, :set, :st, 1, now())",
            f=file_id,
            corpus=corpus_id,
            c=CONN,
            s=DRIVES[SETS[set_id][0]][0],
            d=SETS[set_id][0],
            set=set_id,
            st=state,
        )
    for file_id, corpus_id in [*((f, "col_b" if f == "f_group" else "col_a") for f in FILES), ("f_upload", "col_up")]:
        _exec(
            "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) VALUES (:id, :c, :f, 0, 'text')",
            id=f"c_{file_id}",
            c=corpus_id,
            f=file_id,
        )
    for user_id, (oid, user_type, enabled, completed, members) in USERS.items():
        users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
        if user_id != "u_unlinked":
            _exec(
                "INSERT INTO user_external_identities (user_id, provider_type, subject, tenant_id, email_at_link) "
                "VALUES (:u, :pt, :oid, :t, :e)",
                u=user_id,
                pt=provider_type,
                oid=oid,
                t=TENANT,
                e=f"{user_id}@test.com",
            )
        _exec(
            "INSERT INTO sp_membership_snapshots (user_id, tenant_id, object_id, generation, completed_at, "
            f"account_enabled, user_type) VALUES (:u, :t, :oid, 1, {completed or 'NULL'}, :en, :ut)",
            u=user_id,
            t=TENANT,
            oid=oid,
            en=enabled,
            ut=user_type,
        )
        for kind, ref in members:
            _exec(
                "INSERT INTO sp_membership_snapshot_members (user_id, generation, principal_kind, principal_ref) "
                "VALUES (:u, 1, :k, :r)",
                u=user_id,
                k=kind,
                r=ref,
            )
    for site, group, completed, members in SITE_GROUPS:
        _exec(
            "INSERT INTO sp_site_group_snapshots (connection_id, site_id, group_id, title, generation, status, "
            f"completed_at) VALUES (:c, :s, :g, 't', 1, 'ok', {completed})",
            c=CONN,
            s=site,
            g=group,
        )
        for kind, ref in members:
            _exec(
                "INSERT INTO sp_site_group_snapshot_members (connection_id, site_id, group_id, generation, "
                "principal_kind, principal_ref) VALUES (:c, :s, :g, 1, :k, :r)",
                c=CONN,
                s=site,
                g=group,
                k=kind,
                r=ref,
            )


def _readable_files(user_id: str) -> set[str]:
    from src.db_pg import get_engine
    from src.sharepoint_access.predicate import bound_file_ids_sql, readable_sp_sets

    with get_engine().connect() as conn:
        sets = readable_sp_sets(conn, user_id)
        if not sets.set_ids:
            return set()
        text, params = bound_file_ids_sql(sets)
        return {row[0] for row in conn.execute(sa.text(f"SELECT * FROM ({text}) AS r"), params)}


@pytest.fixture
def store(pg_env):  # noqa: F811
    from src.sharepoint_access import readability_cache

    _seed()
    readability_cache.invalidate()
    yield
    readability_cache.invalidate()


GROUP_READABLE = {"f_group", "f_site_group", "f_walking", "f_failed", "f_unknown_site"}


@pytest.mark.parametrize(
    ("user_id", "expected"),
    [
        ("u_direct", {"f_direct"}),
        ("u_member", GROUP_READABLE | {"f_tenant", "f_restricted_site"}),
        ("u_guest", {"f_site_group"}),
        ("u_disabled", set()),
        ("u_stale", set()),
        ("u_never", set()),
        ("u_unlinked", set()),
        ("nobody", set()),
    ],
)
def test_readable_files_follow_the_permission_store(store, user_id, expected):
    assert _readable_files(user_id) == expected


@pytest.mark.parametrize("id_array_cap", [0, 100_000], ids=["join_shape", "id_array_shape"])
@pytest.mark.parametrize(
    ("mode", "user_id", "expected"),
    [
        ("document", "u_direct", {"col_a", "col_empty", "col_up"}),
        ("document", "u_none", {"col_empty", "col_up"}),
        ("document", "u_member", {"col_a", "col_b", "col_empty", "col_up"}),
        ("collection", "u_none", {"col_a", "col_b", "col_empty", "col_up"}),
    ],
)
def test_collections_without_a_readable_document_are_hidden(store, monkeypatch, id_array_cap, mode, user_id, expected):
    import dataclasses

    from src.db_pg import get_engine
    from src.repositories import users_repo
    from src.sharepoint_access import read_model
    from src.sharepoint_access import scope as scope_module
    from src.sharepoint_access.scope import read_scope_for_user

    monkeypatch.setattr(scope_module, "MAX_FILE_ID_ARRAY", id_array_cap)

    if users_repo().get_by_id(user_id) is None:
        users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    monkeypatch.setattr(read_model, "current", lambda: mode)
    scope = dataclasses.replace(
        read_scope_for_user(users_repo().get_by_id(user_id)),
        known_readable={"col_a", "col_b", "col_empty", "col_up"},
    )
    assert scope.accessible_collection_ids == expected
    files = scope.readable_files("f")
    chunks_rule = scope.readable_chunks("c")
    with get_engine().connect() as conn:
        listed = {r[0] for r in conn.execute(sa.text(f"SELECT f.id FROM {files.text}"), files.params)}
        chunk_files = {
            r[0] for r in conn.execute(sa.text(f"SELECT c.file_id FROM {chunks_rule.text}"), chunks_rule.params)
        }
    if mode == "document":
        assert listed & set(FILES) == _readable_files(user_id)
    assert chunk_files == listed
    from src.repositories import corpus_chunks_repo

    by_name = corpus_chunks_repo().search_by_filename(scope, ["f_"], limit=100)
    assert {r["file_id"] for r in by_name} == chunk_files


KNOWN_READABLE = {"col_a", "col_b", "col_empty", "col_up"}


def _reader(user_id: str, mode: str, monkeypatch):
    import dataclasses

    from src.repositories import users_repo
    from src.sharepoint_access import read_model
    from src.sharepoint_access.scope import read_scope_for_user

    if users_repo().get_by_id(user_id) is None:
        users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    monkeypatch.setattr(read_model, "current", lambda: mode)
    return dataclasses.replace(read_scope_for_user(users_repo().get_by_id(user_id)), known_readable=KNOWN_READABLE)


def _folder_scope(folder: str, **extra) -> dict:
    return {
        "source_scope_id": f"item-{folder.lower()}",
        "drive_id": "d_ok",
        "rel_root": f"Finance/{folder}",
        "display_path": f"Finance/{folder}",
        "collection_id": "col_a",
        **extra,
    }


def _connect_scopes(scopes: list[dict]) -> None:
    from src.repositories import source_connections_repo

    source_connections_repo().create(id=CONN, name="Corp", source_type="sharepoint", config={"scopes": scopes})


@pytest.mark.parametrize(
    ("mode", "user_id", "expected"),
    [
        ("document", "u_direct", ["Finance/Public"]),
        ("document", "u_member", ["Finance/Payroll"]),
        ("document", "u_none", []),
        ("collection", "u_none", ["Finance/Payroll", "Finance/Public"]),
    ],
)
def test_source_paths_name_only_the_scopes_a_reader_can_open(store, monkeypatch, mode, user_id, expected):
    from src.collection_sources import collection_source, collection_sources

    _exec("UPDATE corpus_files SET path = 'Finance/Public/direct.docx' WHERE id = 'f_direct'")
    _exec("UPDATE corpus_files SET path = 'Finance/Payroll/tenant.docx' WHERE id = 'f_tenant'")
    _connect_scopes([_folder_scope("Public"), _folder_scope("Payroll")])
    reader = _reader(user_id, mode, monkeypatch)

    source = collection_sources(reader)["col_a"]

    assert source["paths"] == expected
    assert collection_source("col_a", reader) == source


def test_source_path_probe_is_literal_and_ignores_collections_the_reader_cannot_open(store, monkeypatch):
    import dataclasses

    from src.collection_sources import collection_sources

    _exec("UPDATE corpus_files SET path = 'Finance/QX1/direct.docx' WHERE id = 'f_direct'")
    _connect_scopes(
        [
            _folder_scope("Q_1"),
            _folder_scope("QX1"),
            _folder_scope("Unrooted", rel_root=None),
            {"source_scope_id": "host,site,web", "display_path": "Whole site", "collection_id": "col_a"},
        ]
    )
    reader = _reader("u_direct", "document", monkeypatch)
    blind = dataclasses.replace(reader, known_readable=set())

    assert collection_sources(blind)["col_a"]["paths"] == []
    assert collection_sources(reader)["col_a"]["paths"] == ["Finance/QX1"]


def test_source_paths_are_hidden_when_the_reader_check_fails(store, monkeypatch):
    import sqlalchemy as sa

    from src.collection_sources import collection_sources
    from src.sharepoint_access import source_scopes

    _connect_scopes([_folder_scope("Public")])
    reader = _reader("u_direct", "document", monkeypatch)

    def pool_exhausted(*_args, **_kwargs):
        raise sa.exc.TimeoutError("pool exhausted")

    monkeypatch.setattr(source_scopes, "_readable_probes", pool_exhausted)

    source = collection_sources(reader)["col_a"]

    assert source["paths"] == []
    assert source["connection_name"] == "Corp"


def test_concurrent_source_checks_of_one_reader_run_a_single_probe(store, monkeypatch):
    import threading

    from src.collection_sources import collection_sources
    from src.sharepoint_access import source_scopes

    _exec("UPDATE corpus_files SET path = 'Finance/Public/direct.docx' WHERE id = 'f_direct'")
    _connect_scopes([_folder_scope("Public")])
    reader = _reader("u_direct", "document", monkeypatch)
    source_scopes.invalidate()
    real_probe, real_fresh = source_scopes._readable_probes, source_scopes._fresh
    release, both_missed, calls, askers = threading.Event(), threading.Event(), [], set()

    def counting(*args, **kwargs):
        calls.append(1)
        release.wait(5)
        return real_probe(*args, **kwargs)

    def asking(key):
        askers.add(threading.get_ident())
        if len(askers) == 2:
            both_missed.set()
        return real_fresh(key)

    monkeypatch.setattr(source_scopes, "_readable_probes", counting)
    monkeypatch.setattr(source_scopes, "_fresh", asking)
    results = []
    workers = [
        threading.Thread(target=lambda: results.append(collection_sources(reader)["col_a"]["paths"])) for _ in range(2)
    ]
    for worker in workers:
        worker.start()
    assert both_missed.wait(5)
    release.set()
    for worker in workers:
        worker.join(10)

    assert len(calls) == 1
    assert results == [["Finance/Public"]] * 2


def test_a_source_check_overtaken_by_an_invalidation_is_not_cached(store, monkeypatch):
    from src.collection_sources import collection_sources
    from src.sharepoint_access import source_scopes

    _exec("UPDATE corpus_files SET path = 'Finance/Public/direct.docx' WHERE id = 'f_direct'")
    _connect_scopes([_folder_scope("Public")])
    reader = _reader("u_direct", "document", monkeypatch)
    source_scopes.invalidate()
    real, calls = source_scopes._readable_probes, []

    def invalidating(*args, **kwargs):
        calls.append(1)
        rows = real(*args, **kwargs)
        source_scopes.invalidate()
        return rows

    monkeypatch.setattr(source_scopes, "_readable_probes", invalidating)

    collection_sources(reader)
    collection_sources(reader)

    assert len(calls) == 2


def test_source_check_results_are_shared_only_between_readers_with_the_same_rules(store, monkeypatch):
    import dataclasses

    from src.collection_sources import collection_sources
    from src.sharepoint_access import source_scopes

    _exec("UPDATE corpus_files SET path = 'Finance/Public/direct.docx' WHERE id = 'f_direct'")
    _connect_scopes([_folder_scope("Public")])
    reader = _reader("u_direct", "document", monkeypatch)
    shared_with_one_file = dataclasses.replace(reader, direct_search_files=(("f_tenant", "col_a"),))
    source_scopes.invalidate()
    real, calls = source_scopes._readable_probes, []

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(source_scopes, "_readable_probes", counting)

    for scope in (reader, shared_with_one_file, reader, shared_with_one_file):
        collection_sources(scope)

    assert len(calls) == 2


def test_folder_gate_and_shared_job_counts_follow_each_readers_acl_sets(store):
    from app.auth.human_caller import HumanCaller
    from connectors.sharepoint import crawler
    from connectors.sharepoint.access.folders import nearest_acl_set
    from src.sharepoint_access.scope import ReadScope, SharePointReader

    _exec(
        "INSERT INTO sp_drive_folders (connection_id, drive_id, item_id, parent_item_id) "
        "VALUES (:c, 'd_ok', 'A', 'root-2')",
        c=CONN,
    )

    class GraphParents:
        async def get_json(self, url):
            if "/items/new-folder?" not in url:
                raise crawler.GraphGone(url)
            return {"id": "new-folder", "parentReference": {"id": "A", "driveId": "d_ok"}}

    def scope_of(user_id: str) -> ReadScope:
        return ReadScope(
            {"id": user_id},
            SharePointReader(HumanCaller(user_id, None)),
            True,
            False,
            known_readable=frozenset({"col_a", "col_b"}),
        )

    def opens(scope: ReadScope, item_id: str) -> bool:
        return asyncio.run(scope.can_open_folder(lambda: nearest_acl_set(CONN, "d_ok", item_id, GraphParents())))

    direct, member = scope_of("u_direct"), scope_of("u_member")
    assert not opens(direct, "A") and not opens(direct, "new-folder")
    assert opens(member, "A") and opens(member, "new-folder")
    assert not opens(member, "unknown")

    job = {"rel_path": "Shared Documents/A"}
    result = {
        "files_indexed": 4,
        "file_outcomes": {
            "files_seen": ["f_direct", "f_group", "f_unverified", "f_tenant"],
            "files_indexed": ["f_direct", "f_group", "f_unverified", "f_tenant"],
        },
    }
    assert direct.folder_result_projection(job, result) == {
        "counts": {"files_seen": 1, "files_indexed": 1, "files_unchanged": 0, "files_failed": 0, "files_removed": 0},
        "permission_check": "waiting",
    }
    assert member.folder_result_projection(job, result)["counts"]["files_indexed"] == 2
    assert member.folder_result_projection(job, {"files_indexed": 4})["counts"]["files_indexed"] == 0


def test_a_moved_file_takes_its_readable_collection_with_it(store, monkeypatch):
    from src.repositories import users_repo
    from src.sharepoint_access import read_model
    from src.sharepoint_access.scope import read_scope_for_user

    monkeypatch.setattr(read_model, "current", lambda: "document")
    _exec("UPDATE corpus_files SET corpus_id = 'col_b' WHERE id = 'f_direct'")
    scope = read_scope_for_user(users_repo().get_by_id("u_direct"))
    assert scope._with_readable_documents(frozenset({"col_a", "col_b", "col_empty", "col_up"})) == {
        "col_b",
        "col_empty",
        "col_up",
    }


def test_snapshot_counts_classify_each_snapshot_the_way_the_predicate_does(store):
    from datetime import UTC, datetime, timedelta

    from src.db_pg import get_engine
    from src.sharepoint_access.predicate import effective_principals, snapshot_counts

    _exec("UPDATE sp_membership_snapshots SET account_enabled = NULL WHERE user_id = 'u_guest'")
    now, max_age = datetime.now(UTC), timedelta(hours=24)
    with get_engine().connect() as conn:
        counts = snapshot_counts(conn, TENANT, now - max_age)
        denied = {u for u in USERS if effective_principals(conn, u, now=now, max_age=max_age).members == ()}
    assert counts == {
        "no_identity": 1,
        "never_complete": 1,
        "stale": 1,
        "disabled": 1,
        "state_unknown": 1,
        "complete": 2,
        "last_attempt_failed": 0,
    }
    assert denied == {"u_unlinked", "u_never", "u_stale", "u_disabled", "u_guest"}
