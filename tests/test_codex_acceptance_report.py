from __future__ import annotations

import json

import pytest

from scripts.dev.codex_acceptance_report import (
    ROWS,
    UnknownMatrixRow,
    cell_state,
    cells_from_results,
    main,
    render_html,
    update_matrix,
)

MATRIX = (
    "# Client acceptance matrix\n"
    "\n"
    "Intro text | with a pipe that is not a table.\n"
    "\n"
    "| Capability | Claude Code CLI | Codex CLI | Codex desktop |\n"
    "|---|---|---|---|\n"
    "| Enable/update upload no session content | proven | partial | not tested |\n"
    "| All Agnes marketplace skills installed globally | proven | proven | not tested |\n"
    "| Second opinion and review panel | not Agnes | not Agnes | not Agnes |\n"
    "\n"
    "## Evidence\n"
)


def _row(state, client="codex-cli", row="enable-update-no-upload", area=7, reason=None):
    return {
        "id": "x",
        "scenario": "7.1",
        "area": area,
        "matrix_row": row,
        "client": client,
        "state": state,
        "reason": reason,
        "duration_s": 1.0,
        "evidence": {},
    }


def test_no_rows_is_not_tested():
    assert cell_state([]) == "not tested"


def test_skip_never_counts_as_proven():
    assert cell_state([_row("skipped")]) == "not tested"
    assert cell_state([_row("skipped"), _row("skipped")]) == "not tested"


def test_a_skip_next_to_passes_is_only_partial():
    assert cell_state([_row("passed"), _row("skipped")]) == "partial"


def test_all_passed_is_proven_and_mixed_is_partial():
    assert cell_state([_row("passed"), _row("passed")]) == "proven"
    assert cell_state([_row("passed"), _row("failed")]) == "partial"


def test_failure_is_never_proven():
    assert cell_state([_row("failed")]) == "not tested"


def test_known_issue_is_not_proven():
    assert cell_state([_row("known_issue")]) == "not tested"
    assert cell_state([_row("passed"), _row("known_issue")]) == "partial"


def test_cells_group_by_row_and_client():
    results = {
        "meta": {},
        "results": [
            _row("passed"),
            _row("failed"),
            _row("passed", client="codex-desktop"),
            _row("passed", row=None),
        ],
    }
    assert cells_from_results(results) == {
        "enable-update-no-upload": {"codex-cli": "partial", "codex-desktop": "proven"},
    }


def test_rows_map_to_real_matrix_labels():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "docs" / "client-acceptance-matrix.md").read_text()
    first_cells = {line.split("|")[1].strip() for line in text.splitlines() if line.startswith("| ")}
    assert set(ROWS.values()) <= first_cells


def test_update_matrix_rewrites_only_the_named_cell(tmp_path):
    md = tmp_path / "m.md"
    md.write_text(MATRIX)
    update_matrix(md, {"enable-update-no-upload": {"codex-cli": "proven"}}, run_ref="run-1")
    expected = MATRIX.replace(
        "| Enable/update upload no session content | proven | partial | not tested |",
        "| Enable/update upload no session content | proven | proven (run-1) | not tested |",
    )
    assert md.read_text() == expected


def test_update_matrix_unknown_row_raises(tmp_path):
    md = tmp_path / "m.md"
    md.write_text(MATRIX)
    with pytest.raises(UnknownMatrixRow, match="no-such-row"):
        update_matrix(md, {"no-such-row": {"codex-cli": "proven"}}, run_ref="run-1")
    assert md.read_text() == MATRIX


def test_update_matrix_row_missing_from_table_raises(tmp_path):
    md = tmp_path / "m.md"
    md.write_text(MATRIX)
    with pytest.raises(UnknownMatrixRow, match="Agnes data and global connections"):
        update_matrix(md, {"data-and-connections": {"codex-cli": "proven"}}, run_ref="run-1")
    assert md.read_text() == MATRIX


def test_update_matrix_unknown_client_raises(tmp_path):
    md = tmp_path / "m.md"
    md.write_text(MATRIX)
    with pytest.raises(UnknownMatrixRow, match="vim"):
        update_matrix(md, {"enable-update-no-upload": {"vim": "proven"}}, run_ref="run-1")


def test_html_lists_failures_and_skips_with_reasons():
    html = render_html(
        {
            "meta": {"target": "t"},
            "results": [
                _row("failed", reason="boom"),
                _row("skipped", area=5, reason="feature off"),
                _row("passed") | {"evidence": {"rollout": "/tmp/rollout.jsonl"}},
            ],
        }
    )
    assert "<html" in html
    assert "boom" in html
    assert "feature off" in html
    assert "/tmp/rollout.jsonl" in html
    assert "prefers-color-scheme: dark" in html
    assert "http://" not in html and "https://" not in html


def test_html_escapes_text_from_results():
    html = render_html(
        {
            "meta": {"target": "<b>t</b>"},
            "results": [_row("failed", reason="<script>alert(1)</script>")],
        }
    )
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<b>t</b>" not in html


def test_main_missing_results_file_exits_nonzero(tmp_path, capsys):
    code = main(["--results", str(tmp_path / "absent.json")])
    assert code != 0
    assert "absent.json" in capsys.readouterr().err


def test_main_writes_report_and_updates_matrix(tmp_path):
    results = tmp_path / "results.json"
    results.write_text(json.dumps({"meta": {"target": "t", "finished": 0}, "results": [_row("passed")]}))
    md = tmp_path / "m.md"
    md.write_text(MATRIX)
    code = main(["--results", str(results), "--update-matrix", "--matrix", str(md), "--run-ref", "run-9"])
    assert code == 0
    assert (tmp_path / "report.html").exists()
    assert "| proven | proven (run-9) | not tested |" in md.read_text()
