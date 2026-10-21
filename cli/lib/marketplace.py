"""Where the Claude Code marketplace clone lives and what it is called.

`agnes refresh-marketplace --bootstrap` clones the per-user filtered
marketplace repo to `~/.agnes/marketplace` (`~/.agnes/profiles/<p>/marketplace`
for a named CLI profile), then registers that path with Claude Code via
`claude plugin marketplace add <path>`. The marketplace is named "agnes"
(`agnes-<p>`) inside Claude Code's registry.

Every consumer of the clone reaches it through the functions below —
`agnes refresh-marketplace` (bootstrap + incremental pull), `agnes update`
and `agnes global` (staleness reconcile), and `agnes onboard`, which drives
the bootstrap during install. Keeping the path and the registry name here,
rather than re-spelling them per call site, is what stops a refresh from
reconciling a different directory than the one the bootstrap created.

The install prompt (`app/web/setup_instructions.py`) no longer spells the
clone path out: it delegates the whole marketplace stage to `agnes onboard`,
so the CLI is the only writer of this location.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse


def clone_dir() -> Path:
    from cli.profile import active_profile, profile_agnes_dir

    return profile_agnes_dir(active_profile()) / "marketplace"


def marketplace_name() -> str:
    from cli.profile import DEFAULT_PROFILE, active_profile

    name = active_profile()
    return "agnes" if name == DEFAULT_PROFILE else f"agnes-{name}"


def configured_marketplace_host() -> Optional[str]:
    """The ``host[:port]`` the marketplace SHOULD be served from, or None.

    Resolution order mirrors ``_bootstrap_clone``'s URL derivation:
    ``AGNES_MARKETPLACE_URL`` env override, then ``AGNES_SERVER`` env, then the
    configured ``server`` in ``~/.config/agnes/config.yaml``. Deliberately does
    NOT fall back to a localhost default — callers must only treat the host as
    "known" when it is explicitly configured.

    Vendor-agnostic by construction: the host is always derived from the
    caller's own configuration, never hardcoded.
    """
    base = os.environ.get("AGNES_MARKETPLACE_URL", "").strip()
    if not base:
        # Lazy import keeps this module free of an import-time dependency on
        # cli.config (which pulls in more of the CLI surface).
        from cli.config import load_config

        base = os.environ.get("AGNES_SERVER") or load_config().get("server") or ""
    parsed = urlparse(base)
    if not parsed.scheme or not parsed.hostname:
        return None
    return parsed.netloc.split("@", 1)[-1]


def configured_marketplace_origin() -> Optional[str]:
    """``scheme://host[:port]`` for the configured marketplace, or None.

    Same resolution as ``configured_marketplace_host``, but keeps the scheme —
    git's credential config is keyed by scheme AND host
    (``credential.https://host.helper``), so the host alone can't scope a helper.

    Deriving the scope from configuration rather than from the clone's actual
    ``origin`` is deliberate: if origin has drifted to a different host (the case
    ``_origin_host_mismatch`` exists to detect), that host must NOT receive this
    workspace's PAT.
    """
    base = os.environ.get("AGNES_MARKETPLACE_URL", "").strip()
    if not base:
        from cli.config import load_config

        base = os.environ.get("AGNES_SERVER") or load_config().get("server") or ""
    parsed = urlparse(base)
    if not parsed.scheme or not parsed.hostname:
        return None
    return f"{parsed.scheme}://{parsed.netloc.split('@', 1)[-1]}"


UNDELIVERED_REASONS = {
    "no_grant": "no grant for any of your groups reaches it; an admin has to grant it to one of your groups",
    "unavailable": "disabled, removed or not synced on this server",
}


def undelivered_lines(rows: list[dict]) -> list[str]:
    return [
        f"  {row['marketplace_id']}/{row['plugin_name']}: {UNDELIVERED_REASONS.get(row['reason'], row['reason'])}"
        for row in rows
    ]
