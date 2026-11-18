"""Bounded, on-demand text search over session transcripts.

The sessions browser could filter by *who*, *when* and *how it went*, but
never by *what it was about*: its `q` matched session ids and filenames,
which nobody knows by heart. The content lives in the JSONL transcripts on
disk, and this module is the only thing that reads them for search.

**On-demand, not indexed.** The alternative was a digest table keyed by
session, which would put raw conversation text into app-state — a privacy
decision this feature should not make on its own, and a second copy to keep
current. Scanning the files the operator has already narrowed to costs
nothing when nobody searches, and stays honest about what it did not read.

**Bounded, and it says so.** A window can hold more transcripts than anyone
should read in one request, so the scan stops at a file count, a byte budget
or a deadline — whichever comes first — and reports which. The caller turns
that into "searched 120 of 340", because a search that quietly stopped early
is indistinguishable from one that found nothing, and the second is a lie.

Pure: no DB, no HTTP, no config. It takes paths and a needle, and returns
what it found and what it did not get to.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Read budget for one search. Deliberately modest: this runs inside a web
#: request an operator is waiting on, and the marker makes a partial scan
#: legible rather than silent.
DEFAULT_MAX_FILES = 400
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_DEADLINE_SECONDS = 3.0

#: How much of the matched line to hand back, and how much sits either side
#: of the match inside it.
_SNIPPET_CONTEXT = 70
_SNIPPET_MAX = 220


@dataclass(frozen=True)
class SearchLimits:
    max_files: int = DEFAULT_MAX_FILES
    max_bytes: int = DEFAULT_MAX_BYTES
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS


@dataclass(frozen=True)
class Hit:
    """The first match in one transcript. One is enough to justify the row."""

    key: str
    snippet: str
    role: str | None
    line_no: int


@dataclass
class ScanReport:
    """What the scan found, and what it never looked at.

    `stopped` is the honesty marker: ``None`` means every candidate was read,
    so "no match" really means no match.
    """

    hits: dict[str, Hit] = field(default_factory=dict)
    scanned_files: int = 0
    scanned_bytes: int = 0
    unreadable: int = 0
    stopped: str | None = None

    @property
    def complete(self) -> bool:
        return self.stopped is None


def _snippet(text: str, at: int, needle_len: int) -> str:
    """One readable line around the match, whitespace collapsed."""
    start = max(0, at - _SNIPPET_CONTEXT)
    end = min(len(text), at + needle_len + _SNIPPET_CONTEXT)
    body = " ".join(text[start:end].split())
    if start > 0:
        body = "…" + body
    if end < len(text):
        body = body + "…"
    return body[:_SNIPPET_MAX]


def _locate(text: str, folded_needle: str) -> tuple[int, int] | None:
    """`(start, end)` of the match in `text`'s OWN offsets, or None.

    `str.casefold()` can change length — `ß` folds to `ss`, `ﬁ` to `fi` — so
    an index into the folded string is not an index into the original. Using
    one as the other slides the snippet right by one character per expansion
    before it, which for a chatty German transcript can quote text that has
    nothing to do with the match, or nothing but an ellipsis.

    The cheap fold decides IF there is a match; this walks the string once
    more, per character, only when there is one, to map the position back.
    """
    folded = text.casefold()
    at = folded.find(folded_needle)
    if at < 0:
        return None
    # folded position -> originating index in `text`
    start = end = None
    pos = 0
    for i, ch in enumerate(text):
        width = len(ch.casefold())
        if start is None and pos + width > at:
            start = i
        if pos >= at + len(folded_needle):
            end = i
            break
        pos += width
    if start is None:
        start = len(text)
    if end is None:
        end = len(text)
    return start, end


def snippet_for(text: str, term: str) -> str:
    folded = term.casefold()
    found = _locate(text, folded) if folded else None
    if found is None:
        return _snippet(text, 0, 0)
    return _snippet(text, found[0], found[1] - found[0])


def _texts(obj: Any, rated_only: bool = False) -> Iterable[tuple[str | None, str]]:
    """`(role, text)` pairs a human would call the conversation.

    Deliberately narrow: message content and tool-result text. Matching the
    raw JSON instead would let a search for "user" hit every line's own
    `"type":"user"`, and a search for "error" hit half the tool plumbing.
    """
    if not isinstance(obj, dict):
        return
    if obj.get("type") == "response_item":
        payload = obj.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "message":
            role = payload.get("role")
            content = payload.get("content")
            if isinstance(content, list):
                for item in content:
                    if (
                        isinstance(item, dict)
                        and item.get("type") in ("input_text", "output_text")
                        and isinstance(item.get("text"), str)
                    ):
                        yield role, item["text"]
        elif isinstance(payload, dict) and payload.get("type") in ("function_call_output", "custom_tool_call_output"):
            output = payload.get("output")
            if isinstance(output, dict):
                output = output.get("content")
            if isinstance(output, str):
                yield "tool", output
            elif isinstance(output, list):
                for item in output:
                    if isinstance(item, str):
                        yield "tool", item
                    elif isinstance(item, dict) and isinstance(item.get("text"), str):
                        yield "tool", item["text"]
        return
    message = obj.get("message")
    if isinstance(message, dict):
        role = message.get("role") or obj.get("type")
        content = message.get("content")
        if isinstance(content, str):
            yield role, content
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, str):
                    yield role, block
                elif isinstance(block, dict):
                    if isinstance(block.get("text"), str):
                        yield role, block["text"]
                    # A tool result carries its own nested content.
                    inner = block.get("content")
                    if isinstance(inner, str):
                        yield role, inner
                    elif isinstance(inner, list):
                        for sub in inner:
                            if isinstance(sub, dict) and isinstance(sub.get("text"), str):
                                yield role, sub["text"]
    if rated_only:
        return
    for key in ("summary", "text"):
        value = obj.get(key)
        if isinstance(value, str):
            yield obj.get("type"), value


def search_turns(turns: Iterable[Any], needle: str) -> tuple[str, str | None] | None:
    folded = needle.casefold()
    for turn in turns:
        for role, text in _texts(turn):
            span = _locate(text, folded)
            if span is not None:
                return _snippet(text, span[0], span[1] - span[0]), role
    return None


def _raw_prefilter_is_safe(needle: str) -> bool:
    """True when a raw-line miss COULD prove a decoded miss, for this needle.

    JSON escapes `"`, `\\` and the control characters; every other ASCII
    character survives verbatim, and so does any run of them. A needle made
    only of such characters cannot hide inside an escape. Anything else (a
    quote, a newline, an accent that may arrive as `\\u00e9`) falls back to
    parsing every line.

    Necessary but not sufficient on its own — see `_line_may_hide_a_match`,
    which decides the same question for the LINE.
    """
    return all(32 <= ord(c) < 127 and c not in '"\\' for c in needle)


def _line_may_hide_a_match(line: str) -> bool:
    """True when this raw line must be PARSED before it can be dismissed.

    The prefilter's proof has two halves and the needle is only one of them:
    a `\\uXXXX` escape decodes to a character that is not in the raw text at
    all, and case folding can then turn it into ASCII the needle matches —
    `Stra\\u00dfe` decodes to `Straße`, which casefolds to `strasse`. A
    serializer that escapes non-ASCII (Python's `json.dumps` does by default)
    therefore hides ordinary ASCII matches from any raw comparison. `\\/` is
    the same hazard for `/`, which the needle IS allowed to contain.

    Every other escape (`\\n`, `\\t`, `\\"`, `\\\\`) decodes to a control
    character or to one the needle may not contain, so it cannot create a
    match the raw line lacks — and a literal non-ASCII character is present
    in the raw bytes, where `casefold()` reaches it exactly as it does in the
    decoded text. Those lines keep the fast path.
    """
    return "\\u" in line or "\\/" in line


#: How often a long file checks the clock. Checking every line costs a
#: syscall per line; checking never means one 50 MiB transcript can outlive
#: the whole request's deadline.
_CLOCK_EVERY_LINES = 512


def scan_file(
    path: Path,
    needle: str,
    *,
    key: str,
    max_bytes: int | None = None,
    deadline_at: float | None = None,
    rated_only: bool = False,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[Hit | None, int, str | None]:
    """Search one transcript. Returns `(hit or None, bytes read, stop reason)`.

    The budgets are enforced INSIDE the file, not only between files: an
    upload may be tens of megabytes, so a scan that only checked its limits
    between transcripts could read most of another one past a budget it had
    already spent — and a single slow file could outlive the deadline
    entirely. `max_bytes` is what this file may still read; `deadline_at` is
    a `clock()` reading, not a duration.

    Bytes are counted as bytes. The file is read binary and decoded per line
    precisely so `len()` is not a count of decoded characters, which
    understates every multi-byte UTF-8 transcript — the budget would then be
    a promise the reader cannot keep for a Japanese or emoji-heavy session.

    Never raises for content: a truncated or non-JSON line is skipped, on the
    grounds that one bad line in a transcript is not a reason to refuse the
    other ten thousand.
    """
    folded = needle.casefold()
    prefilter = _raw_prefilter_is_safe(needle)
    read = 0
    with path.open("rb") as fh:
        for line_no, raw in enumerate(fh, start=1):
            if max_bytes is not None and read >= max_bytes:
                return None, read, "byte_cap"
            if deadline_at is not None and line_no % _CLOCK_EVERY_LINES == 0 and clock() >= deadline_at:
                return None, read, "deadline"
            read += len(raw)
            line = raw.decode("utf-8", errors="replace")
            if prefilter and not _line_may_hide_a_match(line) and folded not in line.casefold():
                continue
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            for role, text in _texts(obj, rated_only):
                span = _locate(text, folded)
                if span is not None:
                    start, end = span
                    hit = Hit(
                        key=key, snippet=_snippet(text, start, end - start), role=role, line_no=line_no
                    )
                    return hit, read, None
    return None, read, None


def scan(
    items: Sequence[tuple[str, Path]],
    needle: str,
    limits: SearchLimits | None = None,
    *,
    rated_only: bool = False,
    clock: Callable[[], float] = time.monotonic,
) -> ScanReport:
    """Search `items` in order until a match is found in each, or a limit hits.

    `items` is `(key, path)` in the caller's own ranking — the scan spends its
    budget from the top, so what goes unread is what the caller ranked last.
    """
    limits = limits or SearchLimits()
    report = ScanReport()
    if not needle:
        return report
    started = clock()
    for key, path in items:
        if report.scanned_files >= limits.max_files:
            report.stopped = "file_cap"
            break
        if report.scanned_bytes >= limits.max_bytes:
            report.stopped = "byte_cap"
            break
        if clock() - started >= limits.deadline_seconds:
            report.stopped = "deadline"
            break
        try:
            hit, read, stopped_in_file = scan_file(
                path,
                needle,
                key=key,
                max_bytes=max(0, limits.max_bytes - report.scanned_bytes),
                deadline_at=started + limits.deadline_seconds,
                clock=clock,
                rated_only=rated_only,
            )
        except OSError:
            # A missing or unreadable file is not "no match" — it is an
            # answer nobody gave, and the count says so.
            report.unreadable += 1
            continue
        report.scanned_bytes += read
        if stopped_in_file:
            # The file ran out of budget part-way: it was NOT searched, so it
            # does not count as scanned and the reason travels up.
            report.stopped = stopped_in_file
            break
        report.scanned_files += 1
        if hit is not None:
            report.hits[key] = hit
    return report
