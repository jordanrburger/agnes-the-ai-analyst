"""`agnes admin memory edit --follow-up` — the line grammar reaches the PATCH."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from typer.testing import CliRunner

import cli.commands.memory_admin as mod


def _resp(status_code: int, body: dict):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


def test_follow_up_lines_are_parsed_into_the_patch_body(monkeypatch):
    patch = MagicMock(return_value=_resp(200, {"id": "km_1", "updated": ["follow_ups"]}))
    monkeypatch.setattr(mod, "api_patch", patch)
    result = CliRunner().invoke(
        mod.memory_admin_app,
        [
            "edit",
            "km_1",
            "--follow-up",
            "Compare margin by country @ table:fin_revenue, table:fin_margin",
            "--follow-up",
            "Trend",
        ],
    )
    assert result.exit_code == 0, result.output
    patch.assert_called_once_with(
        "/api/memory/admin/km_1",
        json={
            "follow_ups": [
                {"text": "Compare margin by country", "applies_to": ["table:fin_revenue", "table:fin_margin"]},
                {"text": "Trend", "applies_to": []},
            ]
        },
    )


def test_clear_follow_ups_sends_an_empty_list(monkeypatch):
    patch = MagicMock(return_value=_resp(200, {"id": "km_1", "updated": ["follow_ups"]}))
    monkeypatch.setattr(mod, "api_patch", patch)
    result = CliRunner().invoke(mod.memory_admin_app, ["edit", "km_1", "--clear-follow-ups"])
    assert result.exit_code == 0, result.output
    patch.assert_called_once_with("/api/memory/admin/km_1", json={"follow_ups": []})


def test_a_bad_ref_fails_before_any_request(monkeypatch):
    patch = MagicMock()
    monkeypatch.setattr(mod, "api_patch", patch)
    result = CliRunner().invoke(mod.memory_admin_app, ["edit", "km_1", "--follow-up", "Trend @ bogus"])
    assert result.exit_code == 2
    patch.assert_not_called()
