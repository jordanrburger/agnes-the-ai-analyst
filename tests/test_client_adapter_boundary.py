"""Client-specific paths and commands live in ``cli/clients/`` only.

A command that names ``~/.claude`` or ``codex mcp`` itself grows a per-client
branch the adapter protocol exists to avoid. Legacy Claude-era modules are
allowlisted until they move behind an adapter.
"""

import pathlib
import re

PATTERNS = [
    r"~/\.claude",
    r"~/\.codex",
    r"claude plugin",
    r"codex plugin",
    r"codex mcp",
    r"\.claude/settings\.json",
    r"\bAGENTS\.md\b",
    r"\.codex/config\.toml",
]
ALLOWED = {
    "cli/commands/global_scope.py",
    "cli/lib/user_scope.py",
    "cli/lib/hooks.py",
    "cli/lib/commands.py",
    "cli/lib/session_paths.py",
    "cli/commands/init.py",
    "cli/commands/update_workspace.py",
    "cli/commands/refresh_marketplace.py",
    "cli/lib/marketplace.py",
    "cli/commands/onboard.py",
    "cli/commands/statusline.py",
}

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _offenders():
    offenders = []
    for path in sorted((ROOT / "cli").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith("cli/clients/") or "/templates/" in rel:
            continue
        text = path.read_text(encoding="utf-8")
        if any(re.search(pat, text) for pat in PATTERNS):
            offenders.append(rel)
    return offenders


def test_only_adapters_name_client_paths():
    new = [rel for rel in _offenders() if rel not in ALLOWED]
    assert not new, f"client-specific paths outside cli/clients/: {new}"


def test_allowlist_has_no_stale_entries():
    stale = sorted(ALLOWED - set(_offenders()))
    assert not stale, f"remove from ALLOWED, they no longer offend: {stale}"
