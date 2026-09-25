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
stdlib-only, single file read, no API calls, no heavy imports.

``agnes statusline --session-start`` is the same reader wired as a
synchronous SessionStart hook: when the last `agnes update` report carries a
problem it prints Claude Code's hook JSON with ``additionalContext``, so the
model tells the user at the top of the session (see ``_session_start_context``).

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
    base = os.environ.get("AGNES_CONFIG_DIR") or os.path.expanduser("~/.config/agnes")
    try:
        age = time.time() - os.stat(os.path.join(base, _DEFERRED_UPDATE_SENTINEL)).st_mtime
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


def _seen_in_earlier_session(workspace: Path, ts: str, session_id: str) -> bool:
    """True iff the report `ts` was already shown in a DIFFERENT session.

    The marker holds ``<ts>\n<session_id>``. A marker from before sessions
    were recorded holds just ``<ts>`` and so reads as an earlier session.
    """
    try:
        lines = _summary_marker_path(workspace).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    if not lines or lines[0].strip() != ts:
        return False
    seen_session = lines[1].strip() if len(lines) > 1 else ""
    return seen_session != session_id


def _mark_shown(workspace: Path, ts: str, session_id: str) -> None:
    try:
        marker = _summary_marker_path(workspace)
        current = marker.read_text(encoding="utf-8") if marker.exists() else ""
        wanted = f"{ts}\n{session_id}"
        if current == wanted:
            return  # hot path: every refresh of the same session
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(wanted, encoding="utf-8")
    except OSError:
        pass  # best-effort — worst case the line repeats in one more session


_VERSION_ARROW_RE = re.compile(r"^(\S+)\s*->\s*(\S+)")
_PLUGIN_COUNT_RE = re.compile(r"re-enabled (\d+)")
_DAYS_LEFT_RE = re.compile(r"\((\d+) days?\)")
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
    if status == "deferred":
        # The update was intentionally not applied this run (e.g. no safe
        # rollback artifact yet) — "active next session" would overpromise.
        return f"CLI {shown_from} -> {shown_to} (deferred, retrying next session)"
    if status == "staged":
        # Windows: the real outcome lands later, written by the detached
        # helper to upgrade_status.json — `update.log`'s "staged" line alone
        # can't tell success from failure.
        if read_status().get("last_outcome") == "failure":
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
    match = _DAYS_LEFT_RE.search(detail) if isinstance(detail, str) else None
    if match:
        n = int(match.group(1))
        return f"token expires in {n} day{'s' if n != 1 else ''}"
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
    if status == "error":
        if stage == "pull":
            return "data pull error"
        if stage == "push":
            return "session upload error"
        # Every stage's failure is worth a word; an unnamed one must not
        # vanish just because nobody gave it a phrase here.
        return f"{stage} error" if isinstance(stage, str) and stage else "update error"
    return None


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
_CREDENTIAL_STAGES = frozenset({"workspace", "marketplace", "pull", "push", "global"})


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
    line = f"Agnes: {head}{tail} — run agnes auth login"
    if not independent:
        return line
    named = " · ".join([line, *independent])
    if len(named) <= _MAX_SUMMARY_LEN:
        return named
    n = len(independent)
    return f"{line} · +{n} other error{'s' if n != 1 else ''}"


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

    auth_line = _auth_failure_line(changed)
    if auth_line:
        return _truncate(auth_line, _MAX_SUMMARY_LEN)  # sticky: never marked shown

    problems: list[str] = []
    news: list[str] = []
    for step in changed:
        phrase = _stage_phrase(step)
        if phrase:
            (problems if _is_problem(step, phrase) else news).append(phrase)

    if problems:
        # Sticky until a later `agnes update` report no longer carries them;
        # problems lead so truncation only ever cuts the good news.
        return _truncate("Agnes: " + " · ".join(problems + news), _MAX_SUMMARY_LEN)
    if not news or _seen_in_earlier_session(workspace, ts, session_id):
        return None
    _mark_shown(workspace, ts, session_id)
    return _truncate("Agnes: " + " · ".join(news), _MAX_SUMMARY_LEN)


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

_CONTEXT_DETAIL_MAX = 160


def _token_renewed_since(report_ts: object) -> bool:
    """True iff the stored token was rewritten AFTER the report and is valid.

    Validity alone proves nothing: a revoked PAT keeps its future `exp` and
    goes on 401ing. What `agnes auth login` does leave behind is a freshly
    written `token.json`, so the file must postdate the report. A token that
    only lives in the environment cannot show that, and keeps the warning.
    """
    try:
        from datetime import UTC, datetime

        from cli.config import _config_dir, get_token
        from cli.token_status import days_remaining, get_renew_days

        if not isinstance(report_ts, str):
            return False
        reported_at = datetime.strptime(report_ts, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp()
        token_file = _config_dir() / "token.json"
        if token_file.stat().st_mtime <= reported_at:
            return False
        token = get_token()
        if not token:
            return False
        left = days_remaining(token)
        return left is not None and left > max(get_renew_days(), 0)
    except Exception:
        return False


# Credential-shaped substrings an error detail can carry (an echoed header, a
# URL with userinfo, a `key=value` pair). Agnes PATs are JWTs and are covered
# by the transcript scrub; these catch the rest before it reaches the model.
_SECRET_PATTERNS = (
    # A credential carries a digit; prose after "basic"/"token" does not.
    re.compile(r"(?i)\b(bearer|basic|token)\s+(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b([a-z_]*(?:token|secret|password|passwd|api[_-]?key|access[_-]?key)[a-z_]*)\s*[=:]\s*[^\s,;&]+"),
    re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"),
    # A URL's whole query string: signed URLs and tokens ride there under
    # names no list keeps up with (`sig`, `key`, `X-Amz-Signature`, `code`).
    re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s?#]*)\?[^\s#]*"),
)


def _redact(text: str) -> str:
    from cli.lib.transcript_redact import redact_text

    text = redact_text(text)
    text = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)} [REDACTED]", text)
    text = _SECRET_PATTERNS[1].sub(lambda m: f"{m.group(1)}=[REDACTED]", text)
    text = _SECRET_PATTERNS[2].sub(lambda m: f"{m.group(1)}[REDACTED]@", text)
    return _SECRET_PATTERNS[3].sub(lambda m: f"{m.group(1)}?[REDACTED]", text)


def _one_line(text: object) -> str:
    flat = " ".join(_redact(str(text)).split())
    return _truncate(flat, _CONTEXT_DETAIL_MAX)


def _session_start_context(workspace: Path) -> Optional[str]:
    entry = _read_last_update_entry(workspace)
    if entry is None:
        return None
    steps = entry.get("steps")
    if not isinstance(steps, list):
        return None
    problems = []
    for step in steps:
        if not isinstance(step, dict) or step.get("status") in _NOISE_STATUSES:
            continue
        phrase = _stage_phrase(step)
        if phrase and _is_problem(step, phrase):
            problems.append(step)
    if problems and _token_renewed_since(entry.get("ts")):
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
    else:
        problems = _with_live_token_state(problems)
    if not problems:
        return None

    auth = any(_token_expired(s) or _is_auth_failure(s) for s in problems)
    failing = any(s.get("stage") != "token" for s in problems)
    expiring = next((s for s in problems if s.get("stage") == "token" and not _token_expired(s)), None)
    login = "`agnes auth login` (it opens their browser, so do not run it for them)"
    # The ask comes first: measured against a small model, an instruction
    # trailing the step list was skipped in some sessions.
    if failing or auth:
        ask = "that Agnes background sync is failing and how to fix it (below)"
    else:
        # A token inside its renewal window: nothing is broken yet, and
        # saying so would be a false alarm.
        ask = "that their Agnes token expires soon (below) — sync still works — and how to renew it"
    lines = [
        f"IMPORTANT — start your first reply by telling the user, in one or two sentences, {ask}; "
        "then answer what they asked. Do not attempt the fix unless they ask.",
        "Why they don't know: `agnes update` runs detached at every session start with its output "
        f"discarded. Last run ({_one_line(entry.get('ts', 'unknown time'))}) reported:",
    ]
    for step in problems:
        lines.append(
            f"- {_one_line(step.get('stage', '?'))}: {_one_line(step.get('status', '?'))} "
            f"— {_one_line(step.get('detail', ''))}"
        )
    if auth:
        lines.append(f"Fix: the user runs {login}, then `agnes update`.")
    elif failing:
        lines.append("To retry and see the full output: `agnes update` (without --quiet).")
        if expiring is not None:
            lines.append(f"Separately, renew the expiring token with {login}.")
    else:
        lines.append(f"Renew: the user runs {login} before it expires.")
    return "\n".join(lines)


def _with_live_token_state(problems: list[dict]) -> list[dict]:
    """Re-read the stored token's expiry now: the report can be days old.

    A report that said "renew-soon, 1 day left" on Monday is wrong about a
    session opened on Wednesday — the token is dead and nothing syncs.
    The stored token decides; without one the report stands."""
    try:
        from cli.config import get_token
        from cli.token_status import days_remaining, format_status_line

        token = get_token()
        if not token:
            return problems
        left = days_remaining(token)
    except Exception:
        return problems
    if left is None or left > 0:
        return problems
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


def _emit_session_start_context(workspace: Path) -> None:
    try:
        context = _session_start_context(workspace)
    except Exception:
        return  # a hook must never fail the session start
    if context:
        typer.echo(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}))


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
    except (json.JSONDecodeError, OSError):
        return  # silent — never poison the status bar

    if not isinstance(payload, dict):
        return

    if session_start:
        _emit_session_start_context(_update_report_workspace())
        return

    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return

    from cli.lib.workspace_resolve import resolve_data_workspace

    workspace = resolve_data_workspace() or Path.cwd().resolve()
    try:
        if is_private(workspace, session_id):
            typer.echo("🔒 agnes-private")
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
        typer.echo(line)
        return

    # No fresh `agnes update` convergence to report — this is the surface a
    # QUIET SessionStart self-upgrade (which prints nothing) most reliably
    # reaches next: a render happens on every interactive Claude Code
    # session, unlike a manual `agnes update` rerun. Shares the same
    # persisted "shown" flag as `agnes update`'s own summary
    # (`cli/upgrade_status.py`), so whichever renders first shows it once.
    _changelog_hint_safe()


def _changelog_hint_safe() -> None:
    """Best-effort "what's new" pointer after a self-upgrade — never raises."""
    try:
        from cli.upgrade_status import (
            format_changelog_hint_compact,
            mark_changelog_hint_shown,
            pending_changelog_hint,
        )

        hint = pending_changelog_hint()
    except Exception:
        return  # never poison the status bar
    if hint:
        # Width-capped form -- this is a single status-bar line, unlike
        # `agnes update`'s convergence summary (`format_changelog_hint`,
        # unbounded).
        typer.echo(format_changelog_hint_compact(*hint))
        try:
            mark_changelog_hint_shown(*hint)
        except Exception:
            pass  # an unwritable config dir must not fail the status bar
