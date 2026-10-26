from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cli.commands.refresh_marketplace as rm


class _Recorder:
    def __init__(self, clone: Path | None = None):
        self.calls: list[list[str]] = []
        self.scripts: dict[tuple[str, ...], str] = {}
        self.clone = clone
        self.added_names: list[str] = []

    def run(self, cmd, *args, **kwargs):
        cmd = list(cmd)
        self.calls.append(cmd)
        if cmd[:4] == ["claude", "plugin", "marketplace", "add"]:
            manifest = Path(cmd[4]) / ".claude-plugin" / "marketplace.json"
            self.added_names.append(json.loads(manifest.read_text(encoding="utf-8"))["name"])
        for prefix, stdout in sorted(self.scripts.items(), key=lambda kv: -len(kv[0])):
            if tuple(cmd[: len(prefix)]) == prefix:
                return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


def _clone(root: Path, name: str) -> Path:
    (root / ".git").mkdir(parents=True)
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "marketplace.json").write_text(json.dumps({"name": name, "plugins": []}))
    return root


def test_text_listing_accepts_folder_source():
    text = (
        "Configured marketplaces:\n\n"
        "  ❯ agnes-acme\n"
        "    Source: Folder (/Users/x/.agnes/profiles/acme/marketplace)\n"
        "  ❯ agnes\n"
        "    Source: Local path (/Users/x/.agnes/marketplace)\n"
    )
    assert rm._parse_marketplace_list_text(text) == {
        "agnes-acme": "/Users/x/.agnes/profiles/acme/marketplace",
        "agnes": "/Users/x/.agnes/marketplace",
    }
