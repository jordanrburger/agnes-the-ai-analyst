"""The ``support`` config block — mirroring issue reports to an external tracker.

Vendor-neutral by requirement (``CONTRIBUTING.md`` -> "Vendor-agnostic public
repo"): this names a *configured endpoint*, never a product. An instance that
configures none of it never registers the outbound job and never accepts an
inbound change, and the feature is simply absent.

Non-secret values live in ``instance.yaml`` under ``support:`` with the usual
``AGNES_SUPPORT_*`` env override, exactly like ``issues.webhook_url``.

**The two secrets are environment-only, and that is a decision rather than an
omission.** ``instance.yaml`` is an admin-writable overlay at runtime
(``/admin/server-config``), so honoring a secret key there — even as a
fallback — would let an admin set the credential that authenticates the
external tracker to this instance by typing it into a form, and read it back
out of the same form. The env-only posture matches ``JIRA_WEBHOOK_SECRET``
(``connectors/jira/service.py``). An operator who wants the value to live in
the file can still write ``${AGNES_SUPPORT_PUSH_SECRET}`` there, because
``config/loader.py`` resolves ``${VAR}`` references before this module sees
anything — which keeps the secret in the environment either way.

The two secrets are different credentials in opposite directions:

* ``intake_secret`` authenticates THIS instance TO the tracker, outbound.
* ``push_secret`` authenticates the TRACKER to this instance, inbound, and is
  the one ``POST /api/support/changes`` checks.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

#: How often the retry worker re-attempts whatever the immediate send did not
#: complete. Fifteen minutes: the immediate background task is the delivery
#: path, so this only ever catches a failure, and a tighter loop would add
#: load for no reduction in the time a reporter actually waits.
DEFAULT_RETRY_INTERVAL_SECONDS = 900

#: Shortest secret this module will accept; anything shorter is treated as
#: unset. Matches the floor ``APPS_RUNNER_TOKEN`` applies to the other
#: machine-to-machine shared secret in this codebase. 32 characters is
#: roughly what ``secrets.token_urlsafe(24)`` produces, so it refuses
#: hand-typed values without refusing anything a generator emits.
MIN_SECRET_LENGTH = 32

_ENV_INTAKE_URL = "AGNES_SUPPORT_INTAKE_URL"
_ENV_INTAKE_SECRET = "AGNES_SUPPORT_INTAKE_SECRET"
_ENV_PUSH_SECRET = "AGNES_SUPPORT_PUSH_SECRET"
_ENV_CUTOVER_AT = "AGNES_SUPPORT_CUTOVER_AT"
_ENV_RETRY_INTERVAL = "AGNES_SUPPORT_RETRY_INTERVAL"

#: Logged at most once per process per key — a misconfigured value should say
#: so at boot, not on every inbound request.
_warned: set[str] = set()


def _get_value(*path: str, default: Any = None) -> Any:
    """Read ``instance.yaml``; never raise.

    Seam for the tests, and a guard: config that cannot be loaded means the
    feature is unconfigured, never a crash on a request path.
    """
    try:
        from app.instance_config import get_value

        return get_value(*path, default=default)
    except Exception:  # noqa: BLE001 - unloadable config == unconfigured
        return default


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key in _warned:
        return
    _warned.add(key)
    logger.warning(message, *args)


def _setting(env_name: str, key: str) -> str:
    """Env override, else ``support.<key>`` in ``instance.yaml``, stripped."""
    env = os.environ.get(env_name)
    if env is not None and env.strip():
        return env.strip()
    return str(_get_value("support", key, default="") or "").strip()


def _secret(env_name: str) -> str:
    """A secret, from the environment ONLY.

    No ``instance.yaml`` fallback: see the module docstring. A blank or
    whitespace-only value is treated as absent, so an operator who exported
    the variable empty has configured nothing rather than configured the
    empty string — a receiver that accepted ``""`` would authenticate any
    caller sending an empty bearer token.

    **A value shorter than :data:`MIN_SECRET_LENGTH` is treated as absent
    too**, the same rule ``APPS_RUNNER_TOKEN`` already applies to the other
    machine-to-machine shared secret here (``app/api/data_apps.py::
    record_runner_event``). The inbound receiver can rewrite the status and
    the entire comment thread of every report on the instance, it is not
    rate-limited, and the secret is the only thing in front of that — so a
    secret short enough for an operator to have typed by hand is a
    brute-forceable path into every reporter's conversation. Refusing fails
    CLOSED: the feature reads as unconfigured, the endpoint answers 503, and
    a warning names the variable. Loud, and impossible to mistake for
    working.
    """
    value = (os.environ.get(env_name) or "").strip()
    if value and len(value) < MIN_SECRET_LENGTH:
        _warn_once(
            f"short_secret:{env_name}",
            "%s is set but is shorter than %d characters — treating it as UNSET, so the "
            "feature stays off. Generate one with: "
            "python -c 'import secrets; print(secrets.token_urlsafe(32))'",
            env_name,
            MIN_SECRET_LENGTH,
        )
        return ""
    return value


def intake_url() -> str:
    """Where this instance sends its reports and replies. Empty = outbound off."""
    return _setting(_ENV_INTAKE_URL, "intake_url")


def intake_secret() -> str:
    """Authenticates this instance TO the tracker (outbound)."""
    return _secret(_ENV_INTAKE_SECRET)


def push_secret() -> str:
    """Authenticates the tracker TO this instance (inbound)."""
    return _secret(_ENV_PUSH_SECRET)


def configured() -> bool:
    """Whether the INBOUND path can work at all.

    The push secret alone, deliberately not ``and intake_url()``: an instance
    may be configured only to receive, and requiring both would turn the
    receiver off on one that is mirroring inbound but sending nothing.
    """
    return bool(push_secret())


def cutover_at() -> datetime | None:
    """The instant before which reports are never mirrored. ``None`` = never mirror.

    Always timezone-aware. A naive value is read as UTC rather than as the
    server's local time: it is compared against ``issue_reports.created_at``,
    which Postgres stores with a timezone, and reading it locally would move
    the cutover by hours depending on where the container happens to run.

    An unparseable value returns ``None``, which means "mirror nothing". That
    is the safe direction for a typo: an operator loses a silent no-op they
    can find in the log, rather than getting a backfill that mails every
    historical reporter.
    """
    raw = _setting(_ENV_CUTOVER_AT, "cutover_at")
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        _warn_once(
            "cutover_at",
            "support.cutover_at is not an ISO-8601 date/timestamp (%r); nothing will be mirrored",
            raw,
        )
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def retry_interval_seconds() -> int:
    """How often the retry worker runs. Falls back on anything unusable.

    Zero and negatives are refused rather than clamped: they are not a
    configuration anyone means, and honoring one would busy-loop the worker.
    """
    raw = _setting(_ENV_RETRY_INTERVAL, "retry_interval")
    if not raw:
        return DEFAULT_RETRY_INTERVAL_SECONDS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        _warn_once(
            "retry_interval",
            "support.retry_interval is not a positive number of seconds (%r); using %d",
            raw,
            DEFAULT_RETRY_INTERVAL_SECONDS,
        )
        return DEFAULT_RETRY_INTERVAL_SECONDS
    return value
