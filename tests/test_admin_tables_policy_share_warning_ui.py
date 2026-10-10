from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path("app/web/templates/admin_tables.html")


def _function_source() -> str:
    text = TEMPLATE.read_bytes().decode("utf-8", errors="replace")
    start = text.index("function _apShareWarningText(saved)")
    end = text.index("\n    }\n", start) + len("\n    }\n")
    return text[start:end]


def _run(saved: dict) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _function_source() + f"\nprocess.stdout.write(JSON.stringify(_apShareWarningText({json.dumps(saved)})));"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_save_without_warnings_shows_nothing():
    assert _run({"updated": ["access_policy_sql"]}) == ""


def test_the_warning_lists_each_app_and_marks_a_linked_one_and_carries_the_hint():
    text = _run(
        {
            "data_app_share_warnings": [
                {"slug": "sales-kpi", "kind": "hosted"},
                {"slug": "external-report", "kind": "linked"},
            ],
            "hint": "Switch them to viewer identity.",
        }
    )
    assert "- sales-kpi" in text
    assert "- external-report (linked app)" in text
    assert text.endswith("Switch them to viewer identity.")


def test_a_failed_check_is_reported_instead_of_looking_like_no_risk():
    assert "could not check" in _run({"data_app_share_check": "failed"})
