"""Version diffing for artifacts.

Two versions of an artifact are compared over their most meaningful shared
representation: the original Markdown when both versions carry it, otherwise
the built HTML. Three renderings are produced, all with the standard library
only (``difflib``) -- no new dependencies, no external assets:

- ``"unified"`` -- a classic unified diff (``text/plain``) for machines and CLIs,
- ``"json"`` -- the unified diff plus add/remove counts (``application/json``),
- ``"html"`` -- a self-contained side-by-side page (``text/html``) for humans.

Both sides are size-guarded: anything above ``max_bytes`` or
:data:`MAX_DIFF_LINES` is refused with :class:`DiffError` (the API maps that
to 413). The byte cap alone never bounded the WORK, though:
``SequenceMatcher`` is quadratic -- and worse, through its recursion -- on
repetitive lines, so a few kilobytes of repeated lines could hold a CPU for
seconds. :func:`_opcodes` therefore hands ``SequenceMatcher`` only regions
small enough to be cheap whatever they contain (keeping difflib's exact
alignment for every small document), aligns larger regions on their common
prefix/suffix and on lines unique to both sides (patience-style anchors), and
spends a fixed work budget: a region left over once the budget is gone is
reported as one replaced block -- a coarser diff, never a wrong one.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) src/diff.py,
verbatim except that ``src.store.Envelope`` (a store-layer record) is
replaced by the storage-independent :class:`VersionText`.
"""

from __future__ import annotations

import bisect
import difflib
import html
import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

__all__ = ["MAX_DIFF_LINES", "DiffError", "VersionText", "compute_diff"]

#: Lines per side above which a diff is refused outright ("too large to
#: diff") -- the bound on the linear passes below.
MAX_DIFF_LINES = 100_000
#: A region is handed to ``SequenceMatcher`` only while ``len(a) * len(b)``
#: stays at or under this (e.g. 200 x 200 lines), so every small document
#: keeps difflib's exact alignment.
_MATCHER_MAX_CELLS = 40_000
#: Total work units one diff may spend. An anchor pass costs one unit per
#: line it visits; a ``SequenceMatcher`` region costs ``cells * min(n, m)``
#: -- its measured worst case on repetitive lines grows that way (~60 ms for
#: one 200 x 200 region, ~7 ns a unit). The budget therefore caps the whole
#: diff at a few hundred milliseconds of CPU; past it, the remaining regions are
#: reported as replaced blocks.
_WORK_BUDGET = 50_000_000

Opcode = tuple[str, int, int, int, int]

#: Rendering formats accepted by :func:`compute_diff`.
FORMATS = ("html", "unified", "json")

#: Unified-diff context lines.
_UNIFIED_CONTEXT = 3
#: Unchanged runs longer than this are collapsed in the side-by-side page.
_COLLAPSE_MIN_LINES = 8
#: Unchanged lines kept visible at each end of a collapsed run.
_COLLAPSE_CONTEXT = 3

_CONTENT_TYPES = {
    "html": "text/html; charset=utf-8",
    "unified": "text/plain; charset=utf-8",
    "json": "application/json",
}


class DiffError(Exception):
    """Raised when two versions cannot be diffed (unknown format, too large)."""


@dataclass(frozen=True)
class VersionText:
    """One version's comparable text -- storage-independent, pure data.

    ``queries`` is the raw ``queries.json`` text (wave 2, §4) when the version
    carries a data manifest, else ``None`` -- it never enters the content
    diff, only the separate ``queries_diff`` json field, since a query bundle
    change is a different kind of edit than the document's prose.
    """

    number: int
    html: str
    markdown: str | None = None
    queries: str | None = None


def _comparable(a: VersionText, b: VersionText) -> tuple[str, str, str]:
    """Pick the text to compare: Markdown when both sides have it, else HTML.

    Returns ``(kind, a_text, b_text)`` where ``kind`` is ``"markdown"`` or
    ``"html"``.
    """
    if isinstance(a.markdown, str) and isinstance(b.markdown, str):
        return "markdown", a.markdown, b.markdown
    return "html", a.html or "", b.html or ""


def _opcodes(a: list[str], b: list[str]) -> list[Opcode]:
    """``difflib``-compatible opcodes turning ``a`` into ``b``, in bounded work.

    A small pair goes straight to ``SequenceMatcher`` -- the exact alignment
    this module always produced. A larger one is split into regions: the
    common prefix and suffix match outright, lines occurring exactly once on
    each side are matched along their longest increasing run (the anchors of
    a patience diff), and the gaps between anchors are regions again. Only a
    region under :data:`_MATCHER_MAX_CELLS` ever reaches ``SequenceMatcher``,
    and every pass is charged to :data:`_WORK_BUDGET`; a region with no
    anchor, or one reached after the budget is spent, stays unmatched and so
    reads as one replaced block.
    """
    if len(a) * len(b) <= _MATCHER_MAX_CELLS:
        return [
            (str(tag), i1, i2, j1, j2)
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        ]
    blocks: list[tuple[int, int, int]] = []
    budget = _WORK_BUDGET
    stack = [(0, len(a), 0, len(b))]
    while stack:
        alo, ahi, blo, bhi = stack.pop()
        # Common prefix and suffix: each line is visited once over the whole
        # diff (it is matched and leaves every later region), so these loops
        # are linear in total and need no budget of their own.
        start_a, start_b = alo, blo
        while alo < ahi and blo < bhi and a[alo] == b[blo]:
            alo += 1
            blo += 1
        if alo > start_a:
            blocks.append((start_a, start_b, alo - start_a))
        end_a = ahi
        while ahi > alo and bhi > blo and a[ahi - 1] == b[bhi - 1]:
            ahi -= 1
            bhi -= 1
        if ahi < end_a:
            blocks.append((ahi, bhi, end_a - ahi))
        if alo == ahi or blo == bhi:
            continue
        cells = (ahi - alo) * (bhi - blo)
        if cells <= _MATCHER_MAX_CELLS:
            cost = cells * min(ahi - alo, bhi - blo)
            if cost > budget:
                continue
            budget -= cost
            matcher = difflib.SequenceMatcher(None, a[alo:ahi], b[blo:bhi], autojunk=False)
            blocks.extend((alo + i, blo + j, n) for i, j, n in matcher.get_matching_blocks() if n)
            continue
        size = (ahi - alo) + (bhi - blo)
        if size > budget:
            continue
        budget -= size
        anchors = _unique_anchors(a, b, alo, ahi, blo, bhi)
        if not anchors:
            continue  # nothing to align on: one replaced block
        prev_a, prev_b = alo, blo
        for i, j in anchors:
            stack.append((prev_a, i, prev_b, j))
            blocks.append((i, j, 1))
            prev_a, prev_b = i + 1, j + 1
        stack.append((prev_a, ahi, prev_b, bhi))
    return _blocks_to_opcodes(sorted(blocks), len(a), len(b))


def _unique_anchors(a: list[str], b: list[str], alo: int, ahi: int, blo: int, bhi: int) -> list[tuple[int, int]]:
    """``(i, j)`` pairs of lines occurring exactly once in ``a[alo:ahi]`` and
    once in ``b[blo:bhi]``, reduced to their longest run increasing in both
    -- so matching them never crosses two lines over each other."""
    count_a = Counter(a[alo:ahi])
    count_b = Counter(b[blo:bhi])
    where_b = {b[j]: j for j in range(blo, bhi) if count_b[b[j]] == 1}
    pairs = [(i, where_b[a[i]]) for i in range(alo, ahi) if count_a[a[i]] == 1 and a[i] in where_b]
    return _longest_increasing(pairs)


def _longest_increasing(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The longest subsequence of ``pairs`` (already increasing in ``i``) whose
    ``j`` increases too -- patience sorting, ``O(n log n)``."""
    tails: list[int] = []  # smallest j ending an increasing run of each length
    tail_at: list[int] = []  # index into pairs of that run's last element
    previous = [-1] * len(pairs)
    for k, (_i, j) in enumerate(pairs):
        pos = bisect.bisect_left(tails, j)
        if pos == len(tails):
            tails.append(j)
            tail_at.append(k)
        else:
            tails[pos] = j
            tail_at[pos] = k
        previous[k] = tail_at[pos - 1] if pos else -1
    run: list[tuple[int, int]] = []
    k = tail_at[-1] if tail_at else -1
    while k >= 0:
        run.append(pairs[k])
        k = previous[k]
    run.reverse()
    return run


def _blocks_to_opcodes(blocks: list[tuple[int, int, int]], len_a: int, len_b: int) -> list[Opcode]:
    """Sorted, non-overlapping matching blocks to ``get_opcodes()`` form."""
    merged: list[tuple[int, int, int]] = []
    for i, j, n in blocks:
        if merged and merged[-1][0] + merged[-1][2] == i and merged[-1][1] + merged[-1][2] == j:
            merged[-1] = (merged[-1][0], merged[-1][1], merged[-1][2] + n)
        else:
            merged.append((i, j, n))
    merged.append((len_a, len_b, 0))
    codes: list[Opcode] = []
    i = j = 0
    for ai, bj, size in merged:
        if i < ai and j < bj:
            codes.append(("replace", i, ai, j, bj))
        elif i < ai:
            codes.append(("delete", i, ai, j, bj))
        elif j < bj:
            codes.append(("insert", i, ai, j, bj))
        i, j = ai + size, bj + size
        if size:
            codes.append(("equal", ai, i, bj, j))
    return codes


def _stats(codes: list[Opcode]) -> tuple[int, int]:
    """(added, removed) line counts from a pair's opcodes."""
    added = removed = 0
    for tag, i1, i2, j1, j2 in codes:
        if tag == "replace":
            removed += i2 - i1
            added += j2 - j1
        elif tag == "delete":
            removed += i2 - i1
        elif tag == "insert":
            added += j2 - j1
    return added, removed


def _grouped(codes: list[Opcode], context: int) -> list[list[Opcode]]:
    """``SequenceMatcher.get_grouped_opcodes`` over precomputed opcodes."""
    codes = list(codes) or [("equal", 0, 1, 0, 1)]
    if codes[0][0] == "equal":
        tag, i1, i2, j1, j2 = codes[0]
        codes[0] = (tag, max(i1, i2 - context), i2, max(j1, j2 - context), j2)
    if codes[-1][0] == "equal":
        tag, i1, i2, j1, j2 = codes[-1]
        codes[-1] = (tag, i1, min(i2, i1 + context), j1, min(j2, j1 + context))
    groups: list[list[Opcode]] = []
    group: list[Opcode] = []
    for tag, i1, i2, j1, j2 in codes:
        if tag == "equal" and i2 - i1 > 2 * context:
            group.append((tag, i1, min(i2, i1 + context), j1, min(j2, j1 + context)))
            groups.append(group)
            group = []
            i1, j1 = max(i1, i2 - context), max(j1, j2 - context)
        group.append((tag, i1, i2, j1, j2))
    if group and not (len(group) == 1 and group[0][0] == "equal"):
        groups.append(group)
    return groups


def _hunk_range(start: int, stop: int) -> str:
    """A unified-diff hunk range, exactly as ``difflib.unified_diff`` writes it."""
    beginning, length = start + 1, stop - start
    if length == 1:
        return f"{beginning}"
    if not length:
        beginning -= 1
    return f"{beginning},{length}"


def _unified(
    a: VersionText, b: VersionText, a_lines: list[str], b_lines: list[str], codes: list[Opcode] | None = None
) -> str:
    """``difflib.unified_diff(..., lineterm="")`` output over bounded opcodes."""
    if codes is None:
        codes = _opcodes(a_lines, b_lines)
    out: list[str] = []
    for group in _grouped(codes, _UNIFIED_CONTEXT):
        if not out:
            out.extend((f"--- v{a.number}", f"+++ v{b.number}"))
        first, last = group[0], group[-1]
        out.append(f"@@ -{_hunk_range(first[1], last[2])} +{_hunk_range(first[3], last[4])} @@")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                out.extend(" " + line for line in a_lines[i1:i2])
                continue
            if tag in ("replace", "delete"):
                out.extend("-" + line for line in a_lines[i1:i2])
            if tag in ("replace", "insert"):
                out.extend("+" + line for line in b_lines[j1:j2])
    return "\n".join(out)


def _queries_by_name(text: str | None) -> dict[str, Any]:
    """A ``queries.json`` text as ``{name: query}``; ``{}`` when absent or
    unreadable (the diff is a view, never the validator)."""
    if text is None:
        return {}
    try:
        doc = json.loads(text)
    except ValueError:
        return {}
    items = doc.get("queries") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        return {}
    return {str(q["name"]): q for q in items if isinstance(q, dict) and "name" in q}


def _queries_diff(a: VersionText, b: VersionText, *, include_sql: bool = False) -> dict | None:
    """A ``queries.json`` diff section (wave 2 §4), or ``None`` when neither
    side carries a manifest. Present-but-unchanged still reports
    ``changed: False`` so a caller can tell "no manifest" from "no edit".

    ``queries`` names the queries ``added`` / ``removed`` / ``changed`` --
    what a Reader may know. The raw text diff (``unified``) carries the SQL,
    which is Editor-only everywhere else (``GET /api/artifacts/{id}/data``),
    so it is included only when ``include_sql`` says the caller is one."""
    if a.queries is None and b.queries is None:
        return None
    old, new = _queries_by_name(a.queries), _queries_by_name(b.queries)
    section: dict[str, Any] = {
        "changed": a.queries != b.queries,
        "queries": {
            "added": sorted(new.keys() - old.keys()),
            "removed": sorted(old.keys() - new.keys()),
            "changed": sorted(name for name in old.keys() & new.keys() if old[name] != new[name]),
        },
    }
    if include_sql:
        a_lines = (a.queries or "").splitlines()
        b_lines = (b.queries or "").splitlines()
        section["unified"] = _unified(
            VersionText(a.number, "", None), VersionText(b.number, "", None), a_lines, b_lines
        )
    return section


def compute_diff(
    a: VersionText, b: VersionText, fmt: str, max_bytes: int, *, include_query_sql: bool = False
) -> tuple[str, str]:
    """Diff two versions.

    Returns ``(content_type, body)``. ``a`` is the older ("from") side, ``b``
    the newer ("to") side. Raises :class:`DiffError` for an unknown format or
    when either side exceeds ``max_bytes`` or :data:`MAX_DIFF_LINES`.

    ``include_query_sql`` adds the SQL text diff of ``queries.json`` to the
    json rendering -- pass it only for a caller at Editor level or above.
    """
    if fmt not in FORMATS:
        raise DiffError(f"Unknown diff format: {fmt!r}")

    kind, a_text, b_text = _comparable(a, b)
    for label, text in ((f"v{a.number}", a_text), (f"v{b.number}", b_text)):
        if len(text.encode("utf-8")) > max_bytes:
            raise DiffError(f"{label} is too large to diff ({len(text.encode('utf-8'))} bytes > {max_bytes})")

    a_lines = a_text.splitlines()
    b_lines = b_text.splitlines()
    for label, lines in ((f"v{a.number}", a_lines), (f"v{b.number}", b_lines)):
        if len(lines) > MAX_DIFF_LINES:
            raise DiffError(f"{label} has too many lines to diff ({len(lines)} > {MAX_DIFF_LINES})")

    codes = _opcodes(a_lines, b_lines)
    if fmt == "unified":
        return _CONTENT_TYPES["unified"], _unified(a, b, a_lines, b_lines, codes)

    added, removed = _stats(codes)

    if fmt == "json":
        payload = {
            "from": a.number,
            "to": b.number,
            "kind": kind,
            "stats": {"added": added, "removed": removed},
            "unified": _unified(a, b, a_lines, b_lines, codes),
            "queries_diff": _queries_diff(a, b, include_sql=include_query_sql),
        }
        return _CONTENT_TYPES["json"], json.dumps(payload, ensure_ascii=False)

    body = _render_html(a, b, kind, a_lines, b_lines, added, removed, codes)
    return _CONTENT_TYPES["html"], body


# ---------------------------------------------------------------------------
# Side-by-side HTML
# ---------------------------------------------------------------------------


def _row(
    css_class: str,
    left_no: int | None,
    left: str | None,
    right_no: int | None,
    right: str | None,
) -> str:
    """One two-column table row; both texts are escaped here, never earlier."""
    return (
        f'<tr class="{css_class}">'
        f'<td class="num">{left_no if left_no is not None else ""}</td>'
        f'<td class="code">{html.escape(left) if left is not None else ""}</td>'
        f'<td class="num">{right_no if right_no is not None else ""}</td>'
        f'<td class="code">{html.escape(right) if right is not None else ""}</td>'
        "</tr>"
    )


def _collapse_row(count: int) -> str:
    return f'<tr class="skip"><td class="num"></td><td class="code" colspan="3">… {count} unchanged lines …</td></tr>'


def _equal_rows(a_lines: list[str], b_lines: list[str], i1: int, i2: int, j1: int, j2: int) -> list[str]:
    """Rows for an unchanged run, collapsing the middle of long runs."""
    length = i2 - i1
    if length <= _COLLAPSE_MIN_LINES:
        return [_row("equal", i1 + k + 1, a_lines[i1 + k], j1 + k + 1, b_lines[j1 + k]) for k in range(length)]
    rows: list[str] = []
    for k in range(_COLLAPSE_CONTEXT):
        rows.append(_row("equal", i1 + k + 1, a_lines[i1 + k], j1 + k + 1, b_lines[j1 + k]))
    rows.append(_collapse_row(length - 2 * _COLLAPSE_CONTEXT))
    for k in range(length - _COLLAPSE_CONTEXT, length):
        rows.append(_row("equal", i1 + k + 1, a_lines[i1 + k], j1 + k + 1, b_lines[j1 + k]))
    return rows


def _diff_rows(a_lines: list[str], b_lines: list[str], codes: list[Opcode]) -> list[str]:
    rows: list[str] = []
    for tag, i1, i2, j1, j2 in codes:
        if tag == "equal":
            rows.extend(_equal_rows(a_lines, b_lines, i1, i2, j1, j2))
        elif tag == "replace":
            paired = min(i2 - i1, j2 - j1)
            for k in range(paired):
                rows.append(
                    _row(
                        "replace",
                        i1 + k + 1,
                        a_lines[i1 + k],
                        j1 + k + 1,
                        b_lines[j1 + k],
                    )
                )
            for i in range(i1 + paired, i2):
                rows.append(_row("delete", i + 1, a_lines[i], None, None))
            for j in range(j1 + paired, j2):
                rows.append(_row("insert", None, None, j + 1, b_lines[j]))
        elif tag == "delete":
            for i in range(i1, i2):
                rows.append(_row("delete", i + 1, a_lines[i], None, None))
        elif tag == "insert":
            for j in range(j1, j2):
                rows.append(_row("insert", None, None, j + 1, b_lines[j]))
    if not rows:
        rows.append(_collapse_row(0))
    return rows


_CSS = """
:root {
  color-scheme: light dark;
  --bg: #ffffff; --fg: #1b1f23; --muted: #6a737d; --border: #e1e4e8;
  --head-bg: #f6f8fa; --num: #8b949e;
  --ins: #e6ffec; --del: #ffebe9; --chg: #fff8c5; --skip: #f6f8fa;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --fg: #e6edf3; --muted: #9198a1; --border: #30363d;
    --head-bg: #161b22; --num: #6e7681;
    --ins: #12261e; --del: #2d1214; --chg: #2b2412; --skip: #161b22;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
header { position: sticky; top: 0; z-index: 2; background: var(--head-bg);
  border-bottom: 1px solid var(--border); padding: 12px 16px;
  display: flex; flex-wrap: wrap; gap: 12px; align-items: baseline; }
header h1 { font-size: 15px; margin: 0; font-weight: 600; }
header .meta { color: var(--muted); font-size: 13px; }
header .added { color: #1a7f37; font-weight: 600; }
header .removed { color: #cf222e; font-weight: 600; }
@media (prefers-color-scheme: dark) {
  header .added { color: #3fb950; } header .removed { color: #f85149; }
}
.wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; table-layout: fixed;
  font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  font-size: 12.5px; }
col.num-col { width: 52px; }
td { vertical-align: top; padding: 1px 8px; border: 0; }
td.num { color: var(--num); text-align: right; user-select: none;
  border-right: 1px solid var(--border); white-space: nowrap; }
td.code { white-space: pre-wrap; word-break: break-word; }
tr.insert td:nth-child(3), tr.insert td:nth-child(4) { background: var(--ins); }
tr.delete td:nth-child(1), tr.delete td:nth-child(2) { background: var(--del); }
tr.replace td { background: var(--chg); }
tr.skip td { background: var(--skip); color: var(--muted);
  text-align: center; font-style: italic; }
"""


def _render_html(
    a: VersionText,
    b: VersionText,
    kind: str,
    a_lines: list[str],
    b_lines: list[str],
    added: int,
    removed: int,
    codes: list[Opcode],
) -> str:
    rows = "\n".join(_diff_rows(a_lines, b_lines, codes))
    title = html.escape(f"v{a.number} vs v{b.number}")
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex">'
        f"<title>{title}</title><style>{_CSS}</style></head><body>"
        f"<header><h1>{title}</h1>"
        f'<span class="meta">comparing {html.escape(kind)} · '
        f'<span class="added">+{added}</span> '
        f'<span class="removed">-{removed}</span></span></header>'
        '<div class="wrap"><table>'
        '<colgroup><col class="num-col"><col><col class="num-col"><col></colgroup>'
        f"<tbody>{rows}</tbody></table></div></body></html>"
    )
