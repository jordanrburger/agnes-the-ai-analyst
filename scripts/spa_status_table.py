from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.web.page_registry import STATES, load_fragments


def render(fragments: list[dict[str, Any]]) -> str:
    routed = [f for f in fragments if "status" in f]
    counts = {state: sum(1 for f in routed if f.get("status", {}).get("state") == state) for state in STATES}
    lines = [
        " · ".join(f"{state}: {count}" for state, count in counts.items()) + f" · total: {len(routed)}",
        "",
        "| Page | State | PR | Open question |",
        "|---|---|---|---|",
    ]
    order = {state: index for index, state in enumerate(STATES)}
    for fragment in sorted(routed, key=lambda f: (order.get(f.get("status", {}).get("state"), len(STATES)), f["path"])):
        status = fragment.get("status", {})
        pr = f"#{status['pr']}" if status.get("pr") else ""
        lines.append(f"| `{fragment['path']}` | {status.get('state', '?')} | {pr} | {status.get('blocked') or ''} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    sys.stdout.write(render(load_fragments()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
