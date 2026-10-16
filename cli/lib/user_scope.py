"""User-scope (all-repositories) writers — spec §6.4.

Two direct-edit surfaces, both governed by the same recovery philosophy:
on anything unexpected, warn to stderr and leave the user's file untouched
(never back up + rebuild a user-owned file — mirrors `cli/lib/automode.py`).

1. `~/.claude/CLAUDE.md` rails block, fenced by exact markers.
2. The `hooks` key in `~/.claude/settings.json` — no `claude` CLI exists
   for hook management, so the entry is merged directly using the
   workspace installer's `_OUR_COMMAND_MARKERS` contract.

Claude-Code-owned JSON (`enabledPlugins`, `mcpServers`) is NEVER written
here — the `claude` CLI is the only writer for those (spec §6.4).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from cli.lib.session_paths import user_settings_path


RAILS_BEGIN = "<!-- BEGIN agnes-global (managed by 'agnes global enable'; edits inside are overwritten) -->"
RAILS_END = "<!-- END agnes-global -->"

# Identical literal to the workspace SessionStart entry in
# `cli/lib/hooks.py` — the user-level hook is the same detached update.
GLOBAL_UPDATE_HOOK_CMD = 'bash -c "( nohup agnes update --quiet </dev/null >/dev/null 2>&1 & ) ; true"'

# The user-level copy of the workspace's synchronous SessionStart context
# hook (`cli.lib.hooks.SESSION_START_CONTEXT_HOOK_CMD`): tells the model about
# a failing background update in sessions opened outside the workspace too.
# NOT the identical literal, on purpose: `--user-scope` makes it step aside in
# a directory whose project settings already run the workspace copy, so a
# session in the workspace gets the context once rather than twice.
GLOBAL_CONTEXT_HOOK_CMD = 'bash -c "agnes statusline --session-start --user-scope 2>/dev/null ; true"'

# Installed together, one entry each (like the workspace installer), so one
# failing never suppresses the other.
GLOBAL_SESSION_START_CMDS = (GLOBAL_UPDATE_HOOK_CMD, GLOBAL_CONTEXT_HOOK_CMD)


def user_claude_md_path() -> Path:
    """The user-level CLAUDE.md Claude Code actually reads.

    Derived from the same root as :func:`user_settings_path` so a
    ``CLAUDE_CONFIG_DIR`` relocation moves the rails block along with the
    settings/hook writes — otherwise the block would land in a file Claude
    Code never loads for that user.
    """
    return user_settings_path().parent / "CLAUDE.md"


def user_commands_dir() -> Path:
    return user_settings_path().parent / "commands"


def _split_on_block(text: str, begin: str = RAILS_BEGIN, end_marker: str = RAILS_END) -> tuple[str, str, str] | None:
    """(before, inside, after) for exactly one well-formed marker pair;
    None when markers are absent; raises ValueError when malformed
    (duplicated or unmatched markers)."""
    begins = text.count(begin)
    ends = text.count(end_marker)
    if begins == 0 and ends == 0:
        return None
    if begins != 1 or ends != 1:
        raise ValueError("duplicated markers")
    start = text.index(begin)
    end = text.index(end_marker)
    if end < start:
        raise ValueError("END before BEGIN")
    return (
        text[:start],
        text[start + len(begin) : end],
        text[end + len(end_marker) :],
    )


def _render_block(content: str, begin: str = RAILS_BEGIN, end_marker: str = RAILS_END) -> str:
    return f"{begin}\n{content.rstrip()}\n{end_marker}"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".agnes-user-scope.", dir=str(path.parent))
    try:
        try:
            os.write(fd, text.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except Exception:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        raise


def upsert_rails_block(claude_md: Path, content: str, begin: str = RAILS_BEGIN, end_marker: str = RAILS_END) -> str:
    existing = claude_md.read_text(encoding="utf-8") if claude_md.exists() else None
    block = _render_block(content, begin, end_marker)
    if existing is None:
        _atomic_write(claude_md, block + "\n")
        return "created"
    try:
        parts = _split_on_block(existing, begin, end_marker)
    except ValueError:
        print(
            f"warn: {claude_md} has duplicated/unmatched agnes-global markers; "
            "left untouched. Repair by hand, then re-run `agnes global enable`.",
            file=sys.stderr,
        )
        return "skipped_malformed"
    if parts is None:
        sep = "" if existing.endswith("\n") else "\n"
        _atomic_write(claude_md, existing + sep + block + "\n")
        return "created"
    before, inside, after = parts
    if inside.strip("\n") == content.rstrip():
        return "unchanged"
    _atomic_write(claude_md, before + block + after)
    return "updated"


def remove_rails_block(claude_md: Path, begin: str = RAILS_BEGIN, end_marker: str = RAILS_END) -> str:
    if not claude_md.exists():
        return "absent"
    existing = claude_md.read_text(encoding="utf-8")
    try:
        parts = _split_on_block(existing, begin, end_marker)
    except ValueError:
        print(
            f"warn: {claude_md} has duplicated/unmatched agnes-global markers; left untouched.",
            file=sys.stderr,
        )
        return "skipped_malformed"
    if parts is None:
        return "absent"
    before, _inside, after = parts
    # Precisely invert `upsert_rails_block`: the splice appended exactly one
    # "\n" after END (and never touched `before`), so dropping the block plus
    # that single newline restores the pre-enable content byte-for-byte for
    # every file that ended with a newline (spec §10 "byte-identical outside
    # markers"). A file that lacked an EOF newline before enable keeps the
    # one separator newline enable added — accepted cosmetic residue.
    merged = before + (after[1:] if after.startswith("\n") else after)
    if not merged.strip():
        claude_md.unlink()
    else:
        _atomic_write(claude_md, merged)
    return "removed"


def _load_user_settings() -> dict | None:
    """Parsed user settings dict; {} when the file is absent; None when the
    file exists but is unreadable/not-an-object (leave-untouched signal)."""
    path = user_settings_path()
    if not path.exists():
        return {}
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return cfg if isinstance(cfg, dict) else None


def _write_user_settings(cfg: dict) -> None:
    path = user_settings_path()
    mode = path.stat().st_mode & 0o777 if path.exists() else None
    _atomic_write(path, json.dumps(cfg, indent=2) + "\n")
    if mode is not None:
        os.chmod(path, mode)


def global_update_hook_cmd(profile: str) -> str:
    if profile == "default":
        return GLOBAL_UPDATE_HOOK_CMD
    return f'bash -c "( nohup agnes --profile {profile} update --quiet </dev/null >/dev/null 2>&1 & ) ; true"'


def global_context_hook_cmd(profile: str) -> str:
    if profile == "default":
        return GLOBAL_CONTEXT_HOOK_CMD
    return f'bash -c "agnes --profile {profile} statusline --session-start --user-scope 2>/dev/null ; true"'


def _resolve_profile(profile: str | None) -> str:
    from cli.profile import active_profile, validate_name

    return active_profile() if profile is None else validate_name(profile)


def _is_ours(entry: dict, profile: str | None = None) -> bool:
    from cli.lib.hooks import command_is_ours, command_profile

    cmds = [h.get("command", "") for h in entry.get("hooks", []) if isinstance(h, dict)]
    if not cmds or not all(command_is_ours(c) for c in cmds):
        return False
    return profile is None or all(command_profile(c) == profile for c in cmds)


def install_user_session_hook(profile: str | None = None) -> str:
    profile = _resolve_profile(profile)
    cfg = _load_user_settings()
    if cfg is None:
        print(f"warn: {user_settings_path()} is not valid JSON; left untouched.", file=sys.stderr)
        return "skipped_malformed"
    hooks = cfg.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        print(f"warn: {user_settings_path()} `hooks` is not an object; left untouched.", file=sys.stderr)
        return "skipped_malformed"
    entries = hooks.setdefault("SessionStart", [])
    if not isinstance(entries, list):
        print(
            f"warn: {user_settings_path()} `hooks.SessionStart` is not a list; left untouched.",
            file=sys.stderr,
        )
        return "skipped_malformed"
    ours = [e for e in entries if isinstance(e, dict) and _is_ours(e, profile)]
    canonical = [
        {"hooks": [{"type": "command", "command": cmd}]}
        for cmd in (global_update_hook_cmd(profile), global_context_hook_cmd(profile))
    ]
    if ours == canonical:
        return "unchanged"
    for e in ours:
        entries.remove(e)
    entries.extend(canonical)
    _write_user_settings(cfg)
    return "installed"


def remove_user_session_hook(profile: str | None = None) -> str:
    profile = _resolve_profile(profile)
    cfg = _load_user_settings()
    if cfg is None:
        print(f"warn: {user_settings_path()} is not valid JSON; left untouched.", file=sys.stderr)
        return "skipped_malformed"
    entries = cfg.get("hooks", {}).get("SessionStart") if isinstance(cfg.get("hooks"), dict) else None
    if not isinstance(entries, list):
        return "absent"
    ours = [e for e in entries if isinstance(e, dict) and _is_ours(e, profile)]
    if not ours:
        return "absent"
    for e in ours:
        entries.remove(e)
    _write_user_settings(cfg)
    return "removed"


def user_session_hook_state(command: str = GLOBAL_UPDATE_HOOK_CMD, profile: str | None = None) -> str:
    """`ok` when one of our user-level SessionStart entries runs exactly
    ``command``. Per command, so `status` can tell a layer installed by an
    older CLI (update hook only) from a complete one."""
    cfg = _load_user_settings()
    if cfg is None:
        return "malformed"
    entries = cfg.get("hooks", {}).get("SessionStart") if isinstance(cfg.get("hooks"), dict) else None
    if not isinstance(entries, list):
        return "missing"
    for e in entries:
        if (
            isinstance(e, dict)
            and _is_ours(e, profile)
            and any(isinstance(h, dict) and h.get("command") == command for h in e.get("hooks", []))
        ):
            return "ok"
    return "missing"


def load_global_rails() -> str:
    """The compact rails content shipped with this CLI version (spec §6.1
    step 4). Markers are added by the splice, not stored in the template."""
    template = Path(__file__).parent.parent / "templates" / "global_rails.md"
    return template.read_text(encoding="utf-8")


def load_global_rails_codex() -> str:
    template = Path(__file__).parent.parent / "templates" / "global_rails_codex.md"
    return template.read_text(encoding="utf-8")


def rails_block_state(claude_md: Path, content: str, begin: str = RAILS_BEGIN, end_marker: str = RAILS_END) -> str:
    if not claude_md.exists():
        return "missing"
    try:
        parts = _split_on_block(claude_md.read_text(encoding="utf-8"), begin, end_marker)
    except ValueError:
        return "malformed"
    if parts is None:
        return "missing"
    return "ok" if parts[1].strip("\n") == content.rstrip() else "drifted"
