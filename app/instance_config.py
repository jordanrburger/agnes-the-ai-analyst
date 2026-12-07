"""Instance configuration — loads instance.yaml and exposes to FastAPI."""

import asyncio
import base64
import binascii
import functools
import logging
import math
import os
import re
import threading
import time
from dataclasses import dataclass, field
from html import escape as html_escape
from typing import Any, Final
from urllib.parse import unquote_to_bytes

from config.loader import InstanceConfigNotFoundError
from src.corporate_memory.allocation import RulesBudget
from src.decision_model import Settings as DecisionModelSettings
from src.overlay_merge import REVIEWED_MANIFESTS_PATH
from src.scheduler import parse_duration_minutes
from src.session_analysis.agent_findings import (
    MIN_TOPICS,
    PRIVACY_MAX_PERSON_SHARE,
    PRIVACY_MIN_PEOPLE,
    AgentFindingThresholds,
)
from src.session_analysis.naming import NamingPolicy
from src.session_analysis.taxonomy import DEFAULT_MATCH_THRESHOLD, DEFAULT_RETIRE_AFTER_COLD_REFITS, MatchPolicy
from src.session_analysis.topic_findings import FindingThresholds
from src.session_sensitivity.policy import ACTIONS as SENSITIVITY_ACTIONS
from src.session_sensitivity.policy import AGGREGATES as SENSITIVITY_AGGREGATES
from src.session_sensitivity.policy import DEFAULT_ACTIONS as SENSITIVITY_DEFAULT_ACTIONS
from src.session_sensitivity.policy import DEFAULT_BUILTIN_CATEGORIES as SENSITIVITY_DEFAULT_CATEGORIES
from src.session_sensitivity.policy import ERASE as SENSITIVITY_ERASE
from src.session_sensitivity.policy import RESTRICT as SENSITIVITY_RESTRICT
from src.session_sensitivity.policy import BuiltinCategory, SensitivityConfig

logger = logging.getLogger(__name__)


class InstanceConfigUnreadable(RuntimeError):
    """The overlay exists but cannot be read.

    A distinct type rather than a bare ``RuntimeError`` because the boot path
    has to be able to tell it apart. ``app/main.py`` deliberately wraps its
    startup config load in ``except Exception`` so that a *soft* config
    problem does not stop an instance from serving — which would have
    swallowed this one too, leaving the process up and 500ing every
    ``get_value()`` consumer instead of refusing to start. That is the worse
    of the two failure modes: it looks healthy from the outside. So the boot
    path re-raises this type specifically and keeps logging everything else.
    """


_instance_config: dict | None = None
# True once this process has successfully built a config. Gates the
# unreadable-overlay refusal to startup — see `load_instance_config`.
_loaded_once: bool = False
# The last config this process built successfully. Survives `reset_cache()`
# on purpose: it is what a live instance falls back to when the overlay
# stops being readable, and it is the only thing that HAS the operator's
# sections at that point — `_instance_config` is None by then, since
# `load_instance_config` returns early whenever it is not.
_last_good_config: dict | None = None

_overlay_cache_fingerprint: tuple[int, int, int, int] | None = None

# ``id(_instance_config)`` at the moment this module itself last built and
# cached it. The test suite widely relies on
# ``monkeypatch.setattr(instance_config, "_instance_config", {...})`` to
# inject a config directly, bypassing the loader entirely (25+ files, e.g.
# ``test_theme_overrides_ds.py``) — that pattern must go on being trusted
# completely, exactly as it was before the staleness check below existed.
# Comparing THIS dict's identity, not just "is it None", is what tells the
# two apart: a dict this module built has a matching id and gets the
# staleness check; a dict something else swapped in does not, and is
# returned as-is with no second-guessing. Deliberately not reset by
# `reset_cache()` — an id that no longer matches `_instance_config` (which
# `reset_cache()` sets to ``None``) is inert on its own.
_last_built_instance_config_id: int | None = None

# Why the static `CONFIG_DIR/instance.yaml` could not be loaded, if it could
# not. A validation failure there is NOT fatal — the app boots on built-in
# defaults — which is a footgun: one typo'd key and the instance runs under
# the wrong name, with the wrong data source, and the only evidence is a log
# line. `get_static_config_error()` exposes this for the admin UI to surface
# — not wired up there yet.
_static_config_error: str | None = None

_instance_config_lock = threading.Lock()
_reset_generation = 0

# Keys already warned about once this process — see `_warn_once`. Process
# lifetime, like `_loaded_once` above: a retired config value should log a
# single line at boot, not spam every request that calls the resolver.
_warned_once_keys: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    """Log ``message`` via the module logger the first time this process
    sees ``key``; every later call with the same ``key`` is a no-op.

    Used by resolvers for retired config values (e.g. :func:`get_ui_layout`)
    so a stale ``instance.yaml``/env setting produces one clear warning
    instead of flooding the log on every request."""
    if key in _warned_once_keys:
        return
    _warned_once_keys.add(key)
    logger.warning(message)


def get_static_config_error() -> str | None:
    """Reason the static ``instance.yaml`` failed to load, or ``None``.

    Non-``None`` means the running instance is serving built-in defaults for
    every section the writable overlay does not cover.

    This is a diagnostic accessor, so it must never itself raise — including
    on the process state it exists to explain. ``load_instance_config()``'s
    lenient fallback for an unreadable *overlay* only fires once a good
    config has loaded at least once (``_last_good_config is not None``); on
    a process where the overlay was unreadable from the very first call, it
    raises ``InstanceConfigUnreadable`` instead of falling back. Catch that
    (and any other loader failure) and report it the same way as a static-
    config error rather than propagating — an admin-UI caller of this
    accessor must get a string back on precisely the misconfigured instance
    the page exists to explain.
    """
    try:
        load_instance_config()
    except InstanceConfigUnreadable as exc:
        return str(exc)
    return _static_config_error


@functools.lru_cache(maxsize=16)
def _overlay_file(state_dir):
    return state_dir / "instance.yaml"


def _overlay_fingerprint(path) -> tuple[int, int, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_mode)


def _clear_derived_config_caches() -> None:
    """Invalidate caches this module doesn't own but that are derived from
    a config value — called by both ``reset_cache()`` (an explicit save in
    THIS process) and the automatic staleness reload in
    ``load_instance_config()`` (a save observed from ANOTHER process), so
    neither path trades a fresh ``instance_config`` for a stale derivative.

    Clears ``connectors.bigquery.access.get_bq_access`` so the v2 endpoints
    pick up new BigQuery project IDs after an admin saves `instance.yaml` —
    without this, `get_bq_access`'s `@functools.cache` would freeze the projects
    at first call and require a container restart to pick up changes (Devin
    ANALYSIS_0004 on PR #138). Lazy-imported so this module stays usable in
    environments where the connectors package can't be imported (e.g. unit
    tests of instance_config in isolation)."""
    try:
        from connectors.bigquery.access import get_bq_access

        get_bq_access.cache_clear()
    except Exception:
        # Connectors module not loaded yet, or BQ deps missing — both fine.
        pass
    from src import table_retirement

    table_retirement.invalidate()


def reset_cache() -> None:
    """Drop the in-process instance.yaml cache; the next ``load_instance_config``
    call re-reads from disk. Used by `/api/admin/server-config` after a save.
    Public alias so callers don't have to reach into the private global.

    Also clears every derived cache ``_clear_derived_config_caches`` knows
    about (currently ``get_bq_access``) — see its docstring."""
    global _instance_config, _reset_generation
    with _instance_config_lock:
        _instance_config = None
        _reset_generation += 1
    from src.request_memo import clear as clear_request_memo

    clear_request_memo()
    # `_loaded_once` is deliberately NOT reset: it records that this process
    # got a good config at least once, which is what separates "refuse to
    # start" from "do not 500 every live request". This function runs on a
    # live instance after an admin save, and that must not re-arm a
    # boot-time guard.
    _clear_derived_config_caches()


def get_database_config() -> dict:
    """Return ``{backend: "...", url: "..."}`` from the state machine.

    Centralised so future callers don't reach into src.db_state_machine
    directly. Cache invalidation via reset_database_cache() after
    /api/admin/db/migrate success.
    """
    from src.db_state_machine import read_backend_state

    state, url = read_backend_state()
    return {"backend": state.value, "url": url}


def reset_database_cache() -> None:
    """Drop the in-process backend-state cache.

    Clears the parse-once memoization of the ``instance.yaml`` overlay in
    ``src.db_state_machine``, so the next ``read_backend_state`` /
    ``use_pg`` re-reads from disk. Production backend flips restart the app,
    so runtime correctness gets a fresh process; same-process writes are
    already invalidated inside ``write_backend_state``. This public hook
    exists for tests and any other manual same-process caller.
    """
    from src.db_state_machine import reset_backend_state_cache

    reset_backend_state_cache()


def _deep_merge(base: dict, patch: dict, *, path: tuple[str, ...] = ()) -> dict:
    """Deep-merge `patch` into `base`, returning a new dict.

    Dict-into-dict recurses; everything else (scalars, lists, None) is
    replaced wholesale. Used so the writable overlay can hold only the
    sections an operator has touched, while everything else flows from
    the static file unchanged.
    """
    out = dict(base)
    for key, value in patch.items():
        leaf = (*path, key)
        if leaf != REVIEWED_MANIFESTS_PATH and isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value, path=leaf)
        else:
            out[key] = value
    return out


def _without_reviewed_manifest_approvals(config: dict) -> dict:
    section, setting = REVIEWED_MANIFESTS_PATH
    sources = config.get(section)
    if isinstance(sources, dict) and setting in sources:
        return {**config, section: {**sources, setting: {}}}
    return config


def load_instance_config(*, strict: bool = False) -> dict:
    """Load instance.yaml as a deep-merge of the static file and the
    writable overlay.

    Resolution:
    1. Static base: ``CONFIG_DIR/instance.yaml`` via ``config.loader``
       (the source of truth for sections the editor doesn't expose —
       ``datasets``, etc.).
    2. Overlay patch: ``DATA_DIR/state/instance.yaml`` (written by
       ``/api/admin/configure`` and ``/api/admin/server-config``;
       contains only the sections those endpoints accept).
    3. Overlay wins per-leaf via deep-merge — operator edits persist,
       static-only sections still flow through.

    Pre-2026-04-28 this function returned the overlay verbatim when it
    existed and only fell back to static when it didn't. That was a
    silent footgun: the moment someone saved any section through the
    new editor (which writes a narrow overlay by design), every
    consumer of static-only sections (corporate memory page, dataset
    list) saw empty defaults. See PR #107.
    """
    from src.request_memo import memoized

    return memoized(("instance_config", strict), lambda: _load_instance_config(strict=strict))


RENAMED_FEATURE_KEYS: tuple[tuple[str, str], ...] = (
    ("artifact_collection_reader", "artifact_space_reader"),
    ("artifact_collection_map", "artifact_space_map"),
)


def normalize_renamed_feature_keys(layer: Any) -> Any:
    if not isinstance(layer, dict) or not isinstance(layer.get("features"), dict):
        return layer
    features = dict(layer["features"])
    for old, new in RENAMED_FEATURE_KEYS:
        if old in features:
            value = features.pop(old)
            features.setdefault(new, value)
    return {**layer, "features": features}


def config_revision() -> tuple[int, tuple[int, int, int, int] | None]:
    load_instance_config()
    with _instance_config_lock:
        return (_reset_generation, _overlay_cache_fingerprint)


def _load_instance_config(*, strict: bool = False) -> dict:
    from app.secrets import _state_dir

    overlay_path = _overlay_file(_state_dir())
    config: dict = {}
    for _attempt in range(2):
        generation = _reset_generation
        fingerprint = _overlay_fingerprint(overlay_path)
        cached = _cached_instance_config(overlay_path, fingerprint)
        if cached is not None:
            return cached
        config, good = _build_instance_config(overlay_path, strict=strict)
        if _publish_instance_config(overlay_path, fingerprint, generation, config, good=good):
            return config
    with _instance_config_lock:
        if _instance_config is not None:
            return _instance_config
    return config


def _cached_instance_config(overlay_path: Any, fingerprint: tuple[int, int, int, int] | None) -> dict | None:
    global _instance_config
    with _instance_config_lock:
        cached = _instance_config
        if cached is None:
            return None
        if id(cached) != _last_built_instance_config_id or fingerprint == _overlay_cache_fingerprint:
            return cached
        previous = _overlay_cache_fingerprint
        _instance_config = None
    logger.info(
        "instance.yaml overlay at %s changed on disk since this process's "
        "cached config was built (%r -> %r) — reloading",
        overlay_path,
        previous,
        fingerprint,
    )
    _clear_derived_config_caches()
    return None


def _publish_instance_config(
    overlay_path: Any, fingerprint: tuple[int, int, int, int] | None, generation: int, config: dict, *, good: bool
) -> bool:
    global _instance_config, _loaded_once, _last_good_config
    global _overlay_cache_fingerprint, _last_built_instance_config_id
    with _instance_config_lock:
        if generation != _reset_generation or _overlay_fingerprint(overlay_path) != fingerprint:
            return False
        _instance_config = config
        if good:
            _last_good_config = config
            _loaded_once = True
        _overlay_cache_fingerprint = fingerprint
        _last_built_instance_config_id = id(config)
        return True


def _build_instance_config(overlay_path: Any, *, strict: bool = False) -> tuple[dict, bool]:
    global _static_config_error

    import yaml

    # Static base — strict validation lives in config.loader.
    base: dict = {}
    missing_static: InstanceConfigNotFoundError | None = None
    try:
        from config.loader import load_instance_config as _load

        base = normalize_renamed_feature_keys(_load() or {})
        _static_config_error = None
        logger.info("Loaded instance.yaml base from config/")
    except InstanceConfigNotFoundError as e:
        _static_config_error = str(e)
        missing_static = e
    except Exception as e:
        # ERROR, not WARNING: the app keeps serving, but on built-in
        # defaults — wrong instance name, wrong data source, wrong auth
        # domain. That is a misconfigured instance, not a hiccup, and it
        # is invisible in the UI unless we say so (see
        # `get_static_config_error`, which exists for the admin UI to
        # surface on /admin/server-config — not wired up there yet).
        _static_config_error = str(e)
        logger.error(
            "Could not load static instance.yaml — serving BUILT-IN DEFAULTS for "
            "every section the writable overlay does not cover: %s",
            e,
        )

    # Overlay patch from the writable volume. Best-effort — a corrupt
    # overlay shouldn't take the app offline (we'd rather serve stale/base
    # config than 500 every request), but log loudly with a traceback so
    # the corruption surfaces in the operator's logs immediately. The
    # write-side endpoints (POST /api/admin/server-config and /configure)
    # refuse to overwrite a corrupt overlay with HTTP 500, so an admin
    # noticing the saves break is the second line of defence.
    #
    # ${ENV_VAR} interpolation: ``config.loader.load_instance_config`` runs
    # the static base through ``_resolve_env_refs`` already, but raw
    # ``yaml.safe_load`` here would leave overlay strings like
    # ``${ANTHROPIC_API_KEY}`` as literal placeholders. /api/admin/configure
    # writes exactly that string into the seeded ai: block (#176), so the
    # overlay is resolved before the deep-merge too (#179 review fix) — but
    # through ``resolve_overlay_env_refs``, which resolves a reference only in
    # a credential field and only for an allowlisted env var, because this
    # file is written through the admin API (see ``app.config_env_refs``).
    #
    # `overlay_degraded` tracks whether THIS read/parse attempt failed for
    # any reason short of the fail-closed OSError-unreadable case below
    # (which returns on its own). Checked once, after the whole block, to
    # decide whether to prefer `_last_good_config` over the plain static
    # `base` this attempt produced — see there.
    overlay_degraded = False
    overlay_applied = False
    if overlay_path.exists():
        try:
            raw = overlay_path.read_text()
        except OSError as exc:
            # The file is THERE and we cannot read it, which since 0600 is
            # reachable through a plain uid mismatch rather than only through
            # disk failure.
            #
            # What this refusal is FOR, stated precisely — an earlier version
            # of this comment claimed it stops an instance whose data is on
            # Postgres from coming up on the DuckDB default, and that is not
            # the mechanism. The backend is not resolved through here: it
            # comes from `src.db_state_machine.read_backend_state`, which
            # reads the overlay directly and catches only `yaml.YAMLError`, so
            # a PermissionError propagates out of `use_pg()` rather than
            # quietly answering DuckDB. Do not relax that handler on the
            # belief that this function guards it.
            #
            # The value here is narrower and still worth having: everything
            # ELSE the overlay carries (auth providers, feature flags, theme,
            # `initial_workspace`) would silently revert to its static value,
            # and the failure would otherwise surface as a raw OSError from
            # deep inside a repository factory on some unrelated request. This
            # names the cause at the one moment an operator is watching.
            #
            # A malformed file keeps the lenient path below: that one is
            # visible to the operator and repairable through the editor.
            #
            # Boot only. `load_instance_config` is reached from `get_value()`,
            # i.e. from essentially every request path, and `reset_cache()`
            # re-runs it on a live instance after an admin save. If the file
            # became unreadable AFTER a good boot — an operator chown, a
            # half-finished manual repair — raising here would turn every
            # subsequent request into a 500 where it used to degrade. That is
            # not the trade being made: the danger this guards against is
            # *starting* against the wrong `database.backend`, and a process
            # that already loaded a good config is not about to do that. So it
            # refuses only when nothing good has ever been loaded, and
            # otherwise keeps serving on the config it has, loudly.
            if missing_static is not None:
                _log_missing_static_config(missing_static, overlay_path, overlay_applied=False)
            if not strict and _last_good_config is not None:
                # `_last_good_config`, NOT `_instance_config` — the latter is
                # guaranteed None here, because the function returns early
                # whenever it is set, so `reset_cache()` (which every admin
                # save calls) is exactly the path that reaches this branch.
                # Returning the static base instead would drop every
                # operator-set section while the log claimed they were kept:
                # the silent-wrong-config outcome the refusal exists to
                # prevent, just after boot instead of at it.
                #
                # `strict` is the CALLER's declaration, not a guess from
                # process history. It used to be `_loaded_once`, a module flag
                # meant to mean "we are past startup" — and importing
                # `app.main` sets it, so by the time the startup block ran the
                # refusal was already permanently defused. A guard whose arming
                # depends on nothing else having imported first is not a guard.
                #
                # Cached into `_instance_config` so the next request short-
                # circuits. Without that, every `get_value()` re-reads and
                # re-parses the static YAML and emits another ERROR line — a
                # log storm on top of a config problem.
                logger.error(
                    "instance.yaml overlay at %s became unreadable after startup (%s) — "
                    "serving the last good config; saves through the editor will refuse "
                    "until the file is readable again",
                    overlay_path,
                    exc,
                )
                return _without_reviewed_manifest_approvals(_last_good_config), False
            raise InstanceConfigUnreadable(
                f"cannot read the instance.yaml overlay at {overlay_path}: {exc}. "
                "The file exists but is not readable by this process — it is mode 0600, "
                "so check that the app runs as its owner. Refusing to start on the static "
                "base config, which would silently use a different `database.backend` than "
                "the one this instance's data is on."
            ) from exc
        except Exception:
            # NOT unreadable — undecodable. `Path.read_text()` raises
            # UnicodeDecodeError (a ValueError) for bytes that are not valid
            # UTF-8, which is the partial-write / disk-corruption shape the
            # lenient path was written for in the first place. Leaving it to
            # propagate would recreate the very failure this split exists to
            # prevent, one exception type over: the process starts, the boot
            # path's broad `except` logs it, `_instance_config` is never
            # assigned, and every later `get_value()` re-raises — an instance
            # that looks healthy and 500s on everything. So it degrades to the
            # base config like any other malformed file.
            logger.exception(
                "instance.yaml overlay at %s could not be decoded — this read "
                "will not update the cached config; saves through the editor "
                "will refuse until the file is repaired",
                overlay_path,
            )
            raw = None
            overlay_degraded = True
        try:
            overlay = yaml.safe_load(raw or "") or {}
            from app.config_env_refs import resolve_overlay_env_refs

            overlay = normalize_renamed_feature_keys(resolve_overlay_env_refs(overlay))
            base = _deep_merge(base, overlay)
            overlay_applied = bool(overlay)
            logger.info("Merged overlay from %s", overlay_path)
        except Exception:
            logger.exception(
                "instance.yaml overlay at %s is corrupt — this read will not "
                "update the cached config; saves through the editor will "
                "refuse until the file is repaired",
                overlay_path,
            )
            overlay_degraded = True

    if missing_static is not None:
        _log_missing_static_config(missing_static, overlay_path, overlay_applied=overlay_applied)

    if overlay_degraded and _last_good_config is not None:
        # Same reasoning as the OSError-unreadable branch above, one failure
        # mode over: a corrupt/undecodable overlay observed mid-write by
        # ANOTHER process's save (or a manual edit gone wrong) must not
        # silently demote a process that has already loaded a good config
        # down to `base` — the static file alone, missing every
        # operator-set section the overlay carried. Deliberately does NOT
        # touch `_last_good_config` itself: it must still hold the last
        # actually-good MERGE the next corruption falls back to, not this
        # attempt's degraded static-only `base`.
        logger.error(
            "instance.yaml overlay at %s is corrupt or undecodable — serving "
            "the last good config; saves through the editor will refuse "
            "until the file is repaired",
            overlay_path,
        )
        return _without_reviewed_manifest_approvals(_last_good_config), False

    # LAST, over both layers: a deployment-pinned credential endpoint wins
    # over whatever instance.yaml (static or overlay) holds underneath it.
    # Applied here rather than at each reader so a single place decides, and
    # applied to the value that is about to be cached so the early cache-hit
    # return above and the degraded `_last_good_config` returns both serve an
    # already-pinned config.
    base = _apply_config_endpoint_locks(base)

    return (_without_reviewed_manifest_approvals(base) if overlay_degraded else base), True


def _log_missing_static_config(error: Exception, overlay_path: Any, *, overlay_applied: bool) -> None:
    if overlay_applied:
        logger.info(
            "No static instance.yaml; configuration comes from the writable overlay at %s "
            "and built-in defaults for every section it does not cover",
            overlay_path,
        )
        return
    logger.error(
        "Could not load static instance.yaml and the writable overlay at %s supplied no settings on this read: %s",
        overlay_path,
        error,
    )


def _apply_config_endpoint_locks(config: dict) -> dict:
    """Overwrite each credential-endpoint leaf an operator pinned through
    ``AGNES_CONFIG_ENDPOINT_LOCKS`` with the pinned value (#2515).

    The write side (``POST /api/admin/server-config``) refuses a patch that
    touches a pinned leaf, so in the ordinary case the two agree and this is a
    no-op. It still has to run: the overlay may already hold an older value
    from before the operator pinned the field, a restored backup or a
    hand-edited file can reintroduce one, and the static
    ``config/instance.yaml`` is never written through the editor at all. What
    makes the lock real is that the value the READERS see comes from the
    deployment.

    Never raises — a lock that cannot be applied must not take config loading
    (i.e. every request path) down with it.
    """
    try:
        from src.orchestrator_security import get_config_endpoint_locks

        locks = get_config_endpoint_locks()
    except Exception:  # an unreadable policy is "nothing pinned", never an outage
        logger.exception("could not resolve the pinned credential endpoints; serving config as loaded")
        return config
    if not locks:
        return config
    for path, value in locks.items():
        node = config
        for key in path[:-1]:
            child = node.get(key)
            if not isinstance(child, dict):
                child = {}
                node[key] = child
            node = child
        previous = node.get(path[-1])
        node[path[-1]] = value
        if previous is not None and previous != value:
            _warn_once(
                f"endpoint_lock:{'.'.join(path)}",
                (
                    f"instance.yaml sets {'.'.join(path)}={previous!r} but the deployment pins it to "
                    f"{value!r} via AGNES_CONFIG_ENDPOINT_LOCKS — the pinned value is in force. "
                    "Remove the stale value from the config, or drop the lock on the deployment side."
                ),
            )
    return config


def get_value(*keys, default=None) -> Any:
    """Get nested value from instance config."""
    config = load_instance_config()
    current = config
    for key in keys:
        if isinstance(current, dict):
            current = current.get(key)
        else:
            return default
        if current is None:
            return default
    return current


MCP_OAUTH_REDIRECT_URI_DEFAULTS = (
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "claude://claude.ai/mcp-auth-callback/",
    "https://vscode.dev/redirect",
    "https://insiders.vscode.dev/redirect",
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://chatgpt.com/connector/oauth/",
    "https://www.cursor.com/agents/mcp/oauth/callback",
    "cursor://anysphere.cursor-mcp/oauth/",
    "https://antigravity.google/oauth-callback",
    "https://oauth.cloud.google.com/callback",
    "https://vertexaisearch.cloud.google.com/oauth-redirect",
)


def get_mcp_oauth_redirect_uri_allowlist() -> list[str]:
    value = get_value("mcp", "oauth_redirect_uri_allowlist", default=None)
    if value is None:
        return list(MCP_OAUTH_REDIRECT_URI_DEFAULTS)
    if not isinstance(value, list):
        logger.warning("mcp.oauth_redirect_uri_allowlist must be a list; only loopback redirects are allowed")
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def coerce_flag_value(raw: Any, default: bool = False) -> bool:
    """Shared truthy-parsing convention for every boolean config/env value in
    Agnes (mirrors the inline checks in :func:`get_studio_enabled`,
    :func:`get_home_automode_visibility`, etc.) — factored out so
    :func:`feature_enabled` and any raw-value caller (e.g.
    ``app.chat.config.load_chat_config``, whose ``chat.enabled`` yaml source
    is a caller-supplied path rather than :func:`get_value`'s global merged
    config) share one rule instead of re-deriving it.

    ``None`` -> ``default``. Bools pass through unchanged. Everything else
    is stringified and lowercased: only ``"0"``, ``"false"``, ``"no"``,
    ``"off"``, and ``""`` are false — every other string (including an
    unrecognized typo) is true, so a truthy operator intent never silently
    degrades to disabled.
    """
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


def feature_enabled(*keys: str, env_var: str | None = None, default: bool = False) -> bool:
    """Canonical feature-flag resolution used across Agnes (#1022).

    Resolution order: ``env_var`` (if given and present in ``os.environ``) >
    ``get_value(*keys)`` (the ``instance.yaml`` static base deep-merged with
    the ``/admin/server-config`` writable overlay — see
    :func:`load_instance_config`) > ``default``.

    Every boolean value is parsed with :func:`coerce_flag_value`, the same
    truthy-string convention used elsewhere in this module. See
    ``docs/feature-flags.md`` for the convention this backs and
    :data:`FEATURE_FLAGS` for the registry of flags that route through it.
    """
    if env_var:
        raw_env = os.environ.get(env_var)
        if raw_env is not None:
            return coerce_flag_value(raw_env, default)
    return coerce_flag_value(get_value(*keys, default=default), default)


#: Config keys and env vars the 2026-09-22 graph vocabulary alignment retired,
#: mapped to what replaced them. Read-side only, honoured for ONE release so an
#: `instance.yaml` or `.env` written against the old spelling keeps working
#: through the upgrade instead of silently falling back to the default — which,
#: for `graph.enabled`, means the whole graph going dark on an instance that
#: had deliberately switched it on. Remove with the 0139 view drop.
LEGACY_CONFIG_KEYS: dict[tuple[str, ...], tuple[str, ...]] = {
    ("graph", "enabled"): ("facts", "enabled"),
    ("graph", "visibility_mode"): ("facts", "visibility_mode"),
    ("graph", "single_valued_edges"): ("facts", "single_valued_edges"),
}
LEGACY_ENV_VARS: dict[str, str] = {
    "AGNES_GRAPH_ENABLED": "AGNES_FACTS_ENABLED",
    "AGNES_GRAPH_VISIBILITY_MODE": "AGNES_FACTS_VISIBILITY_MODE",
}

_LEGACY_WARNED: set[str] = set()


def _warn_legacy_once(what: str, replacement: str) -> None:
    """Name a retired spelling once per process, never once per read."""
    if what in _LEGACY_WARNED:
        return
    _LEGACY_WARNED.add(what)
    logger.warning(
        "Config %s is retired and stops being read after the next release; rename it to %s.",
        what,
        replacement,
    )


def get_value_with_legacy(*keys: str, default: Any = None) -> Any:
    """:func:`get_value`, falling back to the pre-rename key when unset.

    The current spelling always wins, so an operator who has migrated pays
    nothing for the fallback and one who has not is warned by name.
    """
    value = get_value(*keys, default=None)
    if value is not None:
        return value
    legacy = LEGACY_CONFIG_KEYS.get(tuple(keys))
    if legacy:
        value = get_value(*legacy, default=None)
        if value is not None:
            _warn_legacy_once(".".join(legacy), ".".join(keys))
            return value
    return default


def feature_enabled_with_legacy(*keys: str, env_var: str | None = None, default: bool = False) -> bool:
    """:func:`feature_enabled` over :func:`get_value_with_legacy`."""
    if env_var:
        raw_env = os.environ.get(env_var)
        if raw_env is not None:
            return coerce_flag_value(raw_env, default)
        legacy_env = LEGACY_ENV_VARS.get(env_var)
        if legacy_env:
            raw_env = os.environ.get(legacy_env)
            if raw_env is not None:
                _warn_legacy_once(legacy_env, env_var)
                return coerce_flag_value(raw_env, default)
    return coerce_flag_value(get_value_with_legacy(*keys, default=default), default)


# The switch registry moved to `app/switches.py` so that a switch's type,
# effect class, editability and the reason for it live in one declaration.
# Re-exported under the old name because `app/web/router.py` and
# `app/api/admin.py` import it from here. `Switch` is a superset of the old
# `FeatureFlag`, so every attribute those callers read still resolves.
from app.switches import SWITCHES as FEATURE_FLAGS  # noqa: F401
from app.switches import Switch as FeatureFlag  # noqa: F401


def get_data_source_type() -> str:
    """Primary connector type for this instance (``keboola``/``bigquery``/``local``).

    Resolution order: ``data_source.type`` in ``instance.yaml`` (the overlay
    ``/admin/server-config`` writes) > ``DATA_SOURCE`` env var > default
    ``"local"``. This is the ONE deliberate exception to this module's usual
    env-wins-everything rule (see docs/CONFIGURATION.md) — D1 residual
    (2026-08): the customer-instance Terraform module used to write an
    always-wins ``DATA_SOURCE=...`` line into ``.env`` on every boot, which
    permanently shadowed an admin's UI edit of the same knob. Provisioning no
    longer writes that line (it seeds ``data_source.type`` into the
    first-boot-only ``instance.yaml`` instead — see
    ``infra/modules/customer-instance``), but flipping precedence here is
    what makes a UI edit take effect even on a VM whose on-disk ``.env`` (or
    a running container's already-baked env) still carries a stale
    ``DATA_SOURCE`` line from before this change. ``DATA_SOURCE`` remains
    consulted when the overlay has no value at all, so the local-dev
    convenience of setting it in a laptop ``.env`` with no instance.yaml
    overlay keeps working.
    """
    overlay = get_value("data_source", "type", default="")
    if overlay:
        return str(overlay)
    return os.environ.get("DATA_SOURCE") or "local"


SLACK_RECHECK_MAX_SECONDS = 86400


def get_slack_transport() -> str:
    """Inbound Slack transport for this instance: "http" (default) | "socket".

    Resolution: ``SLACK_TRANSPORT`` env (Terraform-friendly, overrides
    everything) > ``chat.slack.transport`` in instance.yaml > default
    ``"http"``. Unknown values fall back to ``"http"`` so a typo never
    starts a dead Socket Mode WS. Mirrors :func:`get_data_source_type`.
    """
    raw = os.environ.get("SLACK_TRANSPORT") or get_value("chat", "slack", "transport", default="http")
    value = (raw or "http").strip().lower()
    if value not in ("http", "socket"):
        return "http"
    return value


def _configured_home_route() -> str | None:
    return os.environ.get("AGNES_HOME_ROUTE") or get_value("instance", "home_route", default=None)


def home_route_configured() -> bool:
    return bool((_configured_home_route() or "").strip())


def get_home_route() -> str:
    """Path that ``/`` redirects to for an authenticated user.

    Resolution order: ``AGNES_HOME_ROUTE`` env var (Terraform-friendly,
    overrides everything) > ``instance.home_route`` in instance.yaml >
    default ``/dashboard``. The env-overrides-yaml shape mirrors
    :func:`get_data_source_type` (precedent in this file) so operators
    can flip a fork to ``/home`` per-deployment without forking the
    YAML.

    Validated to start with ``/`` and not ``//`` so a misconfigured
    value can't pivot the root redirect to an external host.

    Retired routes are coerced to the default: ``/ask`` (#896) now 302s to
    ``/``, so an instance that had pinned ``home_route: /ask`` would send
    ``/`` -> ``/ask`` -> ``/`` in an infinite loop. Falling back to
    ``/dashboard`` keeps such configs working — on the rail layout the
    dashboard itself forwards to the working chat or My Stack.
    """
    raw = _configured_home_route() or "/dashboard"
    route = (raw or "").strip()
    if not route.startswith("/") or route.startswith("//"):
        return "/dashboard"
    if route == "/ask":
        return "/dashboard"
    return route


def get_public_url() -> str:
    """Absolute base URL of this instance (scheme + host, no trailing slash).

    Resolution order: ``PUBLIC_URL`` env var (Terraform-friendly, overrides
    everything) > ``server.public_url`` in instance.yaml > the pinned origin
    of :func:`app.auth.public_url.pinned_public_base_url` (``AGNES_BASE_URL``,
    then ``SERVER_URL``, which the instance module writes at boot) > ``""``
    (unset). The env-overrides-yaml shape mirrors :func:`get_home_route`.

    Needed by surfaces that have no inbound HTTP request to derive the host
    from — notably the Slack bot, which runs over Socket Mode and must mint
    *absolute* ``/slack/bind`` magic links and ``/chat`` deep links. Callers
    fall back to a root-relative path when this is empty, so an unset value
    degrades gracefully rather than crashing.
    """
    raw = (os.environ.get("PUBLIC_URL") or get_value("server", "public_url", default="") or "").strip()
    if raw:
        return raw.rstrip("/")
    return _pinned_public_origin()


def absolute_http_origin(raw: str | None) -> str:
    from urllib.parse import urlsplit

    value = (raw or "").strip().rstrip("/")
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    if parts.scheme in ("http", "https") and parts.netloc:
        return value
    return ""


def get_public_link_base() -> str:
    from urllib.parse import urlsplit, urlunsplit

    sources = (
        lambda: os.environ.get("PUBLIC_URL"),
        lambda: get_value("server", "public_url", default=""),
        lambda: os.environ.get("AGNES_BASE_URL"),
        lambda: os.environ.get("SERVER_URL"),
    )
    for source in sources:
        value = absolute_http_origin(str(source() or ""))
        if value:
            parts = urlsplit(value)
            return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))
    return ""


def _pinned_public_origin() -> str:
    """``AGNES_BASE_URL`` / ``SERVER_URL`` when it is an absolute http(s) URL, else ``""``.

    Compose files carry ``SERVER_URL`` as a bare ``host:port`` too. That value
    is not used: callers append a path to it and some trust it as an origin
    (artifact ``frame-ancestors``, the OAuth ``redirect_uri``), so guessing its
    scheme could hand them a transport the host does not serve. Unset is what
    they already handle, loudly where it matters (``HandoffUnavailable``).
    """
    from app.auth.public_url import pinned_public_base_url

    return absolute_http_origin(pinned_public_base_url())


def get_gws_oauth_credentials() -> dict:
    """Pre-configured Google Workspace CLI OAuth client (client_id + secret).

    Consumer: the server-resolved GWS fallback in ``GET
    /api/connectors/params`` (:func:`app.api.connectors.get_params`).
    When this resolves to a configured client, the fallback merges the
    equivalent ``connector-gws`` params — client id, secret value,
    optional project id — into the response, `agnes init` writes them
    into the analyst's ``.claude/agnes/.env``, and the connector-gws
    seed skill skips the "create your own GCP project" walkthrough.
    When unset, the skill falls back to its manual setup branch.

    OAuth client_id + secret here are app identifiers for an installed
    "Desktop app" OAuth client, not a per-user secret — the redirect-URI
    / scope guardrails on the GCP-side OAuth client are what enforce
    safety. Treat them like a publishable bundle ID, not a credential.

    Resolution order (env-overrides-yaml, mirrors :func:`get_home_route`):

    - ``AGNES_GWS_CLIENT_ID`` env > ``instance.gws.client_id`` YAML > None
    - ``AGNES_GWS_CLIENT_SECRET`` env > ``instance.gws.client_secret`` YAML > None

    Both id and secret must be set for the configured branch to engage;
    a half-configured instance falls back to manual setup with a warning.
    """
    # Resolution order: env > vault (admin UI) > instance.yaml > ""
    # Lazy import keeps app.datasource_secrets out of the module-level import
    # graph (avoids circular import via src.repositories at startup).
    try:
        from app.datasource_secrets import datasource_secret as _ds_secret
    except Exception:
        _ds_secret = lambda _n: None

    cid = (
        os.environ.get("AGNES_GWS_CLIENT_ID")
        or _ds_secret("AGNES_GWS_CLIENT_ID")
        or get_value("instance", "gws", "client_id", default="")
    )
    secret = (
        os.environ.get("AGNES_GWS_CLIENT_SECRET")
        or _ds_secret("AGNES_GWS_CLIENT_SECRET")
        or get_value("instance", "gws", "client_secret", default="")
    )
    project_id = os.environ.get("AGNES_GWS_PROJECT_ID") or get_value("instance", "gws", "project_id", default="")
    cid = (cid or "").strip()
    secret = (secret or "").strip()
    project_id = (project_id or "").strip()
    # Derive project_id from the client_id when not explicitly set. Google's
    # OAuth client_id format is "<numeric-project-number>-<random>.apps.
    # googleusercontent.com"; the numeric prefix is required by the
    # client_secret.json schema (gws CLI's Rust struct treats it as
    # non-Option). Falls back to "" when the client_id is empty or
    # malformed; the configured branch in the template degrades gracefully.
    if not project_id and cid and "-" in cid:
        project_id = cid.split("-", 1)[0]
    return {
        "client_id": cid,
        "client_secret": secret,
        "project_id": project_id,
        "configured": bool(cid and secret),
    }


def get_experience() -> str:
    """One-line adoption preset (spec 2026-08-07-default-chrome-ux-parity).

    Always ``"redesign"``. Retired as a choice in Wave 0 (2026-08, spec
    2026-08-13-grounded-analyst-workspace-design), and the switch-registry
    entry this used to resolve through was dropped once the value became
    fixed — an operator switch nobody can move is not a switch. So this now
    mirrors :func:`get_ui_layout`: a configured
    ``AGNES_INSTANCE_EXPERIENCE`` / ``instance.experience`` is ignored and an
    older instance.yaml still boots unchanged. Only a value that asks for
    something the app no longer does (the old ``classic``, a typo) is warned
    about, once; a leftover ``redesign`` asks for exactly what happens, so it
    stays silent.

    Still supplies the DEFAULTS the remaining experience-coupled knobs fall
    back to (theme, stack membership mode); any per-knob env/yaml setting
    still wins, and each knob's own resolution order is unchanged. Chrome
    layout is not among them — :func:`get_ui_layout` hard-wires the rail
    chrome unconditionally, independent of this preset.
    """
    # Warn only when the leftover value asks for something else, the same way
    # :func:`get_ui_layout` does for a non-`rail` layout: the operator
    # otherwise gets no signal that their line stopped doing what it says.
    raw = os.environ.get("AGNES_INSTANCE_EXPERIENCE") or get_value("instance", "experience")
    if isinstance(raw, str) and raw.strip() and raw.strip().lower() != "redesign":
        _warn_once(
            "experience",
            f"instance.experience={raw!r} is retired; the redesign experience is always on",
        )

    return "redesign"


#: Feature flags whose DEFAULT follows the ``instance.experience`` preset.
#: The admin flag inventory uses this to resolve honestly (and label the
#: source ``preset``); keep in step with ``preset_flag_default`` below.
PRESET_COUPLED_FLAGS: frozenset[str] = frozenset({"stack_auto_membership"})


def preset_knob_default(name: str) -> str:
    """Preset-implied default for the experience-coupled STRING knobs — the
    single source of the preset mapping, shared by the runtime getters and
    the ``/admin/server-config`` known-fields resolver (so the editable
    panel can never render a default the runtime doesn't use — Devin Review
    on #1199).

    ``theme`` is the only knob left here: ``ui_layout`` used to be
    preset-coupled too, but Wave 0 (2026-08) hard-wired the rail chrome —
    :func:`get_ui_layout` always returns ``"rail"`` unconditionally now, so
    there is no preset-implied default left to resolve for it."""
    redesign = get_experience() == "redesign"
    return {
        "theme": "paper" if redesign else "blue",
    }[name]


def preset_flag_default(name: str) -> bool:
    """Preset-implied default for the experience-coupled feature flags.

    Callsites pass this as ``feature_enabled``'s ``default`` so the knob's
    own env/yaml still wins; the ``FEATURE_FLAGS`` registry keeps a static
    ``default`` for display, with the description naming the preset.

    Deliberately NOT preset-coupled: ``store.verification_enabled`` (needs a
    reviewer, not a theme) and ``library_show_unverified_trust`` (the whole
    trust vocabulary is already gated to the paper theme at every ``mark()``
    callsite, so default-chrome parity comes from the theme gate itself —
    coupling the flag would only make the inventory disagree with the
    runtime's registry-sourced default).
    """
    redesign = get_experience() == "redesign"
    return {
        "stack_auto_membership": redesign,
    }.get(name, False)


def get_stack_auto_membership() -> bool:
    """Stack membership mode (spec 2026-08-07-default-chrome-ux-parity).

    ``True`` (the default since Wave 0, 2026-08 — the ``redesign``
    experience preset, now the only preset, implies this): auto-membership
    — every granted resource is in the stack the moment it's granted;
    subscribe/unsubscribe only control the local copy.
    ``False`` (the classic value — still a fully-supported explicit
    opt-out, and it always wins over the default): membership is the
    subscribe model — ``required ∪ (subscribed ∩ available)`` — exactly the
    pre-redesign behavior, including the grant-downgrade subscription
    fan-out.
    """
    return feature_enabled(
        "features",
        "stack_auto_membership",
        env_var="AGNES_STACK_AUTO_MEMBERSHIP",
        default=preset_flag_default("stack_auto_membership"),
    )


def get_instance_theme() -> str:
    """Active UI theme for this instance — drives the `data-theme`
    attribute on `<html>` so the design-system token set
    (`--ds-*`) flips between palettes without touching markup.

    Values:
      - ``paper``  — prototype-derived light look (issue #896), the
                     default since Wave 0 (2026-08): warm paper canvas,
                     white panels, emerald accent, pill CTAs; see
                     ``[data-theme="paper"]`` in ``design-tokens.css``.
                     Renders on the rail chrome (see :func:`get_ui_layout`,
                     the only chrome there is now).
      - ``blue``   — pre-redesign palette: brand-blue hero gradient,
                     blue CTAs, translucent-white eyebrow. Still fully
                     supported; set explicitly to opt out of ``paper``.
      - ``navy``   — darker palette opted into via server config.
                     Dark navy hero gradient, mint-green CTAs +
                     eyebrow accents.
      - ``dark``   — full dark surface palette (navy-tinted dark
                     stack, pale-ink text); see ``[data-theme="dark"]``
                     in ``design-tokens.css``.
      - ``auto``   — light by default, flips to the ``dark`` palette
                     when the user's OS prefers dark (resolved
                     client-side in ``_theme_resolve.html``).

    Resolution: ``AGNES_INSTANCE_THEME`` env var (Terraform-friendly) >
    ``instance.theme`` in instance.yaml > the ``experience`` preset's
    implied default (``"paper"`` — see :func:`get_experience`).
    Unrecognised values fall back to that same preset-implied default so a
    typo doesn't silently break every page.
    """
    # Preset-implied default (spec 2026-08-07): the `redesign` experience
    # defaults to paper; explicit env/yaml always wins.
    preset_default = preset_knob_default("theme")
    raw = os.environ.get("AGNES_INSTANCE_THEME")
    if raw is None:
        raw = get_value("instance", "theme", default=preset_default)
    if not isinstance(raw, str):
        return preset_default
    value = raw.strip().lower()
    if value not in ("navy", "blue", "dark", "auto", "paper"):
        return preset_default
    return value


def get_ui_layout() -> str:
    """Structural chrome layout — always ``"rail"`` since the classic
    topnav chrome was retired (Wave 0, 2026-08). The function stays so
    template context + config surface keep one source of truth; a
    configured ``AGNES_UI_LAYOUT``/``instance.ui_layout`` is ignored
    (warned once) rather than an error, so old instance.yaml files boot."""
    raw = os.environ.get("AGNES_UI_LAYOUT") or get_value("instance", "ui_layout")
    if raw and raw != "rail":
        _warn_once("ui_layout", f"instance.ui_layout={raw!r} is retired; rail chrome is always on")
    return "rail"


def get_nav_style() -> str:
    """Navigation placement — ``"rail"`` (default) or ``"topbar"``.

    A separate axis from the retired :func:`get_ui_layout`, which stays
    hard-wired and inert: this one is live, and nothing here reopens the
    old ``ui_layout`` knob.

    Resolution: ``AGNES_NAV_STYLE`` env > ``instance.nav_style`` in
    instance.yaml > the operator brand file's ``shell`` (``sidebar``→rail,
    ``topnav``→topbar; only when an operator brand is active, see
    :func:`app.branding.brand_nav_style`) > ``"rail"``. The first two and the
    default are delegated to the ``nav_style`` entry in
    :data:`app.switches.SWITCHES` (kind ``select``, ``on_invalid="default"``),
    so the knob rides the same registry every operator switch is derived
    from. An unrecognised value falls back to ``"rail"`` rather than
    stripping the navigation — and a knob that is SET but empty is one of
    those: it counts as an explicit override, so it lands on ``"rail"``
    rather than deferring to the brand.
    """
    # `is None`, not `or`: `switch_value` stops at the env var the moment it is
    # SET, empty included, and resolves `""` through `on_invalid="default"` to
    # rail. Asking with `or` would read past an empty `AGNES_NAV_STYLE` to
    # instance.yaml — and past both to the brand's shell — and then hand the
    # answer to a `switch_value` that never looked at either. The check has to
    # mirror the resolution it is gating.
    explicit = os.environ.get("AGNES_NAV_STYLE")
    if explicit is None:
        explicit = get_value("instance", "nav_style", default=None)
    if explicit is None:
        # Local import: app.branding imports this module at module level.
        from app.branding import brand_nav_style

        from_brand = brand_nav_style()
        if from_brand is not None:
            return from_brand
    from app.switches import switch_value

    return switch_value("nav_style")


def get_rail_library_bands_enabled() -> bool:
    """Whether the rail draws Marketplace, Data Packages and Memory as their
    own rows beside Library.

    Off by default: the three sections are Library BANDS, not separate
    pages (``/library?scope=available``, ``?section=data_package``,
    ``?section=memory_domain``), and every caller already reaches them
    through the Library row plus the page's own section tabs. Turning this
    on adds three siblings of Library in the rail's bottom zone for an
    instance whose analysts don't already know those query strings. Hiding
    the rows never removes the routes — they answer exactly as before, and
    the Library row highlights for all three while its own siblings are
    hidden (see ``_app_rail.html``'s ``_on_library`` computation).

    Resolution: ``AGNES_RAIL_LIBRARY_BANDS`` env > ``library.rail_bands``
    in instance.yaml > ``False`` — delegated to the ``rail_library_bands``
    entry in :data:`app.switches.SWITCHES`, so the default and the env-var
    name are declared once there instead of restated here.
    """
    from app.switches import switch_value

    return bool(switch_value("rail_library_bands"))


def get_named_browse_destinations_enabled() -> bool:
    """Whether the rail draws Marketplace, Data Packages, Memory and Activity
    center as their own named pages instead of Library bands / a hidden
    profile-menu page.

    Off by default: the rail and ``/library`` render exactly as they do
    today, and the three sections stay Library bands (or, with
    ``rail_library_bands`` also on, rail rows that open a band). On, the
    rail draws four extra rows — Marketplace, Data Packages, Memory, and
    Activity center — each its own page (``/marketplace``, ``/data-packages``,
    ``/memory``, ``/me/activity``), Library narrows to just ``files`` and
    ``data_app``, and ``rail_library_bands``'s three rows are suppressed (this
    switch wins — see ``app/web/browse_destinations.py``).

    Resolution: ``AGNES_NAMED_BROWSE_DESTINATIONS`` env >
    ``instance.named_browse_destinations`` in instance.yaml > ``False`` —
    delegated to the ``named_browse_destinations`` entry in
    :data:`app.switches.SWITCHES`.
    """
    from app.switches import switch_value

    return bool(switch_value("named_browse_destinations"))


def get_home_automode_visibility() -> bool:
    """Whether /home renders the "Step 3 — turn on auto-accept mode"
    install-block. /home recommends launching with
    `claude --permission-mode auto`, whose classifier auto-approves
    safe actions (file edits and safe Bash) so the setup script runs
    mostly unattended while riskier commands can still prompt. The
    broader-blast-radius YOLO flag (`--dangerously-skip-permissions`)
    is no longer surfaced on /home — it stays documented as an
    advanced option on /setup-advanced.

    Cautious-rollout instances can hide the section by setting
    ``AGNES_HOME_SHOW_AUTOMODE=0`` so users learn the permission flow
    first; the same content stays available on /setup-advanced.

    Resolution: env var > ``instance.home.show_automode`` YAML > True.
    Mirrors :func:`get_home_route` shape so Terraform overrides work
    the same way.
    """
    raw = os.environ.get("AGNES_HOME_SHOW_AUTOMODE")
    if raw is None:
        raw = get_value("instance", "home", "show_automode", default=True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


def get_home_status_frame_visibility() -> bool:
    """Whether /home renders the homepage status frame (Last sync,
    Sessions, Prompts, Tokens, Projects).

    The template ALSO gates rendering on ``users.onboarded`` so a
    fresh user sees a clean install-hero before the all-zero stat
    cards. This helper is the operator-level master switch; the
    onboarding gate is a UX coherence rule layered on top.

    Cautious-rollout instances that would rather not expose token
    counters to analysts yet can disable with
    ``AGNES_HOME_SHOW_STATUS_FRAME=0`` (or
    ``instance.home.show_status_frame: false`` in YAML).

    Resolution: env var > ``instance.home.show_status_frame`` YAML > True.
    Shape mirrors :func:`get_home_automode_visibility` so Terraform
    overrides land the same way.
    """
    raw = os.environ.get("AGNES_HOME_SHOW_STATUS_FRAME")
    if raw is None:
        raw = get_value("instance", "home", "show_status_frame", default=True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


def get_studio_enabled() -> bool:
    """Whether the authoring Studio surface (/admin/studio*) is exposed.

    **OFF by default** since the admin cleanup. It used to be on and
    grandfathered; what changed is that the Library builders (``/library``'s
    "+ New") now do the same authoring jobs, so the Studio was a second way to
    do one thing — and a second place to keep in sync. Off hides the Studio nav
    entries (its landing page, the per-domain builders AND the suggestions
    moderation queue, which reads the same gate), drops the command-palette
    entries, redirects ``/admin/studio*`` home, and 403s the public suggestion
    API.

    Nothing is deleted: re-expose the whole surface with
    ``AGNES_STUDIO_ENABLED=1`` (the infra/Terraform ``.env`` override) or
    ``studio.enabled: true`` in instance.yaml.

    Resolution: env var > ``studio.enabled`` YAML > False — delegates to
    :func:`feature_enabled` (the canonical resolver, #1022); see
    :data:`FEATURE_FLAGS` for the registry entry backing the
    ``/admin/server-config`` inventory panel.
    """
    return feature_enabled("studio", "enabled", env_var="AGNES_STUDIO_ENABLED", default=False)


def get_news_enabled() -> bool:
    """Whether the in-product news surface is exposed: the ``/admin/news``
    editor, the ``/news`` reader, the ``/home`` "What's new" strip, and the
    nav / command-palette entries pointing at them.

    **Off by default** since the admin cleanup. Gates UI ONLY — the
    ``/api/admin/news/*`` endpoints keep serving and a published version stays
    in the table, so flipping this back on restores the surface with its
    content intact.

    Resolution: env var > ``features.news_enabled`` YAML > False.
    """
    return feature_enabled("features", "news_enabled", env_var="AGNES_NEWS_ENABLED", default=False)


def get_home_dashboard_enabled(request: Any = None) -> bool:
    from app.switches import get_switch, switch_value
    from app.web.look import look_mode, look_next

    if switch_value("home_dashboard"):
        return True
    if get_value_with_legacy(*get_switch("home_dashboard").config_keys) is not None:
        return False
    return look_next(request) if request is not None else look_mode() != "off"


def get_artifacts_apps_merged_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifacts_apps_merged"))


def get_artifact_viewer_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_viewer"))


def get_data_app_alert_cooldown_minutes() -> int:
    raw = get_value("data_apps", "alerts", "cooldown_minutes", default=60)
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= 10080 else 60


def get_data_app_alert_tests_per_hour() -> int:
    raw = get_value("data_apps", "alerts", "tests_per_hour", default=10)
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= 1000 else 10


def get_agent_data_app_access_enabled() -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    return (
        bool(switch_value("agent_data_app_access"))
        and bool(use_pg())
        and feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False)
    )


def get_unsaved_changes_guard_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("unsaved_changes_guard"))


def get_admin_apps_status_marks_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("admin_apps_status_marks"))


def get_simple_agents_list_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("simple_agents_list"))


def get_watch_channel_edit_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("watch_channel_edit"))


def get_plugins_destination_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("plugins_destination"))


def get_knowledge_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("knowledge"))


def graph_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph"))


def graph_guidance_enabled() -> bool:
    return feature_enabled_with_legacy("graph", "enabled", env_var="AGNES_GRAPH_ENABLED", default=False)


def get_library_knowledge_map_enabled() -> bool:
    from app.switches import switch_value

    if not switch_value("library_knowledge_map"):
        return False
    return graph_enabled()


def get_knowledge_digests_ui_enabled() -> bool:
    """Whether the maintained-digests ADMIN PAGE
    (``/admin/knowledge-digests``) and its nav entry are exposed.

    **Off by default** since the admin cleanup. Deliberately narrow: this
    gates the page, not the feature. ``/api/admin/knowledge-digests/*``,
    ``agnes admin digest``, the digest scheduler job and ``agnes pull``'s
    digest delivery are all untouched, so an instance already running digests
    keeps running them headlessly while the page is hidden.

    Resolution: env var > ``features.knowledge_digests_enabled`` YAML > False.
    """
    return feature_enabled(
        "features", "knowledge_digests_enabled", env_var="AGNES_KNOWLEDGE_DIGESTS_ENABLED", default=False
    )


def get_contribute_skill_enabled() -> bool:
    """Whether the paste-a-SKILL.md publish page (``/admin/contribute-skill``,
    the landing target for an external "Load skill to Agnes" button) and its
    nav entry are exposed.

    **Off by default** since the admin cleanup — the Library's skill builder is
    the supported path. While it is off the page redirects home, so a stale
    external button cannot open a publish form.

    Resolution: env var > ``features.contribute_skill_enabled`` YAML > False.
    """
    return feature_enabled(
        "features", "contribute_skill_enabled", env_var="AGNES_CONTRIBUTE_SKILL_ENABLED", default=False
    )


def get_store_moderation_enabled() -> bool:
    """Whether the Moderation & Trust hub (``/admin/store``) and its nav +
    command-palette entries are exposed.

    **Off by default.** The hub was a landing page for links the admin column
    already carries: submission review has its own nav row, marketplace
    curation is ``/admin/marketplaces``, and entity verification is gated by
    its own ``store.verification_enabled``.

    Hides UI only. ``/api/admin/share-requests*`` and the store APIs keep
    serving, so a queued agent share can still be decided by API while the
    page is hidden — the hub is the only PAGE that renders that queue.

    Resolution: env var > ``features.store_moderation_enabled`` YAML > False.
    """
    return feature_enabled(
        "features", "store_moderation_enabled", env_var="AGNES_STORE_MODERATION_ENABLED", default=False
    )


def get_onboarding_enabled() -> bool:
    """Whether the unattended ANALYST onboarding layer is exposed: the four
    guided coach-mark tours (the welcome walkthrough on ``/chat``, the
    ``/agents`` and Connect cards, the skill-builder mark) and the analyst
    checklist card in the rail foot, with its popover, its replay control and
    the Help menu's "Restart getting started" entry.

    **On by default** — a kill switch for a surface every instance already
    has, so an upgrade changes nothing and only an explicit ``false``
    disables. The ADMIN setup chain is a different rail card and is not
    affected: an operator silencing the analyst walkthrough keeps their own
    instance-setup progress.

    Gates UI only. ``/api/chat/journey`` keeps serving and keeps recording
    steps, so turning this back on resumes every user exactly where they were
    rather than restarting them. Also outside the switch, deliberately: the
    chat's own greeting and the empty-Stack question that recommends data
    packages, which answer a user's question rather than narrating over it.

    Resolution: ``AGNES_ONBOARDING_ENABLED`` env > ``features.onboarding_enabled``
    in instance.yaml (static base + ``/admin/server-config`` overlay) > ``True``
    — delegated to the ``onboarding`` entry in :data:`app.switches.SWITCHES`,
    so the default and the env-var name are declared once there instead of
    restated here.

    THE canonical read. `app/web/router.py`'s `onboarding_enabled` Jinja
    global and `/api/admin/config-surface` both come through this function, so
    the operator-facing inventory and the pages cannot disagree about whether
    onboarding is on.
    """
    from app.switches import switch_value

    return bool(switch_value("onboarding"))


def get_agent_workflows_works() -> bool:
    from src.workflows import exposure

    return exposure.engine_on()


def get_agnes_features_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agnes_features"))


def get_agent_profiles_enabled() -> bool:
    """Whether the Agent profiles surface (``/agents`` builder, the
    ``/api/v1/agents*`` management + runtime API, and the ``agnes agent`` /
    ``agnes chat`` CLI clients of that API) is exposed.

    On by default — upstream behavior is unchanged; an instance opts out
    per-deployment with ``AGNES_AGENT_PROFILES_ENABLED=0`` (the
    infra/Terraform ``.env`` override) or ``agent_profiles.enabled: false``
    in instance.yaml. Hides the "My agents" nav entry and redirects
    ``/agents`` to home; the guarded REST routers 403 with
    ``{"kind": "agent_profiles_disabled"}``.

    Only gates the HTTP-facing surface. The internal mechanisms a disabled
    instance must keep running regardless — default-agent seeding, chat
    attribution to the default agent, and the broker's agent policy — call
    the repositories directly and never go through this flag.

    Resolution: env var > ``agent_profiles.enabled`` YAML > True — delegates
    to :func:`feature_enabled` (the canonical resolver, #1022); see
    :data:`FEATURE_FLAGS` for the registry entry backing the
    ``/admin/server-config`` inventory panel.
    """
    return feature_enabled("agent_profiles", "enabled", env_var="AGNES_AGENT_PROFILES_ENABLED", default=True)


def get_agent_inbound_triggers_enabled() -> bool:
    """Whether the public inbound-trigger endpoint
    (``POST /api/v1/triggers/{trigger_id}/fire``) answers at all.

    OFF by default: it is an endpoint that acts without a session credential
    — admission is only the trigger's own HMAC signature — so an operator
    opts in explicitly. ``agent_profiles.enabled`` is not a sufficient gate
    for that. While off the fire route answers ``404`` for every id, exactly
    like an unknown trigger, and creating a trigger answers ``403``.

    Resolution: ``AGNES_AGENT_INBOUND_TRIGGERS_ENABLED`` env >
    ``agents.inbound_triggers.enabled`` YAML > False — the
    ``agent_inbound_triggers`` entry in ``app.switches.SWITCHES``.
    """
    from app.switches import switch_value

    return bool(switch_value("agent_inbound_triggers"))


def get_agent_execution_config() -> dict:
    """``agents.execution`` block — the operator's bounds on agent execution
    profiles (``app/agent_execution_policy.py``): ``allowed_templates``,
    ``allowed_egress_hosts``, ``max_turns_ceiling``, ``tool_timeout_s_ceiling``,
    ``run_budget_usd_ceiling``. Always a dict (an absent or explicitly null
    block is ``{}``); defaults and coercion live in
    ``app.agent_execution_policy.policy_from_config``.
    """
    block = get_value("agents", "execution", default={})
    return block if isinstance(block, dict) else {}


_GENERIC_INSTANCE_NAME = "AI Harness"


def _instance_brand_is_configured() -> bool:
    """True when the operator set ``instance.brand`` (env or YAML) to a real
    value. Mirrors :func:`get_instance_brand`'s own resolution order, but
    with an EMPTY default at the ``get_value`` call — that function's own
    default is already ``"Agnes"``, so it cannot tell "the operator typed
    Agnes" apart from "nobody set this at all"; this only needs the latter.
    """
    raw = os.environ.get("AGNES_INSTANCE_BRAND")
    if raw is None:
        raw = get_value("instance", "brand", default="")
    return bool((raw or "").strip())


def _read_instance_id_file(path) -> str:
    """The id stored in `path`, or `""` when there is none to read.

    `""` covers a missing file, an unreadable one, AND a file that exists
    but holds nothing usable — the remnant of a first boot that died between
    creating the file and writing to it (`_publish_instance_id` exists so
    that window is gone, but a file left by an older build is still out
    there). An empty id is never a legitimate value: it would make
    `generated_for.instance_id` an empty string on every response forever,
    so it reads as "absent" and gets regenerated.
    """
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _exclusive_create_instance_id(path, value: str) -> str:
    """Create `path` holding `value`, only if it does not exist yet.

    The create-only primitive for filesystems where `os.link` is not
    available (the `os.link` publish below is preferred because it also
    closes the crash window). `O_CREAT | O_EXCL` is the compare-and-set:
    exactly one of N concurrent processes creates the file and every other
    one gets `FileExistsError` and reads the winner's value, so identity can
    never split (Devin Review on #2529, round 5 — the earlier fallback was a
    plain `os.replace`, which is last-writer-wins: two replicas could each
    replace and each return their OWN id).

    Returns the id now in the file — `value` when this call created it, the
    winner's value when it lost the race, and `""` when the file exists but
    is still the empty remnant of an interrupted boot (the caller repairs).
    """
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return _read_instance_id_file(path)
    try:
        os.write(fd, value.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    # Verified by re-reading the FINAL path, never by assuming our own write
    # won (Devin Review on #2529, round 6): between the exclusive create and
    # this write the name existed but was zero bytes, and a repairer that
    # sampled it in that window could have replaced the file underneath us —
    # we would then have written into an unlinked inode and reported an id
    # nobody can read back. Reading the path is what makes both sides report
    # the id that is actually persisted.
    return _read_instance_id_file(path) or value


def _publish_instance_id(path, value: str) -> str:
    """Put `value` in `path` atomically; return whichever id ended up there.

    The id file is only ever PUBLISHED complete — written to a temp file in
    the same directory, fsynced, and only then given its final name (the
    same publish-by-rename shape the parquet writers use). The previous
    version opened the destination itself with `O_CREAT | O_EXCL` and wrote
    into it afterwards, so a crash in between left a zero-byte
    `.instance_id` that every later boot read as "" (Devin Review on
    #2529) — identity and the Library answering with an empty instance id,
    until someone deleted the file by hand.

    `os.link` keeps the concurrency guarantee the `O_EXCL` version had: it
    is an atomic create-only publish, so exactly one of N racing first boots
    wins and every loser reads the winner's id instead of overwriting it.
    ONLY `FileExistsError` means "someone else won"; any other `OSError`
    (`EPERM`, `ENOTSUP`, a filesystem with no hard links at all) means the
    publish mechanism is unavailable, and that falls back to the exclusive
    create above — never to a bare `os.replace`, which would let two
    replicas return two different ids for one instance.
    """
    import tempfile

    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".instance_id.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(value)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, path)
            # Same read-back verification as the exclusive create above: the
            # persisted value is the answer, never our own assumption.
            return _read_instance_id_file(path) or value
        except FileExistsError:
            existing = _read_instance_id_file(path)
            if existing:
                # Lost the race to a concurrent creator — its id is the
                # instance's id, ours is thrown away.
                return existing
            return _repair_empty_instance_id(path, tmp, value)
        except OSError:
            # Hard links unavailable on this filesystem — fall back to the
            # exclusive create, which is still compare-and-set.
            published = _exclusive_create_instance_id(path, value)
            return published or _repair_empty_instance_id(path, tmp, value)
    finally:
        # `os.link` leaves the temp name behind (the content now has two
        # names); `os.replace` consumed it. Either way nothing may be left
        # in the state dir.
        try:
            os.unlink(tmp)
        except OSError:
            pass


#: How long a repairer waits for another process's in-progress publish
#: before treating the zero-byte file as a genuine crash remnant, and how
#: long a caller that lost the repair lock waits for the winner's value.
#: Generous on purpose: the wait costs nothing when the file really is an
#: abandoned remnant (nobody else is publishing, so the first re-read after
#: the grace period still shows empty), while a real in-progress creator
#: publishes within microseconds.
#: How long a caller that lost the repair lock waits for the winner's value
#: before looking at whether the holder is still alive.
_REPAIR_WAIT_SECONDS = 2.0
#: The shorter of the two: how long a repairer HOLDING the lock waits for a
#: possible in-progress exclusive creator to write its bytes. An exclusive
#: creator publishes within microseconds of taking the name, so this is four
#: orders of magnitude of headroom — and it is paid at most once per
#: instance, only when a genuine remnant is being repaired.
_CREATE_GRACE_SECONDS = 0.5
_REPAIR_POLL_SECONDS = 0.02
#: A lock this old is abandoned even if some process still answers to its
#: recorded pid (a pid can be reused). Deliberately GENEROUS — minutes, not
#: the seconds a waiter is willing to block: breaking a live holder's lock is
#: how two repairers end up publishing two different ids, and the repair
#: itself is a handful of filesystem operations, so any real holder is gone
#: from here long before this elapses (Devin Review on #2529, round 11).
_REPAIR_LOCK_MAX_AGE_SECONDS = 600.0


def _await_instance_id(path, deadline: float) -> str:
    """Poll `path` until it holds an id or `deadline` passes."""
    import time

    while True:
        existing = _read_instance_id_file(path)
        if existing or time.monotonic() >= deadline:
            return existing
        time.sleep(_REPAIR_POLL_SECONDS)


def _lock_owner_token() -> str:
    """What this process writes into the repair lock: its pid and the wall
    time it took the lock. Wall time, not `monotonic`, because the reader is
    a DIFFERENT process."""
    import os as _os
    import time

    return f"{_os.getpid()} {time.time():.3f}"


def _lock_is_abandoned(lock) -> bool:
    """Whether the repair lock may be broken.

    ONLY two things justify it (Devin Review on #2529, round 11 — a plain
    timeout does not): the recorded owner is gone, or the lock is older than
    `_REPAIR_LOCK_MAX_AGE_SECONDS`. A slow holder is still a holder; taking
    its lock away is exactly how two repairers publish two different ids.

    An unreadable or malformed lock counts as abandoned — it cannot name an
    owner to protect, and something has to be able to clear it.
    """
    import os as _os
    import time

    try:
        raw = lock.read_text().strip()
    except OSError:
        return True
    parts = raw.split()
    if len(parts) != 2:
        return True
    try:
        pid, taken_at = int(parts[0]), float(parts[1])
    except ValueError:
        return True
    if time.time() - taken_at > _REPAIR_LOCK_MAX_AGE_SECONDS:
        return True
    try:
        _os.kill(pid, 0)
    except ProcessLookupError:
        return True  # the owner is gone
    except PermissionError:
        return False  # alive, owned by another user
    except OSError:
        return False
    return False


def _repair_empty_instance_id(path, tmp, value: str) -> str:
    """Replace the zero-byte remnant of an interrupted boot with a real id.

    Every hard rule here comes from one failure mode (Devin Review on #2529,
    rounds 6 and 11 — "concurrent repair splits instance identity"):

    - **Never unlink the id file.** A lock-free read seeing zero bytes does
      not prove the file is abandoned: it may belong to an exclusive creator
      that has not written yet, and deleting it makes that creator write
      into an orphaned inode and report an id that was never persisted. The
      replacement is published OVER the remnant with `os.replace`.
    - **Only one repairer at a time.** `os.replace` on its own is
      last-writer-wins, so the repair is serialized by an `O_EXCL` lock file
      beside the id — the same create-only primitive the publish uses.
      Everyone who loses the lock waits for the winner's value instead of
      publishing one of their own.
    - **Never break a LIVE lock.** A waiter that gave up waiting checks
      whether the holder still exists (`os.kill(pid, 0)`) and how old the
      lock is; only a dead owner or a lock older than
      `_REPAIR_LOCK_MAX_AGE_SECONDS` may be cleared, and clearing it
      restarts the whole read-then-repair sequence rather than assuming
      anything about what the previous holder had done.
    - **Release only your OWN lock.** The holder re-reads the lock before
      unlinking it: if it was broken and retaken while this call was slow,
      the file at that path belongs to somebody else and must not be
      removed.
    - **Wait before concluding "remnant".** Under the lock the file is
      re-read, and then polled for a grace period: an in-progress creator
      publishes in microseconds, whereas a real remnant stays empty for the
      whole wait (and only costs that wait once per instance, ever).
    """
    import time

    existing = _read_instance_id_file(path)
    if existing:
        return existing
    lock = path.with_name(path.name + ".repair.lock")
    token = _lock_owner_token()
    try:
        lock_fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as exc:
        # Another process is repairing right now — its value is the
        # instance's id.
        waited = _await_instance_id(path, time.monotonic() + _REPAIR_WAIT_SECONDS)
        if waited:
            return waited
        if not _lock_is_abandoned(lock):
            # A live holder that is merely slow: keep waiting for ITS value
            # rather than starting a competing repair.
            waited = _await_instance_id(path, time.monotonic() + _REPAIR_LOCK_MAX_AGE_SECONDS)
            if waited:
                return waited
            if not _lock_is_abandoned(lock):
                raise RuntimeError(f"instance id repair lock {lock} held by a live process for too long") from exc
        try:
            os.unlink(str(lock))
        except OSError:
            pass
        # Start over from the top: the id file may have been published while
        # we waited, and the next attempt must see that rather than assume.
        return _repair_empty_instance_id(path, tmp, value)
    try:
        os.write(lock_fd, token.encode())
        os.fsync(lock_fd)
    except OSError:
        pass
    try:
        # Re-read UNDER the lock: the previous holder may have just
        # published, in which case there is nothing left to repair.
        existing = _await_instance_id(path, time.monotonic() + _CREATE_GRACE_SECONDS)
        if existing:
            return existing
        os.replace(tmp, path)
        return _read_instance_id_file(path) or value
    finally:
        os.close(lock_fd)
        try:
            if lock.read_text().strip() == token:
                os.unlink(str(lock))
        except OSError:
            pass


def _persisted_instance_id() -> str:
    """Read-or-create the plain, non-secret instance id file.

    Deliberately its OWN helper rather than `app.secrets._load_or_generate`
    (task-2-review Finding 4): that helper is built for genuinely sensitive
    values (`.jwt_secret`, `.session_secret`) and chmods the file `0600` and
    logs "Auto-generated <secret> -> <path>" — both wrong for an identifier
    that is meant to be read by any caller of `GET /api/library` and is not
    a credential. Reuses `app.secrets._state_dir()` purely for the directory
    resolution (`${STATE_DIR}` env var, else `${DATA_DIR}/state`) — the same
    private-but-already-reused-in-this-file helper `load_instance_config`
    calls a few functions up for the overlay path — not for the
    generate-and-persist behavior itself.

    A file that exists but holds nothing usable is treated as ABSENT and
    regenerated (`_read_instance_id_file`), so an interrupted first boot
    repairs itself on the next call instead of pinning the instance's
    identity to "" forever. A file holding anything else is never rewritten:
    the value could have been placed there deliberately by an operator, and
    this function's job is to have ONE stable id, not to enforce a format.
    """
    import uuid

    from app.secrets import _state_dir

    env_override = os.environ.get("AGNES_INSTANCE_ID", "")
    if env_override:
        return env_override
    path = _state_dir() / ".instance_id"
    existing = _read_instance_id_file(path)
    if existing:
        return existing
    if path.exists():
        logger.warning(
            "instance id file %s is empty — regenerating it (an interrupted first boot can leave one behind)",
            path,
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    generated = uuid.uuid4().hex
    value = _publish_instance_id(path, generated)
    if value == generated:
        logger.info("Generated instance id -> %s (set AGNES_INSTANCE_ID to use a fixed value)", path)
    return value


def get_instance_id() -> str:
    """Stable per-instance identifier — `generated_for.instance_id` in
    `GET /api/library` (and, from Task 7 on, `GET /api/me`).

    An explicit `instance.id` in `instance.yaml` wins when set (an operator
    running several instances behind one Terraform module may want a
    predictable value). Otherwise a persisted id under `${STATE_DIR}/.
    instance_id` (`_persisted_instance_id`), generated once and reused
    forever — deliberately never a per-process random value, which would
    make every replica of the SAME instance, or the same instance across a
    restart, report a different identity. Stability across processes (not
    just within one) is what `tests/test_api_library.py::
    test_instance_id_is_stable_across_processes` proves, via a subprocess
    re-import rather than two calls in the same interpreter.
    """
    configured = get_value("instance", "id")
    if configured:
        return str(configured)
    return _persisted_instance_id()


def get_instance_name() -> str:
    """Deployment display name for page titles, email subjects and the login
    page's H1 — see :func:`get_instance_brand` for how this differs from the
    *product* brand.

    ``"AI Harness"`` is both this function's own fallback AND the literal
    placeholder ``config/instance.yaml.example`` ships for this key, so an
    operator who white-labels the product (sets ``instance.brand``, a logo,
    brand copy) without separately touching ``instance.name`` ends up with
    that value "set" to the vendor's own generic placeholder rather than
    truly absent (#2596) — every page title then read "... — AI Harness"
    even though the instance was, in every way that mattered to the
    operator, branded. Since ~85 templates consume this value directly with
    no brand-aware fallback of their own, the fix lives here rather than at
    each call site: when the resolved name is empty OR is that placeholder
    verbatim, fall through to the instance brand when THAT has been
    customized. An instance that customized neither knob keeps the
    vendor-neutral placeholder — silently becoming "Agnes" instead would
    trade one unattributed default for another (see
    ``app/services/instance_doctor.py::check_branding``, which treats a bare
    "Agnes" the same way).

    Resolution: ``instance.name`` YAML (no env override) > the instance
    brand, if customized > ``"AI Harness"``.
    """
    value = _configured_instance_name()
    if value and value != _GENERIC_INSTANCE_NAME:
        return value
    if _instance_brand_is_configured():
        return get_instance_brand()
    return _GENERIC_INSTANCE_NAME


def instance_name_is_generic() -> bool:
    """True when :func:`get_instance_name` would answer the vendor placeholder,
    because neither ``instance.name`` nor a customized brand is set. The
    signed-out pages then name the product instead of a deployment nobody named."""
    return get_instance_name() == _GENERIC_INSTANCE_NAME


def _configured_instance_name() -> str:
    """``instance.name`` as a stripped string, or ``""`` when unset.

    One function because :func:`get_instance_name` and
    :func:`_instance_name_is_derived` must agree byte for byte about what the
    operator configured — two copies of this normalization is two chances for
    the admin config surface to disagree with the page titles.

    ``str()`` is not defensive dressing: YAML parses an unquoted ``name:
    2026`` as an int and ``name: yes`` as a bool, nothing type-checks this
    key on the way in, and the admin panel is not its only writer. Calling
    ``.strip()`` on that scalar raised ``AttributeError`` out of a resolver
    that ~85 templates and all three auth emails call, so a single unquoted
    line in ``instance.yaml`` took out ``/login`` and every rendered page.
    The previous one-line resolver never touched string methods and so
    survived it — this is a regression the fallback introduced, not a
    pre-existing hazard.
    """
    return str(get_value("instance", "name", default="") or "").strip()


def _instance_name_is_derived() -> bool:
    """True when :func:`get_instance_name` answered from the BRAND rather
    than from ``instance.name``.

    Read by ``app/api/config_surface.py``, which otherwise infers the source
    tier from "the value differs from the built-in default, so yaml supplied
    it" — an inference this derivation breaks. Without it the admin config
    surface reports ``source: "yaml"`` for a row whose ``instance.yaml`` has
    no ``name:`` line at all, and an operator debugging config goes looking
    for a key that is not there.

    Deliberately the same two conditions ``get_instance_name`` itself
    branches on, in the same order, and reading the key through the same
    :func:`_configured_instance_name` — a second opinion about when the
    derivation fires is exactly the drift this predicate exists to avoid.
    """
    value = _configured_instance_name()
    if value and value != _GENERIC_INSTANCE_NAME:
        return False
    return _instance_brand_is_configured()


def get_instance_subtitle() -> str:
    return get_value("instance", "subtitle", default="")


def get_instance_copyright() -> str:
    """Attribution for the shared page footer — the organization that *deploys*
    this instance, rendered as "Deployed by {value}".

    Three-way distinct from its neighbours: :func:`get_instance_name` is the
    deployment's display name (page titles, email subjects),
    :func:`get_instance_brand` is the *product* (which the footer renders on
    its own left side), and this is the *operator credit*.

    The empty default is load-bearing: the footer omits the attribution line
    entirely rather than falling back to a name nobody chose, which keeps the
    OSS distribution vendor-neutral. Mirrors :func:`get_instance_support`.

    ``instance.copyright`` shipped in ``instance.yaml.example`` and every
    footer template read it as ``config.INSTANCE_COPYRIGHT`` long before this
    resolver existed — but the context builder hardcoded ``""``, so the YAML
    key was inert and every chrome rendered the literal ``'AI Harness'``
    fallback no matter what the operator configured.

    Resolution: ``AGNES_INSTANCE_COPYRIGHT`` env > ``instance.copyright``
    YAML > ``""``.
    """
    raw = os.environ.get("AGNES_INSTANCE_COPYRIGHT")
    if raw is None:
        raw = get_value("instance", "copyright", default="")
    return (raw or "").strip()


INSTANCE_SLUG_RE = re.compile(r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")


def is_valid_instance_slug(value: object) -> bool:
    return isinstance(value, str) and INSTANCE_SLUG_RE.fullmatch(value) is not None


def get_instance_slug() -> str | None:
    value = get_value("instance", "slug", default="")
    return value if is_valid_instance_slug(value) else None


def get_instance_brand() -> str:
    """Product-name brand string surfaced to end users in the analyst-facing
    UI (``/home`` hero copy, ``/setup``, ``/login``, the clipboard setup
    script, etc.). Defaults to ``"Agnes"`` — operators rebranding this OSS
    set it to e.g. ``"Foundry AI"`` without forking.

    Distinct from :func:`get_instance_name` which drives page titles and
    represents the deploying organization's display name ("AI Harness").
    Brand is the *product*; name is the *deployment*.

    Resolution: ``AGNES_INSTANCE_BRAND`` env > ``instance.brand`` YAML > ``"Agnes"``.
    Mirrors :func:`get_home_route` shape so Terraform env overrides work.
    """
    raw = os.environ.get("AGNES_INSTANCE_BRAND")
    if raw is None:
        raw = get_value("instance", "brand", default="Agnes")
    value = (raw or "").strip()
    return value or "Agnes"


# What a browser's URL parser drops before it looks for a scheme: tab and line breaks anywhere, and C0
# controls plus space at either end. `java<TAB>script:` and `<0x01>javascript:` are `javascript:` to it.
_URL_DROPPED = str.maketrans("", "", "\t\n\r")
_URL_EDGE_CHARS = "".join(map(chr, range(0x21)))
_URL_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*(?=:)")
_SAFE_LINK_SCHEMES = frozenset({"http", "https"})


def is_safe_link_href(value: str) -> bool:
    """False for an ``href`` whose scheme would run or load something instead of opening a page.

    The privacy policy link is an ``<a href>`` on the pre-auth /login page and in every footer.
    Jinja autoescape keeps a quote from leaving the attribute but does nothing about the SCHEME, so
    ``javascript:`` or ``data:`` would run on click. Allowed: ``http:``, ``https:`` and anything with no
    scheme (a path, ``//host/path``, ``?q``, ``#anchor``), which inherits the page's own; ``mailto:`` is not,
    because ``/privacy`` redirects to this value and a crawler cannot follow it. The value is read the way a
    browser's URL parser reads it (see ``_URL_DROPPED``).
    """
    candidate = str(value or "").translate(_URL_DROPPED).strip(_URL_EDGE_CHARS)
    match = _URL_SCHEME_RE.match(candidate)
    return match is None or match.group(0).lower() in _SAFE_LINK_SCHEMES


def logo_markup_element(value: str) -> str | None:
    text = value.lower()
    pos = 0
    while True:
        while pos < len(text) and (text[pos].isspace() or text[pos] == "\ufeff"):
            pos += 1
        if text.startswith("<!--", pos):
            close = text.find("-->", pos + 4)
            after = close + 3
        elif text.startswith("<?", pos):
            close = text.find("?>", pos + 2)
            after = close + 2
        elif text.startswith("<!", pos):
            close = text.find(">", pos)
            bracket = text.find("[", pos, close if close >= 0 else len(text))
            if bracket >= 0:
                bracket_end = text.find("]", bracket)
                close = text.find(">", bracket_end) if bracket_end >= 0 else -1
            after = close + 1
        else:
            return next((tag for tag in ("svg", "img") if text.startswith(f"<{tag}", pos)), None)
        if close < 0:
            return None
        pos = after


def is_logo_mark_markup(value: str) -> bool:
    return logo_markup_element(value) is not None


FAVICON_MAX_BYTES: Final = 50 * 1024


def is_usable_favicon_data_uri(value: str) -> bool:
    text = value.strip()
    if not text.startswith("data:image/"):
        return False
    header, comma, payload = text[len("data:") :].partition(",")
    media_type, *params = (part.strip().lower() for part in header.split(";"))
    if not comma or len(media_type) == len("image/") or "base64" in params[:-1]:
        return False
    if params[-1:] == ["base64"]:
        if len(payload) > (FAVICON_MAX_BYTES + 2) // 3 * 4:
            return False
        try:
            data = base64.b64decode(payload, validate=True)
        except binascii.Error:
            return False
    else:
        data = unquote_to_bytes(payload)
    return len(data) <= FAVICON_MAX_BYTES


def get_privacy_policy_url() -> str:
    """The operator's own privacy policy, when they have one.

    Agnes is self-hosted, so the data controller is the organization running
    the instance — not whoever ships the code. The built-in ``/privacy`` page
    can therefore only describe what the *software* does with data; it cannot
    be the controller's policy, and for most operators it should not try.

    Set this and ``/privacy`` redirects there instead of rendering the
    built-in page, so a single URL (``https://<instance>/privacy``) is a
    stable, correct answer whichever way an operator has arranged things —
    which matters because that is the URL handed to a connector directory,
    and both Anthropic's and OpenAI's submissions reject an unreachable one.

    Resolution: ``AGNES_PRIVACY_POLICY_URL`` env > ``instance.privacy_policy_url``
    YAML > ``""`` (render the built-in page).

    A scheme other than ``http(s):`` (see :func:`is_safe_link_href`) resolves to ``""`` so the
    built-in page renders instead of a link a browser should not follow. ``str()`` because YAML
    can hand back a scalar that is not a string.
    """
    raw = os.environ.get("AGNES_PRIVACY_POLICY_URL")
    if raw is None:
        raw = get_value("instance", "privacy_policy_url", default="")
    value = str(raw or "").strip()
    return value if is_safe_link_href(value) else ""


def get_instance_brand_short() -> str:
    """Short form of the product brand for use mid-sentence in body copy
    ("Set up {brand_short} on your machine"), where the full
    :func:`get_instance_brand` value can be unwieldy (e.g. brand
    "Acme Data Analyst" → short "Acme"). ``/home`` keeps the full brand in
    the hero title and appends "Call me {brand_short}." when the two differ.

    Resolution: ``AGNES_INSTANCE_BRAND_SHORT`` env > ``instance.brand_short``
    YAML > :func:`get_instance_brand`. Mirrors :func:`get_instance_brand`
    shape so Terraform env overrides work.
    """
    raw = os.environ.get("AGNES_INSTANCE_BRAND_SHORT")
    if raw is None:
        raw = get_value("instance", "brand_short", default="")
    value = (raw or "").strip()
    return value or get_instance_brand()


BRAND_PLACEHOLDER = "{brand}"
_ARTICLE_BEFORE_BRAND = re.compile(r"\b([Aa])n? \{brand\}")


def with_brand(text: str, *, html: bool = False) -> str:
    if BRAND_PLACEHOLDER not in text:
        return text
    return fill_brand(text, html_escape(get_instance_brand_short()) if html else get_instance_brand_short())


def fill_brand(text: str, brand: str) -> str:
    if BRAND_PLACEHOLDER not in text:
        return text
    article = "n" if brand[:1].lower() in "aeiou" else ""
    text = _ARTICLE_BEFORE_BRAND.sub(lambda m: f"{m.group(1)}{article} {BRAND_PLACEHOLDER}", text)
    return text.replace(BRAND_PLACEHOLDER, brand)


def fix_brand_articles(text: str, brand: str) -> str:
    article = "n" if brand[:1].lower() in "aeiou" else ""
    pattern = re.compile(rf"\b([Aa])n? (?={re.escape(brand)}\b)")
    return pattern.sub(lambda m: f"{m.group(1)}{article} ", text)


async def with_brand_async(text: str) -> str:
    return await asyncio.to_thread(with_brand, text)


def with_brand_deep(value: Any) -> Any:
    if isinstance(value, str):
        return with_brand(value)
    if isinstance(value, dict):
        return {key: with_brand_deep(item) for key, item in value.items()}
    if isinstance(value, list):
        return [with_brand_deep(item) for item in value]
    if isinstance(value, tuple):
        return tuple(with_brand_deep(item) for item in value)
    return value


def get_instance_logo_svg() -> str:
    """Raw inline ``<svg>`` markup rendered into the nav brand slot
    (``_app_rail.html``). When non-empty, replaces the text brand in
    the nav — typical use is a lockup that already contains the
    brand wordmark. When empty, the nav falls back to
    :func:`get_instance_name` as text.

    Resolution: ``AGNES_INSTANCE_LOGO_SVG`` env > ``instance.logo_svg``
    YAML > ``""``. Mirrors :func:`get_instance_brand` so Terraform env
    overrides work the same way.
    """
    raw = os.environ.get("AGNES_INSTANCE_LOGO_SVG")
    if raw is None:
        raw = get_value("instance", "logo_svg", default="")
    return (raw or "").strip()


def get_instance_logo_mark_svg() -> str:
    """Raw inline ``<svg>`` for the brand mark shown where a full lockup does
    not fit — today the rail's 56px collapsed strip (``_app_rail.html``).

    A lockup and a mark are different assets, not one asset at two sizes: a
    wordmark clipped to 40px is half a word, which is what the collapsed rail
    used to render for any instance with :func:`get_instance_logo_svg` set.
    Operators who have a monogram put it here; those who do not get a derived
    initial in the same slot (see ``.rail-logo-mono`` in ``rail.css``), so the
    strip never shows a cropped wordmark either way.

    Only consulted when ``logo_svg`` is set — with no custom lockup the rail
    renders the built-in orb, which is already a mark.

    Resolution: ``AGNES_INSTANCE_LOGO_MARK_SVG`` env >
    ``instance.logo_mark_svg`` YAML > ``""``. Mirrors
    :func:`get_instance_logo_svg` exactly, including the trusted-operator
    contract: the markup is rendered with ``| safe``, so it is instance
    configuration, never user input.
    """
    raw = os.environ.get("AGNES_INSTANCE_LOGO_MARK_SVG")
    if raw is None:
        raw = get_value("instance", "logo_mark_svg", default="")
    return (raw or "").strip()


def get_instance_favicon() -> str:
    """Favicon href for ``<link rel="icon">`` — resolved to a value templates
    can drop in directly, unlike :func:`get_instance_logo_svg` (raw markup)
    or the CSS/JS asset helpers (which take a bare relative path and expect
    the *template* to call ``static_url()`` on it).

    Contract:
      - A value containing ``"://"`` or starting with ``"data:"`` (an
        absolute URL or a data-URI) is returned AS-IS — the operator is
        pointing at an externally-hosted icon or embedding one inline.
      - Any other non-empty value is treated as a path under
        ``app/web/static/`` and resolved through the same
        ``app.web.router._static_url`` helper the templates already use for
        every other static asset (adds the ``?v=<mtime>`` cache-buster).
      - Unset (env AND YAML both empty) resolves the built-in
        ``img/agnes-orb.png`` asset through that same helper — byte-identical
        to the ``<link>`` this replaces.

    Resolution: ``AGNES_INSTANCE_FAVICON`` env > ``instance.favicon`` YAML >
    the built-in ``img/agnes-orb.png`` asset. Mirrors :func:`get_instance_logo_svg`.

    Lazy-imports ``_static_url`` from ``app.web.router`` — a module-level
    import would be circular (``app.web.router`` imports this module at load
    time); by the time a request reaches this resolver, the app has already
    finished importing. Same pattern as ``src.welcome_template``'s import of
    ``app.web.router._read_agnes_ca_pem``.
    """
    raw = os.environ.get("AGNES_INSTANCE_FAVICON")
    if raw is None:
        raw = get_value("instance", "favicon", default="")
    value = (raw or "").strip()
    if value.startswith("data:") or "://" in value:
        return value

    from app.web.static_assets import static_url

    return static_url(value or "img/agnes-orb.png")


def get_instance_overview() -> str:
    """Operator-authored Overview body rendered on ``/home``. Markdown is
    NOT auto-converted — operators paste HTML (matches the existing
    ``news_intro`` ``| safe`` filter). Empty default = section hidden,
    keeping the OSS vendor-neutral when an instance ships without
    operator-specific framing.

    Resolution: ``AGNES_INSTANCE_OVERVIEW`` env > ``instance.overview``
    YAML > ``""``. Mirrors :func:`get_instance_logo_svg`.
    """
    raw = os.environ.get("AGNES_INSTANCE_OVERVIEW")
    if raw is None:
        raw = get_value("instance", "overview", default="")
    return (raw or "").strip()


def get_instance_support() -> str:
    """Operator-authored Support body rendered inside the welcome hero
    on ``/home``. Same ``| safe``-filter shape as
    :func:`get_instance_overview` — operators paste HTML. Distinct
    config field so help/chat pointers can be updated independently
    from the product framing in ``instance.overview``.

    Typical content: a one-line invitation pointing at a chat space
    (Google Chat / Slack / Teams), a mailing list, or an internal
    runbook. Empty default = block hidden, keeping the OSS
    vendor-neutral when an instance ships without an operator-defined
    support channel.

    Resolution: ``AGNES_INSTANCE_SUPPORT`` env > ``instance.support``
    YAML > ``""``. Mirrors :func:`get_instance_overview`.
    """
    raw = os.environ.get("AGNES_INSTANCE_SUPPORT")
    if raw is None:
        raw = get_value("instance", "support", default="")
    return (raw or "").strip()


def get_ssrf_allowed_hosts() -> frozenset[str]:
    """Operator-trusted host names exempt from the private-network SSRF guard.

    A listed host may resolve to a private address on every guarded path: the
    shared admin URL validator ``app.api.admin._validate_url_not_private``
    (marketplace and initial-workspace clone URLs, the Keboola ``stack_url``,
    URL-bearing server-config fields), the SSO issuer check, the MCP source
    URL policy and the outbound MCP OAuth client. Loopback, link-local and
    metadata addresses stay refused for a listed host.

    The list is ``security.ssrf_allowed_hosts``, an admin setting edited in
    the server-config editor and read on every call, so a change applies
    without a restart. ``AGNES_SSRF_ALLOWED_HOSTS`` (comma-separated), set by
    older deployments, adds its hosts to the setting rather than replacing
    it. Empty by default, so the guard is fail-closed. Host names are
    stripped and lowercased; the setting also accepts a comma-separated
    string.
    """
    return ssrf_allowed_hosts_with(get_value("security", "ssrf_allowed_hosts", default=""))


def ssrf_allowed_hosts_with(setting: Any) -> frozenset[str]:
    """The allowlist :func:`get_ssrf_allowed_hosts` returns when the
    ``security.ssrf_allowed_hosts`` setting holds ``setting``: its hosts plus
    those of ``AGNES_SSRF_ALLOWED_HOSTS``."""
    tokens: list[str] = str(os.environ.get("AGNES_SSRF_ALLOWED_HOSTS") or "").split(",")
    if isinstance(setting, (list, tuple)):
        for item in setting:
            tokens.extend(str(item).split(","))
    else:
        tokens.extend(str(setting or "").split(","))
    return frozenset(token.strip().lower() for token in tokens if token.strip())


def get_instance_custom_preamble() -> str:
    """Operator-authored preamble injected at the TOP of the install
    prompt (above ``Set up the {instance_brand} CLI…``). Empty/unset
    emits zero lines so the rendered prompt stays byte-identical to the
    default — keeping the OSS vendor-neutral; the brand-specific value is
    set in production config, outside this repo.

    ``{instance_brand}`` (and the other server-side placeholders substituted
    by :func:`app.web.setup_instructions.resolve_lines`) are honored inside
    the preamble, but it MUST NOT contain a literal ``{server_url}`` (that
    one is substituted at click time in the JS clipboard flow, not in the
    preamble body) and MUST NOT reference ``{token}`` at all — the token is
    no longer a prompt placeholder anywhere; it is handed off via /home's
    step 4 into ``~/.agnes/token``.

    Resolution: ``AGNES_INSTANCE_CUSTOM_PREAMBLE`` env > ``instance.custom_preamble``
    YAML > ``""``. Mirrors :func:`get_instance_overview`.
    """
    raw = os.environ.get("AGNES_INSTANCE_CUSTOM_PREAMBLE")
    if raw is None:
        raw = get_value("instance", "custom_preamble", default="")
    return (raw or "").strip()


_CUSTOM_SCRIPT_PLACEMENTS = ("head_start", "head_end", "body_end")


def _custom_script_enabled(value) -> bool:
    """Coerce the per-entry ``enabled`` field tolerant of YAML's many
    truthiness shapes.

    Operators hand-editing YAML (or pasting blocks from another source)
    can land ``enabled: "false"`` (quoted string), ``enabled: 0``, or
    ``enabled: no`` rather than the boolean ``false``. ``bool("false")``
    is ``True`` in Python, so a naive truth check silently keeps the
    script live — a footgun for what's meant to be a kill switch on
    admin-injected JS. Missing / ``None`` → live (default-on, matches
    the registered field shape).
    """
    if value is None:
        return True
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() not in ("", "false", "no", "0", "off")
    return bool(value)


def get_custom_scripts() -> list[dict]:
    """Operator-injected HTML/JS blocks rendered by ``base.html``.

    Reads ``instance.custom_scripts`` from instance.yaml — a list of
    dicts ``{name, enabled, placement, html}``. Each block lands in one
    of three template slots:

    - ``head_start`` — first thing in ``<head>``, before any CSS/JS
      (rare; GTM dataLayer init).
    - ``head_end`` — last thing in ``<head>`` (default; analytics +
      feedback widgets like Marker.io, Sentry, Hotjar).
    - ``body_end`` — just before ``</body>`` (vendors that explicitly
      ask for bottom placement).

    Trust boundary: admin-only. ``instance.yaml`` is written through
    ``/api/admin/server-config`` (gated by ``require_admin``) and the
    rendered HTML is interpolated with ``| safe``, exactly mirroring
    ``instance.logo_svg`` / ``instance.overview``.

    Normalization:
    - Drop entries whose ``enabled`` resolves to false via
      :func:`_custom_script_enabled` (handles quoted strings, 0/1, etc.
      — not just the Python ``False`` singleton).
    - Drop entries whose ``html`` strips to empty.
    - Default missing ``name`` to "" and missing ``placement`` to
      "head_end".
    - Drop entries whose ``placement`` isn't in the allowlist, with a
      logged warning naming the offending block — admin sees the
      mistake instead of the server crashing.

    No env-var override: the structure is a list of objects, which
    doesn't round-trip cleanly through env vars; deployment-time
    injection happens by writing the YAML from the deploy script.

    Returns ``[]`` when YAML omits the key — empty by default keeps the
    OSS vendor-neutral.
    """
    raw = get_value("instance", "custom_scripts", default=None)
    if not raw:
        return []
    if not isinstance(raw, list):
        logger.warning(
            "instance.custom_scripts must be a list, got %s — ignoring",
            type(raw).__name__,
        )
        return []
    out: list[dict] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            logger.warning(
                "instance.custom_scripts[%d] must be a dict, got %s — skipping",
                idx,
                type(entry).__name__,
            )
            continue
        if not _custom_script_enabled(entry.get("enabled")):
            continue
        html = (entry.get("html") or "").strip()
        if not html:
            continue
        placement = (entry.get("placement") or "head_end").strip()
        if placement not in _CUSTOM_SCRIPT_PLACEMENTS:
            logger.warning(
                "instance.custom_scripts[%d] (name=%r) has unknown placement %r — must be one of %s — skipping",
                idx,
                entry.get("name", ""),
                placement,
                ", ".join(_CUSTOM_SCRIPT_PLACEMENTS),
            )
            continue
        out.append(
            {
                "name": str(entry.get("name") or ""),
                "enabled": True,
                "placement": placement,
                "html": html,
            }
        )
    return out


_WORKSPACE_DIR_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def is_safe_workspace_dir_name(value: str) -> bool:
    """True for a single-segment folder name that the install guide's UNQUOTED commands can carry.

    The guide prints it inside ``mkdir -p ~/<name>``, ``cd ~/<name>`` and a ``yolo()`` function it tells the
    analyst to append to ``~/.zshrc`` (a PowerShell profile on Windows), and HTML escaping is not shell
    quoting. ASCII letters and digits, ``_``, ``.`` and ``-`` (the first is a letter or digit), and nothing
    else: a space splits the word, a parenthesis is enough for zsh to run code (``.(e:cmd:)`` is a glob
    qualifier), and the launcher word (``src.launcher_word``) keeps ASCII alphanumerics only, so a name
    without one would leave the guide with a blank command.
    """
    return _WORKSPACE_DIR_NAME_RE.fullmatch(value) is not None


def get_workspace_dir_name() -> str:
    """Filesystem-safe folder name for the analyst's local workspace
    (``~/<workspace_dir_name>``). Defaults to :func:`get_instance_brand`
    with every non-alphanumeric character stripped, so ``"Foundry AI"``
    becomes ``"FoundryAI"`` and ``"Agnes"`` stays ``"Agnes"``.

    An explicit override exists for operators who want a folder name that
    doesn't follow the strip-whitespace derivation.

    Resolution: ``AGNES_WORKSPACE_DIR_NAME`` env > ``instance.workspace_dir``
    YAML > derived from :func:`get_instance_brand`.
    """
    raw = os.environ.get("AGNES_WORKSPACE_DIR_NAME")
    if raw is None:
        raw = get_value("instance", "workspace_dir", default="")
    explicit = str(raw or "").strip()
    if explicit:
        if is_safe_workspace_dir_name(explicit):
            return explicit
        # It is pasted into a shell command by the install guide, so an unusable name is not honoured.
        _warn_once(
            "workspace_dir",
            f"instance.workspace_dir={explicit!r} is not a plain folder name; using the derived one",
        )
    import re

    derived = re.sub(r"[^A-Za-z0-9]", "", get_instance_brand())
    return derived or "Agnes"


def get_workspace_launcher_word() -> str:
    """The one word an analyst types to open their workspace.

    ``agnes init`` installs a launcher script under this name (see
    ``cli/lib/shortcut.py``), derived from the workspace folder name stripped
    to lowercase alphanumerics. The install guide has to name the same word,
    so both sides derive it the same way here rather than each approximating
    it — lowercasing the folder name alone is only equivalent while that name
    is already alphanumeric, which the brand-derived default is but an
    explicit ``AGNES_WORKSPACE_DIR_NAME`` override need not be.

    Not covered: the CLI appends an ``ai`` suffix when the word would shadow
    a shell built-in or a command the toolchain needs (``agnes``, ``claude``).
    That check reads the *client's* PATH, so the server cannot predict it.
    """
    from src.launcher_word import launcher_word

    return launcher_word(get_workspace_dir_name())


def get_infra_repo_url() -> str:
    """Optional URL of the infrastructure/provisioning repository for this
    instance (e.g. the Terraform repo that deployed the VM). Used by the
    built-in ``agnes-operator`` marketplace plugin to give the operator's
    Claude a concrete pointer to where they manage infra for this instance.

    Empty string by default — the OSS distribution ships vendor-neutral;
    an operator sets this so the operator plugin can name the real infra
    repo without hardcoding anything in shipped content.

    Resolution: ``AGNES_INFRA_REPO_URL`` env > ``instance.infra_repo_url``
    YAML > ``""`` (unset). Mirrors :func:`get_home_route` shape so Terraform
    overrides work.
    """
    raw = os.environ.get("AGNES_INFRA_REPO_URL")
    if raw is None:
        raw = get_value("instance", "infra_repo_url", default="")
    return (raw or "").strip()


def get_sync_interval() -> str:
    """Human-readable refresh cadence shown in the analyst welcome prompt."""
    return get_value("instance", "sync_interval", default="1 hour")


def get_allowed_domains() -> list:
    """Sign-in domain allowlist, lower-cased.

    Domains are case-insensitive (DNS), but the OAuth providers compare this
    list against an address claim with ``in`` — and Microsoft lower-cases the
    resolved claim before doing so. Folding here means ``allowed_domain:
    "Acme.com"`` doesn't refuse every Microsoft sign-in while leaving Google
    working; the callers fold the claim's domain to match.
    """
    domain = get_value("auth", "allowed_domain", default="")
    if domain:
        return [d.strip().lower() for d in domain.split(",") if d.strip()]
    return []


@dataclass(frozen=True)
class ChatAdminTrust:
    trusted_connectors: frozenset[str]
    mail_connectors: frozenset[str]
    trusted_email_domains: frozenset[str]
    trusted_web_prefixes: tuple[str, ...]


def _trust_list(value: Any, *, lower: bool = True) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple, set, frozenset)):
        return []
    items = [str(item).strip() for item in value if isinstance(item, str) and item.strip()]
    return [item.lower() for item in items] if lower else items


def chat_admin_trust() -> ChatAdminTrust:
    section = get_value("chat_admin_trust", default={})
    if not isinstance(section, dict):
        section = {}
    domains = section.get("trusted_email_domains")
    return ChatAdminTrust(
        trusted_connectors=frozenset(_trust_list(section.get("trusted_connectors"), lower=False)),
        mail_connectors=frozenset(_trust_list(section.get("mail_connectors"), lower=False)),
        trusted_email_domains=frozenset(_trust_list(domains) if domains is not None else get_allowed_domains()),
        trusted_web_prefixes=tuple(_trust_list(section.get("trusted_web_prefixes"), lower=False)),
    )


def get_theme() -> dict:
    return get_value("theme", default={})


# Operator `theme:` colour/style keys (see `config/instance.yaml.example`)
# → the CSS custom properties each one drives. Every key gets its legacy
# `--*` variable (the pre-redesign palette in `style-custom.css`); where a
# clean design-system equivalent exists, it also gets the matching `--ds-*`
# token, so a `theme:` override recolors the "paper"/"navy"/"dark" surfaces
# too, not just the legacy chrome. `radius` and `font_primary` have no
# single `--ds-*` counterpart (the design system splits radius into
# `--ds-radius-btn`/`--ds-radius-pill`, and the font stack is more than a
# swap-in-one-value change) so they stay legacy-only. `font_url` (a retired
# stylesheet URL nothing renders) isn't a CSS variable at all and is
# intentionally absent here.
#
# The design system's status vocabulary is named "warn"/"danger", not
# "warning"/"error" — same colours the operator keys describe, different
# token family names.
THEME_CSS_VAR_MAP: dict[str, tuple[str, ...]] = {
    "primary": ("--primary", "--ds-primary"),
    "primary_dark": ("--primary-dark", "--ds-primary-dark"),
    "primary_light": ("--primary-light", "--ds-primary-light"),
    "background": ("--background", "--ds-bg"),
    "surface": ("--surface", "--ds-surface"),
    "border": ("--border", "--ds-border"),
    "text_primary": ("--text-primary", "--ds-text-primary"),
    "text_secondary": ("--text-secondary", "--ds-text-secondary"),
    "success": ("--success", "--ds-accent-success-ink"),
    "warning": ("--warning", "--ds-accent-warn-ink"),
    "error": ("--error", "--ds-accent-danger-ink"),
    "font_primary": ("--font-primary",),
    "radius": ("--radius",),
}


# A denylist, not a CSS parser. It names what can END a declaration or open a new construct: `;` `{` `}`,
# the tag, at-rule and escape starters `<` `>` `@` `\`, comments, and the two functions people reach for
# to load or run something (`url(`, `expression(`). It ALSO names the three characters Jinja autoescape
# turns into entities (`'` `"` `&` become `&#39;` `&#34;` `&amp;`): `_theme.html` writes the value inside a
# <style> element, which does not decode entities, so the `;` of the entity ends the declaration and what
# follows it becomes a declaration of its own. A quoted font family therefore never worked; write
# `Inter, system-ui, sans-serif`. A value that stays inside the declaration (`image-set(...)`) is not this
# check's business, and an allowlist strict enough to stop it would refuse harmless values too
# (`calc(1px + 2px)`), where a false positive blocks every theme save.
_UNSAFE_CSS_VALUE_RE = re.compile(r"""[;{}<>@\\'"&]|/\*|\burl\s*\(|\bexpression\s*\(|javascript:""", re.IGNORECASE)


def clean_css_value(value: object) -> str | None:
    """``value`` as it may be written into a ``--x: <value>;`` declaration, or ``None`` when it cannot be.

    A trailing ``;`` (and the blanks around it) is dropped: it is a common copy-paste from a stylesheet, it
    rendered as an empty declaration and worked, so it stays working. Anything that could end the declaration
    early, or that autoescape would turn into an entity, makes the whole value unusable. A number is text.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return str(value)
    if not isinstance(value, str):
        return None
    text = value.strip().rstrip("; \t\r\n")
    return None if _UNSAFE_CSS_VALUE_RE.search(text) else text


def get_theme_css_overrides() -> dict[str, str]:
    """CSS custom-property overrides for ``_theme.html``.

    Two layers, in this order:

    1. The operator **brand file** (``app.branding.brand_css_overrides``) —
       contributes nothing unless ``AGNES_BRAND_FILE``/``instance.brand_file``
       points at a valid file, because the selector ``_theme.html`` renders
       under matches every ``data-theme`` palette.
    2. The operator ``theme:`` block — both the legacy ``--*`` family and, per
       :data:`THEME_CSS_VAR_MAP`, the matching ``--ds-*`` token. Applied last,
       so a hand-set ``theme.primary`` still wins over a brand.

    Returns ``{css_var_name: value}`` for every key actually set (never an
    empty value). Rendered by ``_theme.html`` into one inline `<style>` block
    whose selector is deliberately at least as specific as every
    `:root[data-theme="…"]` block in ``design-tokens.css`` — see that template
    for the selector rationale.
    """
    # Local import: app.branding imports this module at module level.
    from app.branding import brand_css_overrides

    overrides: dict[str, str] = dict(brand_css_overrides())
    theme = get_theme()
    if not isinstance(theme, dict):
        return overrides
    operator_fills: dict[str, str] = {}
    for key, value in theme.items():
        if not value or key == "font_url":
            continue
        css_vars = THEME_CSS_VAR_MAP.get(key, ())
        if not css_vars:
            continue
        cleaned = clean_css_value(value)
        if cleaned is None:
            # Already stored (before the write-time check existed) or set outside the editor. This runs on
            # every page render, so it is reported once per key.
            _warn_once(
                f"theme.{key}",
                f"theme.{key} ignored: it holds characters that could end its CSS declaration",
            )
            continue
        if not cleaned:
            continue
        for css_var in css_vars:
            overrides[css_var] = cleaned
        operator_fills[key] = cleaned
    if "primary" in operator_fills:
        # The label on the fill follows the operator's fill in every theme:
        # otherwise a dark theme's own label (dark, for its lightened green)
        # would land on a dark operator primary.
        primary, hover = operator_fills["primary"], operator_fills.get("primary_dark")
        ink = _primary_ink_for(primary)
        overrides["--ds-primary-ink"] = ink
        button_hover = _primary_button_hover_for(primary, ink, hover)
        if button_hover is not None:
            overrides["--ds-primary-hover"] = button_hover
    return overrides


# The two labels a primary fill can take: the light themes' white, and the
# dark themes' canvas colour (`--ds-primary-ink` in design-tokens.css's
# `:root[data-theme="dark"]` block).
_PRIMARY_INKS: Final = ("#ffffff", "#0c1224")


def _primary_ink_for(fill: str) -> str:
    """The label for an operator ``theme.primary``: white, the label every
    operator primary had before the dark themes set their own, unless white
    misses AA (4.5:1) on the fill and the dark label reads better. A fill that
    is not a plain hex colour (``rgb(...)``, a named colour) cannot be
    measured, so it keeps white."""
    from app.branding import contrast_ratio, hex_to_rgb_triplet

    white = _PRIMARY_INKS[0]
    try:
        rgb = hex_to_rgb_triplet(fill)
    except ValueError:
        return white
    if contrast_ratio(hex_to_rgb_triplet(white), rgb) >= 4.5:
        return white
    return max(_PRIMARY_INKS, key=lambda ink: contrast_ratio(hex_to_rgb_triplet(ink), rgb))


def _primary_button_hover_for(primary: str, ink: str, hover: str | None) -> str | None:
    """The primary button's hover fill (``--ds-primary-hover``), or ``None``
    to keep ``theme.primary_dark`` as the hover. The button keeps ``ink`` on
    hover, so an operator hover is kept only when ``ink`` reads on it (or it
    cannot be measured); without one, the theme's stock hover (its own green
    or blue) would sit under an operator's label, so the hover is always
    derived.

    The derived fill is the primary nudged away from the label (toward black
    under white, toward white under the dark label), which only raises the
    label's contrast. It is a button-only variable: ``--ds-primary-dark`` also
    colours links and text on light surfaces, so it stays as configured."""
    from app.branding import contrast_ratio, hex_to_rgb_triplet

    if hover is not None:
        try:
            if contrast_ratio(hex_to_rgb_triplet(ink), hex_to_rgb_triplet(hover)) >= 4.5:
                return None
        except ValueError:
            return None  # an unmeasurable hover is left as written
    away = "#000000" if ink == _PRIMARY_INKS[0] else "#ffffff"
    return f"color-mix(in srgb, {primary} 90%, {away})"


def get_look_next_accent() -> dict[str, str] | None:
    import colorsys

    from app.branding import hex_to_rgb_triplet, rgb_triplet_to_hex

    primary = get_theme_css_overrides().get("--ds-primary")
    if not primary:
        return None
    try:
        triplet = hex_to_rgb_triplet(str(primary))
    except ValueError:
        return None
    r, g, b = (int(c) / 255 for c in triplet.split())
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    if sat < 0.3 or not 0.2 <= light <= 0.75:
        return None
    turned = colorsys.hls_to_rgb((hue + 0.1) % 1.0, light, sat)
    secondary = rgb_triplet_to_hex(" ".join(str(round(c * 255)) for c in turned))
    return {"primary": rgb_triplet_to_hex(triplet), "secondary": secondary}


def get_auth_config() -> dict:
    return get_value("auth", default={})


# Defaults backfilled when the feature is enabled via the AGNES_DATA_APPS_ENABLED
# env override but instance.yaml carries no ``data_apps:`` block — mirror
# config/instance.yaml.example so downstream spec-builders (which read
# ``default_sleep_mode``/``default_mem_limit``/… by key) don't KeyError.
_DATA_APPS_ENV_DEFAULTS = {
    "runtime_image": "keboolapublic.azurecr.io/data-app-python-js:1.6.5_python-3.13_node-24",
    "subdomain_base": "",
    # Serve hosted apps on the main origin (same origin as `/api`)? Off by
    # default — see `app/api/data_apps.py::_CONFIG_DEFAULTS`. Resolution
    # (env > merged config > default) lives in the switch registry
    # (`app/switches.py`, entry `data_apps_allow_same_origin`) read by the
    # call site (`same_origin_serving_allowed`), so this backfill only
    # matters for an instance.yaml-configured value.
    "allow_same_origin": False,
    "default_idle_timeout_s": 1800,
    "default_sleep_mode": "recreate",
    "default_mem_limit": "1g",
    "default_cpus": 1.0,
    "max_apps_per_user": 3,
    "max_idle_timeout_s": 172800,
    "stop_paused_after_s": 14400,
    # Mirrors `app/api/data_apps.py::_CONFIG_DEFAULTS` — read-only rootfs off
    # by default (its tmpfs list is unverified against the shipped runtime
    # image), fork-bomb ceiling on.
    "container_read_only": False,
    "container_pids_limit": 512,
    # Mirrors `app/api/data_apps.py::_CONFIG_DEFAULTS` — deploy-time exposure
    # scan mode (#1946): `warn` (default) / `block` / `off`.
    "deploy_checks": "warn",
    # Mirrors `app/api/data_apps.py::_CONFIG_DEFAULTS` — seconds `POST .../deploy`
    # waits for the container's healthcheck (#2816); 0 = do not wait.
    "deploy_wait_seconds": 30,
    "query_cache_seconds": 60,
    # App-owned tables (data-apps write-back path, task C) — flat caps, plain
    # ints, mirrored in `app/api/data_apps.py::_CONFIG_DEFAULTS` and
    # `src.data_apps.tables_service.TableLimits`.
    "tables_max_tables_per_app": 20,
    "tables_max_columns_per_table": 200,
    "tables_max_rows_per_request": 1000,
    "tables_max_request_bytes": 5242880,
    "tables_max_bytes_per_app": 2147483648,
    "tables_inline_compact_threshold": 256,
    "tables_max_parts_per_table": 4096,
    "tables_compact_after_hours": 6,
    "tables_compact_max_bytes": 4294967296,
}


def get_data_apps_config() -> dict:
    """``data_apps:`` block — hosted user web apps feature (v96).

    ``get_value(..., default={})`` only substitutes the default when the
    key is absent — an explicit null block in instance.yaml (or a
    config-not-loaded-yet state some bootstrap/test paths hit) can still
    make this come back ``None``. Hardened to always return a dict: this
    accessor runs on every request via ``DataAppSubdomainMiddleware``
    (``app/data_apps_subdomain.py``) and ``session_cookie_domain()`` below
    (itself called from every login flow), so callers should never need
    their own ``(get_data_apps_config() or {})`` guard.

    ``AGNES_DATA_APPS_ENABLED`` env override (Terraform-friendly, mirrors
    :func:`get_home_route` / :func:`get_public_url`): the customer-instance
    module flips the feature on by setting this in ``.env`` — alongside the
    apps-runner token, ``DOCKER_GID`` and ``COMPOSE_PROFILES=apps`` — instead
    of editing the instance.yaml overlay on disk. When set, the env var wins
    over instance.yaml in BOTH directions per the canonical flag resolution
    (#1022, :func:`feature_enabled` / ``docs/feature-flags.md``) — a falsy
    value forces the feature off even when the yaml enables it, keeping this
    accessor consistent with the request gates that resolve the same var.
    Instances without the var are byte-for-byte unchanged. When enabled, the
    example-config defaults are backfilled for any key instance.yaml omits so
    the spec-builders have a complete block, and ``runtime_image`` can be
    further pinned with ``AGNES_DATA_APPS_RUNTIME_IMAGE``.

    ``subdomain_base`` has its own override, ``AGNES_DATA_APPS_SUBDOMAIN_BASE``,
    applied whenever the feature resolves enabled — by either source — because
    it drives :func:`session_cookie_domain`. While the feature resolves
    DISABLED the key is dropped entirely, from yaml as well as env: it widens
    the session cookie and switches on host-based routing, and neither reader
    checks ``enabled`` for itself. See the inline note at the bottom of the body.
    """
    cfg = dict(get_value("data_apps", default={}) or {})
    raw = os.environ.get("AGNES_DATA_APPS_ENABLED")
    if raw is not None:
        if coerce_flag_value(raw, default=False):
            cfg = {**_DATA_APPS_ENV_DEFAULTS, **cfg, "enabled": True}
            env_image = os.environ.get("AGNES_DATA_APPS_RUNTIME_IMAGE")
            if env_image:
                cfg["runtime_image"] = env_image
        else:
            cfg["enabled"] = False
    # ``subdomain_base`` is resolved LAST, and resolved here rather than at its
    # readers, because both of them read it unconditionally:
    # :func:`session_cookie_domain` on every login and
    # ``DataAppSubdomainMiddleware`` (``app/data_apps_subdomain.py``) on every
    # request. Neither re-checks ``enabled``, so this accessor is the single
    # place where "the feature is off" can be made to mean "there is no base".
    #
    # Off ⇒ no base, whatever the SOURCE of the base. Widening the session
    # cookie to the base's parent domain, and routing ``<slug>.<base>`` hosts,
    # are both things a deployment that is serving no apps must not be doing —
    # and the config that asks for them outlives the switch that turned the
    # feature on, in both directions: a stale ``.env`` line, or (the case an
    # earlier cut of this change missed — Devin Review on #1588) a
    # ``subdomain_base`` still sitting in instance.yaml under
    # ``AGNES_DATA_APPS_ENABLED=false``.
    if not cfg.get("enabled"):
        # ``pop``, not ``= ""``: an absent/null ``data_apps:`` block must keep
        # resolving to exactly ``{}`` (three tests pin that hardening).
        cfg.pop("subdomain_base", None)
        return cfg
    # ``AGNES_DATA_APPS_SUBDOMAIN_BASE`` — deliberately keyed on the RESOLVED
    # ``enabled`` above, not on the env-enable path the ``runtime_image`` pin
    # sits inside, so the value does not depend on WHETHER the operator
    # switched data apps on via env or yaml.
    # (TODO: ``AGNES_DATA_APPS_RUNTIME_IMAGE`` above still no-ops silently on a
    # yaml-enabled instance — same treatment, separate change.)
    #
    # An empty value wins too (env decides in both directions, per the #1022
    # convention) — it forces path-prefix mode even when instance.yaml names a
    # base.
    env_base = os.environ.get("AGNES_DATA_APPS_SUBDOMAIN_BASE")
    if env_base is not None:
        cfg["subdomain_base"] = env_base.strip()
    return cfg


DATA_APPS_FILES_BACKENDS: Final = ("s3", "gcs", "local")


def data_apps_files_object_store_settings() -> dict[str, str]:
    from app.utils import get_data_dir

    def _text(name: str) -> str:
        raw = get_value("data_apps", "object_store", name, default=None)
        return raw.strip() if isinstance(raw, str) else ""

    return {
        "backend": _text("backend").lower() or "s3",
        "bucket": _text("bucket"),
        "prefix": _text("prefix"),
        "endpoint_url": _text("endpoint_url"),
        "region": _text("region"),
        "root": _text("root") or str(get_data_dir() / "data-apps-files"),
    }


def data_apps_files_object_store_config() -> dict | None:
    settings = data_apps_files_object_store_settings()
    backend = settings["backend"]
    if backend == "local":
        return {"backend": backend, "root": settings["root"], "prefix": settings["prefix"]}
    if backend not in DATA_APPS_FILES_BACKENDS:
        return {"backend": backend, "prefix": settings["prefix"]}
    if not settings["bucket"]:
        return None
    return {
        "backend": backend,
        "bucket": settings["bucket"],
        "prefix": settings["prefix"],
        "endpoint_url": settings["endpoint_url"] or None,
        "region": settings["region"] or None,
    }


def session_cookie_domain() -> str | None:
    """``Domain`` attribute for the session cookie (``access_token``), or
    ``None`` for no ``Domain`` attribute at all — i.e. exactly today's
    pre-data-apps behavior (cookie scoped to the exact host that set it).

    Only set when ``data_apps.subdomain_base`` is configured (Task 8's
    ingress proxy — ``app/data_apps_subdomain.py``): a subdomain like
    ``<slug>.apps.example.com`` needs the cookie minted on the main host to
    also be sent on the data-app subdomain, which requires scoping it to
    the shared parent domain (``.example.com``) rather than the exact host.
    """
    base = (get_data_apps_config().get("subdomain_base") or "").strip()
    if not base or "." not in base:
        return None
    return "." + base.split(".", 1)[1]


def get_guardrails_config() -> dict:
    """Flea-market upload-guardrail config (see docs/STORE_GUARDRAILS.md).

    Returns the ``guardrails:`` block from instance.yaml, or an empty dict
    when not configured. Call site: ``src/store_guardrails/runner.py``.
    """
    return get_value("guardrails", default={})


def get_guardrails_review_model() -> str:
    """Resolved Anthropic model ID used for the LLM security review.

    Reads ``guardrails.review_model`` (one of ``haiku``, ``sonnet``,
    ``opus``, or a concrete ``claude-*`` model ID) and returns the
    concrete model ID. Defaults to Haiku — the cheapest tier — when the
    operator hasn't set the key. Override per-instance for higher-stakes
    review at proportionally higher cost.
    """
    from connectors.llm.factory import resolve_model_tier

    raw = get_value("guardrails", "review_model", default="haiku")
    return resolve_model_tier(raw)


GUARDRAILS_REVIEW_MAX_BYTES_BOUNDS = (256 * 1024, 64 * 1024, 1_968_000)


def get_guardrails_review_max_bytes() -> int:
    return _strict_bounded_int("guardrails", "review_max_bytes", GUARDRAILS_REVIEW_MAX_BYTES_BOUNDS)


def get_mcp_source_url_strict() -> bool:
    """Whether an MCP source's ``url`` must be https to a public address.

    Reads ``mcp.source_url_strict`` (env ``AGNES_MCP_SOURCE_URL_STRICT``).
    **Defaults to False**, which is not the same as unguarded: the baseline
    always refuses link-local / metadata / multicast / reserved addresses and
    cleartext http to a public one. What the default permits is an MCP source
    on an INTERNAL address — an organization's own tool server, a developer's
    localhost — because those are ordinary deployments, and a check that broke
    them would be traded away rather than adopted.

    Set True to hold a source's url to the same bar as its OAuth endpoints
    (https, public address). Right for instances that only ever talk to
    third-party MCP services; it makes an intranet source unconfigurable, so
    it is opt-in. See ``src/net/mcp_source_url.py``.
    """
    return feature_enabled("mcp", "source_url_strict", env_var="AGNES_MCP_SOURCE_URL_STRICT", default=False)


def get_connect_page_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("connect_page"))


def get_mcp_connector_ui_enabled() -> bool:
    """Whether setup is shown for MCP clients that reach the server from their
    vendor's cloud: the Claude connector (claude.ai, Claude desktop) and
    ChatGPT (agents with ``switch="mcp_connector_ui"`` in
    ``app/web/agent_registry.py``).

    On by default. An instance opts out with
    ``AGNES_MCP_CONNECTOR_UI_ENABLED=0`` (or ``mcp.connector_ui_enabled:
    false`` in instance.yaml) when it is reachable only on a private network
    (VPN, intranet hostname/address), which those clients can never reach.
    Setups that work in-network stay. See docs/DEPLOYMENT.md for the
    VPN/intranet-only posture this backs.

    Gates UI ONLY — never the MCP protocol itself. ``/api/mcp/http`` and
    ``/api/mcp/sse`` keep serving any client that can reach them regardless
    of this switch.

    Resolution: env var > ``mcp.connector_ui_enabled`` YAML > True —
    delegates to :func:`feature_enabled` (the canonical resolver, #1022);
    see :data:`FEATURE_FLAGS` for the registry entry backing the
    ``/admin/server-config`` inventory panel.
    """
    return feature_enabled("mcp", "connector_ui_enabled", env_var="AGNES_MCP_CONNECTOR_UI_ENABLED", default=True)


def get_metric_governance_enabled() -> bool:
    return feature_enabled("features", "metric_governance_enabled", default=False)


def get_company_decisions_enabled() -> bool:
    return feature_enabled("company_decisions", "enabled", default=False)


COMPANY_DECISIONS_BOUNDS: dict[str, tuple[int, int, int]] = {
    "request_file_per_minute": (6, 1, 120),
    "bundle_token_budget": (4000, 500, 50000),
}


def _strict_bounded_int(section: str, key: str, bounds: tuple[int, int, int]) -> int:
    default, lo, hi = bounds
    raw = get_value(section, key, default=default)
    if not isinstance(raw, int) or isinstance(raw, bool):
        return default
    return max(lo, min(hi, raw))


def _company_decisions_int(key: str) -> int:
    return _strict_bounded_int("company_decisions", key, COMPANY_DECISIONS_BOUNDS[key])


def get_company_decisions_request_file_per_minute() -> int:
    return _company_decisions_int("request_file_per_minute")


def get_company_decisions_bundle_token_budget() -> int:
    return _company_decisions_int("bundle_token_budget")


def get_memory_rules_budget() -> RulesBudget:
    section = get_value("memory", default=None)
    return RulesBudget.from_settings(section if isinstance(section, dict) else {})


def get_guardrails_blocked_quota_per_day() -> int:
    """Per-submitter cap on `blocked_llm` + `review_error` rows in the
    trailing 24h.

    Defaults to 50. Set to 0 in instance.yaml to disable the quota
    entirely (useful for trusted single-tenant deployments). Bounds
    the worst case where a bot loops on bundles that pass inline
    checks but trip the async LLM reviewer. Inline failures are
    hard-rejected upstream (no row created) and not counted here;
    HTTP-level rate limiting + the
    ``store.upload.security_blocked`` audit trail cover that path.
    """
    val = get_value("guardrails", "blocked_quota_per_day", default=50)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 50


def get_guardrails_dryrun_reviews_per_hour() -> int:
    val = get_value("guardrails", "dryrun_reviews_per_hour", default=30)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 30


def get_guardrails_blocked_bundle_ttl_days() -> int:
    """How many days to keep a blocked bundle's bytes on disk.

    Default 30. The submission row + sha256 + size always survive — only
    the bundle bytes get removed. ``bundle_purged_at`` is stamped so the
    detail UI renders *"Bundle purged on …"*. Set to 0 to disable the
    TTL purge entirely (bundles persist indefinitely until manual
    Delete).
    """
    val = get_value("guardrails", "blocked_bundle_ttl_days", default=30)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 30


def get_guardrails_stuck_review_grace_seconds() -> int:
    """How long a submission may stay at ``status='pending_llm'`` before
    the reaper flips it to ``review_error``.

    The BackgroundTasks worker normally writes a verdict within a few
    seconds. If the worker crashes between status flip and verdict
    write, the row would otherwise sit at pending_llm forever — admin
    queue surfaces it indefinitely; submitter never gets a verdict.

    Default 1800s (30 min). Set to 0 to disable the reaper entirely.
    """
    val = get_value("guardrails", "stuck_review_grace_seconds", default=1800)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 1800


def get_audit_retention_days() -> int:
    """How many days to keep ``audit_log`` rows before the daily
    ``audit-prune`` scheduler job deletes them.

    Reads ``audit.retention_days``. Default 365. Set to 0 to keep audit
    rows forever (disables the prune job's DELETE, mirroring
    ``blocked_bundle_ttl_days``'s "0 = retain indefinitely" convention).
    ``sync_history``, ``llm_usage`` and ``agent_scope_snapshots`` now have
    their own opt-in ``retention.*_days`` knobs (Track E3 Slice 1, default
    0 = off — see the ``get_*_retention_days`` functions below), and so do
    the transcript files of the session store
    (``retention.session_transcripts_days``) — see docs/observability.md.
    """
    val = get_value("audit", "retention_days", default=365)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 365


def get_sync_history_retention_days() -> int:
    """How many days to keep ``sync_history`` rows before the daily
    ``retention-prune`` scheduler job deletes them.

    Reads ``retention.sync_history_days``. Default 0 = keep forever (the
    prune is a no-op until an admin opts in). Never affects ``sync_state``
    — that table is current per-table state, not a trail, and has no
    retention window of its own.
    """
    val = get_value("retention", "sync_history_days", default=0)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def get_llm_usage_retention_days() -> int:
    """How many days to keep ``llm_usage`` rows before the daily
    ``retention-prune`` scheduler job deletes them.

    Reads ``retention.llm_usage_days``. Default 0 = keep forever (the
    prune is a no-op until an admin opts in).
    """
    val = get_value("retention", "llm_usage_days", default=0)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def get_chat_feedback_retention_days() -> int:
    """Days to keep ``chat_message_feedback`` rows.

    Reads ``retention.chat_feedback_days``. Default 0 = keep forever, the
    same posture every other trail's knob has; the rows carry a person's
    free-text comment, so an operator who wants a clock on them has one.
    """
    val = get_value("retention", "chat_feedback_days", default=0)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def get_session_transcripts_retention_days() -> int:
    val = get_value("retention", "session_transcripts_days", default=0)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def get_llm_calls_retention_days() -> int:
    """How many days to keep ``llm_calls`` rows (the LLM observability
    ledger, design 2026-09-08) before the daily ``retention-prune``
    scheduler job deletes them.

    Reads ``retention.llm_calls_days``. Default 0 = keep forever (the
    prune is a no-op until an admin opts in). Postgres-only table — on a
    DuckDB-backed instance the pruner resolves no repo and reports nothing
    pruned rather than raising.
    """
    val = get_value("retention", "llm_calls_days", default=0)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


WORKFLOW_RUNS_MIN_DAYS = 7


def get_workflow_runs_retention_days() -> int | None:
    val = get_value("retention", "workflow_runs_days", default=None)
    if val is None or val == "":
        return None
    try:
        days = int(val)
    except (TypeError, ValueError):
        return None
    return 0 if days <= 0 else max(days, WORKFLOW_RUNS_MIN_DAYS)


def get_artifact_visits_retention_days() -> int:
    """How many days to keep ``artifact_visits`` rows before the daily
    ``retention-prune`` scheduler job deletes them.

    Reads ``retention.artifact_visits_days``. Default **365**, the same as
    ``audit.retention_days``: a visit carries a label that may point at one
    person, so it does not stay forever by default. ``0`` keeps rows forever.
    Postgres-only table.
    """
    val = get_value("retention", "artifact_visits_days", default=365)
    try:
        return max(int(val), 0)
    except (TypeError, ValueError):
        return 365


ARTIFACT_RECENT_OPENS_DAYS_DEFAULT = 90
ARTIFACT_RECENT_OPENS_DAYS_MAX = 3650


_recent_opens_days_warned: set[str] = set()


def get_artifact_recent_opens_retention_days() -> int:
    val = get_value("retention", "artifact_recent_opens_days", default=ARTIFACT_RECENT_OPENS_DAYS_DEFAULT)
    days = val if isinstance(val, int) and not isinstance(val, bool) else None
    if days is None or days < 1:
        marker = repr(val)
        if marker not in _recent_opens_days_warned:
            _recent_opens_days_warned.add(marker)
            logger.warning(
                "retention.artifact_recent_opens_days must be a whole number from 1 to %d; using %d",
                ARTIFACT_RECENT_OPENS_DAYS_MAX,
                ARTIFACT_RECENT_OPENS_DAYS_DEFAULT,
            )
        return ARTIFACT_RECENT_OPENS_DAYS_DEFAULT
    return min(days, ARTIFACT_RECENT_OPENS_DAYS_MAX)


def get_web_journey_retention_days() -> int:
    """How many days to keep ``web_journey_samples`` rows (client-measured
    web-chat journey timings, #2951 phase 1) before the daily
    ``retention-prune`` scheduler job deletes them.

    Reads ``retention.web_journeys_days``. Default **90** — unlike the
    opt-in-only knobs above, these rows carry no content and no user id (a
    duration, a journey label, a long-task/layout-shift figure), so keeping
    a bounded default window rather than forever is the safer default
    without needing an admin to opt in first. Postgres-only table — on a
    DuckDB-backed instance the pruner resolves no repo and reports nothing
    pruned rather than raising.
    """
    val = get_value("retention", "web_journeys_days", default=90)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 90


def get_jobs_retention_days() -> int:
    val = get_value("retention", "jobs_days", default=30)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 30


def get_extraction_runs_retention_days() -> int:
    val = get_value("retention", "extraction_runs_days", default=90)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 90


def get_collections_search_max_chunks() -> int:
    """Server-side cap on how many chunks ``GET /api/collections/search`` (and
    the ``/api/knowledge/search`` chunk leg) may rank per request (#2151).

    Reads ``collections.search_max_chunks``. Default **25000** — the point
    ``scripts/bench_retrieval.py`` measured at ~371 MB peak RSS per query
    (with production-sized, 3200-char chunks it is a conservative upper
    bound, not a floor: the bench used 4x-smaller synthetic chunks), which
    leaves comfortable headroom under the API container's default 4 GiB
    ``mem_limit`` (``docker-compose.yml``) even with a few concurrent
    searches in flight. The next bench point (240k chunks, ~1.8 GB) is close
    to half that budget for a SINGLE query and is exactly the blowup this
    cap exists to prevent.

    A corpus at or under the cap is unaffected (no prefilter, identical
    results to before). Over it, the repository applies a SQL-side lexical
    prefilter + ``LIMIT`` instead of fetching every row — see
    ``src.ingest.retrieval.search_with_meta``. Unlike the retention knobs
    above, ``0`` has no special "unlimited" meaning here (an unbounded cap is
    the exact risk this knob exists to bound), so a non-positive configured
    value clamps to ``1`` rather than being honored, and a non-numeric value
    falls back to the default.
    """
    val = get_value("collections", "search_max_chunks", default=25000)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 25000


def get_agent_scope_snapshots_retention_days() -> int:
    """How many days to keep ``agent_scope_snapshots`` rows before the
    daily ``retention-prune`` scheduler job deletes them.

    Reads ``retention.agent_scope_snapshots_days``. Default 0 = keep
    forever (the prune is a no-op until an admin opts in). Never affects
    the live ``agents`` table — snapshots are forensic audit trail, not
    agent state.
    """
    val = get_value("retention", "agent_scope_snapshots_days", default=0)
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def get_usage_events_retention_days() -> int:
    """How many days to keep ``usage_events`` rows before ``POST
    /api/admin/telemetry/prune`` (``agnes admin telemetry prune``) deletes them.

    ``USAGE_EVENTS_RETENTION_DAYS`` env var wins when set (back-compat with
    the original Phase C.4 knob, still the documented CLI-facing name);
    otherwise reads ``retention.usage_events_days`` from ``instance.yaml``.
    Default 0 = keep forever (the prune stays a no-op). Daily rollup tables
    are never touched — only the raw event ledger.
    """
    raw = os.environ.get("USAGE_EVENTS_RETENTION_DAYS")
    if raw is None or raw == "":
        raw = get_value("retention", "usage_events_days", default=0)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def get_usage_export_statement_timeout_ms() -> int:
    raw = get_value("telemetry", "export_statement_timeout_s", default=300)
    try:
        return max(0, int(raw)) * 1000
    except (TypeError, ValueError):
        return 300_000


def get_guardrails_min_description_chars() -> int:
    """Minimum character floor for skill / agent / plugin descriptions.

    Reads ``guardrails.min_description_chars`` (default 60). Set the
    floor low (e.g. 30) to relax the inline content check; set high
    (e.g. 120) to push submitters closer to the Claude-skill-ecosystem
    norm of 150–220 chars per description.
    """
    val = get_value("guardrails", "min_description_chars", default=60)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 60


def get_guardrails_min_command_description_chars() -> int:
    """Minimum character floor for slash-command descriptions.

    Reads ``guardrails.min_command_description_chars`` (default 25).
    Commands are typically one-verb actions — kept tighter than skills.
    """
    val = get_value("guardrails", "min_command_description_chars", default=25)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 25


def get_guardrails_min_distinct_words() -> int:
    """Minimum distinct-word count for any description string.

    Reads ``guardrails.min_distinct_words`` (default 5). Defends against
    "padding hits the char count but says nothing" cases like
    `"description description description description"`.
    """
    val = get_value("guardrails", "min_distinct_words", default=5)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 5


def get_guardrails_min_body_chars() -> int:
    """Minimum body-content floor for skill / agent files.

    Reads ``guardrails.min_body_chars`` (default 200). Body = the
    markdown after the YAML frontmatter. 200 chars is a "one paragraph"
    floor that catches stubs; real skill bodies run 500–2000 chars.
    """
    val = get_value("guardrails", "min_body_chars", default=200)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 200


def get_guardrails_enabled() -> bool:
    """Operator's stated intent for the guardrail pipeline.

    Reads ``guardrails.enabled`` from instance.yaml. Defaults to True.
    Operators can explicitly disable by setting ``guardrails.enabled:
    false`` — useful for local development against the UI without
    burning Anthropic tokens. ``AGNES_GUARDRAILS_ENABLED`` env var wins
    over both (new, additive — #1022 canonicalization; delegates to
    :func:`feature_enabled`, see :data:`FEATURE_FLAGS`).

    Note: this returns intent ONLY. Whether the LLM provider has
    working credentials is a separate concern — see
    :func:`get_guardrails_llm_provider_ready`. The two are kept apart
    so callers can implement fail-CLOSED behavior: hold submissions at
    ``pending_llm`` (instead of silently auto-approving) when intent is
    True but credentials are missing.
    """
    return feature_enabled("guardrails", "enabled", env_var="AGNES_GUARDRAILS_ENABLED", default=True)


def get_store_verification_enabled() -> bool:
    """Whether the org-verification axis is offered on this instance.

    Reads ``store.verification_enabled``. **Defaults to False.**

    Off by default for upgrade parity: an existing instance must not grow a
    verification workflow (author-facing "Request verification" buttons,
    admin "Verify" / "Request changes" strips on item detail) out of a routine
    upgrade nobody opted into — with no reviewer appointed, every request
    would rot at "pending" and the negative marker would print on every card
    while saying nothing. Instances that adopt the trust vocabulary set this
    to True together with ``library.show_unverified_trust``, which makes all
    three levels (Organization / Verified / Community) positive statements
    and gives the admin action a reason to exist.

    When False the verify endpoints 400 and the author-facing "Request
    verification" button disappears.
    """
    return bool(get_value("store", "verification_enabled", default=False))


def get_guardrails_llm_provider_ready() -> bool:
    """Whether the LLM provider has credentials present in the
    environment (or the instance is configured for Vertex, which needs no
    static key — Google ADC signs its calls).

    Independent from :func:`get_guardrails_enabled` (operator intent).
    A False return here when intent is True is a misconfiguration —
    the caller should hold submissions at ``pending_llm`` and surface
    a loud boot-time warning rather than silently auto-approving.
    """
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return True
    if os.environ.get("LLM_API_KEY", "").strip():
        return True
    try:
        from connectors.llm.factory import vertex_config_or_none

        if vertex_config_or_none():
            return True
    except Exception:  # noqa: BLE001 — readiness probe; a broken import means "not ready"
        pass
    return False


def get_lint_max_body_chars() -> int:
    """Maximum body character length for skill linter (SL002 bloat rule).

    Reads ``guardrails.lint_max_body_chars`` (default 8000). Skills whose
    body length exceeds this threshold trigger a linter warning. Set lower
    (e.g. 5000) to tighten the "keep it lean" guideline; set higher to
    relax the constraint.
    """
    val = get_value("guardrails", "lint_max_body_chars", default=8000)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 8000


def get_lint_duplicate_top_n() -> int:
    """Top N candidate skills the duplicate stage shortlists (feeds SL010's
    LLM confirmation and the SL012 degraded fallback).

    Reads ``guardrails.lint_duplicate_top_n`` (default 5). When linting a
    new skill, the linter compares its description against the top N most
    recent skills in the marketplace to flag possible near-duplicates.
    Increase to broaden the search scope at the cost of more comparisons.
    """
    val = get_value("guardrails", "lint_duplicate_top_n", default=5)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 5


def get_lint_audit_min_interval_hours() -> int:
    """Minimum interval in hours between full-corpus lint audits (the
    ``/api/admin/store/lint-audit`` self-guard; not tied to any single rule).

    Reads ``guardrails.lint_audit_min_interval_hours`` (default 144 = 6 days).
    When a skill is updated, the linter may trigger a fresh audit. This
    threshold prevents audit fatigue by not re-auditing the same skill more
    frequently than this interval.
    """
    val = get_value("guardrails", "lint_audit_min_interval_hours", default=144)
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 144


# --- Distribution (signed-URL bucket mirror, three-plane wave 2-H) ------

_DISTRIBUTION_SIGNED_URL_MODES = ("auto", "on", "off")
_DEFAULT_DISTRIBUTION_OBJECT_STORE_PREFIX = "agnes/distribution"


def distribution_signed_urls_mode() -> str:
    """Signed-URL distribution mode: ``"auto"`` (default) | ``"on"`` | ``"off"``.

    Resolution: ``AGNES_DISTRIBUTION_SIGNED_URLS`` env (Terraform-friendly,
    overrides everything) > ``distribution.signed_urls`` in instance.yaml >
    default ``"auto"``. Mirrors :func:`get_slack_transport` /
    :func:`src.analytics_backend.resolve_analytics_backend_name`'s
    env-overrides-yaml shape.

    ``auto`` means "on when an object store is configured, off otherwise"
    (decided by :func:`src.object_store.object_store`, not here — this
    function only resolves the mode token). ``off`` is an explicit escape
    hatch that forces the app-served download path even with a store
    configured. An unrecognized token falls back to ``"auto"`` (logged) —
    a typo should degrade to the safe default, not crash sync/manifest
    building.
    """
    raw = os.environ.get("AGNES_DISTRIBUTION_SIGNED_URLS") or get_value("distribution", "signed_urls", default="auto")
    value = (raw or "auto").strip().lower()
    if value not in _DISTRIBUTION_SIGNED_URL_MODES:
        logger.warning(
            "invalid distribution.signed_urls mode %r (AGNES_DISTRIBUTION_SIGNED_URLS env var / "
            "instance.yaml::distribution.signed_urls) — falling back to 'auto'",
            value,
        )
        return "auto"
    return value


def distribution_object_store_config() -> dict | None:
    """Resolved object-store connection config, or ``None`` when no bucket
    is configured (the store is simply not set up for this instance).

    Reads ``distribution.object_store.{endpoint_url,bucket,prefix,region,
    access_key_env,secret_key_env}`` from instance.yaml, with
    ``AGNES_DISTRIBUTION_OBJECT_STORE_*`` env vars winning per-field
    (same env-overrides-yaml shape as everything else in this module).

    Credentials are never stored directly in instance.yaml or read
    straight from an ``AGNES_DISTRIBUTION_OBJECT_STORE_ACCESS_KEY`` /
    ``..._SECRET_KEY`` env var — ``access_key_env`` / ``secret_key_env``
    (or their env-var overrides) name *other* environment variables that
    hold the actual credential, resolved via a plain ``os.environ.get``
    lookup. This mirrors the ``token_env`` indirection used throughout the
    codebase (see ``src/connection_resolver.py``, ``src/marketplace.py``)
    so secrets never round-trip through the instance.yaml editor.

    ``prefix`` defaults to ``"agnes/distribution"`` when unset.
    """
    endpoint_url = os.environ.get("AGNES_DISTRIBUTION_OBJECT_STORE_ENDPOINT_URL") or get_value(
        "distribution", "object_store", "endpoint_url", default=None
    )
    bucket = os.environ.get("AGNES_DISTRIBUTION_OBJECT_STORE_BUCKET") or get_value(
        "distribution", "object_store", "bucket", default=None
    )
    prefix = os.environ.get("AGNES_DISTRIBUTION_OBJECT_STORE_PREFIX") or get_value(
        "distribution", "object_store", "prefix", default=_DEFAULT_DISTRIBUTION_OBJECT_STORE_PREFIX
    )
    region = os.environ.get("AGNES_DISTRIBUTION_OBJECT_STORE_REGION") or get_value(
        "distribution", "object_store", "region", default=None
    )
    access_key_env = os.environ.get("AGNES_DISTRIBUTION_OBJECT_STORE_ACCESS_KEY_ENV") or get_value(
        "distribution", "object_store", "access_key_env", default=None
    )
    secret_key_env = os.environ.get("AGNES_DISTRIBUTION_OBJECT_STORE_SECRET_KEY_ENV") or get_value(
        "distribution", "object_store", "secret_key_env", default=None
    )

    bucket = (bucket or "").strip()
    if not bucket:
        return None

    access_key = os.environ.get(access_key_env) if access_key_env else None
    secret_key = os.environ.get(secret_key_env) if secret_key_env else None

    return {
        "bucket": bucket,
        "endpoint_url": (endpoint_url or "").strip() or None,
        "prefix": (prefix or "").strip() or _DEFAULT_DISTRIBUTION_OBJECT_STORE_PREFIX,
        "region": (region or "").strip() or None,
        "access_key": access_key,
        "secret_key": secret_key,
    }


# --- Artifacts (spec docs/superpowers/specs/2026-09-15-publications- --
# --- design.md, §16-17) ---------------------------------------------------

_DEFAULT_ARTIFACTS_OBJECT_STORE_PREFIX = "agnes/artifacts"

_ARTIFACTS_LIMIT_DEFAULTS: dict[str, int] = {
    "max_html_bytes": 31457280,
    "max_versions_per_day": 200,
    "max_comments_per_hour": 100,
    "form_response_max_bytes": 32768,
    "max_live_versions": 9999,
    "max_concurrent_streams": 32,
    "max_exports_per_hour": 20,
    "diff_max_bytes": 2097152,
    "max_working_copies_per_user": 100,
    "max_working_copy_bytes": 31457280,
    "max_transfer_bytes": 536870912,
    "max_transfer_manifest_bytes": 134217728,
    "max_link_rewrite_bytes": 2097152,
    "max_concurrent_imports": 4,
    "max_pages_per_new_document": 30,
    "max_links_per_revision": 500,
    "max_asset_bytes": 209715200,
    "max_asset_bytes_per_artifact": 5368709120,
    "max_assets_per_artifact": 5000,
    "max_comment_image_bytes": 10485760,
    "max_concurrent_asset_uploads": 8,
    "asset_delete_grace_days": 7,
    "draft_retention_days": 30,
    "response_receipt_retention_days": 90,
    "max_sections_per_revision": 2000,
    "max_media_conversions_per_call": 200,
    "max_concurrent_media_conversions": 2,
    "max_composed_part_bytes": 5242880,
    "max_composed_total_bytes": 31457280,
    "max_sheet_cells": 100000,
    "max_sheet_tabs": 50,
    "max_sheet_import_bytes": 10485760,
    "max_sheet_unpacked_bytes": 52428800,
    "max_sheet_workbook_bytes": 8388608,
    "max_sheet_diff_bytes": 262144,
    "sheet_calc_seconds": 5,
    "sheet_calc_memory_mb": 512,
    "sheet_calc_concurrency": 2,
    # Live data (wave 2, spec §2.4). `max_rows_per_query` is the instance
    # default a query's own `max_rows` is clamped to; the hard ceiling no
    # setting can raise lives in `src/artifacts/queries.py`.
    "max_rows_per_query": 5000,
    "publish_row_check_s": 20,
    "max_parameters_per_query": 20,
    "query_timeout_s": 60,
    "max_result_bytes": 5242880,
    "max_refreshes_per_day": 500,
    "max_filtered_runs_per_hour": 60,
    "max_filtered_runs_per_identity_per_hour": 300,
    "max_filtered_cache_bytes_per_artifact": 33554432,
    "max_viewer_cache_bytes_per_reader": 33554432,
    "viewer_results_per_query": 5,
    "viewer_result_retention_s": 259200,
    "viewer_query_concurrency_per_reader": 4,
    "viewer_query_concurrency_total": 8,
    "max_fetches_per_artifact": 10,
    "max_fetch_pages": 10,
    "max_fetch_rows": 10000,
    "max_fetch_bytes": 5242880,
    "max_fetch_run_bytes": 20971520,
    "max_fetch_calls_per_day": 20000,
    "max_fetch_page_concurrency": 4,
    # Floor under the author-set cadence: a document that could refresh every
    # second would turn every reader's tab into a query generator.
    "min_refresh_interval_s": 60,
    "default_refresh_interval_s": 3600,
    # Readership + change webhooks (wave 2 Task 5, spec §3).
    "max_webhooks_per_artifact": 5,
    "max_reads_listed": 200,
    # Readers' watch channels (src/artifacts/watches.py): one user's reusable
    # delivery targets. Watches themselves are uncapped beyond one per
    # (artifact, channel) — the channel's digest window bounds the cost.
    "max_watch_channels_per_user": 20,
    # "Send test" to a URL that is not a webhook yet (an arbitrary URL, so
    # capped per caller per hour).
    "max_webhook_tests_per_hour": 20,
}

_ARTIFACTS_DS_LIMIT_DEFAULTS: dict = {
    "max_bundle_bytes": 2097152,
    "max_per_owner": 20,
    "max_versions": 50,
    "max_versions_per_day": 20,
    "max_tokens": 5000,
    "max_token_depth": 16,
    "max_alias_depth": 32,
    "max_components": 100,
    "max_component_bytes": 65536,
    "max_guidance_bytes": 262144,
    "max_palette": 12,
    "max_description_chars": 500,
}


def _artifacts_section(*path: str, default=None):
    """``artifacts.<path>`` from instance.yaml."""
    return get_value("artifacts", *path, default=default)


def _artifacts_env(name: str) -> str | None:
    """``AGNES_ARTIFACTS_<name>`` from the environment."""
    return os.environ.get(f"AGNES_ARTIFACTS_{name}")


ARTIFACTS_EXTERNAL_ACCESS_ENV = "AGNES_ARTIFACTS_EXTERNAL_ACCESS"


def artifacts_external_access_pin() -> str | None:
    value = _artifacts_env("EXTERNAL_ACCESS")
    return value if value in ("allow", "deny") else None


def _positive_int(value: Any, default: int) -> int:
    """``value`` as an int >= 1, else ``default`` (a typo never becomes 0)."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 1 else default


def _positive_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if 0 < number < float("inf") else default


def artifacts_config() -> dict:
    """``artifacts:`` block — the Artifacts feature (spec 2026-09-15).

    ``enabled`` is the switch ``artifacts``; ``host`` is the dedicated
    reader hostname (REQUIRED when enabled, see ``validate_artifacts``).
    """
    raw = dict(_artifacts_section(default={}) or {})
    _summaries_raw = raw.get("summaries") if isinstance(raw.get("summaries"), dict) else {}
    _code_review_raw = raw.get("code_review") if isinstance(raw.get("code_review"), dict) else {}
    _status_bars_raw = raw.get("status_bars") if isinstance(raw.get("status_bars"), dict) else {}
    _editor_assistant_raw = raw.get("editor_assistant") if isinstance(raw.get("editor_assistant"), dict) else {}
    _expiry_warning_days_raw = _status_bars_raw.get("expiry_warning_days")
    try:
        _expiry_warning_days = int(_expiry_warning_days_raw)
        if _expiry_warning_days < 0:
            _expiry_warning_days = 14
    except (TypeError, ValueError):
        _expiry_warning_days = 14
    _draft_mode = _status_bars_raw.get("draft")
    if _draft_mode not in ("badge", "full"):
        _draft_mode = "badge"
    # Expiry-reminder settings (migration 0168, spec §1 Settings): the
    # instance-wide default lead time and whether it is enforced on every
    # artifact. Read by `ArtifactsService.effective_reminder_days` per call,
    # not cached, so an admin save applies to the next request.
    _expiry_reminders_raw = raw.get("expiry_reminders") if isinstance(raw.get("expiry_reminders"), dict) else {}
    try:
        _expiry_reminders_default_days = int(_expiry_reminders_raw.get("default_days"))
        if not (1 <= _expiry_reminders_default_days <= 365):
            _expiry_reminders_default_days = 14
    except (TypeError, ValueError):
        _expiry_reminders_default_days = 14
    try:
        _access_end_reminder_hours = int(raw.get("access_end_reminder_hours"))
        if not (0 <= _access_end_reminder_hours <= 8760):
            _access_end_reminder_hours = 72
    except (TypeError, ValueError):
        _access_end_reminder_hours = 72
    _telemetry_raw = raw.get("usage_telemetry") if isinstance(raw.get("usage_telemetry"), dict) else {}
    _telemetry_endpoint = str(_telemetry_raw.get("endpoint") or "").strip()
    _telemetry_scope = _telemetry_raw.get("scope")
    if _telemetry_scope not in ("all", "live", "static"):
        _telemetry_scope = "all"
    cfg = {
        "enabled": bool(raw.get("enabled", False)),
        "host": str(raw.get("host") or "").strip().lower().rstrip("."),
        "external_access": str(raw.get("external_access") or "allow"),
        "default_visibility": str(raw.get("default_visibility") or "instance"),
        "reader_menu_default": bool(raw.get("reader_menu_default", True)),
        "upload_grace_seconds": int(raw.get("upload_grace_seconds") or 900),
        # Wave 3: ask the server-side LLM for a summary + keywords when a
        # version is published without an author summary. Off by default —
        # it sends the document's text to the instance's `ai:` provider.
        "summaries_llm_enabled": coerce_flag_value(
            (raw.get("summaries") or {}).get("llm_enabled") if isinstance(raw.get("summaries"), dict) else None,
            default=False,
        ),
        # "Generate with AI" in the summary editor (on demand, independent
        # of the switch above): per-user calls per minute and the whole-call
        # model budget in seconds.
        "summaries_suggest_per_minute": _positive_int(_summaries_raw.get("suggest_per_minute"), 10),
        "summaries_suggest_timeout_seconds": _positive_int(_summaries_raw.get("suggest_timeout_seconds"), 60),
        # The security review a version needs before `viewer`-mode data
        # reaches its script (src/artifacts/code_review.py). ON by default:
        # switched off (or with no server-side model), viewer data waits for
        # an admin to approve each version. The deterministic scan runs
        # either way. `model` overrides the `ai:` block's model for this job
        # only; the timeout is the whole review's budget (all chunks).
        "editor_assistant_model": str(_editor_assistant_raw.get("model") or "").strip() or None,
        "editor_assistant_daily_limit_usd": _positive_float(_editor_assistant_raw.get("daily_limit_usd"), 2.0),
        "code_review_enabled": coerce_flag_value(_code_review_raw.get("enabled"), default=True),
        "code_review_model": str(_code_review_raw.get("model") or "").strip() or None,
        "code_review_timeout_seconds": _positive_int(_code_review_raw.get("timeout_seconds"), 120),
        "code_review_max_input_chars": _positive_int(_code_review_raw.get("max_input_chars"), 200_000),
        "code_review_chunk_chars": _positive_int(_code_review_raw.get("chunk_chars"), 60_000),
        # An Editor's re-runs of a failed check (each is one model call):
        # at most `rerun_limit` per version per `rerun_window_seconds`, and
        # none within `error_cooldown_seconds` of the failure. Admins exempt.
        "code_review_rerun_limit": _positive_int(_code_review_raw.get("rerun_limit"), 3),
        "code_review_rerun_window_seconds": _positive_int(_code_review_raw.get("rerun_window_seconds"), 86_400),
        "code_review_error_cooldown_seconds": _positive_int(_code_review_raw.get("error_cooldown_seconds"), 600),
        # Reader-host status bars (design 2026-09-25 §2): how many calendar
        # days (UTC) before `expires_at` the muted "Expires on {date}" bar
        # starts showing (0 disables the warning, the Expired bar still
        # shows), and whether a draft artifact's bar renders as a small
        # persistent badge (default) or the always-expanded full bar.
        "status_bars_expiry_warning_days": _expiry_warning_days,
        "status_bars_draft_mode": _draft_mode,
        # Expiry-reminder settings (migration 0168, spec §1 Settings):
        # instance-wide default lead time (1-365 days) and whether it
        # overrides every artifact's own `expiry_reminder_days`. Read per
        # call by `ArtifactsService.effective_reminder_days`.
        "expiry_reminders_default_days": _expiry_reminders_default_days,
        "expiry_reminders_enforce": coerce_flag_value(_expiry_reminders_raw.get("enforce"), default=False),
        "access_end_reminder_hours": _access_end_reminder_hours,
        # Workspace usage telemetry (OTLP/HTTP logs, design
        # 2026-09-26 §2). The auth headers are a vault secret
        # (``artifacts/usage_telemetry_headers``), never here. Read per
        # send (``src/artifacts/usage_telemetry.py``), so a save applies to
        # the next send without a restart.
        "usage_telemetry": {
            "enabled": coerce_flag_value(_telemetry_raw.get("enabled"), default=False),
            "endpoint": _telemetry_endpoint,
            "scope": _telemetry_scope,
            "include_identity": coerce_flag_value(_telemetry_raw.get("include_identity"), default=False),
            "events": coerce_flag_value(_telemetry_raw.get("events"), default=True),
        },
    }
    env_code_review = _artifacts_env("CODE_REVIEW_ENABLED")
    if env_code_review is not None:
        cfg["code_review_enabled"] = coerce_flag_value(env_code_review, default=True)
    env_summaries = _artifacts_env("SUMMARIES_LLM_ENABLED")
    if env_summaries is not None:
        cfg["summaries_llm_enabled"] = coerce_flag_value(env_summaries, default=False)
    env_enabled = _artifacts_env("ENABLED")
    if env_enabled is not None:
        cfg["enabled"] = coerce_flag_value(env_enabled, default=False)
    env_host = _artifacts_env("HOST")
    if env_host is not None:
        cfg["host"] = env_host.strip().lower().rstrip(".")
    env_ext = artifacts_external_access_pin()
    if env_ext is not None:
        cfg["external_access"] = env_ext
    if cfg["external_access"] not in ("allow", "deny"):
        cfg["external_access"] = "allow"
    if cfg["default_visibility"] not in ("instance", "public"):
        cfg["default_visibility"] = "instance"
    if cfg["external_access"] == "deny":
        cfg["default_visibility"] = "instance"
    return cfg


def artifacts_origin(host: str | None = None) -> str:
    from urllib.parse import urlsplit

    name = str((artifacts_config().get("host") if host is None else host) or "").strip().lower().rstrip(".")
    if not name:
        return ""
    if name != "localhost" and not name.endswith(".localhost"):
        return f"https://{name}"
    try:
        parts = urlsplit(get_public_url())
        port = parts.port
    except ValueError:
        return f"https://{name}"
    if (parts.hostname or "").lower().rstrip(".") == name:
        return f"https://{name}"
    scheme = parts.scheme if parts.scheme in ("http", "https") else "https"
    return f"{scheme}://{name}" + (f":{port}" if port else "")


def artifacts_mcp_fetch_tools() -> frozenset[str]:
    raw = get_value("artifacts", "mcp_fetch_tools", default=None)
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(item.strip() for item in raw if isinstance(item, str) and item.strip())


def artifact_chat_enabled() -> bool:
    """Whether "Ask Agnes" in artifacts is on for this instance —
    ``artifacts.chat.enabled`` (spec 2026-09-27 §5.2), default off.

    Read on EVERY call, straight from :func:`get_value`: the key is editable
    in ``/admin/server-config`` and gates every per-artifact chat setting
    write (and, later, the companion session itself), so a save must reach
    the next call without a restart. Deliberately not a key of
    :func:`artifacts_config` — that dict is rebuilt per call too, but this is
    the one function every gate reads, and a stray non-object ``chat`` value
    in the yaml reads as off rather than raising into a request.
    """
    return coerce_flag_value(get_value("artifacts", "chat", "enabled", default=False), default=False)


ARTIFACT_CHAT_SELECTION_IMAGES_MAX = 3
ARTIFACT_CHAT_SELECTION_IMAGES_DEFAULT = 3


def artifact_chat_selection_images() -> int:
    raw = get_value("artifacts", "chat", "selection_images", default=ARTIFACT_CHAT_SELECTION_IMAGES_DEFAULT)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return ARTIFACT_CHAT_SELECTION_IMAGES_DEFAULT
    return max(1, min(ARTIFACT_CHAT_SELECTION_IMAGES_MAX, raw))


ARTIFACT_DOWNLOAD_MODES = ("redirect", "stream")


def effective_download_mode(store: Any = None) -> str:
    if not getattr(store, "can_presign", True):
        return "stream"
    raw = get_value("artifacts", "download_mode", default="redirect")
    return raw if raw in ARTIFACT_DOWNLOAD_MODES else "redirect"


def artifacts_object_store_config() -> dict | None:
    def _v(name: str, default=None):
        return _artifacts_env(f"OBJECT_STORE_{name.upper()}") or _artifacts_section(
            "object_store", name, default=default
        )

    backend = artifacts_object_store_backend()
    prefix = (
        _v("prefix", _DEFAULT_ARTIFACTS_OBJECT_STORE_PREFIX) or ""
    ).strip() or _DEFAULT_ARTIFACTS_OBJECT_STORE_PREFIX
    if backend == "local":
        return {"backend": backend, "root": artifacts_local_store_root(), "prefix": prefix}
    bucket = (_v("bucket") or "").strip()
    if not bucket:
        return None
    return {
        "backend": backend,
        "bucket": bucket,
        "endpoint_url": (_v("endpoint_url") or "").strip() or None,
        "prefix": prefix,
        "region": (_v("region") or "").strip() or None,
    }


def artifacts_object_store_backend() -> str:
    return str(_artifacts_section("object_store", "backend", default="s3") or "").strip().lower() or "s3"


def artifacts_local_store_root() -> str:
    from app.utils import get_data_dir

    configured = str(_artifacts_section("object_store", "root", default="") or "").strip()
    return configured or str(get_data_dir() / "artifacts-store")


ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME: Final = "artifacts/object_store_access_key"
ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME: Final = "artifacts/object_store_secret_key"


@dataclass(frozen=True)
class ArtifactsStoreCredentials:
    source: str
    access_key: str | None = field(default=None, repr=False)
    secret_key: str | None = field(default=None, repr=False)


ARTIFACTS_STORE_CREDENTIALS_CACHE_TTL_S: Final = 5.0


class ArtifactsStoreVaultUnreadable(RuntimeError):
    pass


_artifacts_store_vault_cache_lock = threading.Lock()
_artifacts_store_vault_cache: tuple[str, float, tuple[str | None, str | None] | None] | None = None


def _artifacts_store_vault_read() -> tuple[str | None, str | None] | None:
    from src.repositories import system_secrets_repo

    names = (ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME, ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME)
    rows = system_secrets_repo().get_many(names)
    unreadable = [name for name in names if name in rows and rows[name] is None]
    for name in unreadable:
        logger.warning("artifacts object-store credentials: vault row %s exists but cannot be decrypted", name)
    if unreadable:
        return None
    return (rows.get(names[0]) or None, rows.get(names[1]) or None)


def _artifacts_store_vault_pair() -> tuple[str | None, str | None]:
    global _artifacts_store_vault_cache
    from app.utils import get_data_dir

    scope = str(get_data_dir())
    cached = _artifacts_store_vault_cache
    if (
        cached is not None
        and cached[0] == scope
        and time.monotonic() - cached[1] < ARTIFACTS_STORE_CREDENTIALS_CACHE_TTL_S
    ):
        value = cached[2]
    else:
        value = _artifacts_store_vault_read()
        with _artifacts_store_vault_cache_lock:
            _artifacts_store_vault_cache = (scope, time.monotonic(), value)
    if value is None:
        raise ArtifactsStoreVaultUnreadable("an artifacts object-store vault row cannot be decrypted")
    return value


def reset_artifacts_object_store_credentials_cache() -> None:
    global _artifacts_store_vault_cache
    with _artifacts_store_vault_cache_lock:
        _artifacts_store_vault_cache = None


def _artifacts_store_legacy_env_pair() -> tuple[str | None, str | None]:
    access_key_env = _artifacts_env("OBJECT_STORE_ACCESS_KEY_ENV") or _artifacts_section(
        "object_store", "access_key_env"
    )
    secret_key_env = _artifacts_env("OBJECT_STORE_SECRET_KEY_ENV") or _artifacts_section(
        "object_store", "secret_key_env"
    )
    return (
        (os.environ.get(access_key_env) if access_key_env else None) or None,
        (os.environ.get(secret_key_env) if secret_key_env else None) or None,
    )


def artifacts_object_store_credentials() -> ArtifactsStoreCredentials:
    try:
        vault_access, vault_secret = _artifacts_store_vault_pair()
    except ArtifactsStoreVaultUnreadable:
        return ArtifactsStoreCredentials("invalid")
    except Exception:
        logger.warning("artifacts object-store credentials: the vault is unreadable", exc_info=True)
        return ArtifactsStoreCredentials("invalid")
    if vault_access and vault_secret:
        return ArtifactsStoreCredentials("vault", vault_access, vault_secret)
    if vault_access or vault_secret:
        return ArtifactsStoreCredentials("invalid")
    env_access, env_secret = _artifacts_store_legacy_env_pair()
    if env_access and env_secret:
        return ArtifactsStoreCredentials("legacy_env", env_access, env_secret)
    return ArtifactsStoreCredentials("default_chain")


_ARTIFACTS_STORE_KEYLESS_SOURCES: Final = {"gcs": "adc", "local": "none"}


def artifacts_object_store_credential_source() -> str:
    from src.artifacts.store import ArtifactsStoreUnavailable, resolve_store

    reset_artifacts_object_store_credentials_cache()
    try:
        snapshot, _ = resolve_store()
    except ArtifactsStoreUnavailable:
        backend = artifacts_object_store_backend()
    else:
        return snapshot.credentials.source
    if backend == "s3":
        return artifacts_object_store_credentials().source
    return _ARTIFACTS_STORE_KEYLESS_SOURCES.get(backend, "not_configured")


def _set_or_default(raw: dict, key: str, default: Any) -> Any:
    value = raw.get(key)
    return default if value is None else value


ARTIFACTS_PUBLISH_ROW_CHECK_RANGE: tuple[int, int] = (1, 20)


def _publish_row_check_s(value: Any) -> int:
    default = int(_ARTIFACTS_LIMIT_DEFAULTS["publish_row_check_s"])
    low, high = ARTIFACTS_PUBLISH_ROW_CHECK_RANGE
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return default
    return value


def artifacts_limits() -> dict:
    raw = dict(_artifacts_section("limits", default={}) or {})
    out: dict = {
        k: int(_set_or_default(raw, k, d)) for k, d in _ARTIFACTS_LIMIT_DEFAULTS.items() if k != "publish_row_check_s"
    }
    out["publish_row_check_s"] = _publish_row_check_s(raw.get("publish_row_check_s"))
    ds_raw = dict(_artifacts_section("design_systems", default={}) or {})
    out["design_systems"] = {k: int(_set_or_default(ds_raw, k, d)) for k, d in _ARTIFACTS_DS_LIMIT_DEFAULTS.items()}
    return out


#: The four per-feature SharePoint switches that `sharepoint.enabled` replaced.
#: Each entry is ``(env_var, yaml_path)``. Kept as data rather than four
#: hand-written checks so a fifth retirement is one tuple, not another branch.
_RETIRED_SHAREPOINT_FLAGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("AGNES_EXTRACTION_ENABLED", ("extraction", "enabled")),
    ("AGNES_EXTRACTION_WEBHOOK_ENABLED", ("extraction_webhook", "enabled")),
    ("AGNES_ACL_MIRRORING_ENABLED", ("acl_mirroring", "enabled")),
    ("AGNES_ACL_ZONES_ENABLED", ("acl_sync", "zones_enabled")),
)


def warn_retired_sharepoint_flags() -> list[str]:
    """Warn once per retired SharePoint switch that is still set.

    The four flags below were replaced by the single ``sharepoint.enabled``
    (``AGNES_SHAREPOINT_ENABLED``). Nothing reads them any more — which is
    the hazard: an instance that runs extraction, the webhook receiver or
    ACL mirroring today has one of them set and NOT the new one, so the
    upgrade turns the whole connector off with nothing in the log saying
    why. Extraction stops, the receiver 404s, ACL mirroring stops, and the
    only clue is data quietly going stale.

    Warning is all this does: it deliberately does NOT infer the new switch
    from an old one. A flag that turns a data-ingesting, ACL-mirroring
    connector back on is an operator's decision, and guessing it from a
    retired key would be the same silent behaviour in the opposite
    direction. Same shape as :func:`get_ui_layout`'s retired-value warning.

    Returns the env-var names warned about, so a caller (and the test) can
    assert on the result instead of scraping the log.
    """
    warned: list[str] = []
    new_switch_set = (
        bool(os.environ.get("AGNES_SHAREPOINT_ENABLED")) or get_value("sharepoint", "enabled", default=None) is not None
    )
    for env_var, path in _RETIRED_SHAREPOINT_FLAGS:
        if os.environ.get(env_var) is None and get_value(*path, default=None) is None:
            continue
        warned.append(env_var)
        tail = (
            "`sharepoint.enabled` is set, so the connector's state comes from there."
            if new_switch_set
            else "SET `sharepoint.enabled: true` (or AGNES_SHAREPOINT_ENABLED=1) OR THE "
            "WHOLE SHAREPOINT CONNECTOR IS OFF — extraction, the Graph change-notification "
            "receiver and source-ACL mirroring all stop."
        )
        _warn_once(
            f"retired_sharepoint_flag:{env_var}",
            f"{'.'.join(path)} ({env_var}) is retired and no longer read; "
            f"it was replaced by the single sharepoint.enabled switch. {tail}",
        )
    return warned


def warn_retired_bigquery_enforcement_mode() -> bool:
    if get_value("data_source", "bigquery", "enforcement_mode", default=None) is None:
        return False
    _warn_once(
        "retired_bigquery_enforcement_mode",
        "data_source.bigquery.enforcement_mode is set in instance.yaml but is no longer read; BigQuery "
        "enforcement is set on each BigQuery source connection and per table. Set it there and remove this key.",
    )
    return True


_REJECTED_EXPORT_ENDPOINTS: set[str] = set()


def _conversation_export_endpoint_is_acceptable(endpoint: str) -> bool:
    """The push sink posts customer conversations plus the headers from
    ``headers_secret_env`` to ``endpoint`` — an outbound request to an
    operator-chosen URL with a secret attached, which is exactly the shape
    a server-side request forgery abuses. The URL is therefore held to a
    narrow shape before it is ever used: ``https://`` to a named host, or
    plain ``http://`` only to the loopback host (a local relay), never a
    URL carrying credentials in its netloc, never another scheme. Anything
    else disables the sink (the same "off" a blank endpoint means) with one
    warning per distinct value, so a typo is loud instead of a leak.
    """
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(endpoint)
        hostname = (parts.hostname or "").lower()
    except ValueError:
        parts = None
        hostname = ""
    ok = (
        parts is not None
        and bool(hostname)
        and parts.username is None
        and parts.password is None
        and (parts.scheme == "https" or (parts.scheme == "http" and hostname in ("localhost", "127.0.0.1", "::1")))
    )
    if not ok and endpoint not in _REJECTED_EXPORT_ENDPOINTS:
        _REJECTED_EXPORT_ENDPOINTS.add(endpoint)
        logging.getLogger(__name__).warning(
            "observability.conversation_export.endpoint is not an https URL to a named host "
            "(or http to localhost) without credentials; the push sink stays off"
        )
    return ok


def get_conversation_export_config() -> dict | None:
    """Resolved ``observability.conversation_export`` block (design
    2026-09-08 §3.12, Task 11) — the settings the scheduler's
    ``conversation-export`` tick and the worker job kind of the same name
    (``app/worker/kinds_conversation_export.py``) both read, or ``None``
    when the feature is off.

    Reads ``observability.conversation_export.{endpoint,headers_secret_env,
    interval_minutes,surfaces}`` from instance.yaml. ``endpoint`` blank/unset
    means the push sink is off; that single ``None`` return is what both the
    scheduler (whether to enqueue the job at all) and the worker job's own
    no-op guard (a stray manual enqueue via ``POST /api/jobs``) key off, so
    there is exactly one place that decides "is push export configured".
    Unlike most knobs in this module there is no env-var override for
    ``endpoint`` — an outbound export destination is exactly the kind of
    decision this module keeps out of the environment (see
    ``docs/CONFIGURATION.md``).

    ``headers_secret_env`` names an environment variable holding
    ``OTEL_EXPORTER_OTLP_HEADERS``-shaped ``k1=v1,k2=v2`` header pairs
    (``src.observability.otel.parse_otlp_headers``) — never the header
    value itself, mirroring the ``token_env``/``access_key_env`` indirection
    :func:`distribution_object_store_config` above already uses, so a
    credential never round-trips through the instance.yaml editor.

    ``interval_minutes`` defaults to ``60``; a non-positive or unparsable
    value falls back to that default rather than producing a runaway
    "every 0m" schedule. ``surfaces`` is an optional allowlist (empty tuple
    = every surface) the worker job pushes into the underlying
    ``list_completed_between`` query itself (``surface = ANY(...)``), not a
    client-side filter on the returned records — an excluded surface is
    never fetched at all.
    """
    endpoint = str(get_value("observability", "conversation_export", "endpoint", default="") or "").strip()
    if not endpoint:
        return None
    if not _conversation_export_endpoint_is_acceptable(endpoint):
        return None

    raw_headers_env = get_value("observability", "conversation_export", "headers_secret_env", default=None)
    headers_secret_env = str(raw_headers_env).strip() or None if raw_headers_env else None

    raw_interval = get_value("observability", "conversation_export", "interval_minutes", default=60)
    try:
        interval_minutes = int(raw_interval)
        if interval_minutes <= 0:
            raise ValueError("interval_minutes must be positive")
    except (TypeError, ValueError):
        interval_minutes = 60

    raw_surfaces = get_value("observability", "conversation_export", "surfaces", default=None)
    surfaces: tuple[str, ...] = ()
    if isinstance(raw_surfaces, (list, tuple)):
        surfaces = tuple(str(s).strip() for s in raw_surfaces if str(s).strip())

    return {
        "endpoint": endpoint,
        "headers_secret_env": headers_secret_env,
        "interval_minutes": interval_minutes,
        "surfaces": surfaces,
    }


def clamped_int(raw: object, *, default: int, lo: int, hi: int) -> int:
    """Coerce ``raw`` to an ``int`` clamped to ``[lo, hi]``, or ``default``
    when it can't be parsed as one. Shared by :func:`get_session_analysis_config`
    for its two bounded-int knobs, mirroring the inline try/except idiom
    :func:`get_conversation_export_config` uses for ``interval_minutes``
    above, plus clamping instead of a bare positivity check.
    """
    try:
        value = int(raw)  # type: ignore[call-overload]
    except (TypeError, ValueError, OverflowError):
        # OverflowError is not hypothetical: YAML parses `.inf` / `-.inf` as
        # real floats, `int(float("inf"))` raises it, and without it here the
        # exception escapes the resolver — a 500 on every page that reads the
        # config and a crash in the worker, for one malformed knob that is
        # supposed to fall back to its default like any other.
        return default
    return max(lo, min(hi, value))


#: Corpora the facet pipeline knows how to read.
_SESSION_ANALYSIS_CORPORA = ("chat", "analyst")

#: Defaults and clamp bounds for the numeric `session_analysis` knobs, named
#: once so the server-config panel cannot document a default the resolver
#: below does not actually apply. `_flag_default`'s docstring records what
#: hand-copying one costs: `chat.approvals_enabled` shipped documented as
#: off-by-default while the registry and the runtime had it on.
SESSION_ANALYSIS_BOUNDS: dict[str, tuple[int, int, int]] = {
    # key: (default, lo, hi)
    "max_conversations_per_run": (500, 1, 10000),
    # Ceiling is one week, not one day: "sweep less often than daily" is a
    # reasonable thing to want from a feature where every tick spends LLM
    # money, and 1440 made it unsayable. It stops at a week because the
    # `max_conversations_per_run` cap means a slower cadence can leave a
    # busy instance with a backlog it never drains.
    "interval_minutes": (60, 5, 10080),
    "max_concurrent": (8, 1, 32),
    "quiet_minutes": (5, 5, 1440),
}


def _resolve_session_analysis_interval() -> int:
    """Minutes between sweeps, clamped to the block's bounds.

    Two spellings, one resolved int. ``interval`` is a duration an operator
    writes ("1 day", "1 week", "12h"); ``interval_minutes`` is the original
    int key, kept working because every instance already running carries it.
    ``interval`` wins when both are set — it is the one someone added on
    purpose.

    An unparsable ``interval`` falls through to ``interval_minutes`` rather
    than to the default, so a typo in the new key cannot throw away a valid
    value in the old one. Nothing here raises: this is read on a scheduler
    tick, and a typo should degrade the cadence, not take the tick down.
    """
    default, lo, hi = SESSION_ANALYSIS_BOUNDS["interval_minutes"]
    raw = get_value("session_analysis", "interval", default=None)
    # Emptiness is a string question, and only strings are asked it: `str()`
    # on a large enough int raises the same 4300-digit ValueError as `int()`
    # on a long enough string, so stringifying an arbitrary YAML scalar just
    # to test it for blankness would raise before the parser was reached.
    if raw is not None and (not isinstance(raw, str) or raw.strip()):
        parsed = parse_duration_minutes(raw)
        if parsed is not None:
            return max(lo, min(hi, parsed))
        logger.warning(
            "session_analysis.interval=%r is not a duration I can read "
            "(try '1 day', '12h', '90m') — falling back to interval_minutes",
            raw,
        )
    return clamped_int(
        get_value("session_analysis", "interval_minutes", default=default), default=default, lo=lo, hi=hi
    )


def get_session_analysis_config() -> dict | None:
    """Resolved ``session_analysis`` block, or ``None`` when the feature is off.

    Returns ``None`` rather than a dict carrying ``enabled: False`` so every
    caller guards with a single ``if cfg is None: return`` — same shape as
    :func:`get_conversation_export_config` directly above.

    A malformed value is clamped or defaulted, never raised: this is read on
    a scheduler tick, and a typo in ``instance.yaml`` should degrade the
    feature, not take the tick down with it.
    """
    from app.switches import switch_value

    if not switch_value("session_analysis"):
        return None

    model = str(get_value("session_analysis", "model", default="") or "").strip()

    raw_corpora = get_value("session_analysis", "corpora", default=None)
    if isinstance(raw_corpora, (list, tuple)) and raw_corpora:
        corpora = tuple(c for c in raw_corpora if c in _SESSION_ANALYSIS_CORPORA)
    else:
        corpora = ()
    if not corpora:
        # Empty, absent or fully-invalid = every corpus.
        corpora = _SESSION_ANALYSIS_CORPORA

    def _bounded(key: str) -> int:
        default, lo, hi = SESSION_ANALYSIS_BOUNDS[key]
        return clamped_int(get_value("session_analysis", key, default=default), default=default, lo=lo, hi=hi)

    max_per_run = _bounded("max_conversations_per_run")
    interval_minutes = _resolve_session_analysis_interval()
    max_concurrent = _bounded("max_concurrent")

    return {
        "model": model,
        "corpora": corpora,
        "interval_minutes": interval_minutes,
        "max_conversations_per_run": max_per_run,
        "max_concurrent": max_concurrent,
    }


_SENSITIVITY_LEGACY_ACTIONS = {"restricted": SENSITIVITY_RESTRICT, "not_saved": SENSITIVITY_ERASE}
_SENSITIVITY_DEFAULTS = SensitivityConfig()
SESSION_SENSITIVITY_INT_BOUNDS: dict[tuple[str, ...], tuple[int, int, int]] = {
    ("http", "retries"): (_SENSITIVITY_DEFAULTS.http_retries, 0, 10),
    ("erase_hold_days",): (_SENSITIVITY_DEFAULTS.erase_hold_days, 1, 3650),
    ("triggers", "seal_chars"): (_SENSITIVITY_DEFAULTS.seal_chars, 1000, 200_000),
    ("triggers", "tail_after_minutes"): (_SENSITIVITY_DEFAULTS.tail_after_minutes, 1, 10_080),
    ("triggers", "quiet_minutes"): (_SENSITIVITY_DEFAULTS.quiet_minutes, 1, 10_080),
    ("triggers", "min_tail_chars"): (_SENSITIVITY_DEFAULTS.min_tail_chars, 0, 200_000),
    ("error_after_attempts",): (_SENSITIVITY_DEFAULTS.error_after_attempts, 1, 1000),
    ("concurrency",): (_SENSITIVITY_DEFAULTS.concurrency, 1, 64),
    ("redecide", "max_per_run"): (_SENSITIVITY_DEFAULTS.redecide_max_per_run, 0, 100_000_000),
    ("redecide", "pause_ms"): (_SENSITIVITY_DEFAULTS.redecide_pause_ms, 0, 60_000),
    ("builtin", "questions_version"): (_SENSITIVITY_DEFAULTS.builtin_questions_version, 1, 1_000_000),
}
SESSION_SENSITIVITY_FLOAT_BOUNDS: dict[tuple[str, ...], tuple[float, float, float]] = {
    ("http", "timeout_s"): (_SENSITIVITY_DEFAULTS.http_timeout_s, 1.0, 600.0),
}
SESSION_SENSITIVITY_THRESHOLD_BOUNDS = (0.0, 100.0)


def _sensitivity_int(*keys: str) -> int:
    default, lo, hi = SESSION_SENSITIVITY_INT_BOUNDS[keys]
    return clamped_int(
        get_value("session_analysis", "sensitivity", *keys, default=default), default=default, lo=lo, hi=hi
    )


def _sensitivity_action(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    action = _SENSITIVITY_LEGACY_ACTIONS.get(raw.strip(), raw.strip())
    return action if action in SENSITIVITY_ACTIONS else None


def _sensitivity_actions() -> dict[str, str]:
    actions: dict[str, str] = dict(SENSITIVITY_DEFAULT_ACTIONS)
    legacy = get_value("session_analysis", "sensitivity", "categories", default=None)
    if isinstance(legacy, dict):
        for name, entry in legacy.items():
            action = _sensitivity_action(entry.get("action")) if isinstance(entry, dict) else None
            if isinstance(name, str) and name.strip() and action:
                actions[name.strip()] = action
    raw = get_value("session_analysis", "sensitivity", "actions", default=None)
    if isinstance(raw, dict):
        for name, value in raw.items():
            action = _sensitivity_action(value)
            if isinstance(name, str) and name.strip() and action:
                actions[name.strip()] = action
    return actions


def _sensitivity_builtin_categories() -> dict[str, BuiltinCategory]:
    categories: dict[str, BuiltinCategory] = dict(SENSITIVITY_DEFAULT_CATEGORIES)
    raw = get_value("session_analysis", "sensitivity", "builtin", "categories", default=None)
    if not isinstance(raw, dict):
        return categories
    lo, hi = SESSION_SENSITIVITY_THRESHOLD_BOUNDS
    for name, entry in raw.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(entry, dict):
            continue
        key = name.strip()
        base = categories.get(key)
        question = entry.get("question")
        question = question.strip() if isinstance(question, str) and question.strip() else None
        if question is None and base is None:
            continue
        aggregate = entry.get("aggregate")
        categories[key] = BuiltinCategory(
            question=question or (base.question if base else ""),
            threshold=_clamped_float(entry.get("threshold"), default=base.threshold if base else 50.0, lo=lo, hi=hi),
            aggregate=aggregate if aggregate in SENSITIVITY_AGGREGATES else (base.aggregate if base else "max"),
        )
    return categories


def get_session_sensitivity_config() -> SensitivityConfig | None:
    """Resolved ``session_analysis.sensitivity`` block, or ``None`` when rating is off.

    Off means the switch is off or session analysis itself is. A malformed
    value keeps its shipped default, because a bad edit must not switch the
    gate off. The retired ``categories.<name>.action`` and
    ``not_saved_hold_days`` keys are still read where ``actions`` and
    ``erase_hold_days`` are unset.
    """
    from app.switches import switch_value

    if get_session_analysis_config() is None or not switch_value("session_sensitivity"):
        return None
    provider = str(get_value("session_analysis", "sensitivity", "provider", default="") or "").strip().lower()
    url = str(get_value("session_analysis", "sensitivity", "http", "url", default="") or "").strip()
    timeout_default, timeout_lo, timeout_hi = SESSION_SENSITIVITY_FLOAT_BOUNDS[("http", "timeout_s")]
    return SensitivityConfig(
        provider="http" if provider == "http" else "builtin",
        http_url=url or None,
        http_timeout_s=_clamped_float(
            get_value("session_analysis", "sensitivity", "http", "timeout_s", default=timeout_default),
            default=timeout_default,
            lo=timeout_lo,
            hi=timeout_hi,
        ),
        http_retries=_sensitivity_int("http", "retries"),
        http_gzip=bool(switch_value("session_sensitivity_http_gzip")),
        actions=_sensitivity_actions(),
        erase_hold_days=get_session_sensitivity_hold_days(),
        owner_reads_restricted=coerce_flag_value(
            get_value(
                "session_analysis",
                "sensitivity",
                "owner_reads_restricted",
                default=_SENSITIVITY_DEFAULTS.owner_reads_restricted,
            ),
            _SENSITIVITY_DEFAULTS.owner_reads_restricted,
        ),
        seal_chars=_sensitivity_int("triggers", "seal_chars"),
        tail_after_minutes=_sensitivity_int("triggers", "tail_after_minutes"),
        quiet_minutes=_sensitivity_int("triggers", "quiet_minutes"),
        min_tail_chars=_sensitivity_int("triggers", "min_tail_chars"),
        error_after_attempts=_sensitivity_int("error_after_attempts"),
        concurrency=_sensitivity_int("concurrency"),
        redecide_max_per_run=_sensitivity_int("redecide", "max_per_run"),
        redecide_pause_ms=_sensitivity_int("redecide", "pause_ms"),
        builtin_categories=_sensitivity_builtin_categories(),
        builtin_questions_version=_sensitivity_int("builtin", "questions_version"),
        builtin_scorer=("decision_model" if switch_value("session_sensitivity_scorer") == "decision_model" else "llm"),
    )


def get_session_sensitivity_hold_days() -> int:
    default, lo, hi = SESSION_SENSITIVITY_INT_BOUNDS[("erase_hold_days",)]
    raw = get_value("session_analysis", "sensitivity", "erase_hold_days", default=None)
    if raw is None:
        raw = get_value("session_analysis", "sensitivity", "not_saved_hold_days", default=default)
    return clamped_int(raw, default=default, lo=lo, hi=hi)


APPROVAL_POLICIES = ("review", "auto")
MEMORY_MIN_DISTINCT_USERS_BOUNDS = (2, 1, 50)
MEMORY_CHECK_BUDGET_BOUNDS = (5.0, 0.0, 1000.0)
MEMORY_CHECK_RUNS_BOUNDS = (3, 1, 10)
MEMORY_CHECK_MARGIN_BOUNDS = (0.5, 0.1, 1.0)
MEMORY_CHECK_PARALLEL_BOUNDS = (4, 1, 16)
MEMORY_RECHECK_INTERVAL_BOUNDS = (14, 0, 365)
MEMORY_STALE_AFTER_BOUNDS = (90, 0, 3650)
MEMORY_KEEP_QUOTED_MIN_CHARS_BOUNDS = (20, 1, 500)
MEMORY_FAST_PATH_CATCH_TARGET_BOUNDS = (0.9, 0.5, 0.99)
MEMORY_AUTO_AUDIENCE_HINTS = ("org-wide", "team")
MEMORY_AUTO_AUDIENCE_HINTS_DEFAULT = ("org-wide",)


def _clamped_float(raw: object, *, default: float, lo: float, hi: float) -> float:
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default
    if math.isnan(value) or math.isinf(value):
        return default
    return min(max(value, lo), hi)


BRAIN_SCORE_BUDGET_BOUNDS = (15.0, 0.0, 1000.0)
BRAIN_SCORE_PARALLEL_BOUNDS = (8, 1, 25)
BRAIN_SCORE_TIMEOUT_BOUNDS = (600, 60, 3600)
BRAIN_SCORE_WEIGHT_DEFAULTS: dict[str, float] = {"trusted": 1.0, "sourced": 0.75, "improvised": 0.5, "wrong": 0.0}


@dataclass(frozen=True)
class BrainScoreSettings:
    weights: dict[str, float]
    default_budget_usd: float
    parallel_attempts: int
    attempt_timeout_s: int


def get_brain_score_settings() -> BrainScoreSettings:
    raw_weights = get_value("brain_score", "weights", default=None)
    source = raw_weights if isinstance(raw_weights, dict) else {}
    weights = {
        key: _clamped_float(source.get(key, default), default=default, lo=0.0, hi=1.0)
        for key, default in BRAIN_SCORE_WEIGHT_DEFAULTS.items()
    }
    budget, budget_lo, budget_hi = BRAIN_SCORE_BUDGET_BOUNDS
    parallel, parallel_lo, parallel_hi = BRAIN_SCORE_PARALLEL_BOUNDS
    timeout, timeout_lo, timeout_hi = BRAIN_SCORE_TIMEOUT_BOUNDS
    return BrainScoreSettings(
        weights=weights,
        default_budget_usd=_clamped_float(
            get_value("brain_score", "default_budget_usd", default=budget), default=budget, lo=budget_lo, hi=budget_hi
        ),
        parallel_attempts=clamped_int(
            get_value("brain_score", "parallel_attempts", default=parallel),
            default=parallel,
            lo=parallel_lo,
            hi=parallel_hi,
        ),
        attempt_timeout_s=clamped_int(
            get_value("brain_score", "attempt_timeout_s", default=timeout),
            default=timeout,
            lo=timeout_lo,
            hi=timeout_hi,
        ),
    )


DECISION_MODEL_TIMEOUT_BOUNDS = (30.0, 1.0, 300.0)


def get_decision_model_config() -> DecisionModelSettings | None:
    url = str(get_value("decision_model", "url", default="") or "").strip()
    model = str(get_value("decision_model", "model", default="") or "").strip()
    if not url or not model:
        return None
    default, lo, hi = DECISION_MODEL_TIMEOUT_BOUNDS
    return DecisionModelSettings(
        url=url,
        model=model,
        timeout_s=_clamped_float(
            get_value("decision_model", "timeout_s", default=default), default=default, lo=lo, hi=hi
        ),
    )


def memory_fast_path_catch_target() -> float:
    default, lo, hi = MEMORY_FAST_PATH_CATCH_TARGET_BOUNDS
    return _clamped_float(
        get_value("corporate_memory_v2", "fast_path_catch_target", default=default), default=default, lo=lo, hi=hi
    )


def session_analysis_quiet_minutes() -> int:
    default, lo, hi = SESSION_ANALYSIS_BOUNDS["quiet_minutes"]
    return clamped_int(get_value("session_analysis", "quiet_minutes", default=default), default=default, lo=lo, hi=hi)


def _memory_check_config() -> dict:
    budget, budget_lo, budget_hi = MEMORY_CHECK_BUDGET_BOUNDS
    runs, runs_lo, runs_hi = MEMORY_CHECK_RUNS_BOUNDS
    margin, margin_lo, margin_hi = MEMORY_CHECK_MARGIN_BOUNDS
    parallel, parallel_lo, parallel_hi = MEMORY_CHECK_PARALLEL_BOUNDS
    return {
        "check_daily_budget_usd": _clamped_float(
            get_value("corporate_memory_v2", "check_daily_budget_usd", default=budget),
            default=budget,
            lo=budget_lo,
            hi=budget_hi,
        ),
        "check_runs_per_arm": clamped_int(
            get_value("corporate_memory_v2", "check_runs_per_arm", default=runs), default=runs, lo=runs_lo, hi=runs_hi
        ),
        "check_margin": _clamped_float(
            get_value("corporate_memory_v2", "check_margin", default=margin),
            default=margin,
            lo=margin_lo,
            hi=margin_hi,
        ),
        "check_parallel_attempts": clamped_int(
            get_value("corporate_memory_v2", "check_parallel_attempts", default=parallel),
            default=parallel,
            lo=parallel_lo,
            hi=parallel_hi,
        ),
    }


def _memory_recheck_config() -> dict:
    out: dict[str, int] = {}
    for key, (default, lo, hi) in (
        ("recheck_interval_days", MEMORY_RECHECK_INTERVAL_BOUNDS),
        ("stale_after_days", MEMORY_STALE_AFTER_BOUNDS),
    ):
        out[key] = clamped_int(get_value("corporate_memory_v2", key, default=default), default=default, lo=lo, hi=hi)
    return out


def _memory_auto_audience_hints() -> tuple[str, ...]:
    raw = get_value("corporate_memory_v2", "auto_audience_hints", default=None)
    if not isinstance(raw, (list, tuple)):
        return MEMORY_AUTO_AUDIENCE_HINTS_DEFAULT
    hints = tuple(h for h in MEMORY_AUTO_AUDIENCE_HINTS if h in raw)
    return hints or MEMORY_AUTO_AUDIENCE_HINTS_DEFAULT


def memory_keep_quoted_min_chars() -> int:
    default, lo, hi = MEMORY_KEEP_QUOTED_MIN_CHARS_BOUNDS
    return clamped_int(
        get_value("corporate_memory_v2", "keep_quoted_min_chars", default=default), default=default, lo=lo, hi=hi
    )


def get_memory_config() -> dict | None:
    from app.switches import switch_value

    if not switch_value("corporate_memory_v2"):
        return None
    policy = get_value("corporate_memory_v2", "approval_policy", default="review")
    default, lo, hi = MEMORY_MIN_DISTINCT_USERS_BOUNDS
    return {
        "enabled": True,
        "approval_policy": policy if policy in APPROVAL_POLICIES else "review",
        "min_distinct_users": clamped_int(
            get_value("corporate_memory_v2", "min_distinct_users", default=default),
            default=default,
            lo=lo,
            hi=hi,
        ),
        "auto_audience_hints": _memory_auto_audience_hints(),
        **_memory_check_config(),
        **_memory_recheck_config(),
        "trust_upstream_approval": bool(switch_value("memory_trust_upstream_approval")),
    }


#: (default, lo, hi) per clustering knob. Mirrors SESSION_ANALYSIS_BOUNDS
#: above; the commented block in config/instance.yaml.example documents the
#: same numbers.
SESSION_ANALYSIS_CLUSTERING_BOUNDS: dict[str, tuple[int, int, int]] = {
    "target_topic_size": (20, 20, 5000),
    "min_topic_size": (5, 2, 100),
    "min_conversations": (100, 10, 100_000),
    "max_topics": (500, 2, 2000),
    "refit_interval_days": (7, 1, 365),
    "cold_refit_interval_days": (30, 1, 3650),
    "random_seed": (42, 0, 2**31 - 1),
    "max_embed_per_run": (2000, 1, 50_000),
}

_DRIFT_THRESHOLD_DEFAULT = 0.20
SESSION_ANALYSIS_DRIFT_THRESHOLD_BOUNDS = (0.01, 1.0)


def get_session_analysis_clustering_config() -> dict | None:
    """Resolved ``session_analysis.clustering`` block, or ``None`` when off.

    Returns ``None`` — not a dict carrying ``enabled: False`` — so every
    caller guards with one ``if cfg is None: return``, matching
    :func:`get_session_analysis_config`.

    Two gates, not one: clustering additionally requires the ``embeddings``
    extra (a different image variant), so an instance running facets on the
    default image must be able to leave clustering off deliberately rather
    than have it read as a misconfiguration.

    Malformed values are clamped or defaulted, never raised: this is read on a
    scheduler tick.
    """
    if get_session_analysis_config() is None:
        return None
    # NOTE the varargs key path. `feature_enabled(*keys)` and `get_value(*keys)`
    # traverse nested dicts one key per argument — a dotted "clustering.enabled"
    # is looked up as a LITERAL key, silently misses, and returns the default.
    if not feature_enabled(
        "session_analysis",
        "clustering",
        "enabled",
        env_var="AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED",
        default=True,
    ):
        return None

    resolved: dict = {}
    for key, (default, lo, hi) in SESSION_ANALYSIS_CLUSTERING_BOUNDS.items():
        resolved[key] = clamped_int(
            get_value("session_analysis", "clustering", key, default=default),
            default=default,
            lo=lo,
            hi=hi,
        )

    raw_drift = get_value("session_analysis", "clustering", "refit_drift_threshold", default=_DRIFT_THRESHOLD_DEFAULT)
    try:
        drift = float(raw_drift)
    except (TypeError, ValueError):
        drift = _DRIFT_THRESHOLD_DEFAULT
    if not math.isfinite(drift):
        # `.nan` is the dangerous one, and it is dangerous QUIETLY: YAML
        # parses it as a real float, so `float()` never raises, and every
        # comparison against it is False — which means `min(HI, nan)` returns
        # HI and the clamp hands back 1.0. A drift RATIO cannot exceed 1.0
        # and `_refit_reason` compares with `>`, so the threshold that looks
        # merely strict is in fact unreachable, and drift-triggered refits
        # stop happening at all with nothing logged. `-.inf` fails the other
        # way, clamping to 0.0 and refitting on every single tick. Neither is
        # a threshold anyone meant, so both take the documented fallback for
        # a malformed value rather than a clamp.
        drift = _DRIFT_THRESHOLD_DEFAULT
    drift_lo, drift_hi = SESSION_ANALYSIS_DRIFT_THRESHOLD_BOUNDS
    resolved["refit_drift_threshold"] = max(drift_lo, min(drift_hi, drift))

    return resolved


def get_session_analysis_taxonomy_policy() -> MatchPolicy:
    raw = get_value("session_analysis", "taxonomy", "match_threshold", default=DEFAULT_MATCH_THRESHOLD)
    try:
        threshold = float(raw)
    except (TypeError, ValueError):
        threshold = DEFAULT_MATCH_THRESHOLD
    if not math.isfinite(threshold):
        threshold = DEFAULT_MATCH_THRESHOLD
    lo, hi = SESSION_ANALYSIS_TAXONOMY_INT_BOUNDS["retire_after_cold_refits"]
    retire_after = clamped_int(
        get_value("session_analysis", "taxonomy", "retire_after_cold_refits", default=DEFAULT_RETIRE_AFTER_COLD_REFITS),
        default=DEFAULT_RETIRE_AFTER_COLD_REFITS,
        lo=lo,
        hi=hi,
    )
    low, high = SESSION_ANALYSIS_TAXONOMY_FLOAT_BOUNDS["match_threshold"]
    return MatchPolicy(match_threshold=max(low, min(high, threshold)), retire_after_cold_refits=retire_after)


SESSION_ANALYSIS_TAXONOMY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "retire_after_cold_refits": (1, 100),
    "max_naming_calls_per_run": (0, 10_000),
    "max_new_categories_per_run": (0, 100),
    "max_new_themes_per_run": (0, 50),
    "induction_max_topics": (20, 5_000),
    "max_name_fit_checks_per_run": (0, 100),
    "name_fit_recheck_days": (1, 365),
}

SESSION_ANALYSIS_TAXONOMY_FLOAT_BOUNDS: dict[str, tuple[float, float]] = {
    "match_threshold": (0.5, 1.0),
    "rename_check_below": (0.5, 1.0),
    "naming_backfill_threshold": (0.0, 1.0),
    "name_fit_below": (0.0, 1.0),
}


def get_session_analysis_taxonomy_config() -> NamingPolicy:
    defaults = NamingPolicy()

    def _int(key: str, default: int) -> int:
        lo, hi = SESSION_ANALYSIS_TAXONOMY_INT_BOUNDS[key]
        return clamped_int(
            get_value("session_analysis", "taxonomy", key, default=default), default=default, lo=lo, hi=hi
        )

    def _float(key: str, default: float) -> float:
        lo, hi = SESSION_ANALYSIS_TAXONOMY_FLOAT_BOUNDS[key]
        return _clamped_float(
            get_value("session_analysis", "taxonomy", key, default=default), default=default, lo=lo, hi=hi
        )

    model = get_value("session_analysis", "taxonomy", "model", default="")
    return NamingPolicy(
        model=model.strip() if isinstance(model, str) else "",
        rename_check_below=_float("rename_check_below", defaults.rename_check_below),
        max_naming_calls_per_run=_int("max_naming_calls_per_run", defaults.max_naming_calls_per_run),
        max_new_categories_per_run=_int("max_new_categories_per_run", defaults.max_new_categories_per_run),
        max_new_themes_per_run=_int("max_new_themes_per_run", defaults.max_new_themes_per_run),
        induction_max_topics=_int("induction_max_topics", defaults.induction_max_topics),
        naming_backfill_threshold=_float("naming_backfill_threshold", defaults.naming_backfill_threshold),
        max_name_fit_checks_per_run=_int("max_name_fit_checks_per_run", defaults.max_name_fit_checks_per_run),
        name_fit_below=_float("name_fit_below", defaults.name_fit_below),
        name_fit_recheck_days=_int("name_fit_recheck_days", defaults.name_fit_recheck_days),
    )


SESSION_ANALYSIS_FAILURE_ISSUES_BOUNDS: dict[str, tuple[int, int, int]] = {
    "min_conversations": (3, 1, 10_000),
    "min_users": (2, 1, 1_000),
    "window_days": (14, 1, 365),
    "max_sessions_per_update": (25, 1, 200),
}


def get_session_analysis_failure_issues_config() -> dict | None:
    if get_session_analysis_config() is None:
        return None
    return {
        key: clamped_int(
            get_value("session_analysis", "failure_issues", key, default=default),
            default=default,
            lo=lo,
            hi=hi,
        )
        for key, (default, lo, hi) in SESSION_ANALYSIS_FAILURE_ISSUES_BOUNDS.items()
    }


SESSION_ANALYSIS_FINDINGS_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "window_days": (1, 365),
    "low_success_min_conversations": (1, 100_000),
    "low_success_min_users": (1, 10_000),
    "missing_knowledge_min_signals": (1, 100_000),
    "missing_knowledge_min_users": (1, 10_000),
    "teaching_min_users": (1, 10_000),
}
SESSION_ANALYSIS_FINDINGS_FLOAT_BOUNDS: dict[str, tuple[float, float]] = {
    "low_success_gap_points": (1.0, 100.0),
    "low_success_min_behavioral_share": (0.0, 1.0),
    "teaching_rate_multiple": (1.0, 100.0),
}


def get_session_analysis_findings_config() -> FindingThresholds | None:
    if get_session_analysis_config() is None:
        return None
    defaults = FindingThresholds()
    ints = {
        key: clamped_int(
            get_value("session_analysis", "findings", key, default=getattr(defaults, key)),
            default=getattr(defaults, key),
            lo=lo,
            hi=hi,
        )
        for key, (lo, hi) in SESSION_ANALYSIS_FINDINGS_INT_BOUNDS.items()
    }
    floats = {
        key: _clamped_float(
            get_value("session_analysis", "findings", key, default=getattr(defaults, key)),
            default=getattr(defaults, key),
            lo=lo,
            hi=hi,
        )
        for key, (lo, hi) in SESSION_ANALYSIS_FINDINGS_FLOAT_BOUNDS.items()
    }
    return FindingThresholds(**ints, **floats)


AGENT_FINDINGS_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "min_conversations": (1, 100_000),
    "min_users": (PRIVACY_MIN_PEOPLE, 10_000),
    "min_topics": (MIN_TOPICS, 1_000),
    "min_failures_per_topic": (1, 100_000),
}
AGENT_FINDINGS_FLOAT_BOUNDS: dict[str, tuple[float, float]] = {
    "gap_points": (1.0, 100.0),
    "min_behavioral_share": (0.0, 1.0),
    "max_person_share": (0.05, PRIVACY_MAX_PERSON_SHARE),
}


def get_agent_findings_config() -> AgentFindingThresholds | None:
    findings = get_session_analysis_findings_config()
    if findings is None:
        return None
    defaults = AgentFindingThresholds()
    ints = {
        key: clamped_int(
            get_value("session_analysis", "findings", "agent", key, default=getattr(defaults, key)),
            default=getattr(defaults, key),
            lo=lo,
            hi=hi,
        )
        for key, (lo, hi) in AGENT_FINDINGS_INT_BOUNDS.items()
    }
    floats = {
        key: _clamped_float(
            get_value("session_analysis", "findings", "agent", key, default=getattr(defaults, key)),
            default=getattr(defaults, key),
            lo=lo,
            hi=hi,
        )
        for key, (lo, hi) in AGENT_FINDINGS_FLOAT_BOUNDS.items()
    }
    return AgentFindingThresholds(window_days=findings.window_days, **ints, **floats)


def chat_message_max_chars() -> int:
    raw = get_value("chat", "max_message_chars", default=100000)
    if not isinstance(raw, int) or isinstance(raw, bool) or raw <= 0:
        return 100000
    return raw


def local_md_max_bytes() -> int:
    value = get_value("upload", "local_md_max_bytes", default=1_048_576)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 1_048_576
