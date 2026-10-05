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
        hit, _, _ = scan_file(p, "revenue", key="a")
        assert hit and hit.role == "user"
        assert "REVENUE" in hit.snippet
        assert hit.line_no == 1

    def test_an_assistant_text_block_matches(self, tmp_path):
        p = _write(tmp_path, "a.jsonl", [_assistant([{"type": "text", "text": "The margin fell in June."}])])
        hit, _, _ = scan_file(p, "margin", key="a")
        assert hit and hit.role == "assistant"

    def test_a_tool_result_body_matches(self, tmp_path):
        p = _write(
            tmp_path,
            "a.jsonl",
            [_user([{"type": "tool_result", "content": [{"type": "text", "text": "permission denied"}]}])],
        )
        hit, _, _ = scan_file(p, "permission denied", key="a")
        assert hit is not None

    def test_the_json_plumbing_is_not_searchable(self, tmp_path):
        """Every line carries `"type":"user"`; a search for it must not hit
        all of them. This is the whole reason the scanner parses."""
        p = _write(tmp_path, "a.jsonl", [_user("nothing to see"), _assistant([{"type": "text", "text": "quiet"}])])
        hit, _, _ = scan_file(p, "assistant", key="a")
        assert hit is None

    def test_a_needle_that_json_would_escape_still_matches(self, tmp_path):
        """The raw-line prefilter is only correct for characters JSON leaves
        alone; a quoted needle must fall back to parsing, not silently miss."""
        p = _write(tmp_path, "a.jsonl", [_user('she said "ship it" and left')])
        hit, _, _ = scan_file(p, '"ship it"', key="a")
        assert hit is not None

    def test_an_accented_needle_still_matches(self, tmp_path):
        p = _write(tmp_path, "a.jsonl", [_user("dépenses par région")])
        hit, _, _ = scan_file(p, "région", key="a")
        assert hit is not None

    def test_a_corrupt_line_does_not_end_the_file(self, tmp_path):
        p = tmp_path / "a.jsonl"
        p.write_text("{not json at all\n" + json.dumps(_user("found me")) + "\n")
        hit, _, _ = scan_file(p, "found me", key="a")
        assert hit and hit.line_no == 2

    def test_the_snippet_is_one_readable_line(self, tmp_path):
        p = _write(tmp_path, "a.jsonl", [_user("a\n\n   b   \n" + "x" * 500 + " needle " + "y" * 500)])
        hit, _, _ = scan_file(p, "needle", key="a")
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


class TestABudgetIsEnforcedInsideAFileToo:
    """Review of #2686. The caps were checked only BETWEEN transcripts, so a
    scan sitting at 63 MiB of a 64 MiB budget could still read most of a
    50 MiB upload before the next check — and one slow file could outlive
    the deadline entirely. And `len()` over decoded text is not a count of
    bytes: every multi-byte transcript spent more budget than it reported."""

    def test_a_single_file_cannot_exceed_the_remaining_budget(self, tmp_path):
        big = _write(tmp_path, "big.jsonl", [_user("x" * 2000) for _ in range(50)])
        hit, read, stopped = scan_file(big, "nothing-here", key="big", max_bytes=5000)
        assert stopped == "byte_cap"
        assert hit is None
        # A couple of lines of overshoot is the granularity; a whole file is not.
        assert read < 10_000 < big.stat().st_size

    def test_the_deadline_interrupts_a_long_file(self, tmp_path):
        big = _write(tmp_path, "big.jsonl", [_user("hello") for _ in range(4000)])
        ticks = iter([0.0] + [99.0] * 50)
        hit, _, stopped = scan_file(
            big, "not-in-here", key="big", deadline_at=1.0, clock=lambda: next(ticks)
        )
        assert stopped == "deadline" and hit is None

    def test_bytes_are_counted_as_bytes_not_characters(self, tmp_path):
        """A file of multi-byte text must report its real size, or the cap is
        a promise the reader cannot keep."""
        p = _write(tmp_path, "jp.jsonl", [_user("これは日本語のセッションです")])
        _, read, _ = scan_file(p, "no-match", key="jp")
        assert read == p.stat().st_size

    def test_a_file_stopped_part_way_does_not_count_as_scanned(self, tmp_path):
        """It was not searched: counting it would let `complete` certify an
        answer nobody looked for."""
        small = _write(tmp_path, "a.jsonl", [_user("hello")])
        big = _write(tmp_path, "b.jsonl", [_user("y" * 3000) for _ in range(20)])
        report = scan([("a", small), ("b", big)], "hello", SearchLimits(max_bytes=4000))
        assert report.scanned_files == 1  # only the small one
        assert report.stopped == "byte_cap"
        assert not report.complete

    def test_the_whole_scan_still_stops_between_files_on_the_file_cap(self, tmp_path):
        items = [(f"s{i}", _write(tmp_path, f"{i}.jsonl", [_user("hello")])) for i in range(4)]
        report = scan(items, "hello", SearchLimits(max_files=2))
        assert report.stopped == "file_cap" and report.scanned_files == 2


class TestCaseFoldingDoesNotLoseOrMisquoteMatches:
    """Review of #2686, twice over. Both bugs come from the same place:
    `casefold()` is not length-preserving and JSON is not byte-transparent,
    so neither the raw line nor the folded string can be used as a stand-in
    for the decoded original without saying why."""

    def test_an_escaped_character_that_folds_to_ascii_is_still_found(self, tmp_path):
        """`Straße` written as `Stra\\u00dfe` — which is what Python's own
        `json.dumps` emits — casefolds to `strasse`. The raw line contains
        no such string, so a raw-only prefilter drops the session."""
        p = tmp_path / "de.jsonl"
        p.write_text(json.dumps(_user("Hauptstraße 5 war die Adresse"), ensure_ascii=True) + "\n")
        assert "\\u00df" in p.read_text(), "the fixture must actually be escaped"
        hit, _, _ = scan_file(p, "hauptstrasse", key="de")
        assert hit is not None
        assert "Hauptstraße" in hit.snippet

    def test_an_escaped_slash_does_not_hide_a_match(self, tmp_path):
        """`/` is allowed in a needle and MAY arrive as `\\/`."""
        p = tmp_path / "s.jsonl"
        p.write_text('{"type":"user","message":{"role":"user","content":"see docs\\/metrics for it"}}\n')
        hit, _, _ = scan_file(p, "docs/metrics", key="s")
        assert hit is not None

    def test_the_snippet_quotes_the_match_after_an_expanding_fold(self, tmp_path):
        """A folded offset is not an offset into the original: every `ß`
        before the match slides the window one character right, which used
        to quote unrelated text — or nothing but an ellipsis."""
        text = "ß" * 100 + " the needle is here " + "x" * 300
        p = _write(tmp_path, "a.jsonl", [_user(text)])
        hit, _, _ = scan_file(p, "needle", key="a")
        assert hit is not None
        assert "needle" in hit.snippet

    def test_the_span_covers_the_whole_match_not_the_folded_length(self, tmp_path):
        """A needle that FOLDS longer than it is written must still be
        quoted whole."""
        p = _write(tmp_path, "a.jsonl", [_user("the word is Größe and that is all")])
        hit, _, _ = scan_file(p, "grösse", key="a")
        assert hit is not None
        assert "Größe" in hit.snippet

    def test_a_plain_ascii_line_still_takes_the_fast_path(self, tmp_path):
        """The correctness fix must not turn every line into a parse: a line
        with no unicode escape and no match is still dismissed on sight."""
        from src.session_search import _line_may_hide_a_match

        assert not _line_may_hide_a_match('{"type":"user","message":{"content":"plain ascii\\nwith a newline"}}')
        assert _line_may_hide_a_match('{"content":"Stra\\u00dfe"}')


def test_codex_tool_output_and_arguments_are_searchable():
    from src.session_search import _texts

    output = {"type": "response_item", "payload": {"type": "function_call_output", "output": "total invoice-784"}}
    assert list(_texts(output)) == [("tool", "total invoice-784")]
    structured = {
        "type": "response_item",
        "payload": {"type": "function_call_output", "output": {"content": "exit 0\ninvoice-785"}},
    }
    assert ("tool", "exit 0\ninvoice-785") in list(_texts(structured))
    message = {
        "type": "response_item",
        "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hi"}]},
    }
    assert list(_texts(message)) == [("assistant", "hi")]
    assert list(_texts({"type": "response_item", "payload": {"type": "function_call_output", "output": 7}})) == []
    custom = {
        "type": "response_item",
        "payload": {"type": "custom_tool_call_output", "output": [{"type": "input_text", "text": "invoice-786"}]},
    }
    assert list(_texts(custom)) == [("tool", "invoice-786")]
    strings = {"type": "response_item", "payload": {"type": "function_call_output", "output": ["a", "invoice-787"]}}
    assert list(_texts(strings)) == [("tool", "a"), ("tool", "invoice-787")]
