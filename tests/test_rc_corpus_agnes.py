from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import duckdb
import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "tests" / "remote" / "corpus"
AGNES = CORPUS / "agnes"
TABLES = (
    "customers",
    "products",
    "campaigns",
    "web_sessions",
    "web_leads",
    "orders",
    "order_items",
    "payments",
    "support_tickets",
)
SIZES = ("xs", "s")
TOKEN_RE = re.compile(r"AGNX-\d{4}")
PLACEHOLDER_RE = re.compile(r"^\{(data_package|collection|memory_domain):[a-z0-9-]+\}$")
MAX_COMMITTED_BYTES = 1024 * 1024


def _load_entries() -> list[dict]:
    return yaml.safe_load((CORPUS / "agnes_manifest.yaml").read_text(encoding="utf-8"))["agnes"]


ENTRIES = _load_entries()


def _of(*kinds: str) -> list[dict]:
    return [e for e in ENTRIES if e["kind"] in kinds]


def _ids(entries: list[dict]) -> list[str]:
    return [e["path"] for e in entries]


def _flat(text: str) -> str:
    return " ".join(text.split())


@pytest.fixture(scope="module")
def sample_db(tmp_path_factory) -> dict[str, duckdb.DuckDBPyConnection]:
    root = tmp_path_factory.mktemp("agnes_sample")
    conns: dict[str, duckdb.DuckDBPyConnection] = {}
    for size in (*SIZES, "empty"):
        source = "xs" if size == "empty" else size
        out = root / source
        if not out.exists():
            subprocess.run(
                [
                    sys.executable,
                    "scripts/generate_sample_data.py",
                    "--size",
                    source,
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
        limit = " LIMIT 0" if size == "empty" else ""
        for table in TABLES:
            conn.execute(f"CREATE TABLE {table} AS SELECT * FROM read_csv_auto('{out / (table + '.csv')}'){limit}")
        conns[size] = conn
    yield conns
    for conn in conns.values():
        conn.close()


def test_manifest_lists_every_agnes_file_exactly_once():
    listed = [e["path"] for e in ENTRIES]
    on_disk = sorted(str(f.relative_to(CORPUS)) for f in AGNES.rglob("*") if f.is_file())
    assert len(listed) == len(set(listed)), "duplicate manifest paths"
    assert sorted(listed) == on_disk


@pytest.mark.parametrize("entry", ENTRIES, ids=_ids(ENTRIES))
def test_manifest_hash_size_and_planted_tokens(entry):
    path = CORPUS / entry["path"]
    data = path.read_bytes()
    assert len(data) == entry["bytes"]
    assert hashlib.sha256(data).hexdigest() == entry["sha256"]
    assert len(data) <= MAX_COMMITTED_BYTES
    text = None
    if path.suffix == ".pdf":
        from pypdf import PdfReader

        text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
    elif entry.get("bundle_files"):
        root = CORPUS / entry["bundle_root"]
        text = "\n".join((root / rel).read_text(encoding="utf-8") for rel in entry["bundle_files"])
    elif path.suffix != ".png":
        text = data.decode("utf-8")
    for item in entry.get("planted") or []:
        if item.get("visual"):
            continue
        assert item["token"] in text, item["token"]
        assert _flat(item["text"]) in _flat(text), item["text"]


def test_corpus_total_stays_small():
    assert sum(e["bytes"] for e in ENTRIES) < 2 * 1024 * 1024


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


def _import_via_server(monkeypatch, path: Path) -> list[dict]:
    from fastapi import UploadFile

    import app.api.metrics as metrics_api

    repo = _recording_metric_repo()
    monkeypatch.setattr(metrics_api, "metric_repo", lambda: repo)
    upload = UploadFile(file=io.BytesIO(path.read_bytes()), filename=path.name)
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
    assert result["count"] == len(repo.rows)
    assert result["unreadable"] == []
    assert result["skipped"] == []
    return repo.rows


@pytest.mark.parametrize("entry", _of("metric"), ids=_ids(_of("metric")))
def test_metric_imports_through_server_parser(monkeypatch, entry):
    from app.api.metrics import MetricCreate

    rows = _import_via_server(monkeypatch, CORPUS / entry["path"])
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == entry["id"]
    assert row["category"] == entry["category"]
    assert row["table_name"] == entry["table"]
    assert row["source"] == "web_upload"
    assert sorted(row["sql_variants"] or {}) == sorted(entry["variants"])
    MetricCreate(**{k: v for k, v in row.items() if k not in ("source", "source_ref")})


@pytest.mark.parametrize("entry", _of("metric"), ids=_ids(_of("metric")))
def test_metric_sql_runs_and_matches_expectation(entry, sample_db):
    metric = yaml.safe_load((CORPUS / entry["path"]).read_text(encoding="utf-8"))
    queries = [metric["sql"]] + [v for k, v in metric.items() if k.startswith("sql_by_")]
    referenced = {t for t in TABLES if re.search(rf"(?<![\w.]){t}(?![\w])", " ".join(queries))}
    assert referenced == set(entry["tables"])
    for sql in queries:
        sample_db["empty"].execute(sql).fetchall()
    for size in SIZES:
        value = sample_db[size].execute(metric["sql"]).fetchone()[0]
        assert str(value) == entry["expect"][size], size
        for name, sql in ((k, v) for k, v in metric.items() if k.startswith("sql_by_")):
            rows = sample_db[size].execute(sql).fetchall()
            assert rows, f"{name} returns no rows on sample {size}"
            assert all(row[0] is not None for row in rows), f"{name} has a NULL group on sample {size}"


def test_metric_categories_and_count():
    metrics = _of("metric")
    assert 12 <= len(metrics) <= 15
    assert {m["category"] for m in metrics} == {"revenue", "conversion", "retention", "support"}
    assert len({m["id"] for m in metrics}) == len(metrics)


@pytest.mark.parametrize("entry", _of("semantic_model"), ids=_ids(_of("semantic_model")))
def test_semantic_model_validates(entry):
    from src.semantic.document_validation import validate_document

    result = validate_document((CORPUS / entry["path"]).read_text(encoding="utf-8"))
    assert result.ok, result.errors
    model = result.parsed["semantic_model"][0]
    assert model["name"] == entry["slug"]
    assert [d["source"] for d in model["datasets"]] == [
        entry["binding_placeholder"].format(table=d["table"]) for d in entry["datasets"]
    ]


@pytest.mark.parametrize("entry", _of("semantic_model"), ids=_ids(_of("semantic_model")))
def test_semantic_model_projects(entry, e2e_env, sample_db):
    from src.repositories import glossary_repo, metric_repo, table_registry_repo
    from src.semantic.document_validation import validate_document
    from src.semantic.projection import project_document, projected_metric_id

    parsed = validate_document((CORPUS / entry["path"]).read_text(encoding="utf-8")).parsed
    registry = table_registry_repo()
    for dataset in entry["datasets"]:
        registry.register(
            id=dataset["table"],
            name=dataset["table"],
            source_type="collection",
            bucket="kestrel",
            source_table=dataset["table"],
            query_mode="local",
        )
    report = project_document(parsed, source="manual", source_ref=None)
    assert report.skipped == []
    assert report.warehouse_only == []
    assert report.metrics_written == entry["counts"]["metrics"]
    assert report.glossary_written == entry["counts"]["glossary"]
    assert report.columns_written == entry["counts"]["columns"]
    model = parsed["semantic_model"][0]
    for metric in entry["metrics"]:
        row = metric_repo().get(projected_metric_id("manual", None, model, metric["name"]))
        assert row is not None, metric["name"]
        assert row["table_name"] == metric["table"]
        for size in SIZES:
            assert str(sample_db[size].execute(row["sql"]).fetchone()[0]) == metric["expect"][size], metric["name"]
    assert {g["term"] for g in glossary_repo().list(limit=500)} == set(entry["glossary_terms"])
    for item in entry["planted"]:
        assert item["token"] in glossary_repo().find_by_term(item["term"])["definition"]


def test_semantic_glossary_totals():
    models = _of("semantic_model")
    assert 2 <= len(models) <= 3
    assert max(m["counts"]["glossary"] for m in models) >= 15


def _facts() -> dict:
    return yaml.safe_load((AGNES / "memory" / "facts.yaml").read_text(encoding="utf-8"))


def test_memory_items_match_create_request():
    from app.api.memory import CreateKnowledgeRequest

    facts = _facts()
    domains = {d["slug"] for d in facts["domains"]}
    keys = [i["key"] for i in facts["items"]]
    assert len(keys) == len(set(keys))
    assert 35 <= len(keys) <= 45
    for item in facts["items"]:
        assert item["domain"] in domains
        payload = {k: item[k] for k in ("title", "content", "category", "tags", "domain", "entities")}
        request = CreateKnowledgeRequest(**payload)
        assert request.domain_slug == item["domain"]
        assert len(TOKEN_RE.findall(item["content"])) == 1


def test_memory_dedup_matches_declared_pairs():
    from services.corporate_memory.collector import _find_duplicate_in_category

    facts = _facts()
    declared = {p["duplicate"]: p["original"] for p in facts["near_duplicates"]}
    catalog: dict[str, dict] = {}
    found: dict[str, str] = {}
    for item in facts["items"]:
        hit = _find_duplicate_in_category(item["content"], item["category"], catalog)
        if hit is not None:
            found[item["key"]] = hit
        else:
            catalog[item["key"]] = item
    assert found == declared
    entry = _of("memory")[0]
    assert entry["expect_duplicate_on_create"] == sorted(declared)


def test_memory_contradictions_are_not_duplicates():
    from services.corporate_memory.collector import _is_duplicate_content, _normalize_dedup_text

    facts = _facts()
    by_key = {i["key"]: i for i in facts["items"]}
    assert len(facts["contradictions"]) >= 3
    for pair in facts["contradictions"]:
        a, b = by_key[pair["a"]], by_key[pair["b"]]
        assert a["category"] == b["category"]
        assert a["domain"] == b["domain"]
        assert not _is_duplicate_content(_normalize_dedup_text(a["content"]), _normalize_dedup_text(b["content"]))


@pytest.mark.parametrize("entry", _of("agent_profile"), ids=_ids(_of("agent_profile")))
def test_agent_profile_matches_request_models(entry):
    from app.api.agents_admin import (
        _MEMORY_WRITE_MODE_VALUES,
        _SLUG_RE,
        CreateAgentRequest,
        UpdateAgentRequest,
    )

    profile = json.loads((CORPUS / entry["path"]).read_text(encoding="utf-8"))
    create = profile["create"]
    assert set(create) <= set(CreateAgentRequest.model_fields)
    CreateAgentRequest(**create)
    assert set(profile["update"]) <= set(UpdateAgentRequest.model_fields)
    UpdateAgentRequest(**profile["update"])
    assert _SLUG_RE.match(create["slug"])
    assert profile["update"]["memory_write_mode"] in _MEMORY_WRITE_MODE_VALUES
    assert create["knowledge"] and all(PLACEHOLDER_RE.match(k) for k in create["knowledge"])
    for item in profile["planted"]:
        assert item["token"] in create["system_prompt"]


def test_agent_profiles_cover_every_memory_write_mode():
    from app.api.agents_admin import _MEMORY_WRITE_MODE_VALUES

    assert {e["memory_write_mode"] for e in _of("agent_profile")} == set(_MEMORY_WRITE_MODE_VALUES)


STORE_KINDS = ("store_skill", "store_agent", "store_plugin")


@pytest.mark.parametrize("entry", _of(*STORE_KINDS), ids=_ids(_of(*STORE_KINDS)))
def test_store_bundle_passes_upload_validation(entry, tmp_path):
    from app.api.store import (
        _NAME_RE,
        _bake_plugin_tree,
        _safe_zip_extract,
        _validate_and_extract_metadata,
    )
    from src.store_guardrails.runner import run_inline_checks

    root = CORPUS / entry["bundle_root"]
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in entry["bundle_files"]:
            zf.write(root / rel, rel)
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    with zipfile.ZipFile(bundle) as zf:
        _safe_zip_extract(zf, extracted)
    meta = _validate_and_extract_metadata(entry["entity_type"], extracted)
    assert meta == {"name": entry["name"], "description": entry["description"]}
    assert _NAME_RE.match(meta["name"])
    plugin_dir = tmp_path / "plugin"
    _bake_plugin_tree(
        type_=entry["entity_type"],
        extracted_root=extracted,
        plugin_dir=plugin_dir,
        final_name=meta["name"],
        suffixed=f"{meta['name']}-rc1",
        description=meta["description"],
    )
    result = run_inline_checks(plugin_dir, type_=entry["entity_type"], description=meta["description"])
    assert result.passed, result.to_response_dict()


def test_store_assets_pass_asset_validation():
    from PIL import Image

    from src.marketplace_asset_validation import validate_doc_file, validate_image_file

    cover = AGNES / "store" / "assets" / "cover.png"
    assert validate_image_file(cover.name, cover.read_bytes()[:16]).ok
    assert cover.stat().st_size <= 200 * 1024
    with Image.open(cover) as img:
        img.verify()
    for name in ("guide.pdf", "guide.md"):
        doc = AGNES / "store" / "assets" / name
        assert validate_doc_file(doc.name, doc.read_bytes()[:8]).ok, name


@pytest.mark.parametrize("entry", _of("session"), ids=_ids(_of("session")))
def test_session_parses_with_repo_readers(entry):
    from app.api.upload import _FILENAME_RE
    from services.session_pipeline.lib import conversation_turns, parse_jsonl, parse_jsonl_text
    from services.session_processors.facets import record_from_turns
    from services.session_processors.usage_lib import compute_summary, iter_events
    from src.session_analysis.deterministic import compute_deterministic

    path = CORPUS / entry["path"]
    assert _FILENAME_RE.match(path.name)
    turns = parse_jsonl(path)
    assert turns == parse_jsonl_text(path.read_text(encoding="utf-8"))
    assert all(isinstance(json.loads(line), dict) for line in path.read_text(encoding="utf-8").splitlines())
    record = record_from_turns(turns, path.stem)
    summary = compute_summary(turns, [e.__dict__ for e in iter_events(turns)])
    expect = entry["expect"]
    assert summary["session_id"] == entry["session_id"]
    assert len(turns) == expect["records"]
    assert len(conversation_turns(turns)) == expect["conversation_turns"]
    assert record.turn_count == expect["user_turns"]
    assert record.message_count == expect["messages"]
    assert record.tool_call_count == expect["tool_calls"]
    assert sorted(set(record.tool_names)) == expect["tool_names"]
    assert record.tool_error_count == expect["tool_errors"]
    assert record.primary_model == expect["primary_model"]
    for key in (
        "user_messages",
        "assistant_messages",
        "skill_invocations",
        "subagent_dispatches",
        "mcp_calls",
        "slash_commands",
        "input_tokens",
        "output_tokens",
    ):
        assert summary[key] == expect[key], key
    facets = compute_deterministic(record)
    assert facets.last_message_role == "assistant"
    assert facets.tool_error_count == expect["tool_errors"]


def test_sessions_cover_tools_errors_and_commands():
    sessions = [e["expect"] for e in _of("session")]
    assert len(sessions) == 3
    assert sum(s["tool_errors"] for s in sessions) >= 1
    assert sum(s["slash_commands"] for s in sessions) >= 1
    assert sum(s["mcp_calls"] for s in sessions) >= 1
    assert sum(s["subagent_dispatches"] for s in sessions) >= 1
    assert sum(s["skill_invocations"] for s in sessions) >= 1


def test_local_md_is_plain_markdown():
    from app.api.upload import LocalMdRequest

    content = (AGNES / "sessions" / "CLAUDE.local.md").read_text(encoding="utf-8")
    assert LocalMdRequest(content=content).content.startswith("# ")
    assert len(TOKEN_RE.findall(content)) >= 3


@pytest.mark.parametrize("entry", _of("design_system"), ids=_ids(_of("design_system")))
def test_design_system_bundle_validates(entry):
    from app.api.design_systems import BundleSubmit, DesignSystemCreate
    from app.instance_config import artifacts_limits
    from src.artifacts.designs import DesignLimits, validate_bundle

    doc = json.loads((CORPUS / entry["path"]).read_text(encoding="utf-8"))
    DesignSystemCreate(slug=doc["slug"], name=doc["name"], description=doc["description"])
    BundleSubmit(bundle=doc["bundle"])
    limits = DesignLimits.from_config(artifacts_limits()["design_systems"])
    normalized, warnings = validate_bundle(doc["bundle"], limits=limits)
    assert warnings == []
    assert [c["name"] for c in normalized["components"]] == entry["components"]
    assert [f["href"] for f in normalized["fonts"]] == entry["fonts"]


@pytest.mark.parametrize("entry", _of("artifact"), ids=_ids(_of("artifact")))
def test_artifact_page_is_self_contained(entry):
    from app.api.artifacts import ArtifactCreate

    text = (CORPUS / entry["path"]).read_text(encoding="utf-8")
    field = "html" if entry["format"] == "html" else "markdown"
    content = ArtifactCreate(title=entry["title"], **{field: text}).content()
    assert content[field] == text
    hosts = set(re.findall(r"(?:https?:)?//([A-Za-z0-9.-]+\.[A-Za-z]{2,})", text))
    assert hosts <= {"fonts.googleapis.com"}, hosts
    assert "<script" not in text.lower()
    assert entry["planted"]


def test_issue_files_fit_issue_limits():
    from PIL import Image

    from app.api.issues import _MAX_SCREENSHOT_BYTES, _PNG_MAGIC

    shot = (AGNES / "issues" / "screenshot.png").read_bytes()
    assert shot.startswith(_PNG_MAGIC)
    assert len(shot) <= _MAX_SCREENSHOT_BYTES
    with Image.open(io.BytesIO(shot)) as img:
        img.verify()
    attachment = (AGNES / "issues" / "attachment.txt").read_bytes()
    assert 0 < len(attachment) <= 3_500_000
    assert TOKEN_RE.search(attachment.decode("utf-8"))


def test_planted_tokens_are_unique_per_fact():
    owners: dict[str, set[str]] = {}
    for entry in ENTRIES:
        for item in entry.get("planted") or []:
            owners.setdefault(item["token"], set()).add(entry.get("bundle_root") or entry["path"])
    shared = {t: o for t, o in owners.items() if len(o) > 1}
    assert set(shared) <= {"AGNX-7302"}, shared
