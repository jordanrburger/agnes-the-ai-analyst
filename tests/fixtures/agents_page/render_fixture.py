"""One-off recorder for tests/fixtures/agents_page/before.json.

Run this from a temporary `git worktree` checked out at the commit BEFORE
Task 8's card switch-over (`676b375ef`) — never from the current tree, and
never via `git stash` — to regenerate the "before" side of
`tests/test_agents_page_card_parity.py::
test_the_switched_functions_render_the_same_html_as_before_the_card`.
Its row set lives in `tests/fixtures/agents_page/agent_rows.py`, which must
be import-independent of any card/ownership change under test — a
deliberate content change means updating that file and re-running this
script from BOTH the old and current tree so before/after stay comparable.

    export DEVELOPER_DIR=/Library/Developer/CommandLineTools
    TMPWT=$(mktemp -d)
    git worktree add --detach "$TMPWT" 676b375ef
    cp tests/fixtures/agents_page/render_fixture.py "$TMPWT/render_fixture.py"
    cp tests/fixtures/agents_page/agent_rows.py "$TMPWT/agent_rows.py"
    ( cd "$TMPWT" && node --version >/dev/null && python3 render_fixture.py tests/fixtures/agents_page )
    git worktree remove "$TMPWT" --force

The script writes `before.json` directly into the directory named on argv[1]
(default: the current directory) — point it at the real
`tests/fixtures/agents_page/` in the CURRENT tree (not the temporary
worktree's own copy) to update the committed fixture in place.

Why a recorder at all, rather than hand-writing the expected HTML: the
strings below are what `agentCard`/`agentCounts`/`statusPill`/`ownedByHtml`
ACTUALLY produced at `676b375ef`, extracted from the real template source
and executed by a real JS engine (node), rather than typed from memory —
the whole point of a "before" fixture is that nobody hand-writes what
"before" said. `esc` is extracted the same way from
`app/web/static/js/components/builder_shell.js` at the SAME commit, so a
change to escaping rules is captured too.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

TEMPLATE = "app/web/templates/agents.html"
BUILDER_SHELL = "app/web/static/js/components/builder_shell.js"


def _extract_function(source: str, name: str) -> str:
    """The full text of `function <name>(...) { ... }` at 2-space top-level
    indent, matching the convention `tests/test_agents_page_governance.py`
    already relies on (`_fn`) — a brace-balanced regex would be overkill
    for functions this shallow, and every function extracted here returns
    from its own outermost braces with no nested `\\n  }\\n` false match."""
    m = re.search(r"( {2}function " + re.escape(name) + r"\(.*?\n {2}\}\n)", source, re.DOTALL)
    if not m:
        raise AssertionError(f"{name} not found in template source")
    return m.group(1)


def _extract_var(source: str, name: str) -> str:
    m = re.search(r"( {2}var " + re.escape(name) + r" = .*?;\n)", source, re.DOTALL)
    if not m:
        raise AssertionError(f"{name} not found in template source")
    return m.group(1)


def build_harness(template_src: str, builder_shell_src: str) -> str:
    """Assemble a self-contained node script: the real `esc`, `SURFACE_DEFS`,
    `AVA_SVG` and the four switched functions, pulled verbatim from the
    given sources — nothing here is hand-written page logic."""
    esc_fn = _extract_function(builder_shell_src, "esc")
    surface_defs = _extract_var(template_src, "SURFACE_DEFS")
    ava_svg = _extract_var(template_src, "AVA_SVG")
    planned_surfaces = _extract_function(template_src, "plannedSurfaces")
    agent_counts = _extract_function(template_src, "agentCounts")
    status_pill = _extract_function(template_src, "statusPill")
    owned_by_html = _extract_function(template_src, "ownedByHtml")
    agent_card = _extract_function(template_src, "agentCard")
    return "\n".join(
        [
            esc_fn,
            surface_defs,
            ava_svg,
            planned_surfaces,
            agent_counts,
            status_pill,
            owned_by_html,
            agent_card,
            "",
            "const rows = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));",
            "const out = {};",
            "for (const row of rows) {",
            "  out[row.id] = {",
            "    agentCard: agentCard(row),",
            "    agentCounts: agentCounts(row),",
            "    statusPill: statusPill(row),",
            "    ownedByHtml: ownedByHtml(row),",
            "    readyBand: row.status === 'ready' ? 'ready' : 'drafts',",
            "  };",
            "}",
            "process.stdout.write(JSON.stringify(out, null, 2));",
        ]
    )


def main() -> None:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from agent_rows import ROWS

    with open(TEMPLATE, encoding="utf-8") as f:
        template_src = f.read()
    with open(BUILDER_SHELL, encoding="utf-8") as f:
        builder_shell_src = f.read()

    harness = build_harness(template_src, builder_shell_src)
    out_dir = sys.argv[1] if len(sys.argv) > 1 else "."
    harness_path = os.path.join(out_dir, "_harness.js")
    rows_path = os.path.join(out_dir, "_rows.json")
    with open(harness_path, "w", encoding="utf-8") as f:
        f.write(harness)
    with open(rows_path, "w", encoding="utf-8") as f:
        json.dump(ROWS, f)

    result = subprocess.run(
        ["node", harness_path, rows_path],
        capture_output=True,
        text=True,
        check=True,
    )
    os.remove(harness_path)
    os.remove(rows_path)

    fixture = json.loads(result.stdout)
    fixture_path = os.path.join(out_dir, "before.json")
    with open(fixture_path, "w", encoding="utf-8") as f:
        json.dump(fixture, f, indent=2, sort_keys=True)
        f.write("\n")
    print(json.dumps({"rows_rendered": len(fixture)}, indent=2))


if __name__ == "__main__":
    main()
