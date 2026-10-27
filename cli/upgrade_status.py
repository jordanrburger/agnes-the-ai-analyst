"""Persist + surface the outcome of self-upgrade attempts (#478).

The SessionStart hook runs a detached `agnes update --quiet` (see
`cli/lib/hooks.py`), whose CLI step invokes the self-upgrade installer
(`_do_install_with_smoke_and_rollback`). The child is fully detached with
stdout/stderr suppressed, so any failure (network, uv/pip resolution,
smoke-test rollback) is invisible. An analyst can sit on a stale CLI for
weeks with no signal.

This module records each self-upgrade outcome to
``$AGNES_CONFIG_DIR/upgrade_status.json``::

    {"last_attempt_ts": 1718000000.0,
     "last_outcome": "failure",
     "consecutive_failures": 3}

The quiet SessionStart path stays silent but increments the counter on
failure and resets it on success. The next NON-quiet `agnes` command emits
a one-line stderr warning (once, via the root-callback banner path in
``cli/main.py``) when ``consecutive_failures >= _WARN_THRESHOLD`` — or on the
FIRST failure when the recorded reason is a Windows application-control block,
which never clears on its own (#2342). ``--quiet`` commands never warn.

Best-effort throughout: a read/write failure here must never break a
working `agnes` command — that is the whole point of the feature.
"""

from __future__ import annotations

import json
import os
import re
import time

from filelock import FileLock, Timeout

from cli.config import _config_dir
from cli.win_app_control import is_app_control_block

_STATUS_FILENAME = "upgrade_status.json"

# Number of consecutive silent self-upgrade failures before the next
# non-quiet command surfaces a warning. Owner default = 3.
_WARN_THRESHOLD = 3

# Cap + secret-scrub for the persisted failure reason. upgrade_status.json is
# NOT 0600 (unlike token.json), and the smoke-test detail can embed
# `stderr[:200]` which might echo a signed wheel URL carrying a token — so
# redact before persisting.
_MAX_REASON_LEN = 200
_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(AGNES_TOKEN|authorization|bearer)\b\s*[:=]?\s*\S+"),
    re.compile(r"(?i)[?&](token|access_token|sig|signature|api[_-]?key|key)=[^\s&]+"),
    re.compile(r"\b[A-Fa-f0-9]{64,}\b"),  # long hex runs (tokens / hashes); 64+ avoids git SHAs
    re.compile(r"(?<=://)[^\s/@]+(?=@)"),
]


def _redact(reason: str) -> str:
    """Scrub obvious secrets from a failure reason and cap its length."""
    s = reason
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[REDACTED]", s)
    return s[:_MAX_REASON_LEN]


def _status_path():
    return _config_dir() / _STATUS_FILENAME


def read_status() -> dict:
    """Return the persisted status dict, or ``{}`` on missing/malformed file."""
    p = _status_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_status(entry: dict) -> None:
    p = _status_path()
    tmp = p.with_name(p.name + ".tmp")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        # Atomic replace: a concurrent reader never sees a half-written file.
        tmp.write_text(json.dumps(entry), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass  # best-effort — a status-write failure must not break the flow


def _lock_path():
    return _config_dir() / (_STATUS_FILENAME + ".lock")


#: This guards only a few milliseconds of read-decide-write, never a long
#: operation, so a stuck lock must not hang an interactive command for long.
_LOCK_TIMEOUT_S = 2.0


def _locked_read_modify_write(mutate) -> None:
    """Serialize a read -> mutate -> write cycle against other `agnes`
    processes touching the same status file — chiefly `record_outcome`
    (self-upgrade) and `mark_changelog_hint_shown` (statusline / `agnes
    update`) racing right after a background self-upgrade landed.

    ``mutate(prior: dict) -> dict | None`` returns the new full status dict
    to write, or ``None`` to skip the write entirely (a compare-and-set that
    no longer applies — see `mark_changelog_hint_shown`). Best-effort: on a
    lock timeout this proceeds WITHOUT the lock rather than blocking a
    working `agnes` command — the same contract as the rest of this module.
    The residual unlocked-race risk is covered by `mutate` itself carrying
    its own compare-and-set logic where it matters.
    """
    def _cycle() -> None:
        entry = mutate(read_status())
        if entry is not None:
            _write_status(entry)

    # The write happens INSIDE the lock: releasing before it would let a
    # second process read the old state and overwrite this change.
    try:
        lock = FileLock(str(_lock_path()), timeout=_LOCK_TIMEOUT_S)
        with lock:
            _cycle()
        return
    except Timeout:
        pass
    except OSError:
        pass  # unwritable config dir: no lock file possible — stay best-effort
    _cycle()


#: Fields carrying the pending "what's new" hint (see ``pending_changelog_
#: hint`` below) — copied forward on every ``record_outcome`` call that
#: doesn't itself report a fresh version change, so an unrelated later call
#: (a no-op "already current" success, a later failure) never erases a hint
#: nobody has seen yet.
_CHANGELOG_HINT_FIELDS = ("last_upgrade_from", "last_upgrade_to", "changelog_hint_shown")


def _apply_hint_fields(prior: dict, entry: dict, from_version: str, to_version: str) -> None:
    """Mutate ``entry`` in place with the pending-hint fields for a
    successful outcome naming ``from_version``/``to_version``.

    An unshown hint from an EARLIER upgrade keeps its original
    ``last_upgrade_from`` — the version the analyst is actually still
    running — and only ``last_upgrade_to`` moves forward to the latest
    install; a fresh pair starts only once the previous one has been shown
    (or there was none). Otherwise two self-upgrades landing before the
    analyst's next interactive command would announce only the second hop
    and silently drop the first.
    """
    prior_shown = prior.get("changelog_hint_shown")
    prior_from = prior.get("last_upgrade_from")
    if prior_shown is False and isinstance(prior_from, str) and prior_from:
        entry["last_upgrade_from"] = prior_from
    else:
        entry["last_upgrade_from"] = from_version
    entry["last_upgrade_to"] = to_version
    entry["changelog_hint_shown"] = False


def record_outcome(
    success: bool,
    *,
    reason: str | None = None,
    from_version: str | None = None,
    to_version: str | None = None,
    now: float | None = None,
) -> None:
    """Record a self-upgrade attempt outcome.

    On success the consecutive-failure counter resets to 0 (and any prior
    failure reason is cleared); on failure it increments from the prior value
    and — when ``reason`` is given — persists a redacted one-line
    ``last_failure_reason`` so the next non-quiet command can surface WHY it
    failed, not just that it did. ``last_outcome`` is ``"success"`` or
    ``"failure"`` and ``last_attempt_ts`` is the wall-clock time of the attempt.

    When a successful attempt names distinct ``from_version``/``to_version``
    (an actual install, not a "CLI is already current" re-check), the pair is
    persisted as a pending "what's new" hint for the next interactive,
    human-facing surface (``agnes update``'s summary, ``agnes statusline``)
    to show — see ``pending_changelog_hint`` / ``mark_changelog_hint_shown``.
    """
    ts = time.time() if now is None else now

    def _mutate(prior: dict) -> dict:
        prior_failures = prior.get("consecutive_failures", 0)
        if not isinstance(prior_failures, int) or prior_failures < 0:
            prior_failures = 0
        if success:
            entry = {
                "last_attempt_ts": ts,
                "last_outcome": "success",
                "consecutive_failures": 0,
            }
            if from_version and to_version and from_version != to_version:
                _apply_hint_fields(prior, entry, from_version, to_version)
            else:
                for k in _CHANGELOG_HINT_FIELDS:
                    if k in prior:
                        entry[k] = prior[k]
        else:
            entry = {
                "last_attempt_ts": ts,
                "last_outcome": "failure",
                "consecutive_failures": prior_failures + 1,
            }
            if reason:
                entry["last_failure_reason"] = _redact(reason)
            for k in _CHANGELOG_HINT_FIELDS:
                if k in prior:
                    entry[k] = prior[k]
        return entry

    _locked_read_modify_write(_mutate)


def stage_pending_hint(from_version: str, to_version: str) -> None:
    """Record a self-upgrade's version pair as a pending "what's new" hint
    WITHOUT touching the failure counter or ``last_outcome``.

    Called at STAGING time, before the Windows deferred-update helper is
    spawned (`cli/commands/self_upgrade.py::_spawn_windows_deferred_update`),
    so the hint survives even if the detached helper crashes before writing
    its own outcome — that helper runs outside this process and outside the
    agnes venv, and deliberately never imports `cli` (see its own module
    docstring), so it cannot call `record_outcome` itself. Applies the same
    "keep the original `from` while a hint is still unshown" merge as
    `record_outcome`.
    """
    if not from_version or not to_version or from_version == to_version:
        return

    def _mutate(prior: dict) -> dict:
        entry = dict(prior)
        _apply_hint_fields(prior, entry, from_version, to_version)
        return entry

    _locked_read_modify_write(_mutate)


def pending_changelog_hint() -> tuple | None:
    """``(from_version, to_version)`` of the last self-upgrade that actually
    changed version, iff it hasn't been surfaced on any interactive,
    human-facing command yet. ``None`` otherwise (no recorded upgrade, or
    already shown).
    """
    s = read_status()
    if s.get("changelog_hint_shown"):
        return None
    from_v, to_v = s.get("last_upgrade_from"), s.get("last_upgrade_to")
    if not (isinstance(from_v, str) and from_v and isinstance(to_v, str) and to_v):
        return None
    return from_v, to_v


def mark_changelog_hint_shown(from_version: str, to_version: str) -> None:
    """Record that the pending "what's new" hint for exactly
    ``(from_version, to_version)`` — the pair the caller just rendered —
    has been shown.

    Compare-and-set: a caller passes back the exact pair it read from
    `pending_changelog_hint` and displayed. If a concurrent `record_outcome`
    moved the pair forward between that read and this write (a second
    self-upgrade landing in between), the stored pair no longer matches and
    this is a no-op — the newer, still-unshown hint is left alone rather
    than being clobbered into "shown" for a version nobody saw announced.
    """

    def _mutate(prior: dict) -> dict | None:
        if prior.get("last_upgrade_from") != from_version or prior.get("last_upgrade_to") != to_version:
            return None  # pair moved on since it was read — don't touch it
        if prior.get("changelog_hint_shown"):
            return None  # already shown — nothing to do
        entry = dict(prior)
        entry["changelog_hint_shown"] = True
        return entry

    _locked_read_modify_write(_mutate)


def format_changelog_hint(from_version: str, to_version: str) -> str:
    """One-line, terminal-safe "what's new" pointer after a self-upgrade —
    the long form, for `agnes update`'s convergence summary, which has no
    fixed width budget. `agnes statusline` uses the width-capped
    `format_changelog_hint_compact` instead."""
    return (
        f"Agnes CLI updated {from_version} -> {to_version} — "
        f"run `agnes changelog --since {from_version}` to see what's new."
    )


#: `agnes statusline`'s single-line status-bar budget (matches
#: `cli/commands/statusline.py::_MAX_SUMMARY_LEN`, which this module must not
#: import — that would be the tail wagging the dog for one shared constant).
_STATUSLINE_MAX_LEN = 80


def _base_version(version: str) -> str:
    """Strip the PEP 440 local build segment (`1.3.0+2026.09.123` ->
    `1.3.0`) — statusline space is precious and the build stamp adds nothing
    an analyst needs here."""
    return version.split("+", 1)[0]


def format_changelog_hint_compact(from_version: str, to_version: str, *, max_len: int = _STATUSLINE_MAX_LEN) -> str:
    """Width-capped "what's new" pointer for `agnes statusline`'s single-line
    status-bar budget.

    Uses base versions (the build stamp stripped) and picks the LONGEST
    prefix that still fits `max_len` ahead of the `agnes changelog` command
    — which is never truncated: a status line that names a version but not
    the command to see what changed is useless, so if no prefix fits at all
    the bare command still runs on its own.
    """
    from_base, to_base = _base_version(from_version), _base_version(to_version)
    command = f"run `agnes changelog --since {from_base}`"
    for prefix in (
        f"Agnes CLI updated {from_base} -> {to_base}: ",
        f"Agnes CLI {from_base} -> {to_base}: ",
        f"CLI {from_base} -> {to_base}: ",
    ):
        candidate = prefix + command
        if len(candidate) <= max_len:
            return candidate
    return command


def consecutive_failures() -> int:
    """How many self-upgrade attempts have failed in a row (0 if unknown)."""
    n = read_status().get("consecutive_failures", 0)
    return n if isinstance(n, int) and n >= 0 else 0


def should_warn() -> bool:
    """True iff self-upgrade has failed enough times to be worth surfacing
    AND we have not already warned at this exact failure count.

    "Enough times" is ``_WARN_THRESHOLD`` for an ordinary failure — a network
    blip or a transient lock is usually gone by the next session, and warning
    on the first one would be noise. One class of failure is exempt: a Windows
    application-control block (#2342) is a policy decision, not a transient,
    so it never clears on its own and the analyst is stuck on a stale CLI
    until they act. Waiting three sessions to say so would be three sessions
    of silence about something already permanent.

    The "already warned at this count" check keeps the warning to ONCE per
    distinct failure level: a non-quiet command at 3 failures warns; the
    next non-quiet command (still at 3) stays silent. A fresh failure
    (4, 5, …) re-arms the warning so the analyst sees that the situation
    is getting worse, not better."""
    s = read_status()
    n = s.get("consecutive_failures", 0)
    if not isinstance(n, int) or n < 1:
        return False
    if n < _WARN_THRESHOLD and not is_app_control_block(s.get("last_failure_reason")):
        return False
    warned_at = s.get("warned_at_failures")
    return warned_at != n


def mark_warned() -> None:
    """Record that we surfaced the warning at the current failure count, so
    subsequent non-quiet commands at the same level stay silent."""

    def _mutate(s: dict) -> dict | None:
        n = s.get("consecutive_failures", 0)
        if not (isinstance(n, int) and n >= 0):
            return None
        s["warned_at_failures"] = n
        return s

    _locked_read_modify_write(_mutate)


def format_failure_notice() -> str:
    """One-line stderr warning for repeated silent self-upgrade failures.

    Appends the recorded (already-redacted) ``last_failure_reason`` when present
    so the analyst sees WHY it's failing without having to re-run the command.
    """
    n = consecutive_failures()
    times = "time" if n == 1 else "times"
    base = f"agnes self-upgrade has failed {n} {times} — run `agnes self-upgrade` to see the error."
    reason = read_status().get("last_failure_reason")
    if isinstance(reason, str) and reason:
        base += f" Last error: {reason}"
    return base
