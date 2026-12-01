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


def test_item13_text_output_lists_each_viewports_query_findings_and_unrequested_queries(monkeypatch, tmp_path, capsys):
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
