"""CLI tests for the admin semantic surface — `agnes admin semantic` and its
`source` sub-group (open semantic-layer contract, Task 11; regrouped by #1707
Block 6).

The paths here are the NEW ones. The old spellings (`agnes admin
semantic-model …` / `agnes admin semantic-source …`) were hidden aliases for
one release and are gone; their removal is pinned in
`tests/test_cli_semantic_consolidation.py`.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


# `export` and `validate` moved to the any-user `agnes semantic-model` group
# (#1707 Block 6) — neither was ever an admin operation. Their tests moved with
# them, to tests/test_cli_semantic_consolidation.py.


class TestSemanticSourceList:
    def test_table_distinguishes_a_synced_source_that_owns_nothing(self):
        """#1707: both rows read `ok`; only the model count tells them apart."""
        rows = [
            {
                "id": "ss_full",
                "kind": "connection",
                "name": "Warehouse",
                "enabled": True,
                "last_sync_status": "ok",
                "owned_model_count": 4,
            },
            {
                "id": "ss_empty",
                "kind": "connection",
                "name": "Empty",
                "enabled": True,
                "last_sync_status": "ok",
                "owned_model_count": 0,
            },
        ]
        with patch("cli.commands.admin_semantic.api_get", return_value=_resp(200, rows)):
            result = runner.invoke(app, ["admin", "semantic", "source", "list"])
        assert result.exit_code == 0
        lines = {line.split()[0]: line for line in result.output.splitlines() if line.startswith("ss_")}
        assert "4 models" in lines["ss_full"]
        assert "0 models" in lines["ss_empty"]

    def test_a_synced_source_owning_nothing_gets_a_forward_hint(self):
        rows = [
            {
                "id": "ss_empty",
                "kind": "connection",
                "name": "Empty",
                "enabled": True,
                "last_sync_status": "ok",
                "owned_model_count": 0,
            }
        ]
        with patch("cli.commands.admin_semantic.api_get", return_value=_resp(200, rows)):
            result = runner.invoke(app, ["admin", "semantic", "source", "list"])
        assert result.exit_code == 0
        assert "synced but own no models" in result.output
        assert "agnes admin semantic source sync" in result.output

    def test_no_hint_when_every_synced_source_owns_something(self):
        rows = [
            {
                "id": "ss_full",
                "kind": "git",
                "name": "Full",
                "enabled": True,
                "last_sync_status": "ok",
                "owned_model_count": 1,
            }
        ]
        with patch("cli.commands.admin_semantic.api_get", return_value=_resp(200, rows)):
            result = runner.invoke(app, ["admin", "semantic", "source", "list"])
        assert "own no models" not in result.output

    def test_a_never_synced_source_owning_nothing_is_not_flagged(self):
        """Nothing has run yet — "0 models" there is expected, not a finding."""
        rows = [{"id": "ss_new", "kind": "git", "name": "New", "enabled": True, "owned_model_count": 0}]
        with patch("cli.commands.admin_semantic.api_get", return_value=_resp(200, rows)):
            result = runner.invoke(app, ["admin", "semantic", "source", "list"])
        assert "own no models" not in result.output

    def test_an_explicit_null_renders_the_placeholder_not_zero(self):
        """`null` is "cannot say" (the source's provenance could not be
        resolved), not "owns nothing" — and it must not be flagged as a
        silently-empty source either."""
        rows = [
            {
                "id": "ss_murky",
                "kind": "connection",
                "name": "Murky",
                "enabled": True,
                "last_sync_status": "ok",
                "owned_model_count": None,
            }
        ]
        with patch("cli.commands.admin_semantic.api_get", return_value=_resp(200, rows)):
            result = runner.invoke(app, ["admin", "semantic", "source", "list"])
        assert result.exit_code == 0
        assert "0 models" not in result.output
        assert "own no models" not in result.output


class TestSemanticSourceListScanScope:
    """Finding A17 on #1707: "ok · 0 models" still cannot separate "there is
    nothing upstream" from "the role I connect as cannot see it". The row also
    names what was scanned."""

    @staticmethod
    def _row(**overrides) -> dict:
        row = {
            "id": "ss_sf",
            "kind": "connection",
            "name": "Warehouse",
            "enabled": True,
            "last_sync_status": "ok",
            "owned_model_count": 0,
            "scan_scope": "ESHOP_DEMO.RAW as ESHOP_DEMO_ROLE",
        }
        row.update(overrides)
        return row

    def _run(self, rows: list[dict]):
        with patch("cli.commands.admin_semantic.api_get", return_value=_resp(200, rows)):
            return runner.invoke(app, ["admin", "semantic", "source", "list"])

    def test_the_row_names_what_was_scanned(self):
        result = self._run([self._row()])
        assert result.exit_code == 0
        assert "scanned ESHOP_DEMO.RAW as ESHOP_DEMO_ROLE" in result.output

    def test_a_source_without_a_derivable_scope_prints_none(self):
        result = self._run([self._row(scan_scope=None)])
        assert result.exit_code == 0
        assert "scanned" not in result.output
