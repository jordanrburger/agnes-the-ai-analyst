"""`_disclose_image_placeholders` reads a converted document's image-loss markers in linear
time.

The combined pattern it used to walk, `_IMAGE_MARKER_RE`, had four alternatives:

    <!--\\s*Slide number:\\s*(?P<slide>\\d+)\\s*-->
    |^#{1,6}[ \\t]+(?P<heading>[^\\n]+)$
    |!\\[[^\\]]*\\]\\((?P<b64>data:[\\w./+-]*;base64\\.\\.\\.)\\)
    |!\\[[^\\]]*\\]\\((?P<jpgname>\\w+\\.jpg)\\)

Every unbounded piece in the first two alternatives (`\\s*`, `\\d+`, `[^\\n]+`) is a run of a
NARROW character class that a repeated opener always terminates immediately — measured up to
160,000 characters of nothing but unclosed openers, under 2 ms either way. Those two are not
what made this quadratic; this file's timing tests lock that finding in rather than just
asserting it in a comment.

`[^\\]]*` in the last two alternatives is different: its excluded set is a single character
(`]`), so it happily consumes the `!` and `[` of the NEXT `![` too. A document made of many
`![` with no `]` anywhere telescopes — every one's search for `]` re-scans everything the one
before it had already ruled out (2,000 of them: 4.5 ms; 16,000: 284 ms, quadrupling per
doubling). The text is a caller's own converted upload (any tier-1 document a Collections
upload or a SharePoint crawl can produce), and Python's `re` holds the GIL for the whole
match, so a worker thread does not save the caller (security playbook, section 5). Both image
alternatives are now matched by `_image_link_markers`, which lists every `]` position once
and looks up each `![`'s own closer with a bisection instead of a fresh scan each time — the
same "list valid closers once, then bisect" idea PR #2929 used for `_strip_emphasis` in
`app/api/builder_core.py`. That also fixes a shape a plain `str.find` in the regex's place
would not: many `![` sharing ONE distant `]` still re-walks the gap from every earlier
occurrence with `str.find`, but costs only `O(log n)` per lookup against a precomputed list.

A second, less obvious repeat-scan lurks past the bisection: when that shared `]` IS followed
by `(`, every one of those `![` also lands on the SAME tail position for the `_B64_TAIL_RE`/
`_JPGNAME_TAIL_RE` check — and unlike the bracket search, `\\w+`/`[\\w./+-]*` inside those two
patterns are ordinary backtracking quantifiers, so a long run that doesn't end in `.jpg)`/
`;base64...)` costs as much per attempt as the old `[^\\]]*` did (adversarial review finding:
16,000 of them sharing a 16,000-character non-matching tail — 0.54 s; 32,000 — 2.2 s). The tail
check is memoized by its own start position for the same reason the bracket search is bisected
against a precomputed list: once any one `![` has paid for that backtrack, every other one
sharing the same position gets the answer for free.
"""

from __future__ import annotations

import random
import re
import time

import pytest

from src.ingest import convert

# ── linear time ──────────────────────────────────────────────────────────

_N = 100_000
#: Large enough that a plain `str.find` per `![` occurrence (still O(n²) on a shared distant
#: closer, just with a smaller constant than the old regex) would clearly miss the bound
#: below, while the bisected implementation stays well under it.
_LARGE_N = 600_000


class TestDiscloseImagePlaceholdersIsLinear:
    def test_many_unclosed_image_openers_stay_linear(self):
        """No `]` anywhere: every `![` fails, and (proven in the module docstring above)
        the search stops permanently once the FIRST one does — never re-scanned by a later
        occurrence sharing the same "nothing left" answer."""
        hostile = "![" * _N

        started = time.monotonic()
        out, count = convert._disclose_image_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s"
        assert (out, count) == (hostile, 0)

    def test_many_image_openers_sharing_one_distant_closer_stay_linear(self):
        """A single `]` at the very end is reachable from every `![` — the shape a plain
        `str.find` standing in for `[^\\]]*` (no precomputed positions, no bisection) would
        STILL be quadratic on, since each earlier occurrence would re-walk the same gap to
        reach it, just with a far smaller constant than the old regex: measured separately,
        that alternative takes 1.5 s at 300,000 of these and 16 s at 1,000,000, growing
        cleanly with the square, against this implementation's 0.03 s and 0.11 s. None of
        them has a `(` right after the `]` (there is nothing after it at all), so none is a
        match — this uses a LARGER n than the module's other timing tests specifically to
        keep that distinction visible within the bound below."""
        hostile = "![" * _LARGE_N + "]"

        started = time.monotonic()
        out, count = convert._disclose_image_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s"
        assert (out, count) == (hostile, 0)

    def test_many_real_image_matches_around_one_shared_far_closer_stay_linear_and_correct(self):
        """A single alt-text group whose own CONTENT happens to be `n` repetitions of `![`
        (legal — alt text is any non-`]` character), immediately followed by a valid
        `(name.jpg)` tail once the one real `]` is reached — so unlike the two cases above,
        this one exercises the bisection landing on a REAL match, not just a fast rejection,
        while staying just as linear."""
        hostile = "<!-- Slide number: 1 -->\n" + "![" * _N + "](x.jpg)\n"

        started = time.monotonic()
        out, count = convert._disclose_image_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s"
        assert count == 1
        assert "x.jpg" not in out
        assert "[image 1 of 1 in this document — not indexed, slide 1]" in out

    def test_many_valid_separate_image_matches_stay_linear(self):
        """`n` SEPARATE, individually valid, individually disclosable images — the case
        with the most actual work per character, as a sanity check that the fast path for
        `n` non-matches above is not the only thing that got faster."""
        hostile = "<!-- Slide number: 1 -->\n" + "![a](x.jpg)\n" * _N

        started = time.monotonic()
        out, count = convert._disclose_image_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s"
        assert count == _N
        assert "x.jpg" not in out
        assert f"[image {_N} of {_N} in this document — not indexed, slide 1]" in out

    @pytest.mark.parametrize("fill", [" ", "\n", " \n", "\t"], ids=["spaces", "newlines", "mixed", "tabs"])
    def test_an_unclosed_slide_comment_followed_by_whitespace_stays_linear(self, fill):
        """The `\\s*` before `Slide number:` — NOT the piece this file's module docstring
        says was ever the problem, but cheap to lock in now that this function is being
        rewritten anyway."""
        hostile = "<!--" + fill * _N + "x"

        started = time.monotonic()
        out, count = convert._disclose_image_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s"
        assert (out, count) == (hostile, 0)

    def test_many_unclosed_headings_stay_linear(self):
        """The heading branch, `^#{1,6}[ \\t]+[^\\n]+$` — also not the problem piece, also
        cheap to lock in here."""
        hostile = "#\n" * _N  # no space after '#': the branch fails immediately, every line

        started = time.monotonic()
        out, count = convert._disclose_image_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s"
        assert (out, count) == (hostile, 0)

    def test_many_image_openers_sharing_one_far_closer_with_a_long_non_matching_tail_stays_linear(self):
        """Every `![` bisects to the SAME `]`, which IS followed by `(` — so unlike
        `test_many_image_openers_sharing_one_distant_closer_stay_linear` above, the tail-match
        attempt (`_B64_TAIL_RE`, then `_JPGNAME_TAIL_RE`) is actually reached. Neither matches
        (no `data:`, and `\\w+` never reaches `.jpg)`), but `\\w+` backtracking through the `w`
        run before giving up is exactly as expensive per attempt as the old `[^\\]]*` was — and
        every one of the `n` openers reaches the SAME `tail_start`, so repeating that attempt
        `n` times is quadratic all over again unless it is cached per `tail_start`."""
        hostile = "![" * _N + "](" + "w" * _N + ")"

        started = time.monotonic()
        out, count = convert._disclose_image_placeholders(hostile)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s"
        assert (out, count) == (hostile, 0)


# ── the replacement finds the same markers the regex did ───────────────────

_OLD_IMAGE_MARKER_RE = re.compile(
    r"<!--\s*Slide number:\s*(?P<slide>\d+)\s*-->"
    r"|^#{1,6}[ \t]+(?P<heading>[^\n]+)$"
    r"|!\[[^\]]*\]\((?P<b64>data:[\w./+-]*;base64\.\.\.)\)"
    r"|!\[[^\]]*\]\((?P<jpgname>\w+\.jpg)\)",
    re.MULTILINE,
)
_OLD_MAX_LOCATION_HEADING_CHARS = 80


def _old_match_is_the_whole_line(text: str, m: re.Match[str]) -> bool:
    line_start = text.rfind("\n", 0, m.start()) + 1
    line_end = text.find("\n", m.end())
    line_end = len(text) if line_end == -1 else line_end
    return text[line_start:line_end].strip() == m.group(0).strip()


def _old_disclose_image_placeholders(text: str) -> tuple[str, int]:
    """`_disclose_image_placeholders` as it was while `_IMAGE_MARKER_RE` was still one
    combined regex with `[^\\]]*` in it. Kept HERE, as the oracle the replacement is compared
    with, never imported from the module under test."""
    matches = list(_OLD_IMAGE_MARKER_RE.finditer(text))
    saw_slide_marker = any(m.group("slide") is not None for m in matches)

    def _is_disclosable_image(m: re.Match[str]) -> bool:
        if m.group("slide") is not None or m.group("heading") is not None:
            return False
        if m.group("jpgname") is not None:
            if not saw_slide_marker:
                return False
            if not _old_match_is_the_whole_line(text, m):
                return False
        return True

    total = sum(1 for m in matches if _is_disclosable_image(m))
    if total == 0:
        return text, 0

    out: list[str] = []
    last_end = 0
    current_slide: str | None = None
    current_heading: str | None = None
    ordinal = 0
    for m in matches:
        out.append(text[last_end : m.start()])
        last_end = m.end()
        if m.group("slide") is not None:
            current_slide = m.group("slide")
            current_heading = None
            out.append(m.group(0))
            continue
        if m.group("heading") is not None:
            heading_text = (
                m.group("heading").strip()[:_OLD_MAX_LOCATION_HEADING_CHARS].replace("[", "(").replace("]", ")")
            )
            current_heading = heading_text
            out.append(m.group(0))
            continue
        if m.group("jpgname") is not None and not _is_disclosable_image(m):
            out.append(m.group(0))
            continue
        ordinal += 1
        if current_slide is not None:
            current_location: str | None = f"slide {current_slide}"
        elif current_heading is not None:
            current_location = f'in section "{current_heading}"'
        else:
            current_location = None
        location = f", {current_location}" if current_location else ""
        out.append(f"[image {ordinal} of {total} in this document — not indexed{location}]")
    out.append(text[last_end:])
    return "".join(out), total


_EDGE_CASES = [
    "",
    "no markers here at all",
    "<!-- Slide number: 1 -->",
    "<!-- Slide number: 1 -->\n![](Picture1.jpg)",
    "<!-- Slide number: 1 -->\n![](Picture1.jpg)\n<!-- Slide number: 2 -->\n![](Picture2.jpg)",
    "# Heading\n![](data:image/png;base64...)",
    "# Heading\n\n![](data:image/png;base64...)\n\nmore text",
    "![](logo.jpg)",  # no slide marker anywhere: ordinary HTML image link, untouched
    "<!-- Slide number: 1 -->\n![](logo.jpg)",
    "<!-- Slide number: 1 -->\ntext with ![inline](logo.jpg) in it",  # not the whole line
    "![alt text with ] inside is impossible, but nested brackets: [x](logo.jpg)",
    "![](x.jpg)![](y.jpg)",  # two adjacent, same line -- neither is the whole line once slid
    "<!-- Slide number: 1 -->\n![](x.jpg)\n![](y.jpg)\n",
    "![]()",  # empty alt, empty target
    "![](",  # unclosed paren
    "![]",  # no paren at all
    "![",  # bare opener
    "![]()![]()",
    "<!-- Slide number: -->",  # no digits: not a real slide marker
    "<!-- Slide number: 1a -->",  # trailing junk after digits
    "<!--Slide number:1-->",  # no whitespace at all
    "<!--  Slide number:   12345   -->",  # lots of whitespace
    "#NoSpaceAfterHash",
    "####### seven hashes, one too many",
    "# \n",  # heading marker with empty text
    "data:image/png;base64...",  # base64 shape with no `![...]()` wrapper at all
    "![a](data:image/png;base64...)",
    "![a](data:image/png;base64...x)",  # trailing junk after the base64 marker
    "![a](DATA:image/png;BASE64...)",  # case matters: not IGNORECASE
    "![a](x.JPG)",  # case matters here too
    "![a](x.jpeg)",  # not .jpg
    "![a](x.jpg extra)",  # trailing junk inside the parens
    "![a][b](x.jpg)",  # reference-style noise before the real link
    "text\n# Heading 1\nmore\n## Heading 2\n![](data:image/png;base64...)\n",
    "<!-- Slide number: 1 -->\n# Slide Title\n![](Picture1.jpg)\n<!-- Slide number: 2 -->\n![](Picture2.jpg)",
    "x" * 100 + "\n# " + "y" * 100 + "\n![](data:image/png;base64...)",
    # An unfinished `![` inside a heading/slide line: the heading/slide match claims that
    # line first, so the REAL image link after it must still be found (Devin review finding
    # on this PR: an independent image scan starting at the unfinished `![` swallowed the
    # real link into one wrong, oversized match instead).
    "# ![x\n![y](data:x;base64...)",
    "# ![x\n![y](y.jpg)",
    "<!-- Slide number: 1 -->\n![x\n![y](y.jpg)",
    "# a ![b\nc\n![d](e.jpg)",
    "## ![x](\n![y](data:z;base64...)",
]

_ALPHABET = [
    "<!--",
    "-->",
    "Slide number:",
    "Slide number: 1",
    "1",
    "12",
    "\n",
    " ",
    "\t",
    "#",
    "##",
    "###",
    "x",
    "heading text",
    "![",
    "]",
    "(",
    ")",
    "data:image/png;base64...",
    "base64",
    "x.jpg",
    "x.JPG",
    "x.jpeg",
    "a",
    "alt",
]

#: Pure token soup (`_ALPHABET` above) very rarely lines up into a complete `![...](...)` by
#: chance, so it mostly exercises near-misses. A small STRUCTURED generator (same idea as
#: `_claim_block`/`_claim_line` in `tests/test_chat_sources_verdict.py`) fills in the cases
#: where a real disclosure happens, so the comparison also covers the state-machine part of
#: `_disclose_image_placeholders` — slide/heading tracking, the jpgname gate — not just
#: whether a lone image link parses.
_PREFIXES = ["", "", "<!-- Slide number: 1 -->\n", "<!-- Slide number: 42 -->\n", "# Heading\n", "## H\n\n"]
_ALT_TEXTS = ["", "a", "alt text", "a b", "![nested](y.jpg)", "a\nb", "x" * 90]
_TAILS = [
    "data:image/png;base64...",
    "data:image/png;base64...x",
    "data:image/png;base64",
    "x.jpg",
    "x.JPG",
    "x.jpeg",
    "x jpg",
    "",
    "data:x;base64...",
]
_SEPS = ["\n", "", " ", "\n\n"]


def _structured_image_case(rng: random.Random) -> str:
    prefix = rng.choice(_PREFIXES)
    parts = [prefix]
    for _ in range(rng.randint(1, 3)):
        alt, tail, sep = rng.choice(_ALT_TEXTS), rng.choice(_TAILS), rng.choice(_SEPS)
        parts.append(f"![{alt}]({tail}){sep}")
    return "".join(parts)


class TestDiscloseImagePlaceholdersReadsMarkersExactlyAsTheRegexDid:
    """Replacing the combined regex with a merge of one safe sub-regex and a bisected scanner
    was a change of algorithm, not of behaviour, so the OLD implementation is the oracle: the
    edge cases above, thousands of seeded strings over the pieces that matter (both marker
    openers/closers, both image-link shapes and their near-misses, and headings), and
    thousands more STRUCTURED documents that actually contain real image links."""

    def test_disclose_image_placeholders_gives_the_answers_the_regex_did(self):
        rng = random.Random(2947)
        soup = ["".join(rng.choice(_ALPHABET) for _ in range(rng.randint(0, 8))) for _ in range(8_000)]
        structured = [_structured_image_case(rng) for _ in range(8_000)]
        disclosed = 0
        for case in _EDGE_CASES + soup + structured:
            expected = _old_disclose_image_placeholders(case)
            disclosed += expected[1] > 0
            assert convert._disclose_image_placeholders(case) == expected, repr(case)
        assert disclosed > 1_000, "the fuzz alphabet stopped producing disclosures; the comparison proves little"

    def test_all_markers_reads_the_same_spans_and_kinds_the_regex_did(self):
        """One level down: `_all_markers`, reached through the module attribute rather than
        imported at the top, so a version of this module without it fails HERE with
        `AttributeError`, not at collection."""
        rng = random.Random(2948)
        soup = ["".join(rng.choice(_ALPHABET) for _ in range(rng.randint(0, 8))) for _ in range(8_000)]
        structured = [_structured_image_case(rng) for _ in range(8_000)]
        for case in _EDGE_CASES + soup + structured:
            expected = [(m.start(), m.end(), _old_kind(m), _old_value(m)) for m in _OLD_IMAGE_MARKER_RE.finditer(case)]
            got = [(mk.start, mk.end, mk.kind, mk.value) for mk in convert._all_markers(case)]
            assert got == expected, repr(case)


class TestAnImageAfterAnUnfinishedMarkerLineIsStillFound:
    """Devin review finding on this PR: an unfinished `![` inside a heading/slide line let
    `_image_link_markers` start a candidate INSIDE territory the heading/slide match already
    claims. The old combined regex never had this problem — once `.finditer` matches the
    heading, it resumes scanning from the heading's own end, so a `![` earlier than that is
    never tried fresh. Computing image candidates over the whole text independently of where
    the heading/slide matches fall can start one at a position the real scan would never
    revisit, and following `[^\\]]*`'s bisected closer from THERE can swallow a real, later
    image link into one wrong, oversized, non-matching span — losing it and its disclosure
    entirely rather than just misplacing it."""

    def test_a_real_image_after_an_unfinished_marker_in_a_heading_is_disclosed(self):
        text = "# ![x\n![y](data:x;base64...)"
        rewritten, count = convert._disclose_image_placeholders(text)
        assert count == 1
        assert "base64" not in rewritten
        # the heading text is "![x"; disclosure escaping turns its own '[' into '(' so the
        # location clause can never look like a second image marker
        assert '[image 1 of 1 in this document — not indexed, in section "!(x"]' in rewritten

    def test_a_real_image_after_an_unfinished_marker_in_a_slide_comment_is_disclosed(self):
        text = "<!-- Slide number: 1 -->\n![x\n![y](y.jpg)"
        rewritten, count = convert._disclose_image_placeholders(text)
        assert count == 1
        assert "y.jpg" not in rewritten
        assert "[image 1 of 1 in this document — not indexed, slide 1]" in rewritten


def _old_kind(m: re.Match[str]) -> str:
    for name in ("slide", "heading", "b64", "jpgname"):
        if m.group(name) is not None:
            return name
    raise AssertionError("no named group matched")


def _old_value(m: re.Match[str]) -> str:
    if m.group("slide") is not None:
        return m.group("slide")
    if m.group("heading") is not None:
        return m.group("heading")
    return ""
