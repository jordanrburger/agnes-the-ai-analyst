from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "dev" / "route_shadow_compare.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("route_shadow_compare", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dry_run_prints_the_estimate_and_never_builds_an_extractor(seeded_app_both, capsys):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("llm_calls is Postgres-only")
    from src.repositories import llm_calls_repo

    usage = {"input_tokens": 10_000, "output_tokens": 500, "cache_read_tokens": 0, "cache_creation_tokens": 0}
    record = build_record(
        kind="generation",
        context=LlmCallContext(workload="session_analysis", purpose="session_facets"),
        provider="anthropic",
        upstream="anthropic",
        model_requested="claude-sonnet-5",
        model_response="claude-sonnet-5",
        usage=usage,
        latency_ms=5,
        status="ok",
    )
    llm_calls_repo().insert_batch([record.to_row()])
    script = _load_script()

    with patch("connectors.llm.create_routed_extractor", side_effect=AssertionError("built an extractor")):
        code = script.main(
            ["--purpose", "session_facets", "--model", "claude-haiku-5-5", "--sample", "20", "--dry-run"]
        )

    out = capsys.readouterr().out
    assert code == 0
    assert "sample size: 20" in out
    assert "estimated cost for 0 comparable conversations (0 probes skipped)" in out


def test_unsupported_purpose_is_refused(capsys):
    code = _load_script().main(["--purpose", "auto_title", "--model", "claude-haiku-5-5", "--dry-run"])

    assert code != 0
    assert "session_facets" in capsys.readouterr().err


def _stub_session_facets_cost(monkeypatch):
    group = {
        "key": "session_facets",
        "calls": 4,
        "input_tokens": 200_000,
        "output_tokens": 20_000,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }

    class _Repo:
        def cost_summary(self, **_kwargs):
            return [group]

    monkeypatch.setattr("src.repositories.llm_calls_repo", lambda: _Repo())


def test_estimate_prices_retries_and_skips_probes(monkeypatch):
    _stub_session_facets_cost(monkeypatch)

    result = _load_script().estimate_cost("claude-haiku-5-5", 5, comparable=3)

    assert result["per_call_usd"] == pytest.approx(50_000 * 0.10 / 1e6 + 5_000 * 0.50 / 1e6)
    assert result["total_usd"] == pytest.approx(result["per_call_usd"] * 3)
    assert result["comparable"] == 3


def test_dry_run_counts_only_comparable_conversations(monkeypatch, capsys):
    _stub_session_facets_cost(monkeypatch)
    script = _load_script()
    rows = [{"thread_id": f"t{i}", "is_probe": i < 2} for i in range(5)]
    monkeypatch.setattr(script, "_stored_rows", lambda sample: rows)

    code = script.main(["--purpose", "session_facets", "--model", "claude-haiku-5-5", "--sample", "5", "--dry-run"])

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert "estimated cost for 3 comparable conversations (2 probes skipped)" in lines
