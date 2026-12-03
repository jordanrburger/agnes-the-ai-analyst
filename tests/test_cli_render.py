from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from cli.commands import render


def _viewport(label: str, failing: str) -> dict:
    return {
        "label": label,
        "width": 1280,
        "height": 800,
        "ready": True,
        "live_data": {
            "state": "partial",
            "queries": [
                {"name": failing, "state": "failed", "reason": "boom"},
                {"name": "ok", "state": "ready"},
                {"name": "lazy", "state": "not_requested"},
            ],
        },
        "screenshot": None,
    }


def test_text_output_lists_each_viewports_query_findings_and_unrequested_queries(monkeypatch, tmp_path, capsys):
    job = {
        "id": "j" * 32,
        "status": "done",
        "outcome": "errors_found",
        "target": {"kind": "artifact"},
        "viewports": [_viewport("desktop", "alpha"), _viewport("tablet", "beta")],
        "live_data": {"state": "partial", "summary": "live data did not load for 1 of 2 queries", "queries": []},
        "notice": "",
    }
    monkeypatch.setattr(render, "api_post", lambda path, json: SimpleNamespace(status_code=202, json=lambda: job))
    monkeypatch.setattr("src.artifacts.refs.parse_argument_ref", lambda target: ("share", "s1"))

    render.render_command(
        target="s1",
        version=None,
        viewport=None,
        wait_ms=None,
        scheme=None,
        full_page=False,
        out=Path(tmp_path),
        as_url=False,
        as_json=False,
    )

    out = capsys.readouterr().out
    assert "alpha failed: boom" in out and "beta failed: boom" in out
    assert out.count("lazy not_requested") == 2
    assert "ok ready" not in out


def test_page_supplied_query_text_reaches_the_terminal_without_control_sequences(capsys):
    render._echo_live_data(
        {
            "state": "failed",
            "reason": "\x1b]0;owned\x07boom",
            "queries": [{"name": "\x1b[2J\x1b[31msales\x9b\u202e", "state": "failed", "reason": "bad\rline\u2066"}],
        },
        "  ",
    )

    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x9b" not in out and "\r" not in out and "\x07" not in out
    assert "\u202e" not in out and "\u2066" not in out
    assert "sales failed: badline" in out


def test_page_supplied_query_names_are_stored_without_control_characters():
    from app.render import live_data

    raw = {
        "runtime": True,
        "observed": {
            "has_data": True,
            "settled": True,
            "manifest": {"state": "ready"},
            "queries": [{"name": "\x1b[31msales\u202e", "state": "failed", "reason": "x\x9b\u200fy"}],
        },
    }

    (query,) = live_data.summarize(raw, applicable=True)["queries"]

    assert query["name"] == "[31msales" and query["reason"] == "xy"


def test_trace_output_names_omitted_cells_and_escapes_page_text(capsys):
    render._echo_trace(
        {
            "state": "collected",
            "hidden": 2,
            "untraced": 1,
            "dropped": 3,
            "elements": [{"query": "q", "field": "v", "text": "9\x1b[2J", "verdict": "mismatch", "state": "resolved"}],
            "mismatch": 1,
        },
        "  ",
    )

    out = capsys.readouterr().out
    assert "2 hidden, 1 untraced, 3 dropped" in out
    assert "\x1b" not in out and "\\u001b" in out
