from __future__ import annotations

import importlib.util
import json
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

    estimate = json.loads(capsys.readouterr().out)
    assert code == 0
    assert (estimate["requested"], estimate["comparable"], estimate["billed_models"]) == (20, 0, ["claude-haiku-5-5"])
    assert estimate["recorded_calls_30d"] == 1


def test_unsupported_purpose_is_refused(capsys):
    code = _load_script().main(["--purpose", "auto_title", "--model", "claude-haiku-5-5", "--dry-run"])

    assert code != 0
    assert "session_facets" in capsys.readouterr().err
