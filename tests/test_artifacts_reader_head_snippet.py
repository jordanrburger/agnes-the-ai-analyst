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

import pytest

from app.api.artifacts_reader import _insertion_point


class TestInsertionPoint:
    def test_top_of_document_when_nothing_matches(self):
        assert _insertion_point(b"<p>hi</p>") == 0

    def test_header_element_is_not_head(self):
        doc = b"<header>nav</header><!doctype html>"
        assert _insertion_point(doc) == len(b"<header>nav</header><!doctype html>")

    def test_case_insensitive(self):
        assert _insertion_point(b"<HEAD>") == len(b"<HEAD>")
        assert _insertion_point(b"<!DOCTYPE html>") == len(b"<!DOCTYPE html>")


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
    @pytest.mark.parametrize(
        ("opener", "tail"),
        [
            pytest.param(b"<!doctype", b"", id="doctype"),
            pytest.param(b"<head ", b"", id="head"),
            pytest.param(b"<html ", b"", id="html"),
            pytest.param(b"<header", b"<head>", id="header_look_alikes_then_real_head"),
        ],
    )
    def test_repeated_unclosed_opener_stays_linear(self, opener, tail):
        hostile = (opener * (_CAP // len(opener)))[:_CAP] + tail
        started = time.monotonic()
        result = _insertion_point(hostile)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == (len(hostile) if tail else 0)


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
    b"<html><head>",
    b"<!doctype html><html>",
    b'<head data-x="1">',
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


class TestPaperForDocumentsWithoutDarkMode:
    @staticmethod
    def _served(doc: bytes, paper: bool) -> bytes:
        from app.api.artifacts_reader import _with_head_snippet

        return b"".join(_with_head_snippet(iter([doc]), b"<!--ai-->", paper=paper))

    def test_a_hand_written_page_gets_white_paper_in_the_viewer(self):
        served = self._served(b"<!doctype html><html><head><style>body{color:#222}</style></head><body>x</body>", True)
        assert b"background:#fff;color-scheme:light" in served
        assert served.index(b"<!--ai-->") < served.index(b"background:#fff")

    def test_a_page_that_declares_dark_mode_keeps_its_own_look(self):
        served = self._served(b"<html><head><style>:root{color-scheme:light dark}</style></head></html>", True)
        assert b"background:#fff" not in served

    def test_a_page_with_a_dark_media_query_keeps_its_own_look(self):
        served = self._served(
            b"<head><style>@media (prefers-color-scheme: dark){body{color:#eee}}</style></head>", True
        )
        assert b"background:#fff" not in served

    def test_a_page_on_a_design_system_keeps_its_own_look(self):
        served = self._served(b'<head><link rel="stylesheet" href="/ds/ds_abc/css?v=2"></head>', True)
        assert b"background:#fff" not in served

    def test_outside_the_viewer_nothing_is_added(self):
        served = self._served(b"<head><style>body{color:#222}</style></head>", False)
        assert b"background:#fff" not in served
