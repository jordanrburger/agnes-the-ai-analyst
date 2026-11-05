"""Workspace-scoped Claude Code hook installer.

Lifted from `cli/commands/analyst.py:_install_claude_hooks` (which gets
deleted in Task 18) so `agnes init` and any future caller can use it
without dragging in the deleted command module.

Design notes:
- Workspace-scoped (`<workspace>/.claude/settings.json`), NOT user-home.
  The hooks fire only when Claude Code opens this workspace.
- Idempotent: second invocation drops prior `agnes self-upgrade` /
  `agnes pull` / `agnes push` / `agnes refresh-marketplace` / `da sync`
  entries (matched by command substring) and appends fresh entries.
  Third-party hooks (mixed entries, foreign commands) are left alone.
- Each hook trails with `; true` and runs detached (`( nohup ... & )`) so the
  hook never blocks a session on a transient sync error or a slow run.
- SessionStart gets ONE entry: a detached `agnes update --quiet`. That single
  command is the unified convergence — it self-upgrades the CLI, applies the
  workspace template, re-asserts the Agnes-owned hooks/statusLine/commands,
  refreshes marketplace plugins, records the content-export policy for an
  older workspace, and pulls data — then writes a run report. It never uploads
  session content.
  It runs detached (`( nohup ... & )`, like the SessionEnd push) so it never
  blocks session start, sets `AGNES_NO_UPDATE_CHECK` internally so it doesn't
  recurse, and holds a single-instance lock so only one runs at a time. It
  replaces the older two entries (the `agnes self-upgrade; agnes pull` chain
  and a separate `agnes refresh-marketplace --check`); workspaces still on the
  old form auto-migrate because `_OUR_COMMAND_MARKERS` matches those commands.

  There is no `agnes capture-session` entry any more. `agnes push` now
  scans the workspace's Claude Code session folder directly (anchored on
  the `workspace_root` config key), which is reliable on macOS where the
  hook stdin the old capture step depended on is delivered empty. The
  capture-session markers below stay in `_OUR_COMMAND_MARKERS` only so the
  old entries are stripped from a pre-existing settings.json on the next
  `agnes init` / self-upgrade refresh.

- SessionStart gets a second, SYNCHRONOUS entry: `agnes statusline
  --session-start`. Because the update above discards its output, a failing
  sync (an expired PAT 401ing every step for days) was invisible. This entry
  reads the last `update.log` report and, only when it carries a problem,
  prints the hook JSON whose `additionalContext` asks Claude to tell the
  user. Local file read, no network; prints nothing when all is well.

- SessionStart gets a third entry only while the server advertises the
  `telemetry-honours-content-export` capability: `agnes hook content-policy`.
  It reads the SessionStart payload and, when the workspace's export policy is
  off, starts a detached `agnes mark-private --session <id>`. It stays in the
  foreground only as long as a local file read takes, keeps stdin for the
  payload, and goes away on the next update once the capability does.

- SessionEnd gets one entry: `agnes push --quiet` wrapped to detach into
  the background.

- `permissions.allow` gets the `Bash(agnes …)` allow-rules so Claude Code's
  auto-mode classifier never pauses a session on Agnes CLI commands — see
  `_AGNES_PERMISSION_ALLOW_RULES` for the mechanics and the dual spelling.

  The push must detach because Claude Code in `-p` (headless) mode
  terminates SessionEnd hook subprocesses after ~1 second regardless of
  work in progress, so a synchronous `agnes push` (which uploads N session
  JSONLs serially and typically takes 5-30s) gets killed mid-stream and
  most files never reach the server. The `( nohup ... & )` subshell
  orphans the upload child so it survives the Claude shutdown. Errors are
  routed to /dev/null — no worse than the previous `2>/dev/null` form.
  Operators who want visibility into push failures can manually run
  `agnes push --json`.

  SessionEnd is also not guaranteed to fire at all: a closed terminal
  window (or a crash / kill) can take Claude Code down before it reaches
  the hook. Any transcript a push missed that way is uploaded by the NEXT
  SessionEnd push, which re-scans the whole folder; the upload ledger dedups
  what already landed. SessionStart uploads nothing.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# Substrings that identify "our" hook commands. Includes legacy `da sync`
# so a workspace bootstrapped by an older CLI gets cleanly upgraded on the
# next `agnes init` run. `agnes init` is listed so the one-time setup hook
# written into Cowork bundles is replaced by the proper pull/push hooks the
# first time `agnes init` calls `install_claude_hooks`.
#
# `agnes capture-session` and the two `capture-session/*.sh` script paths
# stay here purely for MIGRATION cleanup: the capture step is gone, but a
# settings.json seeded by an older CLI (CLI-form `agnes capture-session`) or
# by the template (`bash .claude/hooks/capture-session/capture.sh`) still
# carries those SessionStart/SessionEnd entries — matching them here lets the
# next install / refresh strip them instead of leaving a dead entry that
# shells out to a deleted script.
# Synchronous SessionStart entry that tells the model about a failing
# background update. Matched by the "agnes statusline" marker below.
SESSION_START_CONTEXT_HOOK_CMD = 'bash -c "agnes statusline --session-start 2>/dev/null ; true"'
CONTENT_POLICY_HOOK_MARKER = "agnes hook content-policy"
CONTENT_POLICY_HOOK_CMD = f'bash -c "{CONTENT_POLICY_HOOK_MARKER} 2>/dev/null ; true"'
SESSION_END_PUSH_HOOK_CMD = (
    'bash -c "( nohup agnes push --quiet --client claude-code --workspace . </dev/null >/dev/null 2>&1 & ) ; true"'
)

_OUR_COMMAND_MARKERS = (
    "agnes self-upgrade",
    "agnes update",
    "agnes pull",
    "agnes push",
    "agnes refresh-marketplace",
    "agnes capture-session",
    "capture-session/capture.sh",
    "capture-session/stop-guard.sh",
    "agnes mark-private",
    "agnes statusline",
    "agnes hook",
    "agnes init",
    "da sync",
)

PROFILE_PREFIX_RE = re.compile(r"\bagnes --profile(?:=|\s+)([a-z0-9][a-z0-9-]{0,31})(?=[\s\"']|$)")


def command_is_ours(command: str) -> bool:
    normalized = PROFILE_PREFIX_RE.sub("agnes", command)
    return any(marker in normalized for marker in _OUR_COMMAND_MARKERS)


def command_profile(command: str) -> str:
    match = PROFILE_PREFIX_RE.search(command)
    return match.group(1) if match else "default"


# Workspace permission allow-rules for the Agnes CLI. Claude Code resolves an
# explicit `permissions.allow` match immediately — BEFORE its auto-mode safety
# classifier evaluates the command — so pre-approving `agnes …` keeps the
# classifier from pausing setup (or any later session) on `agnes init` /
# `agnes refresh-marketplace --bootstrap` / `agnes pull`: commands the
# workspace owner installed this CLI to run. Claude Code live-reloads
# settings.json mid-session, so the rules cover the remainder of the very
# session that ran `agnes init`.
#
# Both spellings are written on purpose: `Bash(agnes:*)` is the classic
# documented prefix form, `Bash(agnes *)` the newer space-wildcard form —
# carrying both keeps the rules effective across Claude Code versions.
_AGNES_PERMISSION_ALLOW_RULES = (
    "Bash(agnes:*)",
    "Bash(agnes *)",
)


def _server_honours_content_export() -> bool:
    from cli.lib.server_features import TELEMETRY_HONOURS_CONTENT_EXPORT, cached_server_features

    try:
        return TELEMETRY_HONOURS_CONTENT_EXPORT in cached_server_features()
    except Exception:  # noqa: BLE001
        return False


def workspace_has_content_policy_hook(workspace: Path) -> bool:
    try:
        cfg = json.loads((workspace / ".claude" / "settings.json").read_text(encoding="utf-8"))
        entries = cfg["hooks"]["SessionStart"]
        return any(CONTENT_POLICY_HOOK_MARKER in h.get("command", "") for e in entries for h in e.get("hooks", []))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def install_claude_hooks(workspace: Path) -> None:
    """Install the SessionStart hook (one detached `agnes update --quiet`) and
    the SessionEnd hook (detached `agnes push`), plus the `agnes statusline`
    statusLine and the `Bash(agnes …)` permission allow-rules.

    Idempotent. Workspace-scoped (writes `<workspace>/.claude/settings.json`).
    Preserves third-party hooks and other event types. On a corrupt
    settings.json it backs the file up (`.corrupt.<ts>`) and rebuilds rather
    than skipping.

    Every caller invokes this writer unconditionally — `agnes init`
    (BOTH default and override modes: in override it runs after
    `apply_override`, re-asserting the Agnes-owned entries on top of the
    admin template), `agnes update` step 3, and
    `maybe_refresh_claude_hooks` from `agnes self-upgrade` — so hooks,
    statusLine, and the permission allow-rules stay converged on every
    path that touches the workspace.
    """
    settings_path = workspace / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)

    current: str | None = None
    if settings_path.exists():
        current = settings_path.read_text(encoding="utf-8")
        try:
            cfg = json.loads(current)
        except json.JSONDecodeError:
            # Self-heal a corrupt settings.json instead of giving up. The old
            # behaviour (`return`) bricked hook repair entirely: a malformed
            # file could never be fixed by `agnes init`/`self-upgrade`/`update`.
            # Back up the unparseable file (so the analyst can recover any
            # third-party keys by hand) and rebuild Agnes's managed entries
            # from an empty config.
            from datetime import datetime, timezone

            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            corrupt = settings_path.with_name(f"{settings_path.name}.corrupt.{ts}")
            try:
                corrupt.write_bytes(settings_path.read_bytes())
                print(
                    f"Warning: {settings_path} was not valid JSON; backed it up to "
                    f"{corrupt.name} and rebuilt the Agnes hook entries.",
                    file=sys.stderr,
                )
            except OSError:
                print(
                    f"Warning: {settings_path} was not valid JSON and could not be "
                    f"backed up; rebuilt the Agnes hook entries from scratch.",
                    file=sys.stderr,
                )
            cfg = {}
    else:
        cfg = {}

    hooks = cfg.setdefault("hooks", {})

    def _replace_or_add(event: str, commands: list[str]) -> None:
        existing = hooks.setdefault(event, [])
        # Remove ALL prior entries that look like ours (every command in
        # the entry matches one of our markers). Third-party entries
        # — which have commands like `echo hi from another tool` — fall
        # through unchanged.
        for entry in list(existing):
            entry_cmds = [h.get("command", "") for h in entry.get("hooks", [])]
            if entry_cmds and all(command_is_ours(c) for c in entry_cmds):
                existing.remove(entry)
        # Append fresh entries — one per command. Independent entries mean
        # a failure in one (e.g. refresh-marketplace on a workspace that
        # never cloned the marketplace) doesn't suppress the other.
        for cmd in commands:
            existing.append({"hooks": [{"type": "command", "command": cmd}]})

    # Both entries are wrapped in `bash -c "..."` for Windows compatibility:
    # Claude Code on Windows runs hook commands directly (no shell), so the
    # `2>/dev/null` redirection, the `( ... & )` detach subshell, and the
    # `; true` short-circuit never get interpreted unless we explicitly invoke
    # bash. (Git Bash on PATH or WSL satisfies this.)
    #
    # No `agnes capture-session` entry: `agnes push` scans the workspace's
    # Claude Code session folder directly (anchored on the `workspace_root`
    # config key), so there's nothing to capture at SessionStart. Any
    # leftover capture entry from a CLI- or template-seeded settings.json is
    # stripped because its command matches a `_OUR_COMMAND_MARKERS` substring
    # ("agnes capture-session" or "capture-session/capture.sh").
    # Detached via `( nohup ... & )` (like the SessionEnd push) so it NEVER
    # blocks session start; a freshly-installed CLI binary, if any, activates
    # next session. `agnes update` sets AGNES_NO_UPDATE_CHECK internally so it
    # doesn't recurse, and holds update.lock so only one runs.
    #
    # This replaces the older two entries (`self-upgrade; pull` chain + a
    # separate `refresh-marketplace --check`). Workspaces still on the old form
    # auto-migrate here: `_replace_or_add` strips entries whose commands match
    # `_OUR_COMMAND_MARKERS` (which covers `agnes self-upgrade` / `agnes pull` /
    # `agnes refresh-marketplace` / `agnes update`) and re-adds just this one.
    #
    # The second entry is synchronous on purpose — its stdout IS the product:
    # Claude Code reads the hook JSON and adds `additionalContext` to the
    # session. It reports problems from the most recent finished update run
    # (usually the previous session's — the one above is normally still in
    # flight) and prints nothing when there are none.
    # stdin is left attached: it carries the SessionStart payload.
    _replace_or_add(
        "SessionStart",
        [
            'bash -c "( nohup agnes update --quiet </dev/null >/dev/null 2>&1 & ) ; true"',
            SESSION_START_CONTEXT_HOOK_CMD,
            *([CONTENT_POLICY_HOOK_CMD] if _server_honours_content_export() else []),
        ],
    )
    # SessionEnd runs the detached push. Claude Code in `-p` (headless) mode
    # SIGTERMs hook subprocesses after ~1 second regardless of work in
    # progress; a synchronous `agnes push` (5-30s for a typical workspace)
    # gets killed mid-first-upload and most session JSONLs never reach the
    # server. The subshell `( ... & )` backgrounds the child and exits
    # immediately, orphaning it to init/launchd so it survives the hook
    # subprocess kill. `bash -c` mirrors the refresh-marketplace pattern
    # for Windows compatibility (Claude Code on Windows runs hook commands
    # directly, no shell). `; true` keeps the line exit-0 like the old
    # `|| true` form. push dedups against its upload ledger, so re-scanning
    # the folder every SessionEnd never re-uploads an unchanged transcript.
    _replace_or_add(
        "SessionEnd",
        [SESSION_END_PUSH_HOOK_CMD],
    )

    _install_statusline(cfg)
    _install_permissions(cfg)

    rendered = json.dumps(cfg, indent=2) + "\n"
    if rendered != current:
        settings_path.write_text(rendered, encoding="utf-8")


# Claude Code's `statusLine` setting tells the editor to invoke a command
# on every status-bar refresh and display the first line of stdout. We
# wire it to `agnes statusline`, which surfaces the `🔒 agnes-private`
# indicator when the current session is marked private.
#
# Politeness: if the user (or another tool) has already set a `statusLine`
# in the workspace `settings.json`, we leave it untouched and emit a
# one-line stderr warning. Customizing the status bar is a personal
# preference and Agnes shouldn't clobber it. Operators who want both
# their custom output and the private indicator can compose `agnes
# statusline` into their own status-line command manually.
_STATUSLINE_MARKER = "agnes statusline"


def _install_statusline(cfg: dict) -> None:
    existing = cfg.get("statusLine")
    # Distinguish "key absent" / "key=null" / "key=empty string" from any
    # real value. A `None` or `""` value is legal JSON but conveys "no
    # statusLine wanted" rather than "default" — overwriting it would
    # silently undo the user's explicit opt-out.
    if existing is None or existing == "":
        cfg["statusLine"] = {"type": "command", "command": "agnes statusline"}
        return
    if isinstance(existing, dict) and _STATUSLINE_MARKER in str(existing.get("command", "")):
        return  # already ours — idempotent re-init
    print(
        "Warning: existing statusLine in .claude/settings.json preserved. "
        "To show the agnes-private indicator alongside your custom status, "
        "add `agnes statusline` to your command.",
        file=sys.stderr,
    )


def _install_permissions(cfg: dict) -> None:
    """Merge the Agnes CLI allow-rules into ``permissions.allow``.

    Additive and idempotent: existing entries (the analyst's own rules,
    an admin template's deny/ask lists) are preserved untouched; each
    Agnes rule is appended only when absent. Unrecognised shapes (a
    non-dict ``permissions``, a non-list ``allow``) are left exactly as
    found — same politeness contract as the statusLine writer: never
    clobber a value we don't understand.
    """
    permissions = cfg.setdefault("permissions", {})
    if not isinstance(permissions, dict):
        return
    allow = permissions.setdefault("allow", [])
    if not isinstance(allow, list):
        return
    for rule in _AGNES_PERMISSION_ALLOW_RULES:
        if rule not in allow:
            allow.append(rule)


def workspace_has_agnes_hooks(workspace: Path) -> bool:
    """True iff ``workspace/.claude/settings.json`` already shows signs of a
    prior ``agnes init``: at least one Agnes-managed hook entry, or our
    statusLine command.

    Used as a guard by :func:`maybe_refresh_claude_hooks` so that a manual
    ``agnes self-upgrade`` (invoked from an arbitrary cwd — e.g. the user's
    home dir) does not accidentally install hooks into a directory that is not
    an Agnes workspace. The automatic SessionStart update path is now a
    detached ``agnes update``.

    Returns False on missing / malformed settings.json — the caller treats
    that as "not an Agnes workspace", so the refresh skips.
    """
    settings_path = workspace / ".claude" / "settings.json"
    if not settings_path.exists():
        return False
    try:
        cfg = json.loads(settings_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    if not isinstance(cfg, dict):
        return False
    sl = cfg.get("statusLine")
    if isinstance(sl, dict) and _STATUSLINE_MARKER in str(sl.get("command", "")):
        return True
    hooks = cfg.get("hooks", {})
    if not isinstance(hooks, dict):
        return False
    for entries in hooks.values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for h in entry.get("hooks", []) or []:
                cmd = h.get("command", "") if isinstance(h, dict) else ""
                if command_is_ours(cmd):
                    return True
    return False


# Substrings that identify a workspace bootstrapped by the OLD server flow
# (pre-`agnes init`). These workspaces have a SessionEnd/SessionStart hook
# that uploaded sessions via the server's `collect_session` script and
# never install the `agnes self-upgrade` / `agnes pull` SessionStart hooks
# — so the CLI sits on a stale version indefinitely. Matched by substring
# so any variant of the old layout (direct python invocation, a wrapper
# shell script under server/scripts/, …) is caught.
_LEGACY_COMMAND_MARKERS = (
    "collect_session",
    "server/scripts/",
)


def workspace_has_legacy_hooks(workspace: Path) -> bool:
    """True iff ``workspace/.claude/settings.json`` carries a hook from the
    OLD server flow (a SessionStart/SessionEnd command referencing
    ``collect_session`` or ``server/scripts/``) AND the workspace does not
    already have modern Agnes hooks.

    Legacy-flow workspaces never invoke ``agnes self-upgrade`` (it is only
    wired by ``agnes init``), so their CLI drifts stale indefinitely.
    ``agnes pull`` calls this to emit a one-line nudge pointing the analyst
    at ``agnes init``. We do NOT auto-migrate — the analyst owns when their
    hook layout changes.

    The ``not workspace_has_agnes_hooks`` guard ensures a workspace already
    on the modern layout is never flagged, even if a stray legacy entry
    lingers alongside the new hooks — once ``agnes init`` has run, the
    self-upgrade hook is wired and the nudge is moot. Returns False on
    missing / malformed settings.json.
    """
    settings_path = workspace / ".claude" / "settings.json"
    if not settings_path.exists():
        return False
    try:
        cfg = json.loads(settings_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    if not isinstance(cfg, dict):
        return False
    hooks = cfg.get("hooks", {})
    if not isinstance(hooks, dict):
        return False
    has_legacy = False
    for event in ("SessionStart", "SessionEnd"):
        entries = hooks.get(event, [])
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for h in entry.get("hooks", []) or []:
                cmd = h.get("command", "") if isinstance(h, dict) else ""
                if any(marker in cmd for marker in _LEGACY_COMMAND_MARKERS):
                    has_legacy = True
    if not has_legacy:
        return False
    # Already on the modern layout → no nudge (self-upgrade is wired).
    return not workspace_has_agnes_hooks(workspace)


def maybe_refresh_claude_hooks(workspace: Path) -> bool:
    """Idempotently re-install Agnes hooks if ``workspace`` already looks like
    an Agnes workspace, otherwise no-op.

    Called from ``agnes self-upgrade`` so that operators on workspaces
    initialized with an older CLI version pick up the current hook layout
    on the next session-start, without needing to re-run ``agnes init``
    manually. This is what migrates an existing workspace off the removed
    ``agnes capture-session`` SessionStart/SessionEnd entries (CLI- or
    template-seeded) and onto the scan-based ``agnes push`` layout —
    otherwise the dead capture entry would keep shelling out to a deleted
    helper on every session.

    The guard (``workspace_has_agnes_hooks``) makes this safe to call from
    any working directory: ``agnes self-upgrade`` invoked from ``~/`` will
    not create ``~/.claude/`` or write hooks there.

    Returns True if hooks were refreshed; False if the workspace looked
    non-Agnes and we skipped.

    Runs regardless of the Initial Workspace Template sentinel
    (`override: true`). Override governs *init-time* skip only —
    runtime hook migration is unconditional so an analyst working in
    an admin-templated workspace still picks up new Agnes hook
    layouts from a stale snapshot. Admin custom hooks are preserved
    because `_replace_or_add` rewrites only entries matching
    `_OUR_COMMAND_MARKERS`; foreign commands fall through unchanged.
    """
    if not workspace_has_agnes_hooks(workspace):
        return False
    install_claude_hooks(workspace)
    return True
