"""CLI tests for `agnes watch` — poll `/api/catalog/tables` for sync
completion (issue #2535, polling re-scope of #412)."""

import json
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    return r


def _body(tables):
    return {"tables": tables, "count": len(tables)}


_TABLE_ORDERS = {
    "id": "t1",
    "name": "orders",
    "description": None,
    "source_type": "keboola",
    "sync_strategy": None,
    "query_mode": "local",
    "last_sync": "2026-09-16T10:00:00+00:00",
    "last_sync_status": "ok",
}


class TestWatchOnce:
    def test_once_does_a_single_fetch_and_exits(self):
        with patch("cli.commands.watch.api_get", return_value=_resp(200, _body([_TABLE_ORDERS]))) as mock_get:
            result = runner.invoke(app, ["watch", "--once"])
        assert result.exit_code == 0, result.output
        mock_get.assert_called_once()

    def test_json_output_is_valid_json(self):
        with patch("cli.commands.watch.api_get", return_value=_resp(200, _body([_TABLE_ORDERS]))):
            result = runner.invoke(app, ["watch", "--once", "--json"])
        assert result.exit_code == 0, result.output
        parsed = json.loads(result.output)
        assert parsed["count"] == 1


class TestWatchLoop:
    def test_stops_cleanly_on_keyboard_interrupt(self):
        with (
            patch("cli.commands.watch.api_get", return_value=_resp(200, _body([_TABLE_ORDERS]))) as mock_get,
            patch("cli.commands.watch.time.sleep", side_effect=[None, KeyboardInterrupt()]),
        ):
            result = runner.invoke(app, ["watch"])
        assert result.exit_code == 0, result.output
        assert mock_get.call_count == 2

    def test_changed_last_sync_produces_a_notification(self):
        first = dict(_TABLE_ORDERS, last_sync=None, last_sync_status="pending")
        second = dict(_TABLE_ORDERS, last_sync="2026-09-16T10:05:00+00:00", last_sync_status="ok")
        with (
            patch(
                "cli.commands.watch.api_get",
                side_effect=[_resp(200, _body([first])), _resp(200, _body([second]))],
            ),
            patch("cli.commands.watch.time.sleep", side_effect=[None, KeyboardInterrupt()]),
        ):
            result = runner.invoke(app, ["watch"])
        assert result.exit_code == 0, result.output
        assert "orders" in result.output
        assert "2026-09-16T10:05:00+00:00" in result.output

    def test_unchanged_table_produces_no_notification(self):
        with (
            patch(
                "cli.commands.watch.api_get",
                side_effect=[_resp(200, _body([_TABLE_ORDERS])), _resp(200, _body([_TABLE_ORDERS]))],
            ),
            patch("cli.commands.watch.time.sleep", side_effect=[None, KeyboardInterrupt()]),
        ):
            result = runner.invoke(app, ["watch"])
        assert result.exit_code == 0, result.output
        # First poll only establishes the baseline; the second poll sees no
        # change, so "orders" is not reported as newly synced.
        assert "synced" not in result.output.lower()
