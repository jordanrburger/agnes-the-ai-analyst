from __future__ import annotations

import hashlib
import html as _html
import re
from pathlib import Path
from typing import NamedTuple

from src.artifacts.code_review_scan import ScanResult

STATIC_ROOT = Path(__file__).resolve().parents[2] / "app" / "web" / "static"


class TrustedScript(NamedTuple):
    file: str
    sha256: str
    description: str


TRUSTED_SCRIPTS: dict[str, TrustedScript] = {
    "/_static/agnes-components.js": TrustedScript(
        "artifacts/agnes-components.js",
        "d97d9111ea558c469d83dcea6207db972dc26c5bebc3fa65a41aaca04fe0d459",
        "Agnes's report components. It defines the custom elements <agnes-kpi>, <agnes-table>, <agnes-chart>, "
        "<agnes-provenance>, <agnes-filter>, <agnes-time-filter> and <agnes-action>. Each element reads the "
        "query named in its query, target-query or options-query attribute through Agnes.data or Agnes.run "
        "(requests to the page's own host only), or, with a data attribute instead, the static dataset of that name "
        "through Agnes.dataset (embedded in the page, no request), and renders the rows inside itself: text set with "
        "textContent, "
        "table cells (with a row's key value also in the row's data-agnes-key attribute when the key attribute "
        "is set, and data-agnes-key-type naming a number or boolean key), a select's option labels, a checkbox list's labels, or a Chart.js canvas. "
        "A bar <agnes-chart> or an <agnes-table> with a drill attribute also renders, with textContent, a line "
        "naming the picked value, a Reset button, a status line, author notes, buttons in its table cells and, on a "
        "chart, a Choose values list of buttons with a search box and a Show more button; a click on one of those "
        "buttons, a table row or a bar (found through Chart.js's own hit test, ignored when another handler already "
        "called preventDefault) sets that reader parameter on the other components, which re-request through "
        "Agnes.run after a short pause (with a fixed per-element scope string in its options when "
        "Agnes.runsDirect(name) is true, so the helper replaces only that element's older request), and outlines the picked bars by setting Chart.js border widths and a colour "
        "read from the element's computed --agnes-selected-line or --ds-state-selected-line value, repainted when a "
        "prefers-color-scheme media query or a MutationObserver on the root element's data-theme, class or style "
        "attribute reports a theme change. It counts document focusin events only to tell whether the reader "
        "moved focus before it returns focus to a re-rendered button, and reads Agnes.freshness().can_filter to "
        "turn filters, period pickers and clicks off where filtered runs are unavailable, re-checking it on "
        "the agnes:data-disconnected document event, and marks a switched-off control with a fixed "
        "data-agnes-filter-off value (sign_in or disconnected). "
        "window.AgnesComponents.unpainted() returns how many connected components have not yet drawn their "
        "latest request, and window.AgnesComponents.bindings() lists, per connected component, whether it drew "
        "its latest request, its query names and each query's outcome (state, reason code and row count, never "
        "values). "
        "It marks each drawn KPI value and table with fixed binding attributes for the number trace and Pick: "
        "data-agnes-query (the query name) or data-agnes-dataset (a static dataset name), data-agnes-source "
        "(component or static), data-agnes-result (the server-issued result id of the rows it drew, never for a "
        "static dataset) and data-agnes-key-field (the key attribute), and each value and table cell with "
        "data-agnes-column (its column name) and data-agnes-format (number, percent, currency or text), and each row "
        "of a table without a key attribute with data-agnes-row (its position in the result). "
        "It never assigns location, opens a window, posts to "
        "an opener, opens a WebRTC connection, or builds script, HTML or CSS from data. Its only links go to the "
        "reader host's own pages: <agnes-provenance> links to /p/<share>/numbers carrying a random server-issued "
        "result id (in Agnes's chat dock, the ?ask=1 frame only the main Agnes origin may embed, a click posts "
        "{type: 'open-numbers', result: <that id>} to window.parent with target origin '*' instead), and "
        "<agnes-action> links to /p/<share>/actions/<id> built from its action and results attributes. Every "
        "other attribute (value, label, format, unit, target, direction, at-risk, off-track, columns, labels, "
        "key, type, x, y, series, dimension, param, options, options-column, multiple, for, presets, scope, drill, "
        "drill-column, drill-for, drill-clears) only chooses what is shown or which components a choice reaches. "
        "On their own the components keep the data on the page. They do not make author "
        "code safe: author script that reads rows back out of a component (its text, a table cell, a "
        "data-agnes-key attribute, an option label, its _results or _chart property, a chart) is reading live "
        "data, and author script that sets a component's "
        "action or results attribute from data builds a link from data, and author CSS that selects on what a "
        "component rendered (for example :has() on a data-agnes-key attribute) to show a link, open a popup or "
        "load a font or image carries data the same way; judge all of these like any other code.",
    ),
    "/_static/chart.umd.min.js": TrustedScript(
        "vendor/chart.umd.min.js",
        "48444a82d4edcb5bec0f1965faacdde18d9c17db3063d042abada2f705c9f54a",
        "Chart.js 4.5.1, the vendored charting library. new Chart(canvas, config) draws the labels and numbers "
        "it is given into that canvas and its tooltip; it makes no network request, navigation, window or "
        "message and generates no code. Callbacks and plugins that author code puts in the config run as author "
        "code and are judged as such.",
    ),
}


def verified_scripts() -> frozenset[str]:
    verified = set()
    for src, pinned in TRUSTED_SCRIPTS.items():
        try:
            digest = hashlib.sha256((STATIC_ROOT / pinned.file).read_bytes()).hexdigest()
        except OSError:
            continue
        if digest == pinned.sha256:
            verified.add(src)
    return frozenset(verified)


_SPACE = r"[\t\n\f\r ]"
_TRUSTED_TAG = re.compile(
    rf"<script{_SPACE}+src=(?P<q>[\"']?)(?P<src>/_static/[A-Za-z0-9._-]+)(?P=q){_SPACE}*>{_SPACE}*</script{_SPACE}*>",
    re.IGNORECASE | re.ASCII,
)
_SCRIPT_OPEN = re.compile(r"<script", re.IGNORECASE | re.ASCII)
_OFF_THE_FAST_PATH = re.compile(r"<(?:svg|math|link)|style", re.IGNORECASE | re.ASCII)


def only_trusted_scripts(html: str, scan: ScanResult, verified: frozenset[str]) -> bool:
    if scan.segments or set(scan.active_markers) != {"script_tag"}:
        return False
    if _OFF_THE_FAST_PATH.search(html) or _OFF_THE_FAST_PATH.search(_html.unescape(html)):
        return False
    found = False
    for opening in _SCRIPT_OPEN.finditer(html):
        tag = _TRUSTED_TAG.match(html, opening.start())
        if tag is None or tag.group("src") not in verified:
            return False
        found = True
    return found


def system_section(loaded: list[str], verified: frozenset[str]) -> str:
    named = sorted({src for src in loaded if src in verified})
    if not named:
        return ""
    head = (
        "Agnes's own scripts. These files are served by Agnes, not written by the author, and their content is "
        "pinned by hash; a <script src> naming exactly one of these paths loads this code:"
    )
    return "\n".join([head, *(f"- {src}: {TRUSTED_SCRIPTS[src].description}" for src in named)])


__all__ = ["TRUSTED_SCRIPTS", "only_trusted_scripts", "system_section", "verified_scripts"]
