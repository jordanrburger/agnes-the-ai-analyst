from __future__ import annotations

import ast
import asyncio
import io
import json
import subprocess
import sys
import weakref
from pathlib import Path

import duckdb
import httpx
import pytest
import yaml

from tests.remote import _config, _purge
from tests.remote import _corpus_agnes_data as data

REPO = Path(__file__).resolve().parents[1]
PREFIX = "rcqa_unit_run"
MEMORY_PREFIX = "rcqa-unit-run-"
REMOTE_DIR = REPO / "tests" / "remote"
COLLECTION_CREATORS = {"create_collection": 3, "_create_collection": 0, "load_tables": 3}
CORPUS_ID = "col_unit01"
SIZES = ("xs", "s")
METRICS = data.agnes_entries("metric")
MODELS = data.agnes_entries("semantic_model")
ALL_TABLES = sorted({t for e in METRICS for t in e["tables"]} | {t for e in MODELS for t in data.semantic_tables(e)})


def _view(table: str) -> str:
    return f"collection_{CORPUS_ID}_{table[:24]}_abcd1234"


def _registry(table: str) -> str:
    return f"unit_s_{table}"[:24]


VIEWS = {t: _view(t) for t in ALL_TABLES}
NAMES = {t: _registry(t) for t in ALL_TABLES}


@pytest.fixture(scope="module")
def view_db(tmp_path_factory) -> dict[str, duckdb.DuckDBPyConnection]:
    root = tmp_path_factory.mktemp("agnes_data_sample")
    conns: dict[str, duckdb.DuckDBPyConnection] = {}
    for size in SIZES:
        out = root / size
        subprocess.run(
            [
                sys.executable,
                "scripts/generate_sample_data.py",
                "--size",
                size,
                "--seed",
                "42",
                "--format",
                "csv",
                "--output",
                str(out),
            ],
            cwd=REPO,
            check=True,
            capture_output=True,
        )
        conn = duckdb.connect()
        for table in ALL_TABLES:
            source = out / f"{table}.csv"
            conn.execute(f"CREATE TABLE {data.quote_ident(VIEWS[table])} AS SELECT * FROM read_csv_auto('{source}')")
        conns[size] = conn
    yield conns
    for conn in conns.values():
        conn.close()


def test_agnes_entries_filters_by_kind():
    kinds = {e["kind"] for e in data.agnes_entries()}
    assert {"metric", "semantic_model", "memory"} <= kinds
    assert all(e["kind"] == "metric" for e in METRICS)
    assert len(METRICS) == len({e["id"] for e in METRICS})


def test_metric_expect_reads_each_size():
    for entry in METRICS:
        for size in SIZES:
            assert data.metric_expect(entry, size) == str(entry["expect"][size])
    with pytest.raises(KeyError):
        data.metric_expect(METRICS[0], "xxl")


def test_rewrite_sql_replaces_whole_identifiers_only():
    sql = "SELECT o.orders_total FROM orders AS o JOIN order_items USING (order_id) WHERE x.orders = 1"
    out = data.rewrite_sql(sql, {"orders": "v_o", "order_items": "v_oi"})
    assert out == 'SELECT o.orders_total FROM "v_o" AS o JOIN "v_oi" USING (order_id) WHERE x.orders = 1'
    assert data.quote_ident('a"b') == '"a""b"'


def test_rewrite_sql_does_not_rewrite_inside_inserted_views():
    out = data.rewrite_sql("FROM customers, orders", {"customers": "c_orders_1", "orders": "c_customers_2"})
    assert out == 'FROM "c_orders_1", "c_customers_2"'


@pytest.mark.parametrize("entry", METRICS, ids=[e["id"] for e in METRICS])
def test_render_metric_yaml_scopes_name_and_tables(entry):
    rendered = yaml.safe_load(data.render_metric_yaml(entry, prefix=PREFIX, views=VIEWS, registry_names=NAMES))
    assert rendered["name"] == f"{PREFIX}_{entry['name']}"
    assert rendered["category"] == entry["category"]
    assert rendered["table"] == NAMES[entry["table"]]
    source = yaml.safe_load(data._corpus.corpus_path(entry["path"]).read_text(encoding="utf-8"))
    if source.get("tables"):
        assert rendered["tables"] == [NAMES[t] for t in source["tables"]]
    queries = {k: v for k, v in rendered.items() if k == "sql" or k.startswith("sql_by_")}
    assert sorted(k[4:] for k in queries if k != "sql") == sorted(entry["variants"])
    for sql in queries.values():
        assert data.referenced_tables(sql, entry["tables"]) == set()
        for table in entry["tables"]:
            assert data.quote_ident(VIEWS[table]) in sql


def test_render_metric_yaml_requires_every_table():
    entry = next(e for e in METRICS if len(e["tables"]) > 1)
    with pytest.raises(KeyError):
        data.render_metric_yaml(entry, prefix=PREFIX, views={entry["tables"][0]: "v"}, registry_names=NAMES)


def _recording_metric_repo():
    from src.repositories._orchestration_mixins import MetricYamlMixin

    class _RecordingMetricRepo(MetricYamlMixin):
        def __init__(self) -> None:
            self.rows: list[dict] = []

        def list(self, category: str | None = None) -> list[dict]:
            return []

        def create(self, **kwargs) -> dict:
            self.rows.append(kwargs)
            return kwargs

        def delete(self, metric_id: str) -> None:
            raise AssertionError(f"an upload import must not delete {metric_id}")

    return _RecordingMetricRepo()


@pytest.mark.parametrize("entry", METRICS, ids=[e["id"] for e in METRICS])
def test_rendered_metric_imports_through_server_parser(monkeypatch, entry):
    from fastapi import UploadFile

    import app.api.metrics as metrics_api

    repo = _recording_metric_repo()
    monkeypatch.setattr(metrics_api, "metric_repo", lambda: repo)
    payload = data.render_metric_yaml(entry, prefix=PREFIX, views=VIEWS, registry_names=NAMES)
    upload = UploadFile(file=io.BytesIO(payload), filename="metric.yml")
    result = asyncio.run(
        metrics_api.import_metrics(
            file=[upload],
            mode="upload",
            dry_run=False,
            prune=False,
            source_ref=None,
            user={"id": "u"},
            conn=None,
        )
    )
    assert result["status"] == "imported"
    assert result["count"] == 1
    assert result["unreadable"] == []
    assert result["skipped"] == []
    row = repo.rows[0]
    assert row["id"] == data.metric_id(entry, PREFIX)
    assert row["table_name"] == NAMES[entry["table"]]
    assert row["source"] == "web_upload"
    metrics_api.MetricCreate(**{k: v for k, v in row.items() if k not in ("source", "source_ref")})


@pytest.mark.parametrize("entry", METRICS, ids=[e["id"] for e in METRICS])
def test_rendered_metric_sql_matches_expectation(entry, view_db):
    rendered = yaml.safe_load(data.render_metric_yaml(entry, prefix=PREFIX, views=VIEWS, registry_names=NAMES))
    for size in SIZES:
        value = view_db[size].execute(rendered["sql"]).fetchone()[0]
        assert data.same_value(value, data.metric_expect(entry, size)), size
        for key in rendered:
            if key.startswith("sql_by_"):
                assert view_db[size].execute(rendered[key]).fetchall(), key


def test_same_value_compares_numbers_and_text():
    assert data.same_value(1034.62, "1034.62")
    assert data.same_value("1034.6200", "1034.62")
    assert data.same_value(4, "4.0")
    assert data.same_value("2025-10-01", "2025-10-01")
    assert not data.same_value(0.0496, "0.0495")
    assert data.same_value(True, "true")


def _ids_for(entry: dict) -> tuple[dict[str, str], dict[str, str]]:
    tables = data.semantic_tables(entry)
    return {t: VIEWS[t] for t in tables}, {t: CORPUS_ID for t in tables}


@pytest.mark.parametrize("entry", MODELS, ids=[e["slug"] for e in MODELS])
def test_render_semantic_document_rebinds_and_validates(entry):
    table_ids, corpus_ids = _ids_for(entry)
    text = data.render_semantic_document(entry, prefix=PREFIX, table_ids=table_ids, corpus_ids=corpus_ids)
    assert "kestrel." not in text
    model = yaml.safe_load(text)["semantic_model"][0]
    assert model["name"] == data.semantic_slug(entry, PREFIX)
    assert [d["source"] for d in model["datasets"]] == [VIEWS[d["table"]] for d in entry["datasets"]]
    bindings = []
    for metric in model["metrics"]:
        for ext in metric.get("custom_extensions") or []:
            if ext.get("vendor_name") == "AGNES":
                bindings.append(json.loads(ext["data"])["dataset"])
    expected = [f"{CORPUS_ID}.{VIEWS[m['table']]}" for m in entry["metrics"]]
    assert bindings == expected
    fields = data.semantic_fields(text)
    assert sum(len(v) for v in fields.values()) == entry["counts"]["columns"]


def test_render_semantic_document_refuses_foreign_binding():
    entry = MODELS[0]
    with pytest.raises(ValueError):
        data._logical_table("warehouse.orders", data._placeholder_prefix(entry))


@pytest.mark.parametrize("entry", MODELS, ids=[e["slug"] for e in MODELS])
def test_rendered_semantic_document_projects_against_collection_rows(entry, e2e_env):
    from src.repositories import glossary_repo, metric_repo, table_registry_repo
    from src.semantic.document_validation import validate_document
    from src.semantic.projection import project_document, projected_metric_id

    table_ids, corpus_ids = _ids_for(entry)
    registry = table_registry_repo()
    for table, table_id in table_ids.items():
        registry.register(
            id=table_id,
            name=NAMES[table],
            source_type="collection",
            bucket=corpus_ids[table],
            source_table=table_id,
            query_mode="local",
        )
    text = data.render_semantic_document(entry, prefix=PREFIX, table_ids=table_ids, corpus_ids=corpus_ids)
    parsed = validate_document(text).parsed
    report = project_document(parsed, source="manual", source_ref=None)
    assert report.skipped == []
    assert report.metrics_written == entry["counts"]["metrics"]
    assert report.glossary_written == entry["counts"]["glossary"]
    assert report.columns_written == entry["counts"]["columns"]
    model = parsed["semantic_model"][0]
    slug = data.semantic_slug(entry, PREFIX)
    for metric in entry["metrics"]:
        stored_id = projected_metric_id("manual", None, model, metric["name"])
        assert stored_id == data.projected_id("manual", None, slug, metric["name"])
        row = metric_repo().get(stored_id)
        assert row is not None, metric["name"]
        assert row["table_name"] == table_ids[metric["table"]]
    assert {g["term"] for g in glossary_repo().list(limit=500)} == set(entry["glossary_terms"])


def test_memory_domains_and_items_are_prefixed():
    facts = data.memory_facts()
    domains = data.memory_domains(MEMORY_PREFIX)
    assert [d["slug"] for d in domains] == [f"{MEMORY_PREFIX}{d['slug']}" for d in facts["domains"]]
    assert all(d["name"].startswith(MEMORY_PREFIX) for d in domains)
    items = data.memory_items(MEMORY_PREFIX)
    assert [i["key"] for i in items] == [i["key"] for i in facts["items"]]
    slugs = {d["slug"] for d in domains}
    for item, source in zip(items, facts["items"], strict=True):
        assert item["title"] == f"{MEMORY_PREFIX}{source['title']}"
        assert item["category"] == f"{MEMORY_PREFIX}{source['category']}"
        assert item["domain"] in slugs
        assert item["content"] == source["content"]


def test_memory_requests_match_create_model():
    from app.api.memory import CreateKnowledgeRequest

    for item in data.memory_items(MEMORY_PREFIX):
        request = CreateKnowledgeRequest(**data.memory_request(item))
        assert request.domain_slug == item["domain"]
        assert request.category == item["category"]


def test_memory_dedup_with_prefixed_categories_matches_declared_pairs():
    from services.corporate_memory.collector import _find_duplicate_in_category

    catalog: dict[str, dict] = {}
    found: dict[str, str] = {}
    for item in data.memory_items(MEMORY_PREFIX):
        hit = _find_duplicate_in_category(item["content"], item["category"], catalog)
        if hit is None:
            catalog[item["key"]] = item
        else:
            found[item["key"]] = hit
    assert found == data.memory_near_duplicates()
    entry = data._memory_entry()
    assert sorted(found) == entry["expect_duplicate_on_create"]
    assert [list(p) for p in data.memory_contradictions()] == entry["contradictions"]


def _fresh_config(monkeypatch, **env: str) -> _config.RemoteConfig:
    monkeypatch.setattr(_config, "_CONFIG", None)
    for name in (_config.ENV_VOLUME, "AGNES_RC_INGEST_TIMEOUT_S", _config.ENV_RUN_ID):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return _config.get_config()


def test_volume_comes_from_config(monkeypatch):
    assert _fresh_config(monkeypatch).volume == _config.VOLUME_STANDARD
    assert data.sample_sizes() == ("xs", "s")
    assert _fresh_config(monkeypatch, AGNES_RC_VOLUME="heavy").volume == _config.VOLUME_HEAVY
    assert data.sample_sizes() == ("xs", "s", "m")
    with pytest.raises(ValueError, match="AGNES_RC_VOLUME"):
        _fresh_config(monkeypatch, AGNES_RC_VOLUME="huge")


def test_ingest_timeout_has_one_default_and_one_reader(monkeypatch):
    default = _config.NUMERIC_DEFAULTS["AGNES_RC_INGEST_TIMEOUT_S"]
    assert _fresh_config(monkeypatch).ingest_timeout_s == default
    assert _fresh_config(monkeypatch, AGNES_RC_INGEST_TIMEOUT_S="42").ingest_timeout_s == 42.0
    readers = sorted(p.name for p in REMOTE_DIR.glob("*.py") if "AGNES_RC_INGEST_TIMEOUT_S" in p.read_text())
    assert readers == ["_config.py"]


def _suffix_template(node: ast.expr, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    return None


def _assigned(nodes: list[ast.AST], inherited: dict[str, str]) -> dict[str, str]:
    seen: dict[str, set[str | None]] = {}
    for n in (child for node in nodes for child in ast.walk(node)):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    seen.setdefault(t.id, set()).add(_suffix_template(n.value, {}))
    local = {name: values.pop() for name, values in seen.items() if len(values) == 1 and None not in values}
    return {**inherited, **local}


class _SuffixFinder(ast.NodeVisitor):
    def __init__(self, filename: str, module: dict[str, str]) -> None:
        self.filename = filename
        self.scopes = [module]
        self.found: list[tuple[str, str]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.scopes.append(_assigned(node.body, self.scopes[-1]))
        self.generic_visit(node)
        self.scopes.pop()

    def visit_Call(self, node: ast.Call) -> None:
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
        index = COLLECTION_CREATORS.get(name)
        if index is not None and len(node.args) > index:
            template = _suffix_template(node.args[index], self.scopes[-1])
            if template is not None:
                self.found.append((template, f"{self.filename}:{node.lineno}"))
        self.generic_visit(node)


def collection_suffixes() -> list[tuple[str, str]]:
    found = []
    for path in sorted(REMOTE_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        finder = _SuffixFinder(path.name, _assigned([n for n in tree.body if isinstance(n, ast.Assign)], {}))
        finder.visit(tree)
        found += finder.found
    return found


def test_collection_suffixes_are_unique_across_the_suite():
    found = collection_suffixes()
    assert ("sample-{}", "_corpus_agnes_data.py") in {(t, w.split(":")[0]) for t, w in found}
    by_template: dict[str, list[str]] = {}
    for template, where in found:
        by_template.setdefault(template, []).append(where)
    clashes = {t: w for t, w in by_template.items() if len(w) > 1}
    assert not clashes, f"two call sites create the same collection slug, the second answers 409: {clashes}"


def test_corpus_names_carry_a_prefix_the_purge_finds(monkeypatch):
    cfg = _fresh_config(monkeypatch, AGNES_RC_RUN_ID="run1")
    names = [data.metric_name(e, data.name_prefix(cfg)) for e in METRICS]
    names += [data.semantic_slug(e, data.name_prefix(cfg)) for e in MODELS]
    names += [d["slug"] for d in data.memory_domains(cfg.slug_prefix)]
    names += [i["title"] for i in data.memory_items(cfg.slug_prefix)]
    missed = [n for n in names if not _purge._prefixed(cfg.prefix, n)]
    assert not missed, f"the orphan purge would not find {missed[:3]}"


class _RecordingClient:
    def __init__(self, name: str, log: list, replies: dict[tuple[str, str], tuple[int, dict]]) -> None:
        self.name = name
        self.log = log
        self.replies = replies

    def _send(self, method: str, path: str, body: dict | None) -> httpx.Response:
        self.log.append((self.name, method, path, body))
        status, payload = self.replies.get((method, path), (200, {}))
        return httpx.Response(status, json=payload, request=httpx.Request(method, f"https://rc.test{path}"))

    def post(self, path: str, json: dict | None = None) -> httpx.Response:
        return self._send("POST", path, json)

    def delete(self, path: str) -> httpx.Response:
        return self._send("DELETE", path, None)


class _RecordingSeeder:
    def __init__(self, analyst: _RecordingClient) -> None:
        self.analyst = analyst
        self.cleanups: list = []

    def group_id(self, key: str) -> str:
        return f"group-{key}"

    def client(self, key: str) -> _RecordingClient:
        assert key == data.GRANTED_PERSONA
        return self.analyst

    def register_cleanup(self, label: str, action) -> None:
        self.cleanups.append((label, action))


def _package_setup(monkeypatch, subscribe_status: int = 200):
    monkeypatch.setattr(data, "_PACKAGES", weakref.WeakKeyDictionary())
    log: list = []
    admin = _RecordingClient(
        "admin",
        log,
        {
            ("POST", "/api/admin/data-packages"): (201, {"id": "pkg1"}),
            ("POST", "/api/admin/grants"): (201, {"id": "grant1"}),
        },
    )
    analyst = _RecordingClient(data.GRANTED_PERSONA, log, {("POST", "/api/stack/subscribe"): (subscribe_status, {})})
    cfg = type("Cfg", (), {"prefix": "rc_", "slug_prefix": "rc-"})()
    return admin, _RecordingSeeder(analyst), cfg, log


def test_granted_package_subscribes_the_granted_analyst(monkeypatch):
    admin, seeder, cfg, log = _package_setup(monkeypatch)
    assert data.granted_package(admin, seeder, cfg, ["t1"]) == "pkg1"
    subscribe = (
        data.GRANTED_PERSONA,
        "POST",
        "/api/stack/subscribe",
        {"resource_type": "data_package", "resource_id": "pkg1"},
    )
    assert subscribe in log
    assert log.index(subscribe) > next(i for i, e in enumerate(log) if e[2] == "/api/admin/grants")
    seeder.cleanups[-1][1]()
    assert log[-1] == (data.GRANTED_PERSONA, "DELETE", "/api/stack/subscription/data_package/pkg1", None)


def test_granted_package_subscribes_only_once(monkeypatch):
    admin, seeder, cfg, log = _package_setup(monkeypatch)
    data.granted_package(admin, seeder, cfg, ["t1"])
    data.granted_package(admin, seeder, cfg, ["t1", "t2"])
    assert [e for e in log if e[2] == "/api/stack/subscribe"] == [
        (data.GRANTED_PERSONA, "POST", "/api/stack/subscribe", {"resource_type": "data_package", "resource_id": "pkg1"})
    ]
    assert [e[3] for e in log if e[2] == "/api/admin/data-packages/pkg1/tables"] == [
        {"table_id": "t1"},
        {"table_id": "t2"},
    ]


def test_granted_package_fails_when_subscribe_is_refused(monkeypatch):
    admin, seeder, cfg, _ = _package_setup(monkeypatch, subscribe_status=403)
    with pytest.raises(data.SeedError, match="subscribe analyst_a"):
        data.granted_package(admin, seeder, cfg, ["t1"])


class _BareSeeder:
    pass


def _ingested(name: str, file_id: str, table_id: str) -> dict:
    return {
        "file_id": file_id,
        "filename": name,
        "processing_status": "indexed",
        "processing_detail": {"derived_table_id": table_id},
    }


def _load_setup(monkeypatch) -> list[str]:
    created: list[str] = []
    monkeypatch.setattr(data, "_LOADED", weakref.WeakKeyDictionary())

    def create_collection(admin, seeder, cfg, key, *, cleanup):
        created.append(key)
        return f"col{len(created)}"

    monkeypatch.setattr(data, "create_collection", create_collection)
    monkeypatch.setattr(
        data, "upload", lambda admin, cid, specs: httpx.Response(201, request=httpx.Request("POST", "https://rc.test"))
    )
    monkeypatch.setattr(
        data,
        "wait_for_ingest",
        lambda admin, cid, names, **kw: {n: _ingested(n, f"file-{n}", f"table-{n}") for n in names},
    )
    monkeypatch.setattr(data, "registry_by_id", lambda admin: {})
    monkeypatch.setattr(data, "wait_for_views", lambda admin, ids, **kw: set(ids))
    return created


def _cfg():
    return type("Cfg", (), {"poll_interval_s": 0.0, "ingest_timeout_s": 1.0, "view_wait_s": 1.0})()


def test_load_tables_keeps_the_file_id_of_the_listing(monkeypatch, tmp_path):
    _load_setup(monkeypatch)
    loaded = data.load_tables(None, _BareSeeder(), _cfg(), "set", {"orders": ("rc_orders.csv", tmp_path / "o.csv")})
    assert loaded.tables["orders"].file_id == "file-rc_orders.csv"
    assert loaded.tables["orders"].table_id == "table-rc_orders.csv"


def test_loaded_tables_are_cached_per_seeder(monkeypatch, tmp_path):
    created = _load_setup(monkeypatch)
    files = {"orders": ("rc_orders.csv", tmp_path / "o.csv")}
    first, second = _BareSeeder(), _BareSeeder()
    one = data.load_tables(None, first, _cfg(), "set", files)
    assert data.load_tables(None, first, _cfg(), "set", files) is one
    other = data.load_tables(None, second, _cfg(), "set", files)
    assert other is not one
    assert other.collection_id != one.collection_id
    assert created == ["set", "set"]


def test_packages_are_cached_per_seeder(monkeypatch):
    admin, seeder, cfg, log = _package_setup(monkeypatch)
    data.granted_package(admin, seeder, cfg, ["t1"])
    data.granted_package(admin, _RecordingSeeder(seeder.analyst), cfg, ["t1"])
    assert [e[2] for e in log].count("/api/admin/data-packages") == 2


def test_repair_views_reingests_by_file_id_and_follows_a_new_table_id(monkeypatch):
    table = data.LoadedTable(
        logical="orders",
        filename="rc_orders.csv",
        status="indexed",
        table_id="old-table",
        registry_name="old_name",
        bucket="old_bucket",
        detail={},
        file_id="file-1",
    )
    loaded = data.LoadedSet(key="set", collection_id="col1", tables={"orders": table})
    log: list = []
    admin = _RecordingClient("admin", log, {})
    waited: list[list[str]] = []
    monkeypatch.setattr(data, "view_answers", lambda client, table_id: False)
    monkeypatch.setattr(
        data,
        "wait_for_ingest",
        lambda client, cid, names, **kw: {n: _ingested(n, "file-1", "new-table") for n in names},
    )
    monkeypatch.setattr(data, "registry_by_id", lambda client: {"new-table": {"name": "new_name", "bucket": "b2"}})

    def wait_for_views(client, ids, **kw):
        waited.append(list(ids))
        return set(ids)

    monkeypatch.setattr(data, "wait_for_views", wait_for_views)
    assert data.repair_views(admin, _cfg(), loaded) == ["orders"]
    assert log == [("admin", "POST", "/api/collections/col1/files/file-1/reingest", None)]
    assert waited == [["new-table"]]
    repaired = loaded.tables["orders"]
    assert (repaired.table_id, repaired.registry_name, repaired.bucket, repaired.view_ready) == (
        "new-table",
        "new_name",
        "b2",
        True,
    )


BROKEN_REASON = "table_view_unavailable: the table was written but its query view did not appear; reingest the file"


def _sample_table(table: str, status: str = "indexed", detail: dict | None = None, **changes) -> data.LoadedTable:
    detail = ({"reason": BROKEN_REASON} if status != "indexed" else {}) if detail is None else detail
    fields = {"table_id": VIEWS[table], "registry_name": NAMES[table], "bucket": CORPUS_ID, **changes}
    return data.LoadedTable(logical=table, filename=f"{table}.csv", status=status, detail=detail, **fields)


def _sample_set(broken: tuple[str, ...] = ()) -> data.LoadedSet:
    tables = {t: _sample_table(t, "needs_review" if t in broken else "indexed") for t in ALL_TABLES}
    return data.LoadedSet(key="sample-s", collection_id="col1", tables=tables)


def test_missing_tables_names_each_unloaded_table_with_its_reason():
    loaded = data.LoadedSet(
        key="set",
        collection_id="col1",
        tables={
            "orders": _sample_table("orders"),
            "support_tickets": _sample_table("support_tickets", "needs_review"),
            "customers": _sample_table("customers", table_id=None),
            "products": _sample_table("products", registry_name=None),
            "campaigns": _sample_table("campaigns", "rejected", {}, table_id=None),
        },
    )
    assert data.missing_tables(loaded, ["orders"]) == []
    assert data.missing_tables(loaded, ["support_tickets", "orders", "support_tickets", "customers", "web_leads"]) == [
        "customers (no derived table)",
        f"support_tickets (needs_review: {BROKEN_REASON})",
        "web_leads (not in the loaded set)",
    ]
    assert data.missing_tables(loaded, ["products", "campaigns"]) == [
        "campaigns (rejected: no reason given)",
        "products (no registry row)",
    ]


def test_first_loaded_model_prefers_the_named_model_and_falls_back():
    support = "northwind_support"
    assert data.first_loaded_model(MODELS, _sample_set(), support)["slug"] == support
    fallback = data.first_loaded_model(MODELS, _sample_set(broken=("support_tickets",)), support)
    assert fallback["slug"] != support
    assert "support_tickets" not in data.semantic_tables(fallback)
    assert data.first_loaded_model(MODELS, _sample_set(broken=tuple(ALL_TABLES)), support) is None


def test_sample_fixtures_keep_the_loaded_tables_when_one_is_broken(monkeypatch):
    from tests.remote import test_content_metrics as metrics
    from tests.remote import test_content_semantic as semantic

    loaded = _sample_set(broken=("support_tickets",))
    monkeypatch.setattr(data, "load_sample", lambda *args: loaded)
    monkeypatch.setattr(data, "repair_views", lambda *args: [])
    factory = type("Factory", (), {"mktemp": lambda self, name: Path(name)})()
    assert metrics.sample_s.__wrapped__(None, None, None, None, factory) is loaded
    assert semantic.sample_s.__wrapped__(None, None, None, None, factory) is loaded


def test_semantic_models_over_a_broken_table_are_not_created(monkeypatch):
    from tests.remote import test_content_semantic as semantic

    log: list = []
    admin = _RecordingClient("admin", log, {("POST", "/api/admin/semantic-models"): (201, {})})
    seeder = _RecordingSeeder(admin)
    cfg = type("Cfg", (), {"prefix": "rcqa-unit-run-"})()
    created = semantic.manual_models.__wrapped__(admin, seeder, cfg, _sample_set(broken=("support_tickets",)))
    broken = {e["slug"] for e in MODELS if "support_tickets" in data.semantic_tables(e)}
    assert broken
    for slug, item in created.items():
        if slug in broken:
            assert item.status == 0
            assert f"support_tickets (needs_review: {BROKEN_REASON})" in item.brief
        else:
            assert item.status == 201, item.brief
    assert len([e for e in log if e[2] == "/api/admin/semantic-models"]) == len(MODELS) - len(broken)


class _MetricsClient:
    def __init__(self, rows: dict[str, dict]) -> None:
        self.rows = rows

    def get(self, path: str, params: dict | None = None) -> httpx.Response:
        request = httpx.Request("GET", f"https://rc.test{path}")
        if path == "/api/metrics":
            return httpx.Response(200, json={"metrics": [{"id": i} for i in self.rows]}, request=request)
        metric_id = path.removeprefix("/api/metrics/")
        if metric_id in self.rows:
            return httpx.Response(200, json=self.rows[metric_id], request=request)
        return httpx.Response(404, json={}, request=request)


@pytest.mark.parametrize("entry", MODELS, ids=[e["slug"] for e in MODELS])
def test_projected_metrics_are_expected_on_the_collection_view(entry):
    from tests.remote import test_content_semantic as semantic

    slug = data.semantic_slug(entry, PREFIX)
    rows = {
        data.projected_id(data.MANUAL_SOURCE, None, slug, m["name"]): {"table_name": VIEWS[m["table"]]}
        for m in entry["metrics"]
    }
    item = semantic.Created(entry, slug, "", 201, "", {})
    semantic.test_model_projects_metrics(entry["slug"], {entry["slug"]: item}, _MetricsClient(rows), _sample_set())
