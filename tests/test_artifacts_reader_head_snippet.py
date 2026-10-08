"""Tests for app.api.artifacts_reader's head-snippet insertion point.

`_insertion_point` decides where `_with_head_snippet` splices the AI-assistant
hint into a streamed document: right after `<head`, else `<html`, else the
doctype, else at the very top. All three patterns in `_INSERT_AFTER` turned
out to have the same quadratic shape on ordinary (non-adversarial) content --
see the ReDoS-hardening tests below for why.
"""

import random
import re
import time

from app.api.artifacts_reader import _insertion_point


class TestInsertionPoint:
    def test_after_head_tag(self):
        assert _insertion_point(b"<html><head>") == len(b"<html><head>")

    def test_head_wins_over_html_and_doctype(self):
        doc = b"<!doctype html><html><head>"
        assert _insertion_point(doc) == len(doc)

    def test_html_used_when_no_head(self):
        doc = b"<!doctype html><html>"
        assert _insertion_point(doc) == len(doc)

    def test_doctype_used_when_no_head_or_html(self):
        doc = b"<!doctype html>"
        assert _insertion_point(doc) == len(doc)

    def test_top_of_document_when_nothing_matches(self):
        assert _insertion_point(b"<p>hi</p>") == 0

    def test_header_element_is_not_head(self):
        doc = b"<header>nav</header><!doctype html>"
        assert _insertion_point(doc) == len(b"<header>nav</header><!doctype html>")

    def test_case_insensitive(self):
        assert _insertion_point(b"<HEAD>") == len(b"<HEAD>")
        assert _insertion_point(b"<!DOCTYPE html>") == len(b"<!DOCTYPE html>")

    def test_head_with_attributes(self):
        doc = b'<head data-x="1">'
        assert _insertion_point(doc) == len(doc)

    def test_head_followed_by_slash(self):
        # Self-closing-ish spelling: "<head/>" -- '/' is one of the allowed
        # boundary bytes right after "<head".
        doc = b"<head/>"
        assert _insertion_point(doc) == len(doc)


# --------------------------------------------------------------------------
# _insertion_point is linear (ReDoS hardening)
# --------------------------------------------------------------------------
#
# All three patterns in `_INSERT_AFTER` (`<head(?=[\s>/])[^>]*>`,
# `<html(?=[\s>/])[^>]*>`, `<!doctype[^>]*>`) go quadratic on ordinary content
# with no closing '>': `.search()` retries the same failed
# scan-to-end-of-buffer at every later occurrence of the opener. The buffer
# is capped at `_HEAD_SNIFF_BYTES` (16 KiB) plus up to one 256 KiB chunk, so
# the worst case is bounded per request (~272 KiB) but still costs real CPU
# on every GET of a document shaped this way -- and GET /p/{share_id} is
# reachable by anonymous link holders.

_CAP = 272 * 1024


class TestInsertionPointIsLinear:
    def test_many_doctype_occurrences_with_no_closing_bracket_stay_linear(self):
        hostile = (b"<!doctype" * (_CAP // 9))[:_CAP]
        started = time.monotonic()
        result = _insertion_point(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == 0

    def test_many_head_occurrences_with_no_closing_bracket_stay_linear(self):
        hostile = (b"<head " * (_CAP // 6))[:_CAP]
        started = time.monotonic()
        result = _insertion_point(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == 0

    def test_many_html_occurrences_with_no_closing_bracket_stay_linear(self):
        hostile = (b"<html " * (_CAP // 6))[:_CAP]
        started = time.monotonic()
        result = _insertion_point(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == 0

    def test_many_header_look_alikes_correctly_keep_scanning_past_all_of_them(self):
        # Each occurrence fails the boundary check (next byte is 'e', not one
        # of [\s>/]) cheaply, in both the old and new code -- not a timing
        # regression case, but a correctness one: the scan must keep looking
        # for a LATER, real "<head " rather than bailing out after the first
        # look-alike (a failed boundary check is not the same as "no '>'
        # anywhere", which IS a reason to stop).
        hostile = (b"<header" * (_CAP // 7))[:_CAP] + b"<head>"
        started = time.monotonic()
        result = _insertion_point(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == len(hostile)


# --------------------------------------------------------------------------
# The replacement reads every buffer exactly as the old regex did
# --------------------------------------------------------------------------

_OLD_INSERT_AFTER = (
    re.compile(rb"<head(?=[\s>/])[^>]*>", re.IGNORECASE),
    re.compile(rb"<html(?=[\s>/])[^>]*>", re.IGNORECASE),
    re.compile(rb"<!doctype[^>]*>", re.IGNORECASE),
)


def _old_insertion_point(prefix: bytes) -> int:
    for pattern in _OLD_INSERT_AFTER:
        match = pattern.search(prefix)
        if match:
            return match.end()
    return 0


_INSERTION_POINT_EDGE_CASES = [
    b"",
    b"<head>",
    b"<head",
    b"<head ",
    b"<head/>",
    b"<head\t>",
    b"<head\n>",
    b"<head\r>",
    b"<HEAD>",
    b"<Head>",
    b"<header>",
    b"<headx>",
    b"<head x='1'>",
    b"<head>x</head>",
    b"<html>",
    b"<html/>",
    b"<htmlx>",
    b"<HTML>",
    b"<!doctype html>",
    b"<!DOCTYPE html>",
    b"<!doctype>",
    b"<!doctypex>",
    b"no tags at all",
    b"<!doctype html><html><head>",
    b"<html><!doctype html><head>",
    b"<header><head>",
    b"<head><header>",
    b"<htmlfoo><head>",
    b"<>",
    b"<head><head>",
    b"garbage<head garbage>more",
]


class TestInsertionPointMatchesTheOldRegex:
    """Removing the unbounded `[^>]*` scans-to-end-of-buffer was a change of
    algorithm, not of behaviour, so the OLD patterns are the oracle: the edge
    cases above, plus 10,000 mostly-well-formed documents (real head/html/
    doctype markers, sometimes corrupted or left unclosed) and 4,000
    pure-soup ones over the bytes that matter."""

    def test_insertion_point_matches_the_old_regex(self):
        rng = random.Random(70117)
        structured = [_insertion_point_candidate(rng) for _ in range(10_000)]
        soup_alphabet = [b"<", b">", b"head", b"html", b"doctype", b"!", b"/", b" ", b"\t", b"\n", b"x"]
        soup = [b"".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 25))) for _ in range(4_000)]

        nonzero = 0
        for doc in _INSERTION_POINT_EDGE_CASES + structured + soup:
            expected = _old_insertion_point(doc)
            nonzero += expected != 0
            assert _insertion_point(doc) == expected, repr(doc)
        assert nonzero > 500, "the generator stopped producing matches; the comparison proves little"


_MARKERS = [b"head", b"HEAD", b"Head", b"html", b"HTML", b"header", b"!doctype", b"!DOCTYPE"]
_BOUNDARY_BYTES = [b" ", b"\t", b"\n", b"\r", b">", b"/", b"x", b""]


def _insertion_point_candidate(rng: random.Random) -> bytes:
    """A mostly-well-formed `<marker...>`, sometimes corrupted at the
    boundary or missing its closing '>', with 0-2 more markers around it."""
    parts = []
    for _ in range(rng.randint(1, 3)):
        marker = rng.choice(_MARKERS)
        boundary = rng.choice(_BOUNDARY_BYTES)
        attrs = rng.choice([b"", b"x", b" x='1'"])
        closer = b"" if rng.random() < 0.15 else b">"
        parts.append(b"<" + marker + boundary + attrs + closer)
        parts.append(rng.choice([b"", b"x", b" "]))
    return b"".join(parts)
