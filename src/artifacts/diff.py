"""Version diffing for publications.

Two versions of a publication are compared over their most meaningful shared
representation: the original Markdown when both versions carry it, otherwise
the built HTML. Three renderings are produced, all with the standard library
only (``difflib``) -- no new dependencies, no external assets:

- ``"unified"`` -- a classic unified diff (``text/plain``) for machines and CLIs,
- ``"json"`` -- the unified diff plus add/remove counts (``application/json``),
- ``"html"`` -- a self-contained side-by-side page (``text/html``) for humans.

Both sides are size-guarded: comparing multi-megabyte documents line by line is
quadratic in the worst case, so anything above ``max_bytes`` is refused with
:class:`DiffError` (the API maps that to 413).

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) src/diff.py,
verbatim except that ``src.store.Envelope`` (a store-layer record) is
replaced by the storage-independent :class:`VersionText`.
"""

from __future__ import annotations

import difflib
import html
import json
from dataclasses import dataclass

__all__ = ["DiffError", "VersionText", "compute_diff"]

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


def _stats(a_lines: list[str], b_lines: list[str]) -> tuple[int, int]:
    """(added, removed) line counts between two line lists."""
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "replace":
            removed += i2 - i1
            added += j2 - j1
        elif tag == "delete":
            removed += i2 - i1
        elif tag == "insert":
            added += j2 - j1
    return added, removed


def _unified(a: VersionText, b: VersionText, a_lines: list[str], b_lines: list[str]) -> str:
    return "\n".join(
        difflib.unified_diff(
            a_lines,
            b_lines,
            fromfile=f"v{a.number}",
            tofile=f"v{b.number}",
            n=_UNIFIED_CONTEXT,
            lineterm="",
        )
    )


def _queries_diff(a: VersionText, b: VersionText) -> dict | None:
    """A ``queries.json`` diff section (wave 2 §4), or ``None`` when neither
    side carries a manifest. Present-but-unchanged still reports
    ``changed: False`` so a caller can tell "no manifest" from "no edit"."""
    if a.queries is None and b.queries is None:
        return None
    a_lines = (a.queries or "").splitlines()
    b_lines = (b.queries or "").splitlines()
    return {
        "changed": a.queries != b.queries,
        "unified": _unified(VersionText(a.number, "", None), VersionText(b.number, "", None), a_lines, b_lines),
    }


def compute_diff(a: VersionText, b: VersionText, fmt: str, max_bytes: int) -> tuple[str, str]:
    """Diff two versions.

    Returns ``(content_type, body)``. ``a`` is the older ("from") side, ``b``
    the newer ("to") side. Raises :class:`DiffError` for an unknown format or
    when either side exceeds ``max_bytes``.
    """
    if fmt not in FORMATS:
        raise DiffError(f"Unknown diff format: {fmt!r}")

    kind, a_text, b_text = _comparable(a, b)
    for label, text in ((f"v{a.number}", a_text), (f"v{b.number}", b_text)):
        if len(text.encode("utf-8")) > max_bytes:
            raise DiffError(f"{label} is too large to diff ({len(text.encode('utf-8'))} bytes > {max_bytes})")

    a_lines = a_text.splitlines()
    b_lines = b_text.splitlines()

    if fmt == "unified":
        return _CONTENT_TYPES["unified"], _unified(a, b, a_lines, b_lines)

    added, removed = _stats(a_lines, b_lines)

    if fmt == "json":
        payload = {
            "from": a.number,
            "to": b.number,
            "kind": kind,
            "stats": {"added": added, "removed": removed},
            "unified": _unified(a, b, a_lines, b_lines),
            "queries_diff": _queries_diff(a, b),
        }
        return _CONTENT_TYPES["json"], json.dumps(payload, ensure_ascii=False)

    body = _render_html(a, b, kind, a_lines, b_lines, added, removed)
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


def _diff_rows(a_lines: list[str], b_lines: list[str]) -> list[str]:
    matcher = difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False)
    rows: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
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
) -> str:
    rows = "\n".join(_diff_rows(a_lines, b_lines))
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
