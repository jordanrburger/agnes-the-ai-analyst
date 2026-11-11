from __future__ import annotations

import hashlib
from pathlib import Path
from typing import NamedTuple

STATIC_ROOT = Path(__file__).resolve().parents[2] / "app" / "web" / "static"


class TrustedScript(NamedTuple):
    file: str
    sha256: str
    description: str


TRUSTED_SCRIPTS: dict[str, TrustedScript] = {
    "/_static/agnes-components.js": TrustedScript(
        "artifacts/agnes-components.js",
        "45a07aabed86396c930d6a7d18d7ea8bcab71e3eefb01f11cb087824b7c49f29",
        "Agnes's report components. It defines the custom elements <agnes-kpi>, <agnes-table>, <agnes-chart>, "
        "<agnes-provenance>, <agnes-filter>, <agnes-time-filter> and <agnes-action>. Each element reads the "
        "query named in its query, target-query or options-query attribute through Agnes.data or Agnes.run "
        "(requests to the page's own host only) and renders the rows inside itself: text set with textContent, "
        "a table, a select's options, or a Chart.js canvas. It never assigns location, opens a window, posts to "
        "an opener, opens a WebRTC connection, or builds script, HTML or CSS from data. Its only links go to the "
        "reader host's own pages: <agnes-provenance> links to /p/<share>/numbers carrying a random server-issued "
        "result id (in Agnes's chat dock a click posts that id to the Agnes parent frame instead), and "
        "<agnes-action> links to /p/<share>/actions/<id> built from its action and results attributes. Every "
        "other attribute (value, label, format, unit, target, direction, at-risk, off-track, columns, labels, "
        "key, type, x, y, series, dimension, options, options-column, multiple, for, presets, scope) only "
        "chooses what is shown. On their own the components keep the data on the page. They do not make author "
        "code safe: author script that reads rows back out of a component (its text, a table cell, its "
        "_results or _chart property, a chart) is reading live data, and author script that sets a component's "
        "action or results attribute from data builds a link from data; judge both like any other code.",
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


def system_section(loaded: list[str], verified: frozenset[str]) -> str:
    named = sorted({src for src in loaded if src in verified})
    if not named:
        return ""
    head = (
        "Agnes's own scripts. These files are served by Agnes, not written by the author, and their content is "
        "pinned by hash; a <script src> naming exactly one of these paths loads this code:"
    )
    return "\n".join([head, *(f"- {src}: {TRUSTED_SCRIPTS[src].description}" for src in named)])


__all__ = ["STATIC_ROOT", "TRUSTED_SCRIPTS", "TrustedScript", "system_section", "verified_scripts"]
