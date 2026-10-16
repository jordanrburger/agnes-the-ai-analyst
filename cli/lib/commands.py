"""Claude Code slash-command installer.

Sibling to `cli/lib/hooks.py`. Where hooks live in
`<workspace>/.claude/settings.json`, slash commands live as one
markdown file per command in `<workspace>/.claude/commands/`. This
module installs the Agnes-managed slash commands into a workspace.

Design notes:
- Idempotent: always overwrites *our* files (server-managed canonical
  content, naturally evolves with the CLI version) but never touches
  third-party slash commands the user (or another tool) may have
  authored under `.claude/commands/`. Listing files individually
  rather than wiping the directory keeps custom commands safe.
- Templates ship inside the wheel under `cli/templates/commands/`.
  `pyproject.toml` declares `cli` as a hatch wheel package, so
  hatchling includes the markdown bodies during the build the same
  way it ships `config/agnes_workspace_template.txt`.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

# Slash commands managed by `agnes init`. Source (template name on
# disk under `cli/templates/commands/`) → destination filename in
# `<workspace>/.claude/commands/`. Today both names match; the indirection
# keeps the door open for renaming (e.g. internal template name vs the
# `/<command>` slug exposed to Claude Code).
_MANAGED_COMMANDS: tuple[tuple[str, str], ...] = (
    ("update-agnes-plugins.md", "update-agnes-plugins.md"),
    ("agnes-wallet.md", "agnes-wallet.md"),
)

_USER_SCOPE_COMMANDS: tuple[tuple[str, str], ...] = (("agnes-private.md", "agnes-private.md"),)


# Defensive fallbacks used when the bundled template is missing on disk
# (broken install, stripped-down test environment). Keyed by source
# template filename so a missing `agnes-private.md` doesn't get
# clobbered with `update-agnes-plugins` content.
_FALLBACK_BODIES: dict[str, str] = {
    "update-agnes-plugins.md": (
        "---\n"
        "description: Update Agnes marketplace plugins to latest versions\n"
        "---\n"
        "\n"
        "Run `agnes refresh-marketplace` and report the output.\n"
    ),
    "agnes-private.md": (
        "---\n"
        "description: Mark the current Claude Code session as private\n"
        "disable-model-invocation: true\n"
        "allowed-tools: Bash(agnes mark-private:*)\n"
        "---\n"
        "\n"
        "!`agnes mark-private`\n"
    ),
    "agnes-wallet.md": (
        "---\n"
        "description: Buy a paid (x402) data source or service through the Agnes Agent Wallet\n"
        "---\n"
        "\n"
        "Read `agnes wallet buy --help`, check `agnes wallet status`, quote first with "
        "`agnes wallet buy <url> --max-usd <usd> --purpose <why> --expect <what> --quote` (pays nothing), "
        "then buy with the same command without `--quote`; "
        "retry only with the same `--idempotency-key`.\n"
    ),
}


def _templates_dir() -> Path:
    """Locate the bundled-template directory.

    `cli/lib/commands.py` → `cli/templates/commands/`.
    Two `.parent` hops: lib/ → cli/, then descend into templates/commands/.
    """
    return Path(__file__).parent.parent / "templates" / "commands"


def _template_body(source_name: str) -> str:
    source_path = _templates_dir() / source_name
    try:
        return source_path.read_text(encoding="utf-8")
    except OSError:
        print(
            f"Warning: bundled slash-command template {source_path} missing; writing defensive fallback.",
            file=sys.stderr,
        )
        return _FALLBACK_BODIES.get(source_name, "")


def install_user_claude_commands() -> bool:
    from cli.lib.user_scope import user_commands_dir
    from cli.profile import atomic_write_text

    commands_dir = user_commands_dir()
    try:
        commands_dir.mkdir(parents=True, exist_ok=True)
        for source_name, dest_name in _USER_SCOPE_COMMANDS:
            body = _template_body(source_name)
            target = commands_dir / dest_name
            with contextlib.suppress(OSError):
                if target.read_text(encoding="utf-8") == body:
                    continue
            atomic_write_text(target, body)
    except OSError as exc:
        print(f"Warning: could not install the user-level slash commands in {commands_dir}: {exc}", file=sys.stderr)
        return False
    return True


def _remove_workspace_copies_of_user_commands(workspace_commands_dir: Path) -> None:
    from cli.lib.user_scope import user_commands_dir

    if workspace_commands_dir.resolve() == user_commands_dir().resolve():
        return
    for _source_name, dest_name in _USER_SCOPE_COMMANDS:
        with contextlib.suppress(OSError):
            (workspace_commands_dir / dest_name).unlink(missing_ok=True)


def install_claude_commands(workspace: Path) -> None:
    """Install the Agnes-managed slash commands.

    Always writes (overwrites) the managed command files; never touches
    other files the user may have under `.claude/commands/`. Idempotent.

    Override-sentinel handling lives at the call site, not here. The
    init-time caller (`cli/commands/init.py`, gated by `override_active`)
    decides whether to skip this writer for admin-templated workspaces.
    Future runtime callers can invoke us unconditionally.
    """
    commands_dir = workspace / ".claude" / "commands"
    commands_dir.mkdir(parents=True, exist_ok=True)

    for source_name, dest_name in _MANAGED_COMMANDS:
        (commands_dir / dest_name).write_text(_template_body(source_name), encoding="utf-8")

    if install_user_claude_commands():
        _remove_workspace_copies_of_user_commands(commands_dir)
