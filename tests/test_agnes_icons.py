from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SET = json.loads((ROOT / "web/src/patterns/icons/agnes-icons.json").read_text(encoding="utf-8"))["icons"]


def test_generated_copies_match_the_set():
    spec = importlib.util.spec_from_file_location("agnes_icons", ROOT / "scripts/agnes_icons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stale = [str(p.relative_to(ROOT)) for p, text in module.outputs().items() if p.read_text(encoding="utf-8") != text]
    assert stale == [], f"run python scripts/agnes_icons.py: {stale}"


def test_every_icon_a_template_asks_for_exists():
    asked: set[str] = set()
    for template in (ROOT / "app/web/templates").rglob("*.html"):
        asked |= set(re.findall(r"agnes\.icon\('([a-z-]+)'", template.read_text(encoding="utf-8")))
    assert asked, "no template draws an Agnes icon"
    assert asked <= SET.keys(), sorted(asked - SET.keys())


def test_every_icon_the_kind_script_asks_for_exists():
    source = (ROOT / "app/web/static/js/kind_glyph.js").read_text(encoding="utf-8")
    asked = set(re.findall(r'window\.AgnesIconSvg\["([a-z-]+)"\]', source))
    assert asked <= SET.keys(), sorted(asked - SET.keys())
