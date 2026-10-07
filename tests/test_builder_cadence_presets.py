"""The builder's cadence presets (scheduled-agents UX plan, Task 9), run under
node against the real functions in `agents.html`.

Two promises pinned: every expression a preset writes is one the server's
own grammar accepts and describes in the same words the preview shows; and
an existing schedule opens on a preset only when composing it back gives
its EXACT stored text — otherwise Save would send a "changed" cadence,
which re-anchors the next run behind the owner's back.
"""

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

from src.scheduler import describe_schedule, is_valid_schedule

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

_PRESETS = [
    {"kind": "hourly", "n": 1, "time": "07:00", "day": 1},
    {"kind": "hourly", "n": 6, "time": "07:00", "day": 1},
    {"kind": "daily", "n": 1, "time": "07:00", "day": 1},
    {"kind": "daily", "n": 1, "time": "23:45", "day": 1},
    {"kind": "weekdays", "n": 1, "time": "06:05", "day": 1},
    {"kind": "weekly", "n": 1, "time": "09:00", "day": 1},
    {"kind": "weekly", "n": 1, "time": "18:30", "day": 0},
]
_STORED = [
    "every 4h",
    "daily 07:00",
    "cron 0 7 * * 1-5",
    "cron 0 9 * * 1",
    "cron 00 07 * * 1-5",
    "daily 07:00,19:00",
    "every 30m",
    "cron 0 9 1 */3 *",
    "every 24h",
    "",
]


@pytest.fixture(scope="module")
def run() -> dict:
    page = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
    src = "\n".join(
        [
            extract_var(page, "CAD_DAYS"),
            extract_function(page, "pad2"),
            extract_function(page, "composeCadence"),
            extract_function(page, "parseCadence"),
            extract_function(page, "cadenceWords"),
            "const presets = " + json.dumps(_PRESETS) + ";",
            "const stored = " + json.dumps(_STORED) + ";",
            "process.stdout.write(JSON.stringify({",
            "  composed: presets.map(p => [composeCadence(p), cadenceWords(p)]),",
            "  parsed: stored.map(s => [s, parseCadence(s), composeCadence(parseCadence(s))]),",
            "}));",
        ]
    )
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "cad.js"
        f.write_text(src, encoding="utf-8")
        out = subprocess.run(["node", str(f)], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def test_every_preset_writes_what_the_server_accepts_and_says_the_same(run):
    for expr, words in run["composed"]:
        assert is_valid_schedule(expr), expr
        assert describe_schedule(expr) == words, (expr, words)


def test_a_stored_cadence_opens_on_a_preset_only_if_it_round_trips_exactly(run):
    for stored, parsed, recomposed in run["parsed"]:
        if not stored:
            assert parsed["kind"] == "daily", "a new schedule starts on a sensible preset"
        elif parsed["kind"] == "custom":
            assert recomposed is None
        else:
            assert recomposed == stored, f"{stored!r} would be rewritten to {recomposed!r} on Save"
    kinds = {s: p["kind"] for s, p, _ in run["parsed"]}
    assert kinds["cron 00 07 * * 1-5"] == "custom", "a non-canonical spelling must not be rewritten"
    assert kinds["daily 07:00,19:00"] == "custom"
    assert kinds["every 24h"] == "custom", "the hourly preset stops at 23"


def _local(label: str, tz: str) -> str:
    helper = (ROOT / "app" / "web" / "static" / "js" / "components" / "cadence_time.js").read_text(encoding="utf-8")
    src = "var window = {};\n" + helper + "\nprocess.stdout.write(window.cadenceLocal(" + json.dumps(label) + "));"
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "t.js"
        f.write_text(src, encoding="utf-8")
        env = {**os.environ, "TZ": tz, "LANG": "en_GB.UTF-8"}
        node = shutil.which("node") or "node"
        return subprocess.run([node, str(f)], capture_output=True, text=True, check=True, env=env, timeout=30).stdout


def test_the_reader_s_own_time_is_added_beside_utc():
    """Display only: the UTC fact stays, the local answer is added; nothing is
    added for a reader already on UTC or a label with no time of day."""
    out = _local("Weekdays at 06:00 UTC", "Asia/Kolkata")
    assert out.startswith("Weekdays at 06:00 UTC · ") and out.endswith(" your time")
    assert "11:30" in out
    assert _local("Weekdays at 06:00 UTC", "UTC") == "Weekdays at 06:00 UTC"
    assert _local("Every hour", "Asia/Kolkata") == "Every hour"


def test_crossing_midnight_is_said():
    assert "next day" in _local("Every day at 23:00 UTC", "Asia/Tokyo")
    assert "previous day" in _local("Every day at 02:00 UTC", "America/New_York")
