"""`agnes statusline` — Claude Code statusLine helper.

Claude Code's ``statusLine`` setting in ``settings.json`` invokes a shell
command on every status-bar render and displays the first line of its
stdout. The session payload (a JSON object containing ``session_id``,
``transcript_path``, ``workspace``, ``model``, etc.) arrives on stdin.

This command:
1. Reads the JSON payload from stdin.
2. Extracts ``session_id``.
3. Checks the workspace private list.
4. Prints ``🔒 agnes-private`` if the session is private; otherwise, when
   the last `agnes update` convergence (#744, see below) hit a problem
   (a failed step, an expiring or expired token) prints it on every render
   until a later run clears it; when it only changed something, prints a
   one-line summary for the session it landed in; otherwise prints nothing
   (empty status bar segment — lets other tools paint the rest).

Performance: this is invoked on EVERY status-bar refresh, which can be
once per second or more. The implementation is intentionally minimal —
no API calls, no heavy imports. A clean render reads `update.log` and
resolves the workspace from local config; only a report that carries a
problem also reads and decodes the stored token (a local JWT decode, no
signature check) to reconcile it. Measured at ~0.6 ms per render against
~450 ms for the `agnes` process start that every render pays anyway.

``agnes statusline --session-start`` is the same reader wired as a
synchronous SessionStart hook: when the last `agnes update` report carries a
problem it prints Claude Code's hook JSON with ``additionalContext``, so the
model tells the user at the top of the session (see ``_session_start_context``).
``--user-scope`` marks the copy `agnes global enable` installs in
``~/.claude/settings.json``: it stays silent in a directory whose own
``.claude/settings.json`` already runs the workspace copy, so a session opened
in the analyst workspace gets the context once, not twice.

All failure modes (malformed JSON, missing session_id, unreadable list)
end with exit 0 + empty stdout. Polluting Claude Code's status bar with
errors would be worse than a missing indicator.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional

import typer

from cli.lib.private_list import is_private
from cli.upgrade_status import read_status


# A Windows deferred self-update (cli/commands/_win_deferred_update) drops this
# sentinel in the config dir while it swaps the tool venv. Every render of this
# statusline is a fresh ``agnes`` process running FROM that venv, so while the
# swap is in flight we step aside (empty output, exit at once) rather than
# relaunch — and re-lock — the very files ``uv tool install --force`` must
# replace. Windows-only: POSIX upgrades in place and never writes the sentinel,
# so the check is skipped entirely there (no extra stat on the hot path).
_IS_WINDOWS = sys.platform == "win32"
_DEFERRED_UPDATE_SENTINEL = "deferred-update.active"
_DEFERRED_UPDATE_TTL_S = 600.0  # ignore a stale sentinel from a crashed helper


def _deferred_update_in_progress() -> bool:
    """True iff a Windows deferred self-update is mid-swap (a fresh sentinel)."""
    if not _IS_WINDOWS:
        return False
    from cli.profile import install_state_dir

    try:
        age = time.time() - os.stat(install_state_dir(create=False) / _DEFERRED_UPDATE_SENTINEL).st_mtime
    except OSError:
        return False
    return age < _DEFERRED_UPDATE_TTL_S


# --------------------------------------------------------------------------- #
# #744 — one-line "what changed" summary after an `agnes update` convergence.
#
# The writer is unchanged: `agnes update` (cli/commands/update.py) already
# appends one JSON line per run to `<workspace>/.claude/agnes/update.log`:
# `{ts, agnes_version, workspace, steps: [{stage, status, detail}, ...]}`.
# This reads the LAST line and renders a compact line from every step whose
# status isn't "ok"/"skipped". Two kinds of line, with different lifetimes:
#
# - PROBLEMS (a step that errored, a token about to expire or already
#   expired) render on every refresh for as long as the last report carries
#   them, and come first so truncation never cuts them. The update runs
#   detached with its output discarded, so this line is the only place a
#   user learns their sync has stopped — a PAT that expired silently for
#   days, with every authenticated step 401ing, is the case this exists for.
#   An auth failure collapses to one actionable line naming the fix.
# - NEWS (CLI upgraded, workspace refreshed, plugins enabled) renders for the
#   rest of the session in which it was first seen, then stops: the marker
#   next to the log records the report `ts` and the session that saw it.
#
# CLI honesty nuance: a freshly-installed CLI binary only activates on the
# NEXT `agnes` invocation (the running interpreter can't replace itself), so
# the "cli" stage compares the version the update.log detail names against
# the version ACTUALLY running right now (a fresh read at render time) to
# decide "already active" vs "active next session". On Windows the real
# swap happens in a detached helper *after* `update.log`'s "staged" line is
# written, so for that status the true success/failure is only known via
# `upgrade_status.json` (which the helper also writes) — used here purely to
# catch a failed deferred swap, not for version numbers.
# --------------------------------------------------------------------------- #

_UPDATE_LOG_RELPATH = (".claude", "agnes", "update.log")
_SUMMARY_MARKER_NAME = ".update-summary-shown"
_MAX_SUMMARY_LEN = 80
_NOISE_STATUSES = {"ok", "skipped"}


def _running_version() -> Optional[str]:
    """Best-effort read of the CLI version actually running right now."""
    try:
        import importlib.metadata as _md

        return _md.version("agnes-the-ai-analyst")
    except Exception:
        return None


def _update_log_path(workspace: Path) -> Path:
    return workspace.joinpath(*_UPDATE_LOG_RELPATH)


def _summary_marker_path(workspace: Path) -> Path:
    return _update_log_path(workspace).with_name(_SUMMARY_MARKER_NAME)


def _read_last_update_entry(workspace: Path) -> Optional[dict]:
    """Return the last JSON line of `update.log` as a dict, or None on any
    missing-file / read / parse problem (never raises)."""
    try:
        text = _update_log_path(workspace).read_text(encoding="utf-8")
    except OSError:
        return None
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    try:
        data = json.loads(lines[-1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _report_digest(entry: dict) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def _seen_in_earlier_session(workspace: Path, report_key: str, session_id: str) -> bool:
    """True iff this report was already shown in a DIFFERENT session.

    The marker holds ``<report_key>\n<session_id>``, the key being the
    report `ts` plus a digest of its content. A marker written by an older
    CLI holds another key shape, so its report's news shows once more.
    """
    try:
        lines = _summary_marker_path(workspace).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    if not lines or lines[0].strip() != report_key:
        return False
    seen_session = lines[1].strip() if len(lines) > 1 else ""
    return seen_session != session_id


def _mark_shown(workspace: Path, report_key: str, session_id: str) -> None:
    try:
        marker = _summary_marker_path(workspace)
        current = marker.read_text(encoding="utf-8") if marker.exists() else ""
        wanted = f"{report_key}\n{session_id}"
        if current == wanted:
            return  # hot path: every refresh of the same session
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(wanted, encoding="utf-8")
    except OSError:
        pass  # best-effort — worst case the line repeats in one more session


_VERSION_ARROW_RE = re.compile(r"^(\S+)\s*->\s*(\S+)")
_PLUGIN_COUNT_RE = re.compile(r"re-enabled (\d+)")
_TIME_LEFT_RE = re.compile(r"\((\d+ (?:day|hour|minute)s?|less than a minute)\)")
_AUTH_FAILURE_RE = re.compile(r"\b401\b|unauthori[sz]ed", re.IGNORECASE)
_CLI_FAILED = "CLI update failed"


def _same_version(a: str, b: str) -> bool:
    """Compare as PEP 440 versions: the server reports the normalised form
    (``2026.9.1``) while the installed metadata keeps the build's spelling
    (``2026.09.1``) — a string compare calls the running CLI stale."""
    if a == b:
        return True
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:
        return False
    try:
        return Version(a) == Version(b)
    except InvalidVersion:
        return False


def _short_version(v: str) -> str:
    """Drop the build's local segment for display: ``1.3.0+2026.9.36006967932``
    → ``1.3.0``. Every push stamps one, and it alone ate most of the line."""
    return v.split("+", 1)[0]


def _cli_phrase(step: dict) -> Optional[str]:
    """Render the "cli" stage, honest about staged-vs-live activation."""
    status = step.get("status")
    detail = step.get("detail")
    if status == "error":
        return _CLI_FAILED
    if status not in ("updated", "staged", "deferred"):
        return None
    if not isinstance(detail, str):
        return None
    match = _VERSION_ARROW_RE.match(detail)
    if not match:
        return None
    from_version, to_version = match.group(1), match.group(2)
    shown_from, shown_to = _short_version(from_version), _short_version(to_version)
    if shown_from == shown_to:
        shown_from, shown_to = from_version, to_version  # a build-only bump: keep the difference visible
    recorded = read_status() if status == "staged" else {}
    outcome = recorded.get("last_outcome")
    if outcome == "deferred":
        status = "deferred"
    if status == "deferred":
        # The update was intentionally not applied this run (e.g. no safe
        # rollback artifact yet) — "active next session" would overpromise.
        held = recorded.get("deferred_reason")
        if isinstance(held, str) and held:
            return f"CLI {shown_from} -> {shown_to} (deferred: {held})"
        return f"CLI {shown_from} -> {shown_to} (deferred, retrying next session)"
    if status == "staged":
        # Windows: the real outcome lands later, written by the detached
        # helper to upgrade_status.json — `update.log`'s "staged" line alone
        # can't tell success from failure.
        if outcome == "failure":
            return _CLI_FAILED
    running = _running_version()
    if running and _same_version(running, to_version):
        return f"CLI now {shown_to}"
    return f"CLI {shown_from} -> {shown_to} (active next session)"


def _token_expired(step: dict) -> bool:
    if step.get("stage") != "token":
        return False
    if step.get("status") == "expired":
        return True
    # Reports written before the "expired" status existed filed a dead token
    # under "renew-soon"; the detail still says so.
    detail = step.get("detail")
    return step.get("status") == "renew-soon" and isinstance(detail, str) and detail.startswith("expired")


def _token_phrase(step: dict) -> Optional[str]:
    if _token_expired(step):
        return "token expired"
    if step.get("status") != "renew-soon":
        return None
    detail = step.get("detail")
    match = _TIME_LEFT_RE.search(detail) if isinstance(detail, str) else None
    if match:
        return f"token expires in {match.group(1)}"
    return "token expires soon"


def _stage_phrase(step: dict) -> Optional[str]:
    stage = step.get("stage")
    status = step.get("status")
    detail = step.get("detail")
    if stage == "cli":
        return _cli_phrase(step)
    if stage == "workspace":
        if status == "merged":
            return "workspace updated"
        if status == "refreshed":
            return "workspace refreshed"
        if status == "error":
            return "workspace error"
        return None
    if stage == "marketplace":
        if status == "enabled":
            count_match = _PLUGIN_COUNT_RE.search(detail) if isinstance(detail, str) else None
            if count_match:
                n = int(count_match.group(1))
                return f"+{n} plugin{'s' if n != 1 else ''}"
            return "plugins updated"
        if status in ("bootstrapped", "reconciled"):
            return "marketplace updated"
        if status == "error":
            return "marketplace error"
        return None
    if stage == "token":
        return _token_phrase(step)
    if stage == "private-removal" and status == "warning":
        return "private session removal not confirmed"
    if status == "error":
        if stage == "pull":
            return "data pull error"
        if stage == "push":
            return "session upload error"
        if stage == "private-removal":
            return "a private session is still on the server"
        # Every stage's failure is worth a word; an unnamed one must not
        # vanish just because nobody gave it a phrase here.
        return f"{_safe_stage(stage)} error"
    return None


_STAGE_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
_REPORT_TS_RE = re.compile(r"^\d{8}T\d{6}Z$")


def _safe_stage(stage: object) -> str:
    """A stage name as printed: the update's own identifiers pass, anything
    else in that field (a hand-edited or foreign log) becomes "update"."""
    return stage if isinstance(stage, str) and _STAGE_NAME_RE.match(stage) else "update"


def _is_problem(step: dict, phrase: str) -> bool:
    return step.get("status") == "error" or phrase == _CLI_FAILED or step.get("stage") == "token"


def _is_auth_failure(step: dict) -> bool:
    detail = step.get("detail")
    return step.get("status") == "error" and isinstance(detail, str) and bool(_AUTH_FAILURE_RE.search(detail))


# Steps that talk to the server with the stored PAT. When the credential is
# bad these all fail together, whatever their detail says (`exit_code=1`,
# `check exit=1`), so under an auth failure they are counted, not listed.
# Any OTHER failing step — a CLI install that rolled back, an unwritable
# config dir — is not something `agnes auth login` fixes and stays named.
_CREDENTIAL_STAGES = frozenset({"workspace", "marketplace", "pull", "push", "global", "private-removal"})


def _stored_service_account_slug() -> Optional[str]:
    try:
        from cli.config import get_token
        from cli.token_status import service_account_slug

        return service_account_slug(get_token())
    except Exception:
        return None


def _stored_service_account_hint() -> Optional[str]:
    from cli.token_status import service_account_renewal_hint

    slug = _stored_service_account_slug()
    return service_account_renewal_hint(slug) if slug else None


def _auth_failure_line(steps: list[dict]) -> Optional[str]:
    """One actionable line when sync is failing because the credential is bad.

    An expired PAT fails every authenticated step at once; listing them one
    by one ("workspace error · marketplace error · data pull error · …")
    overflows the line and never names the fix. Failures the credential
    does not explain follow the remedy, collapsed to a count when naming
    them would push the remedy — the one thing to act on — off the line."""
    expired = any(_token_expired(s) for s in steps)
    if not expired and not any(_is_auth_failure(s) for s in steps):
        return None
    independent: list[str] = []
    failing = 0
    for step in steps:
        if step.get("status") != "error" and _stage_phrase(step) != _CLI_FAILED:
            continue
        if step.get("stage") in _CREDENTIAL_STAGES or _is_auth_failure(step):
            failing += 1
        else:
            phrase = _stage_phrase(step)
            if phrase:
                independent.append(phrase)
    head = "token expired" if expired else "sign-in rejected"
    tail = f", {failing} step{'s' if failing != 1 else ''} failing" if failing else ""
    if _stored_service_account_slug():
        return _fit([f"{head} — ask an admin for a new service account token", *independent])
    return _fit([f"{head}{tail} — run agnes auth login", *independent])


def _fit(parts: list[str]) -> str:
    """Join ``parts`` into one ``Agnes: …`` line of at most 80 characters.

    Parts are in priority order. When they do not fit, trailing parts are
    replaced by a count ("+2 more") rather than cut mid-word, so what is
    shown is whole and nothing disappears without a trace. The first part is
    always kept; only it can still be truncated."""
    for keep in range(len(parts), 0, -1):
        dropped = len(parts) - keep
        shown = parts[:keep] + ([f"+{dropped} more"] if dropped else [])
        line = "Agnes: " + " · ".join(shown)
        if len(line) <= _MAX_SUMMARY_LEN:
            return line
    return _truncate("Agnes: " + parts[0], _MAX_SUMMARY_LEN)


def _truncate(line: str, max_len: int) -> str:
    if len(line) <= max_len:
        return line
    return line[: max_len - 1].rstrip() + "…"


def _update_summary_line(workspace: Path, session_id: str) -> Optional[str]:
    entry = _read_last_update_entry(workspace)
    if entry is None:
        return None
    ts = entry.get("ts")
    if not isinstance(ts, str) or not ts:
        return None

    steps = entry.get("steps")
    if not isinstance(steps, list):
        return None
    changed = [s for s in steps if isinstance(s, dict) and s.get("status") not in _NOISE_STATUSES]
    if not changed:
        return None  # nothing actually changed — render nothing

    problems = _outstanding_problems(entry)
    auth_line = _auth_failure_line(problems)
    if auth_line:
        return auth_line  # sticky: never marked shown

    news: list[str] = []
    for step in changed:
        phrase = _stage_phrase(step)
        if phrase and not _is_problem(step, phrase):
            news.append(phrase)

    if problems:
        # Sticky until a later `agnes update` report no longer carries them
        # (or the stored token shows they are resolved); problems lead so
        # fitting the line only ever drops the good news first.
        phrases = [p for p in (_stage_phrase(s) for s in problems) if p]
        return _fit(phrases + news)
    # Keyed on the report's content, not just its `ts`: `ts` has one-second
    # resolution, and two reports stamped alike must not share a marker.
    report_key = f"{ts}:{_report_digest(entry)}"
    if not news or _seen_in_earlier_session(workspace, report_key, session_id):
        return None
    _mark_shown(workspace, report_key, session_id)
    return _fit(news)


def _update_summary_line_safe(workspace: Path, session_id: str) -> Optional[str]:
    """Never-raise wrapper — statusline must stay best-effort."""
    try:
        return _update_summary_line(workspace, session_id)
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# SessionStart context — the same problems, told to the model.
#
# The status bar is easy to miss, so a synchronous SessionStart hook
# (`agnes statusline --session-start`, installed by cli/lib/hooks.py next to
# the detached `agnes update`) hands the problems to Claude as
# `additionalContext` and asks it to tell the user. It reads the most recent
# FINISHED report: usually the previous session's, since the update starting
# alongside it is still in flight, occasionally this session's own when that
# update wins the race. Either is right for what it is for — a failure that
# persists — and the token's expiry is re-read live, since the report can be
# days old.
#
# News never goes here, only problems: context in every session is paid for
# in every session. And a token renewed since that report (`agnes auth login`
# between sessions) drops the auth findings — telling the user to log in
# again right after they did would train them to ignore the message.
# --------------------------------------------------------------------------- #


def _token_renewed_since(report_ts: object) -> bool:
    """True iff the stored token was rewritten AFTER the report and is valid.

    Validity alone proves nothing: a revoked PAT keeps its future `exp` and
    goes on 401ing. What `agnes auth login` does leave behind is a freshly
    written `token.json`, so the file must postdate the report. A token that
    only lives in the environment cannot show that, and keeps the warning.
    """
    try:
        from datetime import UTC, datetime

        from cli.config import _config_dir, base_token, get_token
        from cli.token_status import days_remaining, get_renew_days

        if not isinstance(report_ts, str):
            return False
        reported_at = datetime.strptime(report_ts, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp()
        token_file = _config_dir() / "token.json"
        # `ts` has one-second resolution and is stamped after the steps ran,
        # so a token written earlier in that same second would look newer
        # than the report. Only a write in a LATER second counts.
        if token_file.stat().st_mtime < reported_at + 1:
            return False
        token = base_token(get_token())
        if not token:
            return False
        left = days_remaining(token)
        return left is not None and left > max(get_renew_days(), 0)
    except Exception:
        return False


def _outstanding_problems(entry: dict) -> list[dict]:
    """The report's problem steps, reconciled with the stored token NOW.

    Shared by the status bar and the SessionStart context so they never
    disagree. The report can be hours or days old: a sign-in since then
    resolves its auth findings, and a token that was "renew-soon" then may
    be dead now."""
    steps = entry.get("steps")
    if not isinstance(steps, list):
        return []
    problems = []
    for step in steps:
        if not isinstance(step, dict) or step.get("status") in _NOISE_STATUSES:
            continue
        phrase = _stage_phrase(step)
        if phrase and _is_problem(step, phrase):
            problems.append(step)
    if not problems:
        return []
    if _token_renewed_since(entry.get("ts")):
        report_had_auth_trouble = any(_token_expired(s) or _is_auth_failure(s) for s in problems)
        # A bad credential fails every step that uses it, and most of them
        # record only an exit code (`check exit=1`, `exit_code=1`). Once the
        # user has signed in again, those are explained, not outstanding.
        problems = [
            s
            for s in problems
            if s.get("stage") != "token"
            and not _is_auth_failure(s)
            and not (report_had_auth_trouble and s.get("stage") in _CREDENTIAL_STAGES)
        ]
        return problems
    return _with_live_token_state(problems)


def _session_start_context(workspace: Path) -> Optional[str]:
    entry = _read_last_update_entry(workspace)
    if entry is None:
        return None
    problems = _outstanding_problems(entry)
    if not problems:
        return None

    auth = any(_token_expired(s) or _is_auth_failure(s) for s in problems)
    failing = any(s.get("stage") != "token" for s in problems)
    expiring = next((s for s in problems if s.get("stage") == "token" and not _token_expired(s)), None)
    sa_hint = _stored_service_account_hint()
    login = "`agnes auth login` (it opens their browser, so do not run it for them)"
    # The ask comes first: measured against a small model, an instruction
    # trailing the step list was skipped in some sessions.
    if failing or auth:
        ask = "that Agnes background sync is failing and how to fix it (below)"
    else:
        # A token inside its renewal window: nothing is broken yet, and
        # saying so would be a false alarm.
        ask = "that their Agnes token expires soon (below) — sync still works — and how to renew it"
    ts = entry.get("ts")
    when = ts if isinstance(ts, str) and _REPORT_TS_RE.match(ts) else "unknown time"
    # Only text this module writes goes to the model — a stage identifier and
    # a fixed phrase, never a step's `detail`. Details are exception text and
    # server responses: they can carry credentials in shapes no redactor
    # enumerates, and text shaped as instructions. The user sees them in
    # `agnes update`'s own output.
    lines = [
        f"IMPORTANT — start your first reply by telling the user, in one or two sentences, {ask}; "
        "then answer what they asked. Do not attempt the fix unless they ask.",
        "Why they don't know: `agnes update` runs detached at every session start with its output "
        f"discarded. Last run ({when}) reported:",
    ]
    for step in problems:
        rejected = " (the server rejected the sign-in)" if _is_auth_failure(step) else ""
        lines.append(f"- {_safe_stage(step.get('stage'))}: {_stage_phrase(step) or 'error'}{rejected}")
    if auth:
        if sa_hint:
            lines.append(f"Fix: this is a service account, so {sa_hint}, then run `agnes update`.")
        else:
            lines.append(f"Fix: the user runs {login}, then `agnes update`.")
    elif failing:
        lines.append("To retry and see the full error output: `agnes update` (without --quiet).")
        if expiring is not None:
            lines.append(
                f"Separately, renew the expiring token: {sa_hint}."
                if sa_hint
                else f"Separately, renew the expiring token with {login}."
            )
    else:
        lines.append(
            f"Renew: {sa_hint} before it expires." if sa_hint else f"Renew: the user runs {login} before it expires."
        )
    return "\n".join(lines)


def _with_live_token_state(problems: list[dict]) -> list[dict]:
    """Re-read the stored token's expiry now: the report can be days old.

    A report that said "renew-soon, 1 day left" on Monday is wrong about a
    session opened on Wednesday — the token is dead and nothing syncs.
    While the token is still inside its renewal window, the time left is
    re-read too, so a countdown in hours or minutes does not stand still.
    The stored token decides; without one the report stands."""
    try:
        from cli.config import base_token, get_token
        from cli.token_status import days_remaining, format_status_line, get_renew_days

        token = base_token(get_token())
        if not token:
            return problems
        left = days_remaining(token)
        renew_days = get_renew_days()
    except Exception:
        return problems
    if left is None or left > renew_days:
        return problems
    if left > 0:
        current = format_status_line(token)
        return [
            {**s, "detail": current} if s.get("stage") == "token" and s.get("status") == "renew-soon" else s
            for s in problems
        ]
    live = {"stage": "token", "status": "expired", "detail": format_status_line(token)}
    return [live, *(s for s in problems if s.get("stage") != "token")]


def _update_report_workspace() -> Path:
    """The workspace whose `update.log` the detached `agnes update` writes.

    Resolved exactly as the updater resolves it (`AGNES_LOCAL_DIR`, then the
    configured `workspace_root`, then an initialised cwd) — not by the data
    resolver, which prefers a workspace-shaped cwd and so, with two
    initialised workspaces, would read a report the updater never wrote."""
    from cli.commands.update import _resolve_workspace

    return _resolve_workspace() or Path.cwd().resolve()


def _workspace_hook_covers(project_dir: Path, source: object) -> bool:
    """True when ``project_dir``'s own `.claude/settings.json` carries the
    workspace SessionStart context hook (`cli/lib/hooks.py`) and that entry
    fires for this session's ``source`` (`startup`, `resume`, ...).

    Claude Code runs user-level and project-level hooks side by side, so in
    the analyst workspace the user-level copy would hand the model the same
    context a second time. Only the directory the session was opened in is
    checked, not its ancestors: a project's settings load from its own root,
    and a false "covered" costs the user the message while a false "not
    covered" only repeats it — so every doubt (unreadable file, a `matcher`
    that does not select this source, a hook that is not a command) resolves
    to "not covered". Matched on the command, not the exact literal, so a
    workspace seeded by another CLI version still counts."""
    try:
        cfg = json.loads((project_dir / ".claude" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    hooks_cfg = cfg.get("hooks") if isinstance(cfg, dict) else None
    entries = hooks_cfg.get("SessionStart") if isinstance(hooks_cfg, dict) else None
    if not isinstance(entries, list):
        return False
    for entry in entries:
        if not isinstance(entry, dict) or not _matcher_selects(entry.get("matcher"), source):
            continue
        hooks = entry.get("hooks")
        for hook in hooks if isinstance(hooks, list) else []:
            if not isinstance(hook, dict) or hook.get("type") != "command":
                continue
            cmd = hook.get("command")
            if isinstance(cmd, str) and "agnes statusline --session-start" in cmd and "--user-scope" not in cmd:
                return True
    return False


def _matcher_selects(matcher: object, source: object) -> bool:
    """Whether a SessionStart entry's ``matcher`` fires for ``source``.
    No matcher, an empty one or ``*`` fires for every source (the workspace
    installer writes none). Otherwise the matcher is read as a ``|``-separated
    list of literal source names (``startup|resume``) — never compiled as a
    regex: the pattern comes from a repository's settings, and this runs
    synchronously on every session start. Anything else counts as not firing,
    which only risks the context being shown twice."""
    if matcher is None or matcher in ("", "*"):
        return True
    if not isinstance(matcher, str) or not isinstance(source, str):
        return False
    # Exact alternatives, whitespace included: Claude Code matches the pattern
    # as a regex, so `startup |resume` does not select `startup`, and trimming
    # would claim coverage for a project hook that never runs.
    return source in matcher.split("|")


def _session_dir(payload: dict) -> Path:
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        return Path(cwd)
    return Path.cwd()


TELEMETRY_OFF_NOTICE = (
    "Agnes: session telemetry is off on this machine, so your Activity counts only sessions uploaded from "
    "your Agnes workspace, not Codex or other folders. Turn it on: agnes telemetry enable"
)


def _telemetry_off_notice(workspace: Path, source: object) -> str | None:
    if source not in (None, "startup"):
        return None
    entry = _read_last_update_entry(workspace)
    steps = entry.get("steps") if entry else None
    if not isinstance(steps, list):
        return None
    if not any(isinstance(s, dict) and s.get("stage") == "telemetry" and s.get("off_notice") is True for s in steps):
        return None
    from cli.config import load_config

    if load_config().get("telemetry_enabled"):
        return None
    return TELEMETRY_OFF_NOTICE


def _emit_session_start_context(workspace: Path, source: object = None) -> None:
    out: dict = {}
    try:
        context = _session_start_context(workspace)
    except Exception:
        context = None
    if context:
        out["hookSpecificOutput"] = {"hookEventName": "SessionStart", "additionalContext": context}
    try:
        notice = _telemetry_off_notice(workspace, source)
    except Exception:
        notice = None
    if notice:
        out["systemMessage"] = notice
    if out:
        typer.echo(json.dumps(out))


statusline_app = typer.Typer(
    help="Status-line helper for Claude Code — prints '🔒 agnes-private' when the current session is private, "
    "or a one-line summary of what the last `agnes update` convergence changed or failed at.",
)


@statusline_app.callback(invoke_without_command=True)
def statusline(
    session_start: bool = typer.Option(
        False,
        "--session-start",
        hidden=True,
        help="Run as the SessionStart hook: hand update problems to the model as additionalContext.",
    ),
    user_scope: bool = typer.Option(
        False,
        "--user-scope",
        hidden=True,
        help="With --session-start: the user-level copy; silent where the workspace copy already runs.",
    ),
) -> None:
    """Read stdin session JSON; emit private indicator or update-summary line."""
    # Windows deferred self-update in flight: step aside at once so this render
    # isn't relaunching (and re-locking) the tool venv the swap must replace.
    # Claude Code keeps the previous status bar line. Inert off-Windows.
    if _deferred_update_in_progress():
        return
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except (ValueError, OSError):
        return  # silent — never poison the status bar

    if not isinstance(payload, dict):
        return

    if session_start:
        try:
            if user_scope and _workspace_hook_covers(_session_dir(payload), payload.get("source")):
                return
            workspace = _update_report_workspace()
        except Exception:
            return  # a hook must never fail the session start
        _emit_session_start_context(workspace, payload.get("source"))
        return

    tag = _profile_tag()
    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        if tag:
            typer.echo(tag)
        return

    from cli.lib.workspace_resolve import resolve_data_workspace
    from cli.profile import WorkspaceProfileMismatch

    try:
        workspace = resolve_data_workspace() or Path.cwd().resolve()
    except WorkspaceProfileMismatch:
        workspace = Path.cwd().resolve()
    try:
        if is_private(workspace, session_id):
            typer.echo(_tagged(tag, "🔒 agnes-private"))
            return
    except OSError:
        return  # filesystem hiccup — empty output is better than a crash

    # Private marker takes precedence over the update summary (both are
    # single-line status segments; showing both would blow the width budget
    # and the private indicator is the higher-priority signal). The summary
    # reads the report where the updater wrote it, same as the hook.
    try:
        report_workspace = _update_report_workspace()
    except Exception:
        return
    line = _update_summary_line_safe(report_workspace, session_id)
    if line:
        typer.echo(_tagged(tag, line))
        return

    # No fresh `agnes update` convergence to report — this is the surface a
    # QUIET SessionStart self-upgrade (which prints nothing) most reliably
    # reaches next: a render happens on every interactive Claude Code
    # session, unlike a manual `agnes update` rerun. Shares the same
    # persisted "shown" flag as `agnes update`'s own summary
    # (`cli/upgrade_status.py`), so whichever renders first shows it once.
    if not _changelog_hint_safe(tag) and tag:
        typer.echo(tag)


def _profile_tag() -> str:
    from cli.profile import DEFAULT_PROFILE, WorkspaceProfileMismatch, active_profile

    try:
        name = active_profile()
    except (ValueError, OSError, WorkspaceProfileMismatch):
        return ""
    return "" if name == DEFAULT_PROFILE else f"[{name}]"


def _tagged(tag: str, text: str) -> str:
    return f"{tag} {text}" if tag else text


def _changelog_hint_safe(tag: str = "") -> bool:
    """Best-effort "what's new" pointer after a self-upgrade — never raises."""
    try:
        from cli.upgrade_status import (
            format_changelog_hint_compact,
            mark_changelog_hint_shown,
            pending_changelog_hint,
        )

        hint = pending_changelog_hint()
    except Exception:
        return False
    if not hint:
        return False
    typer.echo(_tagged(tag, format_changelog_hint_compact(*hint)))
    try:
        mark_changelog_hint_shown(*hint)
    except Exception:  # noqa: BLE001, S110
        pass
    return True
