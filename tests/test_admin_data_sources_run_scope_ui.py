"""The SharePoint source card must not read one run as the connection's state.

2026-09-30 finding: a first crawl indexed 6 documents, a later one-file retry
finished, and the card then read "INDEXED 0" (the head tile was server-rendered
once and never refreshed by the poll) and "Runs: done · 1 files · 0 new ·
0 changed" (the latest run's own counters, unlabeled). Rules this file holds:

- The head's `Indexed` tile follows the poll's connection-wide
  `indexed_documents`; a poll that could not read it (`null`) leaves the tile
  alone rather than blanking it.
- The Run row says it is the LATEST run, names its kind when the server knows
  it (`trigger`), and carries the connection's own indexed total beside it.

Harness: the same execute-the-real-functions-under-`node` approach as
`tests/test_admin_data_sources_stop_live_ui.py`, whose helpers this reuses.
"""

from __future__ import annotations

import json

from tests.test_admin_data_sources_stop_live_ui import _run_js, _state


def _completed(**over) -> dict:
    run = {
        "id": "er_2",
        "outcome": "done",
        "started_at": "2026-09-30T09:00:00+00:00",
        "finished_at": "2026-09-30T09:01:00+00:00",
        "duration_s": 60,
        "files_done": 1,
        "new": 0,
        "changed": 0,
        "unchanged": 0,
        "trigger": "retry_failed",
    }
    run.update(over)
    return run


def _status(**over) -> dict:
    status = {
        "connection_id": "sp1",
        "running": None,
        "last_completed": _completed(),
        "last_failed": None,
        "runs_total": 2,
        "can_stop": True,
        "indexed_documents": 6,
        "as_of": "2026-09-30T09:02:00+00:00",
    }
    status.update(over)
    return status


def _head_tiles(status: dict) -> dict:
    return _run_js(
        f"""
_extRenderHeadTiles("sp1", {json.dumps(status)});
console.log(JSON.stringify({{indexed: _elements["sp-tile-indexed-sp1"].textContent}}));
"""
    )


def _row(status: dict) -> str:
    return _run_js(
        'console.log(JSON.stringify({html: _extRunRowHtml("sp1", _extState["sp1"])}));',
        state=_state(data=status),
    )["html"]


class TestIndexedTileFollowsThePoll:
    def test_the_tile_shows_the_connection_wide_count_from_the_poll(self):
        assert _head_tiles(_status(indexed_documents=6))["indexed"] == "6"

    def test_a_large_count_is_grouped_like_every_other_tile(self):
        assert _head_tiles(_status(indexed_documents=292279))["indexed"] == (292279).__format__(",")

    def test_an_unreadable_count_leaves_the_server_rendered_value(self):
        assert _head_tiles(_status(indexed_documents=None))["indexed"] == "0"

    def test_an_older_server_without_the_field_leaves_the_tile_alone(self):
        status = _status()
        del status["indexed_documents"]
        assert _head_tiles(status)["indexed"] == "0"


class TestRunRowIsLabelledAsTheLatestRun:
    def test_the_row_is_named_latest_run(self):
        html = _row(_status())
        assert ">Latest run<" in html

    def test_a_retry_names_its_kind(self):
        html = _row(_status())
        assert "retry of failed files" in html

    def test_an_ordinary_crawl_names_its_kind(self):
        html = _row(_status(last_completed=_completed(trigger="crawl", files_done=6, new=6)))
        assert "· crawl ·" in html

    def test_a_full_recrawl_names_its_kind(self):
        html = _row(_status(last_completed=_completed(trigger="resync", files_done=6)))
        assert "full re-crawl" in html

    def test_an_unknown_kind_says_nothing_rather_than_guessing(self):
        html = _row(_status(last_completed=_completed(trigger=None)))
        assert "retry" not in html
        assert "crawl ·" not in html

    def test_a_running_retry_names_its_kind_too(self):
        run = {
            "id": "er_3",
            "outcome": "running",
            "started_at": "2026-09-30T09:00:00+00:00",
            "checkpoint_at": "2026-09-30T09:00:30+00:00",
            "files_done": 1,
            "trigger": "retry_empty",
        }
        html = _row(_status(running=run))
        assert "retry of empty files" in html

    def test_the_connection_total_rides_beside_the_latest_run(self):
        html = _row(_status(indexed_documents=6))
        assert "Connection total: 6 documents indexed" in html

    def test_one_file_is_singular(self):
        html = _row(_status())
        assert "1 files" not in html
        assert "1 file" in html

    def test_no_connection_total_when_the_count_is_unknown(self):
        html = _row(_status(indexed_documents=None))
        assert "Connection total" not in html
