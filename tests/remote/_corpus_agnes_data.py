from __future__ import annotations

import json
import mimetypes
import os
import re
import time
import weakref
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx
import yaml

from tests.remote import _corpus
from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import RemoteConfig
from tests.remote._seed import CLEANUP_OK_STATUSES, GROUP_A, TERMINAL_FILE_STATUSES, Seeder, SeedError

AGNES_VENDOR = "AGNES"
MANUAL_SOURCE = "manual"
SQL_KEY = "sql"
SQL_VARIANT_PREFIX = "sql_by_"
VOLUME_ENV = "AGNES_RC_VOLUME"
VOLUME_STANDARD = "standard"
VOLUME_HEAVY = "heavy"
STANDARD_SIZES = ("xs", "s")
HEAVY_SIZES = ("m",)
METRIC_SIZE = "s"
SAMPLE_FORMAT = "csv"
FILE_LIST_LIMIT = 200
MEMORY_LIST_PAGE = 100
GRANTED_PERSONA = "analyst_a"
PACKAGE_RESOURCE = "data_package"


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    value = float(raw) if raw else default
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {raw!r}")
    return value


INGEST_TIMEOUT_S = _seconds("AGNES_RC_INGEST_TIMEOUT_S", 900.0)
UPLOAD_TIMEOUT_S = _seconds("AGNES_RC_UPLOAD_TIMEOUT_S", 600.0)
QUERY_TIMEOUT_S = _seconds("AGNES_RC_QUERY_TIMEOUT_S", 180.0)
SYNC_TIMEOUT_S = _seconds("AGNES_RC_SEMANTIC_SYNC_TIMEOUT_S", 180.0)
VIEW_WAIT_S = _seconds("AGNES_RC_VIEW_WAIT_S", 90.0)


def volume() -> str:
    value = os.environ.get(VOLUME_ENV, "").strip() or VOLUME_STANDARD
    if value not in (VOLUME_STANDARD, VOLUME_HEAVY):
        raise ValueError(f"{VOLUME_ENV} must be {VOLUME_STANDARD!r} or {VOLUME_HEAVY!r}, got {value!r}")
    return value


def sample_sizes() -> tuple[str, ...]:
    return STANDARD_SIZES + (HEAVY_SIZES if volume() == VOLUME_HEAVY else ())


def agnes_entries(kind: str | None = None) -> list[dict]:
    return [row for row in _corpus.entries("agnes") if kind is None or row.get("kind") == kind]


def metric_expect(entry: dict, size: str) -> str:
    expect = entry.get("expect") or {}
    if size not in expect:
        raise KeyError(f"{entry.get('id')!r} has no expectation for size {size!r}")
    return str(expect[size])


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def table_pattern(table: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w.]){re.escape(table)}(?![\w])")


def referenced_tables(sql: str, candidates: list[str] | tuple[str, ...] | set[str]) -> set[str]:
    return {t for t in candidates if table_pattern(t).search(sql)}


def rewrite_sql(sql: str, views: dict[str, str]) -> str:
    for table in sorted(views, key=len, reverse=True):
        replacement = quote_ident(views[table])
        sql = table_pattern(table).sub(lambda _m, value=replacement: value, sql)
    return sql


def metric_name(entry: dict, prefix: str) -> str:
    return f"{prefix}_{entry['name']}"


def metric_id(entry: dict, prefix: str) -> str:
    return f"{entry['category']}/{metric_name(entry, prefix)}"


def _metric_source(entry: dict) -> dict:
    return yaml.safe_load(_corpus.corpus_path(entry["path"]).read_text(encoding="utf-8"))


def render_metric(entry: dict, *, prefix: str, views: dict[str, str], registry_names: dict[str, str]) -> dict:
    tables = list(entry["tables"])
    missing = sorted(t for t in tables if t not in views or t not in registry_names)
    if missing:
        raise KeyError(f"metric {entry['id']!r} needs a view and a registry name for {missing}")
    metric = _metric_source(entry)
    metric["name"] = metric_name(entry, prefix)
    scoped = {t: views[t] for t in tables}
    for key in list(metric):
        if key == SQL_KEY or key.startswith(SQL_VARIANT_PREFIX):
            metric[key] = rewrite_sql(metric[key], scoped)
    if metric.get("table"):
        metric["table"] = registry_names[metric["table"]]
    if metric.get("tables"):
        metric["tables"] = [registry_names[t] for t in metric["tables"]]
    return metric


def render_metric_yaml(entry: dict, *, prefix: str, views: dict[str, str], registry_names: dict[str, str]) -> bytes:
    metric = render_metric(entry, prefix=prefix, views=views, registry_names=registry_names)
    return yaml.safe_dump(metric, sort_keys=False, allow_unicode=True).encode("utf-8")


def semantic_slug(entry: dict, prefix: str) -> str:
    return f"{prefix}_{entry['slug']}"


def _placeholder_prefix(entry: dict) -> str:
    placeholder = entry["binding_placeholder"]
    head, sep, _ = placeholder.partition("{table}")
    if not sep:
        raise ValueError(f"binding placeholder {placeholder!r} has no {{table}} slot")
    return head


def _logical_table(ref: str, head: str) -> str:
    if not ref.startswith(head):
        raise ValueError(f"binding {ref!r} does not use the placeholder {head!r}")
    return ref[len(head) :]


def render_semantic(entry: dict, *, prefix: str, table_ids: dict[str, str], corpus_ids: dict[str, str]) -> dict:
    head = _placeholder_prefix(entry)
    document = yaml.safe_load(_corpus.corpus_path(entry["path"]).read_text(encoding="utf-8"))
    model = document["semantic_model"][0]
    model["name"] = semantic_slug(entry, prefix)
    for dataset in model.get("datasets") or []:
        dataset["source"] = table_ids[_logical_table(dataset["source"], head)]
    for metric in model.get("metrics") or []:
        for ext in metric.get("custom_extensions") or []:
            if str(ext.get("vendor_name") or "").upper() != AGNES_VENDOR or not ext.get("data"):
                continue
            data = json.loads(ext["data"])
            if isinstance(data, dict) and data.get("dataset"):
                table = _logical_table(data["dataset"], head)
                data["dataset"] = f"{corpus_ids[table]}.{table_ids[table]}"
                ext["data"] = json.dumps(data)
    return document


def render_semantic_document(entry: dict, *, prefix: str, table_ids: dict[str, str], corpus_ids: dict[str, str]) -> str:
    from src.semantic.document_validation import validate_document

    document = render_semantic(entry, prefix=prefix, table_ids=table_ids, corpus_ids=corpus_ids)
    text = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    result = validate_document(text)
    if not result.ok:
        raise ValueError(f"rendered semantic model {entry['slug']!r} does not validate: {result.errors}")
    return text


def semantic_tables(entry: dict) -> list[str]:
    return sorted({d["table"] for d in entry["datasets"]})


def projected_id(source: str, source_ref: str | None, slug: str, name: str) -> str:
    return "/".join([source, source_ref or "_", slug, name])


def semantic_fields(document_text: str) -> dict[str, set[str]]:
    model = yaml.safe_load(document_text)["semantic_model"][0]
    return {d["source"]: {f["name"] for f in d.get("fields") or []} for d in model.get("datasets") or []}


def _memory_entry() -> dict:
    found = agnes_entries("memory")
    if len(found) != 1:
        raise LookupError(f"expected exactly one memory entry in the agnes manifest, found {len(found)}")
    return found[0]


def memory_facts() -> dict:
    return yaml.safe_load(_corpus.corpus_path(_memory_entry()["path"]).read_text(encoding="utf-8"))


def memory_domain_slug(prefix: str, slug: str) -> str:
    return f"{prefix}-{slug}"


def memory_category(prefix: str, category: str) -> str:
    return f"{prefix}_{category}"


def memory_domains(prefix: str) -> list[dict]:
    return [
        {
            "slug": memory_domain_slug(prefix, d["slug"]),
            "name": f"{prefix} {d['name']}",
            "description": d.get("description"),
        }
        for d in memory_facts()["domains"]
    ]


def memory_items(prefix: str) -> list[dict]:
    return [
        {
            "key": item["key"],
            "title": f"{prefix} {item['title']}",
            "content": item["content"],
            "category": memory_category(prefix, item["category"]),
            "domain": memory_domain_slug(prefix, item["domain"]),
            "tags": list(item.get("tags") or []),
            "entities": list(item.get("entities") or []),
        }
        for item in memory_facts()["items"]
    ]


def memory_near_duplicates() -> dict[str, str]:
    return {pair["duplicate"]: pair["original"] for pair in memory_facts()["near_duplicates"]}


def memory_contradictions() -> list[tuple[str, str]]:
    return [(pair["a"], pair["b"]) for pair in memory_facts()["contradictions"]]


def memory_request(item: dict) -> dict:
    return {k: item[k] for k in ("title", "content", "category", "tags", "domain", "entities")}


def run_tag(cfg: RemoteConfig) -> str:
    return re.sub(r"[^a-z0-9]", "", cfg.run_id.lower())[-8:] or "rcqa"


def name_prefix(cfg: RemoteConfig) -> str:
    return re.sub(r"[^a-z0-9]+", "_", cfg.prefix.lower()).strip("_")


def slug_tag(cfg: RemoteConfig) -> str:
    return cfg.slug_prefix.rstrip("-")


def same_value(actual: Any, expect: str) -> bool:
    if isinstance(actual, bool):
        return str(actual).lower() == expect.lower()
    try:
        return Decimal(str(actual)) == Decimal(expect)
    except (InvalidOperation, ValueError):
        return str(actual) == expect


def delete_action(client: RemoteClient, path: str) -> Callable[[], None]:
    def run() -> None:
        response = client.delete(path)
        if response.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(response))

    return run


def query(client: RemoteClient, sql: str) -> httpx.Response:
    return client.post("/api/query", json={"sql": sql}, timeout=QUERY_TIMEOUT_S)


def first_value(response: httpx.Response) -> Any:
    rows = (json_or_none(response) or {}).get("rows") or []
    if not rows or not rows[0]:
        return None
    return rows[0][0]


def detail_of(row: dict) -> dict:
    detail = row.get("processing_detail") or {}
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except json.JSONDecodeError:
            return {"raw": detail}
    return detail if isinstance(detail, dict) else {}


@dataclass(frozen=True)
class LoadedTable:
    logical: str
    filename: str
    status: str
    table_id: str | None
    registry_name: str | None
    bucket: str | None
    detail: dict
    file_id: str | None = None
    view_ready: bool = False


@dataclass(frozen=True)
class LoadedSet:
    key: str
    collection_id: str
    tables: dict[str, LoadedTable]

    def indexed(self) -> dict[str, LoadedTable]:
        return {k: t for k, t in self.tables.items() if t.status == "indexed" and t.table_id}

    def table_ids(self) -> dict[str, str]:
        return {k: t.table_id for k, t in self.indexed().items() if t.table_id}

    def registry_names(self) -> dict[str, str]:
        return {k: t.registry_name for k, t in self.indexed().items() if t.registry_name}

    def corpus_ids(self) -> dict[str, str]:
        return {k: t.bucket for k, t in self.indexed().items() if t.bucket}


_LOADED: weakref.WeakKeyDictionary[Seeder, dict[str, LoadedSet]] = weakref.WeakKeyDictionary()
_PACKAGES: weakref.WeakKeyDictionary[Seeder, dict[str, dict]] = weakref.WeakKeyDictionary()


def _cache(store: weakref.WeakKeyDictionary, seeder: Seeder) -> dict:
    return store.setdefault(seeder, {})


def create_collection(admin: RemoteClient, seeder: Seeder, cfg: RemoteConfig, suffix: str) -> str:
    response = admin.post(
        "/api/collections",
        json={
            "name": f"{cfg.prefix}{suffix}",
            "slug": f"{cfg.slug_prefix}{suffix}",
            "description": "RC corpus content test collection, safe to delete",
        },
    )
    if response.status_code != 201:
        raise SeedError(f"create collection {suffix}: {brief(response)}")
    collection_id = (json_or_none(response) or {})["id"]
    seeder.register_cleanup(
        f"collection {suffix} ({collection_id})", delete_action(admin, f"/api/collections/{collection_id}")
    )
    return collection_id


def upload(admin: RemoteClient, collection_id: str, files: list[tuple[str, Path]]) -> httpx.Response:
    with ExitStack() as stack:
        parts = [
            (
                "files",
                (
                    name,
                    stack.enter_context(path.open("rb")),
                    mimetypes.guess_type(name)[0] or "application/octet-stream",
                ),
            )
            for name, path in files
        ]
        return admin.post(f"/api/collections/{collection_id}/files", files=parts, timeout=UPLOAD_TIMEOUT_S)


def wait_for_ingest(
    admin: RemoteClient, collection_id: str, filenames: list[str], *, timeout_s: float, interval_s: float
) -> dict[str, dict]:
    deadline = time.monotonic() + timeout_s
    while True:
        listing = admin.get(f"/api/collections/{collection_id}/files", params={"limit": FILE_LIST_LIMIT})
        if listing.status_code != 200:
            raise SeedError(f"list files of {collection_id}: {brief(listing)}")
        by_name = {row.get("filename"): row for row in (json_or_none(listing) or {}).get("files") or []}
        statuses = {name: (by_name.get(name) or {}).get("processing_status") for name in filenames}
        if all(status in TERMINAL_FILE_STATUSES for status in statuses.values()):
            return {name: by_name[name] for name in filenames}
        if time.monotonic() > deadline:
            pending = sorted(n for n, s in statuses.items() if s not in TERMINAL_FILE_STATUSES)
            raise SeedError(
                f"ingest of {collection_id} not finished after {timeout_s}s: {len(pending)} file(s) pending"
            )
        time.sleep(interval_s)


def registry_by_id(admin: RemoteClient) -> dict[str, dict]:
    response = admin.get("/api/admin/registry")
    if response.status_code != 200:
        raise SeedError(f"read registry: {brief(response)}")
    body = json_or_none(response)
    rows = body.get("tables") if isinstance(body, dict) else body
    return {str(r.get("id")): r for r in rows or [] if isinstance(r, dict)}


def load_tables(
    admin: RemoteClient, seeder: Seeder, cfg: RemoteConfig, key: str, files: dict[str, tuple[str, Path]]
) -> LoadedSet:
    loaded_sets = _cache(_LOADED, seeder)
    if key in loaded_sets:
        return loaded_sets[key]
    collection_id = create_collection(admin, seeder, cfg, key)
    ordered = list(files.items())
    response = upload(admin, collection_id, [spec for _, spec in ordered])
    if response.status_code not in (201, 422):
        raise SeedError(f"upload into {key}: {brief(response)}")
    rows = wait_for_ingest(
        admin,
        collection_id,
        [name for _, (name, _) in ordered],
        timeout_s=INGEST_TIMEOUT_S,
        interval_s=cfg.poll_interval_s,
    )
    registry = registry_by_id(admin)
    tables: dict[str, LoadedTable] = {}
    for logical, (name, _) in ordered:
        row = rows[name]
        detail = detail_of(row)
        table_id = detail.get("derived_table_id")
        reg = registry.get(str(table_id)) if table_id else None
        tables[logical] = LoadedTable(
            logical=logical,
            filename=name,
            status=str(row.get("processing_status")),
            table_id=table_id,
            registry_name=(reg or {}).get("name"),
            bucket=(reg or {}).get("bucket"),
            detail=detail,
            file_id=row.get("file_id"),
        )
    ready = wait_for_views(
        admin,
        [t.table_id for t in tables.values() if t.table_id],
        timeout_s=VIEW_WAIT_S,
        interval_s=cfg.poll_interval_s,
    )
    tables = {k: replace(t, view_ready=t.table_id in ready) for k, t in tables.items()}
    loaded = LoadedSet(key=key, collection_id=collection_id, tables=tables)
    loaded_sets[key] = loaded
    return loaded


def view_answers(admin: RemoteClient, table_id: str) -> bool:
    return query(admin, f"SELECT 1 FROM {quote_ident(table_id)} LIMIT 1").status_code == 200


def wait_for_views(admin: RemoteClient, table_ids: list[str], *, timeout_s: float, interval_s: float) -> set[str]:
    deadline = time.monotonic() + timeout_s
    ready: set[str] = set()
    while True:
        ready |= {t for t in table_ids if t not in ready and view_answers(admin, t)}
        if len(ready) == len(set(table_ids)) or time.monotonic() > deadline:
            return ready
        time.sleep(interval_s)


def wait_for_views_gone(admin: RemoteClient, table_ids: list[str], *, timeout_s: float, interval_s: float) -> set[str]:
    deadline = time.monotonic() + timeout_s
    while True:
        alive = {t for t in table_ids if view_answers(admin, t)}
        if not alive or time.monotonic() > deadline:
            return alive
        time.sleep(interval_s)


def repair_views(admin: RemoteClient, cfg: RemoteConfig, loaded: LoadedSet) -> list[str]:
    repaired: list[str] = []
    for table in loaded.indexed().values():
        if table.table_id is None or table.file_id is None or view_answers(admin, table.table_id):
            continue
        response = admin.post(f"/api/collections/{loaded.collection_id}/files/{table.file_id}/reingest")
        if response.status_code not in (200, 202):
            raise SeedError(f"reingest {table.logical}: {brief(response)}")
        rows = wait_for_ingest(
            admin, loaded.collection_id, [table.filename], timeout_s=INGEST_TIMEOUT_S, interval_s=cfg.poll_interval_s
        )
        table_id = detail_of(rows[table.filename]).get("derived_table_id") or table.table_id
        if table_id != table.table_id:
            reg = registry_by_id(admin).get(str(table_id)) or {}
            table = replace(table, table_id=table_id, registry_name=reg.get("name"), bucket=reg.get("bucket"))
        ready = wait_for_views(admin, [table_id], timeout_s=VIEW_WAIT_S, interval_s=cfg.poll_interval_s)
        loaded.tables[table.logical] = replace(table, view_ready=bool(ready))
        if ready:
            repaired.append(table.logical)
    return repaired


def load_sample(admin: RemoteClient, seeder: Seeder, cfg: RemoteConfig, tmp_root: Path, size: str) -> LoadedSet:
    key = f"sample-{size}"
    loaded_sets = _cache(_LOADED, seeder)
    if key in loaded_sets:
        return loaded_sets[key]
    paths = _corpus.sample_tables(tmp_root, size, fmt=SAMPLE_FORMAT)
    tag = run_tag(cfg)
    files = {stem: (f"{tag}_{size}_{stem}.{SAMPLE_FORMAT}", path) for stem, path in paths.items()}
    return load_tables(admin, seeder, cfg, key, files)


def tabular_entries() -> list[dict]:
    return _corpus.entries("tabular")


def tabular_logical(entry: dict) -> str:
    return Path(entry["path"]).name


def load_tabular(admin: RemoteClient, seeder: Seeder, cfg: RemoteConfig) -> LoadedSet:
    tag = run_tag(cfg)
    files = {
        tabular_logical(e): (f"{tag}_{Path(e['path']).name}", _corpus.corpus_path(e["path"])) for e in tabular_entries()
    }
    return load_tables(admin, seeder, cfg, "tabular", files)


def granted_package(admin: RemoteClient, seeder: Seeder, cfg: RemoteConfig, table_ids: list[str]) -> str:
    packages = _cache(_PACKAGES, seeder)
    state = packages.get("granted")
    if state is None:
        response = admin.post(
            "/api/admin/data-packages",
            json={
                "name": f"{cfg.prefix}corpus-tables",
                "slug": f"{cfg.slug_prefix}corpus-tables",
                "description": "RC corpus content test package, safe to delete",
                "status": "prod",
            },
        )
        if response.status_code != 201:
            raise SeedError(f"create corpus package: {brief(response)}")
        package_id = (json_or_none(response) or {})["id"]
        seeder.register_cleanup(
            f"corpus data package ({package_id})", delete_action(admin, f"/api/admin/data-packages/{package_id}")
        )
        grant = admin.post(
            "/api/admin/grants",
            json={
                "group_id": seeder.group_id(GROUP_A),
                "resource_type": PACKAGE_RESOURCE,
                "resource_id": package_id,
                "requirement": "available",
            },
        )
        if grant.status_code != 201:
            raise SeedError(f"grant corpus package: {brief(grant)}")
        grant_id = (json_or_none(grant) or {})["id"]
        seeder.register_cleanup(
            f"corpus package grant ({grant_id})", delete_action(admin, f"/api/admin/grants/{grant_id}")
        )
        analyst = seeder.client(GRANTED_PERSONA)
        subscribed = analyst.post(
            "/api/stack/subscribe", json={"resource_type": PACKAGE_RESOURCE, "resource_id": package_id}
        )
        if subscribed.status_code != 200:
            raise SeedError(f"subscribe {GRANTED_PERSONA} to corpus package: {brief(subscribed)}")
        seeder.register_cleanup(
            f"corpus package subscription of {GRANTED_PERSONA}",
            delete_action(analyst, f"/api/stack/subscription/{PACKAGE_RESOURCE}/{package_id}"),
        )
        state = {"id": package_id, "tables": set()}
        packages["granted"] = state
    for table_id in table_ids:
        if table_id in state["tables"]:
            continue
        added = admin.post(f"/api/admin/data-packages/{state['id']}/tables", json={"table_id": table_id})
        if added.status_code not in (200, 201):
            raise SeedError(f"add table to corpus package: {brief(added)}")
        state["tables"].add(table_id)
    return state["id"]


def catalog_ids(client: RemoteClient) -> set[str] | None:
    response = client.get("/api/v2/catalog")
    if response.status_code != 200:
        return None
    return {str(t.get("id")) for t in (json_or_none(response) or {}).get("tables") or [] if isinstance(t, dict)}


def wait_for_catalog(client: RemoteClient, table_ids: set[str], *, timeout_s: float, interval_s: float) -> set[str]:
    deadline = time.monotonic() + timeout_s
    while True:
        listed = catalog_ids(client) or set()
        if table_ids <= listed or time.monotonic() > deadline:
            return listed & table_ids
        time.sleep(interval_s)


def memory_list(client: RemoteClient, **params: Any) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        response = client.get("/api/memory", params={**params, "page": page, "per_page": MEMORY_LIST_PAGE})
        if response.status_code != 200:
            raise SeedError(f"list memory: {brief(response)}")
        body = json_or_none(response) or {}
        batch = [i for i in body.get("items") or [] if isinstance(i, dict)]
        items += batch
        if page >= int(body.get("total_pages") or 1) or not batch:
            return items
        page += 1
