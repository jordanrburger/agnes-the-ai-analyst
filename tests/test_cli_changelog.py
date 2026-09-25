"""Tests for `agnes changelog` (cli/commands/changelog.py)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from cli.commands.changelog import changelog_app

runner = CliRunner()

_PAYLOAD = {
    "running_version": "1.3.0",
    "versions": [
        {
            "version": "1.3.0",
            "date": "2026-09-23",
            "is_build": False,
            "sections": [
                {
                    "name": "Added",
                    "entries": [
                        {"headline": "A new thing.", "detail": "Detail.", "breaking": False},
                        {"headline": "The old flag is gone.", "detail": "", "breaking": True},
                    ],
                }
            ],
        }
    ],
}


def _fake_resp(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


def test_changelog_json_output():
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(_PAYLOAD)) as mock_get:
        result = runner.invoke(changelog_app, ["--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == _PAYLOAD
    mock_get.assert_called_once()
    assert mock_get.call_args.args[0] == "/api/whats-new"
    assert mock_get.call_args.kwargs["params"] == {}  # the server applies its default


def test_changelog_human_output_marks_breaking():
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(_PAYLOAD)):
        result = runner.invoke(changelog_app, [])
    assert result.exit_code == 0, result.output
    assert "1.3.0" in result.stdout
    assert "A new thing." in result.stdout
    assert "BREAKING: The old flag is gone." in result.stdout


def test_changelog_human_output_renders_detail_indented_under_headline():
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(_PAYLOAD)):
        result = runner.invoke(changelog_app, [])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    headline_idx = next(i for i, ln in enumerate(lines) if "A new thing." in ln)
    detail_line = lines[headline_idx + 1]
    assert "Detail." in detail_line
    assert detail_line.startswith("      ")  # indented deeper than the bullet
    # The entry with no detail ("The old flag is gone.") prints no detail line.
    breaking_idx = next(i for i, ln in enumerate(lines) if "BREAKING: The old flag is gone." in ln)
    assert "Detail." not in lines[breaking_idx + 1]


def test_changelog_human_output_ends_with_source_server():
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(_PAYLOAD)):
        result = runner.invoke(changelog_app, [])
    assert result.exit_code == 0, result.output
    assert result.stdout.rstrip().splitlines()[-1] == "source: server"


def test_changelog_json_output_never_carries_source_trailer():
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(_PAYLOAD)):
        result = runner.invoke(changelog_app, ["--json"])
    assert result.exit_code == 0, result.output
    assert "source: server" not in result.stdout
    json.loads(result.stdout)  # still exactly one JSON object


def test_changelog_since_and_limit_forwarded_as_params():
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(_PAYLOAD)) as mock_get:
        result = runner.invoke(changelog_app, ["--since", "1.2.0", "--limit", "3"])
    assert result.exit_code == 0, result.output
    assert mock_get.call_args.kwargs["params"] == {"limit": 3, "since": "1.2.0"}


def test_changelog_human_output_strips_markdown():
    payload = {
        "running_version": "1.3.0",
        "versions": [
            {
                "version": "1.3.0",
                "date": None,
                "is_build": False,
                "sections": [
                    {
                        "name": "Added",
                        "entries": [
                            {
                                "headline": "See the *new* docs.",
                                "detail": (
                                    "Read [the guide](https://example.com/guide) for **details** "
                                    "and set `AGNES_CONFIG_DIR` first."
                                ),
                                "breaking": False,
                            }
                        ],
                    }
                ],
            }
        ],
    }
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(payload)):
        result = runner.invoke(changelog_app, [])
    assert result.exit_code == 0, result.output
    assert "See the new docs." in result.stdout
    assert "*" not in result.stdout
    assert "the guide (https://example.com/guide)" in result.stdout
    assert "**details**" not in result.stdout
    assert "details" in result.stdout
    # Backticked code stays untouched.
    assert "`AGNES_CONFIG_DIR`" in result.stdout


def test_changelog_json_output_never_strips_markdown():
    payload = {
        "running_version": "1.3.0",
        "versions": [
            {
                "version": "1.3.0",
                "date": None,
                "is_build": False,
                "sections": [
                    {
                        "name": "Added",
                        "entries": [{"headline": "**Bold** headline.", "detail": "", "breaking": False}],
                    }
                ],
            }
        ],
    }
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(payload)):
        result = runner.invoke(changelog_app, ["--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == payload


def test_changelog_empty_versions_prints_message():
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp({"versions": []})):
        result = runner.invoke(changelog_app, ["--since", "9.9.9"])
    assert result.exit_code == 0, result.output
    assert "No changelog entries since 9.9.9" in result.stdout
    assert "source: server" in result.stdout


def test_changelog_server_error_exits_nonzero():
    resp = _fake_resp({"detail": "boom"}, status_code=500)
    with patch("cli.commands.changelog.api_get", return_value=resp):
        result = runner.invoke(changelog_app, [])
    assert result.exit_code != 0
    assert "boom" in result.stderr


def test_changelog_unreleased_build_labeled():
    payload = {
        "running_version": "1.3.0",
        "versions": [
            {
                "version": "__build__",
                "date": None,
                "is_build": True,
                "sections": [{"name": "Added", "entries": [{"headline": "Pending.", "detail": "", "breaking": False}]}],
            }
        ],
    }
    with patch("cli.commands.changelog.api_get", return_value=_fake_resp(payload)):
        result = runner.invoke(changelog_app, [])
    assert result.exit_code == 0, result.output
    assert "Unreleased" in result.stdout
    assert "Pending." in result.stdout
