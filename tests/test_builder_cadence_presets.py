from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "fixtures" / "agents_page"))
from js_extract import extract_function, extract_var

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

_FUNCTIONS = (
    "pad2",
    "dayDiff",
    "toUtcClock",
    "toLocalClock",
    "cadDays",
    "shiftDays",
    "isWeekdays",
    "parseDow",
    "cadWith",
    "parseCadence",
    "composeCadence",
    "cadenceProblem",
    "cadClock",
    "cadOrdinal",
    "cadAnd",
    "cadenceWords",
    "localLabel",
    "scheduleCadenceText",
)


def _run(tz: str, script: str) -> object:
    page = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
    src = "\n".join(
        [extract_var(page, "CAD_DAYS"), extract_var(page, "CAD_WEEK"), extract_var(page, "CAD_DEFAULT")]
        + [extract_function(page, name) for name in _FUNCTIONS]
        + ["process.stdout.write(JSON.stringify((function () {" + script + "})()));"]
    )
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "cad.js"
        f.write_text(src, encoding="utf-8")
        out = subprocess.run(
            ["node", str(f)],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
            env={**os.environ, "TZ": tz},
        )
    return json.loads(out.stdout)


def _compose(tz: str, presets: list[dict]) -> list:
    return _run(
        tz, "return " + json.dumps(presets) + ".map(function (p) { return [composeCadence(p), cadenceWords(p)]; });"
    )


def test_a_stored_cadence_opens_on_a_preset_only_if_it_round_trips_exactly():
    stored = [
        "every 4h",
        "daily 07:00",
        "cron 0 7 * * 1-5",
        "cron 0 22 * * 0",
        "cron 00 07 * * 1-5",
        "daily 07:00,19:00",
        "every 30m",
        "cron 0 9 1 */3 *",
        "every 24h",
        "",
    ]
    got = _run(
        "Asia/Tokyo",
        "return " + json.dumps(stored) + ".map(function (s) { var p = parseCadence(s);"
        " return [s, p, composeCadence(p), cadenceWords(p)]; });",
    )
    by = {s: (p, again, words) for s, p, again, words in got}
    for s, (parsed, again, _) in by.items():
        if not s:
            assert parsed["kind"] == "daily"
        elif parsed["kind"] != "custom":
            assert again == s, f"{s!r} would be rewritten to {again!r} on Save"
    assert by["cron 0 22 * * 0"][0]["kind"] == "days"
    assert by["cron 0 22 * * 0"][0]["days"] == [1]
    assert by["cron 0 22 * * 0"][2] == "Mondays at 7:00"
    assert by["daily 07:00"][2] == "Every day at 16:00"
    assert by["cron 0 7 * * 1-5"][2] == "Weekdays at 16:00"
    for s in ("cron 00 07 * * 1-5", "daily 07:00,19:00", "every 24h", "every 30m", "cron 0 9 1 */3 *"):
        assert by[s][0]["kind"] == "custom", s
