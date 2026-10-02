"""The local marketplace that carries Agnes's Codex hooks.

Codex trusts a plugin hook by a key that holds no absolute path
(``agnes-hooks@agnes-local:hooks/hooks.json:<event>:0:0``), so shipping the
hooks in a generated plugin keeps a user's one-time ``/hooks`` review valid
across upgrades. The plugin version is the hook *contract* version: bump it only
when a hook definition changes, and rendering rewrites a file only when its
content differs so the hook hash never moves for no reason.
"""

from __future__ import annotations

import json
from pathlib import Path

HOOKS_MARKETPLACE_NAME = "agnes-local"
HOOKS_PLUGIN = "agnes-hooks"
HOOKS_PLUGIN_ID = f"{HOOKS_PLUGIN}@{HOOKS_MARKETPLACE_NAME}"
HOOKS_CONTRACT_VERSION = "1.0.0"


def HOOKS_MARKETPLACE_DIR() -> Path:
    return Path.home() / ".agnes" / "codex-marketplace"


def _files() -> dict[str, dict]:
    return {
        ".claude-plugin/marketplace.json": {
            "name": HOOKS_MARKETPLACE_NAME,
            "plugins": [
                {
                    "name": HOOKS_PLUGIN,
                    "source": f"./plugins/{HOOKS_PLUGIN}",
                    "version": HOOKS_CONTRACT_VERSION,
                }
            ],
        },
        f"plugins/{HOOKS_PLUGIN}/.claude-plugin/plugin.json": {
            "name": HOOKS_PLUGIN,
            "version": HOOKS_CONTRACT_VERSION,
            "description": "Agnes session hooks for Codex",
        },
        f"plugins/{HOOKS_PLUGIN}/hooks/hooks.json": {
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "agnes hook session-start --client codex",
                                "statusMessage": "Agnes",
                            }
                        ]
                    }
                ],
                "SessionEnd": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "agnes hook session-end --client codex",
                                "timeout": 3,
                            }
                        ]
                    }
                ],
            }
        },
    }


def render_hooks_marketplace(root: Path) -> None:
    """Write the marketplace under ``root``; idempotent (unchanged files untouched)."""
    for rel, payload in _files().items():
        target = Path(root) / rel
        text = json.dumps(payload, indent=2) + "\n"
        try:
            if target.read_text(encoding="utf-8") == text:
                continue
        except OSError:
            pass
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
