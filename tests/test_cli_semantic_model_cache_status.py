"""CLI tests for `agnes semantic-model cache-status` — real TTL enforcement
over the local semantic-layer cache `agnes pull` writes (replaces the
"agent computes the arithmetic itself" prompt instruction with a
deterministic command)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from cli.main import app
from src.semantic.cache_render import render_semantic_cache

runner = CliRunner()


def _write_cache(workspace, slug, *, content_hash, generated_at, ttl_seconds):
    row = {
        "slug": slug,
        "name": slug,
        "content_hash": content_hash,
        "document_json": {"semantic_model": [{"name": slug, "datasets": [], "metrics": []}]},
    }
    files = render_semantic_cache([row], generated_at=generated_at, ttl_seconds=ttl_seconds)
    for relpath, content in files.items():
        path = workspace / "semantic" / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    return r


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "_agnes_cfg"))
    (tmp_path / "_agnes_cfg").mkdir()
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
    yield tmp_path


class TestCacheStatus:
    def test_fresh_cache_exits_zero(self, tmp_path):
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2026-08-26T12:00:00Z", ttl_seconds=999999999)
        with patch("cli.commands.semantic_model.api_get") as m:
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail"])
        assert result.exit_code == 0
        assert "fresh" in result.output
        m.assert_not_called()

    def test_stale_but_hash_matches_exits_zero(self, tmp_path):
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2020-01-01T00:00:00Z", ttl_seconds=1)
        with patch(
            "cli.commands.semantic_model.api_get",
            return_value=_resp(200, {"results": [], "unknown_types": [], "model_hashes": {"retail": "h1"}}),
        ):
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail"])
        assert result.exit_code == 0
        assert "unchanged" in result.output

    def test_stale_and_hash_differs_exits_one(self, tmp_path):
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2020-01-01T00:00:00Z", ttl_seconds=1)
        with patch(
            "cli.commands.semantic_model.api_get",
            return_value=_resp(200, {"results": [], "unknown_types": [], "model_hashes": {"retail": "h2"}}),
        ):
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail"])
        assert result.exit_code == 1
        assert "agnes pull" in result.output

    def test_stale_and_slug_missing_from_model_hashes_exits_one(self, tmp_path):
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2020-01-01T00:00:00Z", ttl_seconds=1)
        with patch(
            "cli.commands.semantic_model.api_get",
            return_value=_resp(200, {"results": [], "unknown_types": [], "model_hashes": {}}),
        ):
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail"])
        assert result.exit_code == 1
        assert "agnes pull" in result.output

    def test_verification_outage_reports_failed_not_changed(self, tmp_path):
        """Devin review (PR #2519): a non-200 from the live round trip must
        not be reported as "stale AND changed" — that claims a hash
        comparison that never happened. It should be its own status, exit
        non-zero (there IS a real problem — verification could not run), but
        the human/JSON output must be honest that nothing was compared."""
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2020-01-01T00:00:00Z", ttl_seconds=1)
        with patch("cli.commands.semantic_model.api_get", return_value=_resp(503)):
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail", "--json"])
        assert result.exit_code == 1
        payload = json.loads(result.stdout)
        assert payload[0]["status"] == "verification_failed"
        assert payload[0]["checked"] == "local+server"
        assert "503" in payload[0]["error"]

    def test_verification_network_exception_reports_failed_not_a_crash(self, tmp_path):
        """Devin review (PR #2519): `api_get` raises `AgnesTransportError` for
        a connection/DNS/timeout failure rather than returning a response
        (`cli/client.py`) — a network outage must land as a
        `verification_failed` entry, same as an HTTP error, not escape as an
        uncaught exception that gives `--json` callers no array at all."""
        from cli.client import AgnesTransportError

        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2020-01-01T00:00:00Z", ttl_seconds=1)
        with patch(
            "cli.commands.semantic_model.api_get",
            side_effect=AgnesTransportError("connection refused"),
        ):
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail", "--json"])
        assert result.exit_code == 1
        payload = json.loads(result.stdout)
        assert payload[0]["status"] == "verification_failed"
        assert "connection refused" in payload[0]["error"]

    def test_no_args_on_empty_workspace_reports_not_a_silent_success(self, tmp_path):
        """Devin review (PR #2519): scanning a workspace with no `semantic/`
        directory at all (no slugs passed, nothing to discover) must say so —
        not exit 0 with zero output, which reads as a hang or a silent skip
        rather than a "nothing here" verdict (command-ux "not found"
        contract)."""
        with patch("cli.commands.semantic_model.api_get") as m:
            result = runner.invoke(app, ["semantic-model", "cache-status"])
        assert result.exit_code == 0
        assert "run `agnes pull`" in result.output
        m.assert_not_called()

        with patch("cli.commands.semantic_model.api_get") as m:
            result = runner.invoke(app, ["semantic-model", "cache-status", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout) == []
        m.assert_not_called()

    def test_no_local_cache_exits_zero(self, tmp_path):
        with patch("cli.commands.semantic_model.api_get") as m:
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail"])
        assert result.exit_code == 0
        assert "no local cache" in result.output
        assert "agnes pull" in result.output
        m.assert_not_called()

    def test_no_args_scans_every_local_model_directory(self, tmp_path):
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2026-08-26T12:00:00Z", ttl_seconds=999999999)
        _write_cache(tmp_path, "finance", content_hash="h2", generated_at="2026-08-26T12:00:00Z", ttl_seconds=999999999)
        with patch("cli.commands.semantic_model.api_get") as m:
            result = runner.invoke(app, ["semantic-model", "cache-status"])
        assert result.exit_code == 0
        assert "retail" in result.output
        assert "finance" in result.output
        m.assert_not_called()

    def test_json_output_shape(self, tmp_path):
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2026-08-26T12:00:00Z", ttl_seconds=999999999)
        result = runner.invoke(app, ["semantic-model", "cache-status", "retail", "--json"])
        assert result.exit_code == 0
        payload = json.loads(result.stdout)
        assert payload == [
            {"slug": "retail", "status": "fresh", "checked": "local", "generated_at": "2026-08-26T12:00:00Z"}
        ]

    def test_mixed_slugs_one_stale_changed_exits_one_overall(self, tmp_path):
        _write_cache(tmp_path, "retail", content_hash="h1", generated_at="2026-08-26T12:00:00Z", ttl_seconds=999999999)
        _write_cache(tmp_path, "finance", content_hash="h1", generated_at="2020-01-01T00:00:00Z", ttl_seconds=1)
        with patch(
            "cli.commands.semantic_model.api_get",
            return_value=_resp(200, {"results": [], "unknown_types": [], "model_hashes": {"finance": "h2"}}),
        ):
            result = runner.invoke(app, ["semantic-model", "cache-status", "retail", "finance"])
        assert result.exit_code == 1
        assert "retail" in result.output
        assert "finance" in result.output
