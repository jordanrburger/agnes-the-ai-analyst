"""`${VAR}` references in the admin-writable instance.yaml overlay.

``config.loader`` resolves every reference in the operator-authored static
``CONFIG_DIR/instance.yaml``. The overlay at ``STATE_DIR/instance.yaml`` is
written through the admin API, so :func:`resolve_overlay_env_refs` substitutes
a reference only when :func:`env_ref_refusal` has no objection:

- the value sits in a credential field inside a section — a key matching
  :data:`SECRET_KEY_PATTERNS`, the list the server-config editor masks by,
  that is neither an ``*_env`` field (it holds an env-var NAME) nor a boolean
  or numeric knob that only happens to be named like a credential;
- the section is not one whose values are served verbatim to every
  authenticated principal (:data:`DISTRIBUTED_SECTIONS`);
- the env var is bound to that exact field
  (:func:`src.orchestrator_security.is_config_overlay_env_ref_allowed`), so a
  secret allowed for one consumer's field cannot be moved into another's.

A refused reference stays the literal text that was saved, and
``POST /api/admin/server-config`` refuses to save one (:func:`refused_env_refs`).
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from app.switches import SWITCHES
from config.loader import _ENV_PATTERN
from src.orchestrator_security import is_config_overlay_env_ref_allowed

logger = logging.getLogger(__name__)

# Keys whose values are credentials. Matched as case-insensitive substrings so
# `client_secret`, `api_token`, `webapp_secret_key`, `bot_token`, `password`,
# `smtp_password`, etc. all count even when nested. `app.api.admin` masks
# the server-config GET, the audit diff and the overlay export by this list.
SECRET_KEY_PATTERNS: tuple[str, ...] = (
    "secret",
    "token",
    "password",
    "passwd",
    "api_key",
    # #19 hardening: mask credentials stored under keys that the original
    # four-pattern list missed — private keys, generic credential fields, and
    # DB DSNs with embedded userinfo. ("pat" is intentionally omitted: it would
    # substring-match innocuous keys like "path"/"data_path" and over-redact.)
    "private",
    "credential",
    "dsn",
)

# `/api/connectors/params` hands the `connectors:` section to every
# authenticated principal, agent PATs included.
DISTRIBUTED_SECTIONS: frozenset[str] = frozenset({"connectors"})

# Boolean/numeric knobs named like a credential. The editor exempts these from
# masking (`app.api.admin._declared_boolean_fields` /
# `_declared_numeric_fields`), so a reference must never resolve into one.
# Switches are derived; the panel-only field is listed because the panel
# registry lives in `app.api.admin`, which this module cannot import —
# tests/test_config_overlay_env_refs.py fails when the two drift.
_NON_CREDENTIAL_NAMES: frozenset[str] = frozenset(
    {s.config_keys[-1].lower() for s in SWITCHES if s.kind in ("bool", "int", "float") and s.config_keys}
    | {
        "max_session_tokens",
        "max_input_tokens",
        "max_output_tokens",
        "bundle_token_budget",
        "rules_budget_tokens",
        "credential_refresh_days",
        "credential_expiry_warning_days",
        "credential_max_age_days",
        "default_token_ttl_days",
    }
)


def is_credential_slot(key: Any) -> bool:
    """True if a config key names a credential field an overlay reference may resolve into."""
    k = str(key).lower()
    if k.endswith("_env") or k in _NON_CREDENTIAL_NAMES:
        return False
    return any(pattern in k for pattern in SECRET_KEY_PATTERNS)


def env_ref_refusal(path: tuple[Any, ...], name: str) -> str | None:
    """Why ``${name}`` at ``path`` in the overlay is not resolved, or ``None``
    when it is. ``path`` holds dict keys as ``str`` and list positions as
    ``int``, section first."""
    keys = [p for p in path if isinstance(p, str)]
    if len(keys) < 2:
        return "an env reference is only resolved in a credential field inside a section"
    if keys[0] in DISTRIBUTED_SECTIONS:
        return f"`{keys[0]}` values are served verbatim to every user, so env references are never resolved there"
    if not is_credential_slot(keys[-1]):
        return (
            "only a credential field (api_key, client_secret, password, …) may reference an env var — "
            "enter this value literally"
        )
    if not is_config_overlay_env_ref_allowed(tuple(keys), name):
        return f"{name} is not bound to {'.'.join(keys)} (AGNES_CONFIG_OVERLAY_ENV_REFS)"
    return None


def resolve_overlay_env_refs(overlay: Any) -> Any:
    """Return ``overlay`` with every allowed ``${VAR}`` replaced by its value.

    A refused reference is kept verbatim and logged by path and name, never by
    value. An allowed reference to an unset variable becomes ``""``, the same
    as in the static file."""
    return _resolve(overlay, ())


def refused_env_refs(tree: Any) -> list[tuple[str, str, str]]:
    """``(path, name, reason)`` for every ``${VAR}`` in ``tree`` the overlay
    would keep verbatim, in document order. ``path`` is dotted
    (``ai.fallbacks[0].api_key``)."""
    refused: list[tuple[str, str, str]] = []
    _collect_refused(tree, (), refused)
    return refused


def _resolve(value: Any, path: tuple[Any, ...]) -> Any:
    if isinstance(value, dict):
        return {k: _resolve(v, (*path, str(k))) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(item, (*path, i)) for i, item in enumerate(value)]
    if not isinstance(value, str):
        return value

    def _substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        refusal = env_ref_refusal(path, name)
        if refusal:
            logger.warning("instance.yaml overlay: ${%s} at %s is not resolved: %s", name, _dotted(path), refusal)
            return match.group(0)
        env_value = os.environ.get(name)
        if env_value is None:
            logger.warning("Environment variable %s not set (referenced in config %s)", name, _dotted(path))
            return ""
        return env_value

    return _ENV_PATTERN.sub(_substitute, value)


def _collect_refused(value: Any, path: tuple[Any, ...], refused: list[tuple[str, str, str]]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _collect_refused(v, (*path, str(k)), refused)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _collect_refused(item, (*path, i), refused)
    elif isinstance(value, str):
        for match in _ENV_PATTERN.finditer(value):
            refusal = env_ref_refusal(path, match.group(1))
            if refusal:
                refused.append((_dotted(path), match.group(1), refusal))


def _dotted(path: tuple[Any, ...]) -> str:
    out = ""
    for part in path:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out = f"{out}.{part}" if out else part
    return out
