"""The bounded transcript scanner — stage 3 of #2649.

Two properties this file exists to pin:

- **A partial scan is never silent.** Every limit that stops the scan early
  names itself in the report, because "searched 40 of 900 and found nothing"
  and "searched everything and found nothing" are different answers and only
  one of them means the session is not there.
- **It searches the conversation, not the plumbing.** Matching raw JSON would
  make "user" hit every line's own `"type":"user"`.
"""

from __future__ import annotations

import json
from pathlib import Path

from src.session_search import SearchLimits, scan, scan_file


def _write(tmp_path: Path, name: str, lines: list[dict]) -> Path:
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    return p


def _user(text: str) -> dict:
    return {"type": "user", "message": {"role": "user", "content": text}}


def _assistant(blocks: list[dict]) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": blocks}}


class TestWhatCountsAsAMatch:
    def test_a_plain_user_message_matches_case_insensitively(self, tmp_path):
        p = _write(tmp_path, "a.jsonl", [_user("Where did Q3 REVENUE land?")])
        hit, _ = scan_file(p, "revenue", key="a")
        assert hit and hit.role == "user"
        assert "REVENUE" in hit.snippet
        assert hit.line_no == 1

    def test_an_assistant_text_block_matches(self, tmp_path):
        p = _write(tmp_path, "a.jsonl", [_assistant([{"type": "text", "text": "The margin fell in June."}])])
        hit, _ = scan_file(p, "margin", key="a")
        assert hit and hit.role == "assistant"

    def test_a_tool_result_body_matches(self, tmp_path):
        p = _write(
            tmp_path,
            "a.jsonl",
            [_user([{"type": "tool_result", "content": [{"type": "text", "text": "permission denied"}]}])],
        )
        hit, _ = scan_file(p, "permission denied", key="a")
        assert hit is not None

    def test_the_json_plumbing_is_not_searchable(self, tmp_path):
        """Every line carries `"type":"user"`; a search for it must not hit
        all of them. This is the whole reason the scanner parses."""
        p = _write(tmp_path, "a.jsonl", [_user("nothing to see"), _assistant([{"type": "text", "text": "quiet"}])])
        hit, _ = scan_file(p, "assistant", key="a")
        assert hit is None

    def test_a_needle_that_json_would_escape_still_matches(self, tmp_path):
        """The raw-line prefilter is only correct for characters JSON leaves
        alone; a quoted needle must fall back to parsing, not silently miss."""
        p = _write(tmp_path, "a.jsonl", [_user('she said "ship it" and left')])
        hit, _ = scan_file(p, '"ship it"', key="a")
        assert hit is not None

    def test_an_accented_needle_still_matches(self, tmp_path):
        p = _write(tmp_path, "a.jsonl", [_user("dépenses par région")])
        hit, _ = scan_file(p, "région", key="a")
        assert hit is not None

    def test_a_corrupt_line_does_not_end_the_file(self, tmp_path):
        p = tmp_path / "a.jsonl"
        p.write_text("{not json at all\n" + json.dumps(_user("found me")) + "\n")
        hit, _ = scan_file(p, "found me", key="a")
        assert hit and hit.line_no == 2

    def test_the_snippet_is_one_readable_line(self, tmp_path):
        p = _write(tmp_path, "a.jsonl", [_user("a\n\n   b   \n" + "x" * 500 + " needle " + "y" * 500)])
        hit, _ = scan_file(p, "needle", key="a")
        assert hit and "\n" not in hit.snippet
        assert len(hit.snippet) <= 240 and "needle" in hit.snippet
        assert hit.snippet.startswith("…") and hit.snippet.endswith("…")


class TestTheScanStaysInsideItsBudget:
    def test_it_reports_every_file_it_read(self, tmp_path):
        items = [(f"s{i}", _write(tmp_path, f"{i}.jsonl", [_user("hello")])) for i in range(3)]
        report = scan(items, "hello")
        assert report.scanned_files == 3
        assert set(report.hits) == {"s0", "s1", "s2"}
        assert report.complete and report.stopped is None

    def test_the_file_cap_stops_it_and_says_so(self, tmp_path):
        items = [(f"s{i}", _write(tmp_path, f"{i}.jsonl", [_user("hello")])) for i in range(5)]
        report = scan(items, "hello", SearchLimits(max_files=2))
        assert report.scanned_files == 2
        assert len(report.hits) == 2
        assert report.stopped == "file_cap" and not report.complete

    def test_the_byte_budget_stops_it_and_says_so(self, tmp_path):
        items = [(f"s{i}", _write(tmp_path, f"{i}.jsonl", [_user("x" * 4000)])) for i in range(5)]
        report = scan(items, "nothing-here", SearchLimits(max_bytes=5000))
        assert report.stopped == "byte_cap"
        assert 0 < report.scanned_files < 5

    def test_the_deadline_stops_it_and_says_so(self, tmp_path):
        items = [(f"s{i}", _write(tmp_path, f"{i}.jsonl", [_user("hello")])) for i in range(5)]
        ticks = iter([0.0, 0.0, 1.0, 9.0, 9.0, 9.0])
        report = scan(items, "hello", SearchLimits(deadline_seconds=3.0), clock=lambda: next(ticks))
        assert report.stopped == "deadline"
        assert report.scanned_files < 5

    def test_the_budget_is_spent_in_the_callers_order(self, tmp_path):
        """What goes unread must be what the caller ranked last, or a partial
        scan is a random sample dressed as a ranking."""
        items = [(f"s{i}", _write(tmp_path, f"{i}.jsonl", [_user(f"item {i}")])) for i in range(5)]
        report = scan(items, "item", SearchLimits(max_files=2))
        assert set(report.hits) == {"s0", "s1"}

    def test_an_unreadable_file_is_counted_not_swallowed(self, tmp_path):
        good = _write(tmp_path, "good.jsonl", [_user("hello")])
        report = scan([("gone", tmp_path / "missing.jsonl"), ("good", good)], "hello")
        assert report.unreadable == 1
        assert set(report.hits) == {"good"}
        assert report.scanned_files == 1

    def test_an_empty_needle_reads_nothing(self, tmp_path):
        items = [("s", _write(tmp_path, "a.jsonl", [_user("hello")]))]
        report = scan(items, "")
        assert report.scanned_files == 0 and not report.hits
