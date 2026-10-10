from __future__ import annotations

import asyncio
import io
import json
import re
import subprocess
import sys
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


def _load_entries() -> list[dict]:
    return yaml.safe_load((CORPUS / "agnes_manifest.yaml").read_text(encoding="utf-8"))["agnes"]


ENTRIES = _load_entries()


def _of(*kinds: str) -> list[dict]:
    return [e for e in ENTRIES if e["kind"] in kinds]


def _ids(entries: list[dict]) -> list[str]:
    return [e["path"] for e in entries]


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


def _facts() -> dict:
    return yaml.safe_load((AGNES / "memory" / "facts.yaml").read_text(encoding="utf-8"))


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


def test_agent_profiles_cover_every_memory_write_mode():
    from app.api.agents_admin import _MEMORY_WRITE_MODE_VALUES

    assert {e["memory_write_mode"] for e in _of("agent_profile")} == set(_MEMORY_WRITE_MODE_VALUES)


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
