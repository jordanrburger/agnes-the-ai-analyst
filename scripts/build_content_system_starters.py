from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.content_systems import starters


def main() -> int:
    manifest = starters.build()
    starters.manifest.cache_clear()
    starters.get.cache_clear()
    starters.write_plugin_skill()
    for entry in manifest["starters"]:
        print(f"{starters.NAMESPACE}/{entry['slug']}@{entry['latest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
