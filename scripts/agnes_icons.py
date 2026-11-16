from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "web/src/patterns/icons/agnes-icons.json"
SCRIPT = ROOT / "app/web/static/js/agnes_icons.js"


def svg(name: str, icon: dict, stroke: float, head: str, body_opacity: str = "0") -> str:
    parts = [head]
    if icon.get("body"):
        parts.append(
            f'<path class="agnes-icon-body" d="{icon["body"]}" fill="currentColor" fill-opacity="{body_opacity}"/>'
        )
    parts.append(
        f'<path d="{icon["line"]}" stroke="currentColor" stroke-width="{stroke:g}" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
    )
    for cx, cy, r in icon.get("dots", []):
        parts.append(f'<circle cx="{cx:g}" cy="{cy:g}" r="{r:g}" fill="currentColor"/>')
    parts.append("</svg>")
    return "".join(parts)


def plain_head(name: str) -> str:
    return f'<svg class="agnes-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true" data-agnes-icon="{name}">'


def build_script(data: dict) -> str:
    stroke = data["stroke"]
    rows = [
        f"  {json.dumps(name)}: '{svg(name, icon, stroke, plain_head(name))}',"
        for name, icon in data["icons"].items()
    ]
    return "window.AgnesIconSvg = {\n" + "\n".join(rows) + "\n};\n"


def outputs() -> dict[Path, str]:
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    return {SCRIPT: build_script(data)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Write the script copy of the Agnes icon set.")
    parser.add_argument("--check", action="store_true", help="exit 1 when a generated copy is stale")
    args = parser.parse_args()
    files = outputs()
    stale = [p for p, text in files.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if args.check:
        for p in stale:
            print(f"{p.relative_to(ROOT)} is stale; run python scripts/agnes_icons.py", file=sys.stderr)
        return 1 if stale else 0
    for p, text in files.items():
        p.write_text(text, encoding="utf-8")
        print(f"wrote {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
