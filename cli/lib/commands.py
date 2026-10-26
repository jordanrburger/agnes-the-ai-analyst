from __future__ import annotations

import contextlib
import sys
from pathlib import Path

from src.text_files import holds_text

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
            if not holds_text(target, body):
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


def _private_everywhere() -> bool:
    from cli.lib.server_features import AGNES_PRIVATE_EVERYWHERE, cached_server_features

    try:
        return AGNES_PRIVATE_EVERYWHERE in cached_server_features()
    except Exception:  # noqa: BLE001
        return False


def _remove_user_copies_we_installed(workspace_commands_dir: Path) -> None:
    from cli.lib.user_scope import user_commands_dir

    commands_dir = user_commands_dir()
    if workspace_commands_dir.resolve() == commands_dir.resolve():
        return
    for source_name, dest_name in _USER_SCOPE_COMMANDS:
        target = commands_dir / dest_name
        if holds_text(target, _template_body(source_name)):
            with contextlib.suppress(OSError):
                target.unlink()


def install_claude_commands(workspace: Path) -> None:
    commands_dir = workspace / ".claude" / "commands"
    commands_dir.mkdir(parents=True, exist_ok=True)

    everywhere = _private_everywhere()
    workspace_commands = _MANAGED_COMMANDS if everywhere else _MANAGED_COMMANDS + _USER_SCOPE_COMMANDS
    for source_name, dest_name in workspace_commands:
        body = _template_body(source_name)
        dest = commands_dir / dest_name
        if not holds_text(dest, body):
            dest.write_text(body, encoding="utf-8")

    if not everywhere:
        _remove_user_copies_we_installed(commands_dir)
    elif install_user_claude_commands():
        _remove_workspace_copies_of_user_commands(commands_dir)
