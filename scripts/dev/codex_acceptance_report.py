from __future__ import annotations

import argparse
import html
import json
import sys
import time
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = REPO_ROOT / "docs" / "client-acceptance-matrix.md"

ROWS = {
    "enable-update-no-upload": "Enable/update upload no session content",
    "marketplace-skills-global": "All Agnes marketplace skills installed globally",
    "data-and-connections": "Agnes data and global connections",
    "second-opinion-review-panel": "Second opinion and review panel",
    "usage-and-hook-metadata": "Global usage and hook metadata",
    "prompt-log-project-switch": "Local prompt log and project switch",
    "protective-events": "Functional protective events (pre-tool gate)",
    "continuity-concurrency": "Local continuity and concurrency",
}

COLUMNS = {
    "claude-code-cli": "Claude Code CLI",
    "codex-cli": "Codex CLI",
    "codex-desktop": "Codex desktop",
}

STATES = ("passed", "failed", "known_issue", "skipped")


class UnknownMatrixRow(ValueError):
    pass


def cell_state(rows: Iterable[dict]) -> str:
    ran = [r for r in rows if r.get("state") != "skipped"]
    if not ran:
        return "not tested"
    passed = [r for r in ran if r.get("state") == "passed"]
    if len(passed) == len(ran):
        return "proven"
    if passed:
        return "partial"
    return "not tested"


def cells_from_results(results: dict) -> dict[str, dict[str, str]]:
    grouped: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for row in results.get("results", []):
        if row.get("matrix_row") and row.get("client"):
            grouped[row["matrix_row"]][row["client"]].append(row)
    return {row: {client: cell_state(rows) for client, rows in clients.items()} for row, clients in grouped.items()}


def _cells(line: str) -> list[str]:
    return line.rstrip("\r\n").split("|")


def update_matrix(path: Path, cells: dict[str, dict[str, str]], run_ref: str | None) -> None:
    lines = path.read_text().splitlines(keepends=True)
    header_index = next(
        (i for i, line in enumerate(lines) if line.startswith("|") and _cells(line)[1].strip() == "Capability"),
        None,
    )
    if header_index is None:
        raise UnknownMatrixRow(f"{path}: no table with a 'Capability' header")
    header = [c.strip() for c in _cells(lines[header_index])]
    by_label = {}
    for i in range(header_index + 2, len(lines)):
        if not lines[i].startswith("|"):
            break
        by_label[_cells(lines[i])[1].strip()] = i
    for row_id, clients in cells.items():
        if row_id not in ROWS:
            raise UnknownMatrixRow(f"unknown matrix row {row_id!r}; known rows: {', '.join(sorted(ROWS))}")
        label = ROWS[row_id]
        if label not in by_label:
            raise UnknownMatrixRow(f"matrix row {row_id!r} ({label!r}) is not in the table of {path}")
        for client in clients:
            if client not in COLUMNS or COLUMNS[client] not in header:
                raise UnknownMatrixRow(f"unknown matrix client {client!r}; known clients: {', '.join(sorted(COLUMNS))}")
    for row_id, clients in cells.items():
        index = by_label[ROWS[row_id]]
        line = lines[index]
        ending = line[len(line.rstrip("\r\n")) :]
        parts = _cells(line)
        for client, state in clients.items():
            value = f"{state} ({run_ref})" if run_ref else state
            parts[header.index(COLUMNS[client])] = f" {value} "
        lines[index] = "|".join(parts) + ending
    path.write_text("".join(lines))


_CSS = """
:root { --bg: #ffffff; --fg: #1d1d1f; --muted: #5f6368; --line: #d9d9de; --card: #f6f6f8;
  --passed: #1a7f37; --failed: #c62828; --known_issue: #9a6700; --skipped: #5f6368; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #16161a; --fg: #ececf1; --muted: #a0a0ab; --line: #34343c; --card: #202027;
    --passed: #4cc66e; --failed: #ff6b6b; --known_issue: #e3b341; --skipped: #a0a0ab; }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 16px; background: var(--bg); color: var(--fg);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 960px; margin: 0 auto; }
h1 { font-size: 1.6rem; margin: 0 0 4px; }
h2 { font-size: 1.15rem; margin: 32px 0 8px; }
.meta { color: var(--muted); margin: 0 0 16px; }
.table-wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 600; }
.state-passed { color: var(--passed); }
.state-failed { color: var(--failed); }
.state-known_issue { color: var(--known_issue); }
.state-skipped { color: var(--skipped); }
.item { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; margin: 8px 0; }
.item code { word-break: break-all; }
pre { white-space: pre-wrap; word-break: break-word; margin: 6px 0 0; font-size: 13px; }
.empty { color: var(--muted); }
dl { margin: 6px 0 0; display: grid; grid-template-columns: max-content 1fr; gap: 2px 12px; }
dt { color: var(--muted); }
dd { margin: 0; word-break: break-all; }
"""


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value))


def _evidence(evidence: object) -> str:
    if not evidence:
        return ""
    if not isinstance(evidence, dict):
        return f"<pre>{_e(evidence)}</pre>"
    items = []
    for key, value in evidence.items():
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        items.append(f"<dt>{_e(key)}</dt><dd><code>{_e(text)}</code></dd>")
    return f"<dl>{''.join(items)}</dl>"


def _item(row: dict) -> str:
    title = f"{_e(row.get('scenario'))} · {_e(row.get('client'))} · <code>{_e(row.get('id'))}</code>"
    reason = f"<pre>{_e(row.get('reason'))}</pre>" if row.get("reason") else ""
    return f'<div class="item"><div>{title}</div>{reason}{_evidence(row.get("evidence"))}</div>'


def _section(title: str, rows: list[dict]) -> str:
    body = "".join(_item(r) for r in rows) or '<p class="empty">None.</p>'
    return f"<h2>{_e(title)} ({len(rows)})</h2>{body}"


def _area_key(area: object) -> tuple[int, str]:
    return (0, f"{int(area):04d}") if isinstance(area, int) else (1, str(area))


def render_html(results: dict) -> str:
    meta = results.get("meta") or {}
    rows = list(results.get("results") or [])
    per_area: dict[object, dict[str, int]] = defaultdict(lambda: dict.fromkeys(STATES, 0))
    for row in rows:
        per_area[row.get("area")][row.get("state")] = per_area[row.get("area")].get(row.get("state"), 0) + 1
    summary_rows = []
    for area in sorted(per_area, key=_area_key):
        counts = per_area[area]
        cells = "".join(f'<td class="state-{s}">{counts.get(s, 0)}</td>' for s in STATES)
        summary_rows.append(f"<tr><td>{_e(area)}</td>{cells}</tr>")
    head = "".join(f"<th>{_e(s.replace('_', ' '))}</th>" for s in STATES)
    cells = cells_from_results(results)
    matrix_rows = []
    for row_id, clients in sorted(cells.items()):
        for client, state in sorted(clients.items()):
            label = ROWS.get(row_id, row_id)
            matrix_rows.append(f"<tr><td>{_e(label)}</td><td>{_e(client)}</td><td>{_e(state)}</td></tr>")
    finished = meta.get("finished")
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(finished)) if isinstance(finished, (int, float)) else ""
    meta_items = "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in meta.items() if k != "finished")
    by_state = {s: [r for r in rows if r.get("state") == s] for s in STATES}
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Codex acceptance report</title>"
        f"<style>{_CSS}</style></head><body><main>"
        "<h1>Codex acceptance report</h1>"
        f'<p class="meta">{_e(len(rows))} scenarios{" · finished " + _e(when) if when else ""}</p>'
        f"<dl>{meta_items}</dl>"
        "<h2>Summary per area</h2>"
        f'<div class="table-wrap"><table><thead><tr><th>Area</th>{head}</tr></thead>'
        f"<tbody>{''.join(summary_rows)}</tbody></table></div>"
        "<h2>Matrix cells</h2>"
        '<div class="table-wrap"><table><thead><tr><th>Capability</th><th>Client</th><th>State</th></tr></thead>'
        f"<tbody>{''.join(matrix_rows)}</tbody></table></div>"
        f"{_section('Failures', by_state['failed'])}"
        f"{_section('Known issues', by_state['known_issue'])}"
        f"{_section('Skipped', by_state['skipped'])}"
        f"{_section('Passed', by_state['passed'])}"
        "</main></body></html>\n"
    )


def _default_results() -> Path:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from tests.remote.codex._results import results_path

    return results_path()


def _default_run_ref(results: dict) -> str:
    finished = (results.get("meta") or {}).get("finished")
    if isinstance(finished, (int, float)):
        return "run " + time.strftime("%Y-%m-%d", time.gmtime(finished))
    return "run " + time.strftime("%Y-%m-%d", time.gmtime())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Turn a Codex acceptance results.json into an HTML report and matrix cells."
    )
    parser.add_argument("--results", type=Path, help="results.json to read (default: the suite's results path)")
    parser.add_argument("--out", type=Path, help="HTML report to write (default: report.html next to the results)")
    parser.add_argument(
        "--update-matrix", action="store_true", help="rewrite the cells of the client acceptance matrix"
    )
    parser.add_argument("--matrix", type=Path, default=MATRIX_PATH, help="matrix file to rewrite")
    parser.add_argument("--run-ref", help="label written next to each rewritten cell (default: run date)")
    args = parser.parse_args(argv)
    results_file = args.results or _default_results()
    if not results_file.is_file():
        print(f"results file not found: {results_file}; run the Codex acceptance suite first", file=sys.stderr)
        return 2
    try:
        results = json.loads(results_file.read_text())
    except json.JSONDecodeError as exc:
        print(f"results file is not valid JSON: {results_file}: {exc}", file=sys.stderr)
        return 2
    out = args.out or results_file.with_name("report.html")
    out.write_text(render_html(results))
    print(f"report: {out}")
    if args.update_matrix:
        try:
            update_matrix(args.matrix, cells_from_results(results), args.run_ref or _default_run_ref(results))
        except UnknownMatrixRow as exc:
            print(f"matrix not updated: {exc}", file=sys.stderr)
            return 1
        print(f"matrix: {args.matrix}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
