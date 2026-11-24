"""Resolution layer for the `/admin` dashboard signals declared in
`app/web/admin_signals.py`.

Two things live here that the spec list deliberately does not:

**Isolation.** Every resolver runs inside its own try/except. `/admin` is the
page an admin lands on when something is already wrong, so it is exactly the
page that must not 500 because one repo raised. A failing resolver degrades to
a single row rendered as "unavailable" and the other eight still render.

**Cost control.** Zone 1 resolvers are COUNT-shaped and run inline during the
page render. Zone 2 resolvers read `sync_history` and `usage_events` — the
tables that grow without bound on a busy instance — so they are fetched
after first paint via `GET /api/admin/dashboard/signals` and memoised behind a
short process-local TTL. The TTL is what stops a tab left open on `/admin`
(or three admins during an incident) from turning a dashboard into a load
source; it is deliberately short enough that an admin who fixes a failing sync
and refreshes sees it clear within the minute.

The cache is per-process and unsynchronised across replicas on purpose: it
memoises a read-only rollup, so the worst case of a cold replica is one extra
aggregate query, not an inconsistency anyone can observe.
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from app.services.memory_queue_counts import invalidate_counts
from app.web.admin_signals import (
    ADMIN_SIGNALS,
    ZONE_NEEDS_FIXING,
    ZONE_NEEDS_YOU,
    Signal,
    SignalSpec,
    signals_for_zone,
)
from src.request_memo import memoized

logger = logging.getLogger(__name__)

# Zone 2 only. Zone 1 is cheap and always fresh — an approval queue that keeps
# showing a submission the admin just approved is worse than one extra COUNT.
_ZONE_FIXING_TTL_SECONDS = 60


@dataclass(frozen=True)
class ResolvedSignal:
    """A spec plus its outcome, ready to render.

    ``signal is None and not failed`` means "nothing to report" — the row is
    dropped by `resolve_zone`. ``failed`` means the resolver raised; the row
    survives so the admin knows a check is broken rather than clear.
    """

    key: str
    title: str
    zone: str
    severity: str
    signal: Signal | None
    failed: bool = False

    @property
    def count(self) -> int:
        return self.signal.count if self.signal else 0

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "title": self.title,
            "zone": self.zone,
            "severity": self.severity,
            "failed": self.failed,
            "count": self.count,
            "href": self.signal.href if self.signal else None,
            "blurb": self.signal.blurb if self.signal else "Could not be checked.",
        }


def _resolve_one(spec: SignalSpec) -> ResolvedSignal | None:
    try:
        signal = spec.resolve()
    except Exception:
        # Never let one bad signal take the admin's home page with it.
        logger.warning("admin dashboard signal %r failed to resolve", spec.key, exc_info=True)
        return ResolvedSignal(
            key=spec.key,
            title=spec.title,
            zone=spec.zone,
            severity="warn",
            signal=None,
            failed=True,
        )
    if signal is None:
        return None
    return ResolvedSignal(
        key=spec.key,
        title=spec.title,
        zone=spec.zone,
        severity=spec.severity,
        signal=signal,
    )


def resolve_zone(zone: str) -> list[ResolvedSignal]:
    """Every signal in *zone* that has something to say, in declaration order.

    Clear signals are dropped entirely (rule 1 in `admin_signals`), so an
    empty list is the "nothing needs your attention" state and the caller
    renders it as such.
    """
    out = []
    for spec in signals_for_zone(zone):
        resolved = _resolve_one(spec)
        if resolved is not None:
            out.append(resolved)
    return out


def resolve_needs_you() -> list[ResolvedSignal]:
    """Zone 1, resolved inline during the `/admin` render."""
    return resolve_zone(ZONE_NEEDS_YOU)


def resolve_waiting_decisions() -> list[ResolvedSignal]:
    out = []
    for spec in signals_for_zone(ZONE_NEEDS_YOU):
        if spec.severity != "action":
            continue
        resolved = _resolve_one(spec)
        if resolved is not None:
            out.append(resolved)
    return out


@dataclass(frozen=True)
class NavSignal:
    path: str
    count: int
    phrase: str


def nav_signals(resolved: list[ResolvedSignal]) -> list[NavSignal]:
    from urllib.parse import urlsplit

    from app.services.admin_queue_notify import waiting_phrase
    from app.services.improvement_waiting import review_waiting

    waiting = review_waiting()
    out = []
    for item in resolved:
        if item.signal is None or item.failed or item.severity != "action":
            continue
        if waiting is not None and item.key == "memory_review":
            phrase = waiting.phrase()
        else:
            phrase = waiting_phrase(item.key, item.count, item.title)
        out.append(NavSignal(urlsplit(item.signal.href).path, item.count, phrase))
    return out


def _attention(resolved: list[ResolvedSignal]) -> tuple[dict[str, int], dict[str, str]]:
    from app.web.admin_nav import attention_counts, attention_hints

    signals = nav_signals(resolved)
    counts = attention_counts((item.path, item.count) for item in signals)
    hints = attention_hints((item.path, item.phrase) for item in signals)
    return counts, hints


def nav_waiting(resolved: list[ResolvedSignal]) -> list[dict[str, Any]]:
    counts, hints = _attention(resolved)
    prefix = "section:"
    return [
        {"section": key.removeprefix(prefix), "count": count, "label": hints.get(key, f"{count} waiting")}
        for key, count in counts.items()
        if key.startswith(prefix)
    ]


def tab_counts(signals: Iterable[NavSignal]) -> list[dict[str, Any]]:
    from app.web.admin_nav import resolve_section_tabs

    counts: dict[str, int] = {}
    phrases: dict[str, list[str]] = {}
    for item in signals:
        href = next((tab["href"] for tab in resolve_section_tabs(item.path) if tab["active"]), None)
        if href is None:
            continue
        counts[href] = counts.get(href, 0) + item.count
        phrases.setdefault(href, []).append(item.phrase)
    return [
        {"href": href, "count": count, "label": ", ".join(phrases[href]) + " waiting"} for href, count in counts.items()
    ]


def tab_waiting(resolved: list[ResolvedSignal]) -> list[dict[str, Any]]:
    return tab_counts(nav_signals(resolved))


# --- Zone 2 cache -----------------------------------------------------------

_cache_lock = threading.Lock()
_cache_value: list[ResolvedSignal] | None = None
_cache_at: float = 0.0


def resolve_needs_fixing(*, force: bool = False) -> list[ResolvedSignal]:
    """Zone 2, memoised for `_ZONE_FIXING_TTL_SECONDS`.

    The lock is held across resolution so a burst of concurrent requests on a
    cold cache produces ONE pass over the audit/history tables rather than one
    per caller — the stampede is the whole reason this is cached.
    """
    global _cache_value, _cache_at
    now = time.monotonic()
    with _cache_lock:
        if not force and _cache_value is not None and (now - _cache_at) < _ZONE_FIXING_TTL_SECONDS:
            return _cache_value
        _cache_value = resolve_zone(ZONE_NEEDS_FIXING)
        _cache_at = time.monotonic()
        return _cache_value


def needs_fixing_if_cached() -> list[ResolvedSignal] | None:
    if _cache_value is None or (time.monotonic() - _cache_at) >= _ZONE_FIXING_TTL_SECONDS:
        return None
    return _cache_value


#: The setup chain is INSTANCE state, not per-user — every admin sees the same
#: six steps at the same progress — so one memo serves them all. It exists
#: because the chain moved from one page (`/chat`) to the rail, which renders
#: on every page: six areas of repo reads per request, on every request, is a
#: sitewide latency regression that would later be blamed on templates.
_SETUP_RAIL_TTL_SECONDS = 30
_setup_rail_lock = threading.Lock()
_setup_rail_value: dict | None = None
_setup_rail_at: float = 0.0


def resolve_setup_rail(*, force: bool = False) -> dict | None:
    """The chain as the rail needs it, memoised for `_SETUP_RAIL_TTL_SECONDS`.

    Returns ``{"done", "total", "complete", "steps": [{label, done, failed,
    href}]}`` or None when the whole build raised — the rail then renders the
    analyst card exactly as it did before, which is the honest fallback for
    "we could not check" and never a chain claiming zero progress.

    A step whose own area raised is carried through as ``failed`` rather than
    dropped or counted done: the reader needs to see that the check itself is
    broken, not a chain that looks healthy because a read failed.
    """
    global _setup_rail_value, _setup_rail_at
    now = time.monotonic()
    with _setup_rail_lock:
        if not force and _setup_rail_value is not None and (now - _setup_rail_at) < _SETUP_RAIL_TTL_SECONDS:
            return _setup_rail_value
        try:
            setup = (resolve_journey() or {}).get("setup") or {}
            if not setup.get("total"):
                _setup_rail_value, _setup_rail_at = None, time.monotonic()
                return None
            _done = setup.get("done_count") or 0
            _setup_rail_value = {
                "done": _done,
                "total": setup["total"],
                # What the rail actually renders: how much is LEFT. The column
                # shows a count on the Admin row rather than a checklist, and
                # "3 left" is the number a reader acts on — "3 of 6 done" makes
                # them do the subtraction to find out whether they are finished.
                # Zero is falsy on purpose, so the template's `if` hides the
                # count on a complete chain without a second condition.
                "remaining": max(setup["total"] - _done, 0),
                "complete": bool(setup.get("complete")),
                # Kept even though the rail no longer draws them: /admin reads
                # the same resolver, and a caller that wants the list should not
                # have to pay a second six-area resolve to get it.
                "steps": [
                    {
                        # `done_cta` is the verb for a finished step ("Add
                        # another source"); the rail lists what the chain IS,
                        # so it always shows the step's own name.
                        "label": st.get("title") or st.get("key") or "",
                        "done": bool(st.get("done")),
                        "failed": bool(st.get("failed")),
                        "href": st.get("href") or "/admin",
                    }
                    for st in (setup.get("steps") or [])
                ],
            }
            _setup_rail_at = time.monotonic()
            return _setup_rail_value
        except Exception:
            logger.exception("setup rail: chain resolution failed")
            _setup_rail_value, _setup_rail_at = None, time.monotonic()
            return None


_setup_rail_refreshing = threading.Lock()


def _refresh_setup_rail() -> None:
    try:
        resolve_setup_rail(force=True)
    finally:
        _setup_rail_refreshing.release()


def setup_rail_without_waiting() -> dict | None:
    value, at = _setup_rail_value, _setup_rail_at
    stale = at == 0.0 or time.monotonic() - at >= _SETUP_RAIL_TTL_SECONDS
    if stale and _setup_rail_refreshing.acquire(blocking=False):
        try:
            threading.Thread(target=_refresh_setup_rail, name="setup-rail-refresh", daemon=True).start()
        except BaseException:
            _setup_rail_refreshing.release()
            raise
    return value


@contextlib.contextmanager
def setup_rail_refresh_barred(timeout_s: float) -> Iterator[bool]:
    held = _setup_rail_refreshing.acquire(blocking=False)
    if not held:
        logger.info("setup rail: waiting up to %.1fs for the background refresh before closing the database", timeout_s)
        held = _setup_rail_refreshing.acquire(timeout=max(timeout_s, 0.0))
        if not held:
            logger.warning(
                "setup rail: the background refresh is still running after %.1fs; the database stays open",
                timeout_s,
            )
    try:
        yield held
    finally:
        if held:
            _setup_rail_refreshing.release()


def invalidate_cache() -> None:
    """Drop the Zone-2 cache. Used by tests, which must not inherit a rollup
    computed against a previous fixture's data."""
    global _cache_value, _cache_at, _setup_rail_value, _setup_rail_at
    invalidate_counts()
    with _cache_lock:
        _cache_value = None
        _cache_at = 0.0
    with _setup_rail_lock:
        _setup_rail_value = None
        _setup_rail_at = 0.0


def signal_keys() -> list[str]:
    """Every declared key — used by the guard test and for debugging."""
    return [s.key for s in ADMIN_SIGNALS]


# ---------------------------------------------------------------------------
# Journey — the guided setup chain on `/admin`.
#
# A different contract from the signal zones above, which is why these are NOT
# SignalSpecs: rule 1 there is "zero renders nothing", while this chain always
# has something to say — the healthy state ("every table is in a package") is
# information, not noise, because it is People → Data → Access read end to end.
#
# ONE list, not two. This layer shipped as a four-step setup path ABOVE three
# gap cards, which stated the same facts twice in different words: the path's
# "Share with people — grant packages to groups" sat directly above a card
# reading "4 packages are shared with nobody", and an admin had to work out
# that they were the same sentence. The path also retired itself for good once
# its four stages were done, so the guidance vanished exactly when a second
# admin inherited the instance. Now: six ordered steps, each carrying its own
# counts AND its own gap line, and the panel graduates to a one-line summary
# it can be reopened from instead of disappearing.
#
# Each step answers three questions in this order — what state it is in, WHY it
# exists at all (the dependency the product otherwise leaves invisible), and
# where the work is done. The "why" is the difference between a checklist and
# onboarding, and it is the same rule the analyst-side journey follows
# (`static/js/chat_onboarding.js`'s STEP_META).
#
# Same isolation rule as the zones: each AREA resolves inside its own
# try/except and every step that reads a failed area degrades to a `failed`
# marker, never a 500 — `/admin` is the page an admin opens when something is
# already wrong. Areas (not steps) are the unit of isolation so that the
# numbers shared by several steps are read once and can never disagree with
# each other mid-page.
# ---------------------------------------------------------------------------

# `query_mode` values whose parquet is distributed to analysts via data
# packages (`agnes pull`). Blank/NULL reads as `local`, the same fold the
# manifest and the distribution gate use (see `_assert_distributable` in
# app/api/data.py). `remote` tables are reachable without a package
# (server-side execution), so they are deliberately NOT counted as
# "unreachable" when unpackaged.
_DISTRIBUTABLE_QUERY_MODES = ("", "local", "materialized")


def _is_distributable(row: dict) -> bool:
    return (row.get("query_mode") or "") in _DISTRIBUTABLE_QUERY_MODES


def _data_package_grants() -> list[dict]:
    from connectors.internal.registry import SYSTEM_PACKAGE_SLUGS
    from src.repositories import data_packages_repo, resource_grants_repo
    from src.semantic_drafter_access import drafter_system_group_id

    repo = data_packages_repo()
    seeded_ids = {
        pkg["id"] for slug in SYSTEM_PACKAGE_SLUGS if (pkg := repo.get_by_slug(slug, include_deleted=True)) is not None
    }
    grants = memoized(
        ("resource_grants_list_all", "data_package"),
        lambda: resource_grants_repo().list_all(resource_type="data_package"),
    )
    drafter_group_id = drafter_system_group_id()
    return [g for g in grants if g["resource_id"] not in seeded_ids and g["group_id"] != drafter_group_id]


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


# --- Areas: the three reads the six steps are composed from ----------------


#: Substrings that mark a ``*_env`` config key as naming a CREDENTIAL rather
#: than an ordinary setting. The convention here is that a key ending in
#: ``_env`` holds the NAME of an environment variable; most are secrets
#: (``private_key_env``, ``auth_secret_env``, ``client_secret_env``,
#: ``cert_private_key_env``, ``hmac_key_env``…) but not all — ``deployment_env``
#: names a deployment. Matching every ``*_env`` would let a non-secret vouch for
#: a connection, which is the one direction this check must not fail in.
_CREDENTIAL_KEY_HINTS = ("token", "secret", "key", "cert", "password", "credential")

#: Keys that LOOK like a credential by the hints above but are auxiliary to
#: one: a key-pair passphrase unlocks a private key and authenticates nothing
#: on its own, so `private_key_passphrase_env` being set must not vouch for a
#: Snowflake connection whose `private_key_env` is not.
_AUXILIARY_KEY_HINTS = ("passphrase",)


def _config_credential_present(config: Any) -> bool:
    """Whether this connection's ``config`` names a credential env var that is set.

    ``token_env`` is a column, but it is not the only place a credential
    reference lives: SharePoint keeps a certificate and Snowflake a key pair,
    both as ``*_env`` keys inside ``config``. Ignoring those reported a working
    source as unreadable and withheld its packages' questions (review on
    #2389). That direction is the safe one — a withheld suggestion, not a broken
    promise — but it is still wrong, and on an instance whose sources all
    authenticate this way it withholds everything.

    Presence, like the rest of this module: that the variable holds something,
    never that it authenticates.

    WHAT IT STILL MISSES, deliberately. A connector may apply a DEFAULT env
    name when its config omits the key — SharePoint's wizard saves no
    `cert_private_key_env` when the admin accepts the displayed default, and
    `resolve_sharepoint_settings` then reads `SHAREPOINT_CERT_PRIVATE_KEY`
    anyway. Only keys physically present in `config` are seen here, so such a
    connection reads as unreadable and its packages' questions are withheld
    (review on #2389).

    Consulting those defaults unconditionally would be worse, not better. The
    default is used only on the env credential path; a vault-auth connection
    whose vault secret is missing is genuinely unreadable, and it would start
    reporting readable the moment that variable happened to be set in the
    environment for some other connection. That turns a withheld suggestion
    into an offered question the turn cannot answer — the one direction this
    page must never fail in. Closing it honestly means resolving per source
    type through the connector's own settings resolver, or persisting the
    resolved name at connection-creation time; both are real work with a
    write-path or a backfill, and neither belongs bolted onto this helper.
    """
    if not isinstance(config, dict):
        return False
    for key, value in config.items():
        k = str(key).lower()
        if not k.endswith("_env") or not any(h in k for h in _CREDENTIAL_KEY_HINTS):
            continue
        if any(h in k for h in _AUXILIARY_KEY_HINTS):
            continue
        name = str(value or "").strip()
        if name and (os.environ.get(name) or "").strip():
            return True
    return False


def connection_is_readable(row: dict, secrets=None) -> bool:
    """Can this source connection actually be read?

    A connection with neither a vault secret nor a ``token_env`` naming one
    cannot read a single table. Failing to reach the vault counts as "cannot
    prove it works" rather than as healthy — every caller uses this only to
    suppress something (a green tick, a suggestion), so erring toward the
    warning is the safe direction.

    Module-level, and shared, on purpose. The chat landing gates suggestions
    on whether the sources behind a data package are readable; if it carried
    its own copy of this rule the landing and /admin could disagree about
    whether the same connection works.

    Which is exactly what happened: this accepted a ``token_env`` NAME while
    `readable_connection_ids` below required that variable to hold a VALUE, so
    an unset variable had setup reporting the source healthy while the landing
    withheld its questions. The name is not the credential — one rule, one
    answer, in the one place that says so.
    """
    token_env = (row.get("token_env") or "").strip()
    if token_env and (os.environ.get(token_env) or "").strip():
        return True
    if _config_credential_present(row.get("config")):
        return True
    if secrets is None:
        from src.repositories import connection_secrets_repo

        secrets = connection_secrets_repo()
    try:
        return bool(secrets.has(row["id"]))
    except Exception:  # noqa: BLE001
        return False


def _readable_connection_ids_uncached() -> set[str]:
    """Ids of every source connection that can actually be read.

    RAISES rather than degrading. The caller — the chat landing's suggestion
    gate — distinguishes "these connections are broken" from "I could not
    find out", and only the first may withhold a reader's suggestions. An
    earlier version swallowed both failures into an empty set, which made
    them indistinguishable: a vault that was briefly unreachable returned
    "nothing is readable", the gate dropped every package, and an instance
    where nothing was wrong told its admins that named sources "can't be read
    right now". The exception is the signal that keeps the gate's fail-open
    reachable.

    One bulk vault query, not one per connection. Instances that provision a
    source connection per project at login (see
    ``app/auth/keboola_provisioning.py``) can carry a lot of rows, and this
    runs on the landing page.

    WHAT IT DOES NOT PROVE: that authentication succeeds. This is credential
    PRESENCE — a vault secret exists, or the named environment variable has a
    value — so a present-but-expired token still reads as readable, and a
    connector that keeps its credential reference elsewhere in `config`
    (Snowflake's `private_key_env`, for instance) is not inspected at all.
    Proving connectivity would mean a round-trip per source on a page render,
    which is the wrong trade for this gate; it fails in the honest direction
    (a question whose source is up but whose token expired) and the answer
    then says so.
    """
    from src.repositories import connection_secrets_repo, source_connections_repo

    rows = source_connections_repo().list() or []
    if not rows:
        return set()
    # A `token_env` names an environment variable holding the token, so those
    # rows need no vault lookup — but the NAME IS NOT THE CREDENTIAL. A
    # connection naming `KEBOOLA_TOKEN` on a process that never had it set has
    # nothing to authenticate with, and counting it readable put its packages'
    # questions back on the landing under a rule that says a suggestion may
    # only be shown if it can be completed (review on #2389). An empty
    # name resolves to `None` here and falls through to the vault lookup
    # below, which is the answer it got before.
    by_env = {
        r["id"]
        for r in rows
        if (os.environ.get((r.get("token_env") or "").strip()) or "").strip()
        # …or a credential named inside `config`, which is where a SharePoint
        # certificate and a Snowflake key pair live. Same rule as the singular
        # reader above and from the same helper, because those two disagreeing
        # is its own bug class (see `connection_is_readable`).
        or _config_credential_present(r.get("config"))
    }
    rest = [r["id"] for r in rows if r["id"] not in by_env]
    return by_env | connection_secrets_repo().has_many(rest)


def readable_connection_ids() -> set[str]:
    return set(memoized(("readable_connection_ids",), _readable_connection_ids_uncached))


def _admin_packages(packages: list[dict]) -> list[dict]:
    from connectors.internal.registry import SYSTEM_PACKAGE_SLUGS

    return [p for p in packages if p.get("slug") not in SYSTEM_PACKAGE_SLUGS]


def _area_data() -> dict:
    """Sources, registered tables, packages, and the tables that reach nobody."""
    from src.repositories import (
        connection_secrets_repo,
        data_packages_repo,
        source_connections_repo,
        table_registry_repo,
    )

    tables = memoized(("table_registry_list_all",), lambda: table_registry_repo().list_all())
    packages_repo = data_packages_repo()
    member_ids = memoized(("package_member_ids_bulk",), packages_repo.list_member_ids_bulk)
    packaged: set[str] = set()
    for ids in member_ids.values():
        packaged.update(ids)
    # A connection with neither a vault secret nor a `token_env` naming one
    # cannot read a single table. Counting rows called that "connected" — the
    # chain's first link was the only one with no integrity term, so a failed
    # token validation still ticked the step and the wizard went on to say
    # "already connected, no token to paste again".
    #
    # `has_secret` is derived exactly as app/api/admin_source_connections.py
    # derives it for the source card, so the card and the checklist cannot
    # disagree about whether a connection works. Failing to read the vault is
    # treated as "cannot prove it works" rather than as healthy: this counter
    # only ever suppresses a green tick, so erring toward the warning is safe.
    connections = source_connections_repo().list()
    secrets = connection_secrets_repo()
    own = {t["id"] for t in tables if (t.get("source_type") or "") != "internal"}

    return {
        "sources": len(connections),
        "sources_unhealthy": sum(1 for c in connections if not connection_is_readable(c, secrets)),
        "tables": len(tables),
        "own_tables": len(own),
        "packages": len(_admin_packages(memoized(("data_packages_list", None), packages_repo.list))),
        "packages_with_tables": sum(1 for ids in member_ids.values() if ids),
        "packages_with_own_tables": sum(1 for ids in member_ids.values() if own.intersection(ids)),
        "unpackaged": sum(1 for t in tables if _is_distributable(t) and t["id"] not in packaged),
    }


def _area_people() -> dict:
    """Accounts, groups, and the people no grant reaches.

    ``uncovered`` is the People→Access link of the chain: an account in no
    group that holds a data-package grant can sign in and see nothing.
    """
    from src.repositories import (
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    groups = user_groups_repo().list_all()
    active_users = [u for u in users_repo().list_all() if u.get("active", True)]
    grants = _data_package_grants()
    granted_group_ids = {g["group_id"] for g in grants}

    everyone_ids = {g["id"] for g in groups if g.get("is_system") and g.get("name") == "Everyone"}
    admin_ids = {g["id"] for g in groups if g.get("is_system") and g.get("name") == "Admin"}

    member_ids = user_group_members_repo().list_active_member_ids_by_group(sorted(admin_ids | granted_group_ids))

    def members_of(group_ids: set[str]) -> set[str]:
        if group_ids & everyone_ids:
            return {u["id"] for u in active_users}
        out: set[str] = set()
        for gid in group_ids:
            out.update(member_ids.get(gid, ()))
        return out

    admin_members = members_of(admin_ids)
    covered = admin_members | members_of(granted_group_ids)
    covered_count = sum(1 for u in active_users if u["id"] in covered)

    return {
        "people": len(active_users),
        "groups": len(groups),
        "covered": covered_count,
        "uncovered": len(active_users) - covered_count,
        **_delivery(active_users, grants, admin_members, member_ids),
    }


_DELIVERY_CONFIRMATIONS = 3


def _delivery(
    active_users: list[dict],
    grants: list[dict],
    admin_members: set[str],
    member_ids: dict[str, list[str]] | None = None,
) -> dict:
    from app.instance_config import get_stack_auto_membership
    from app.resource_types import ResourceType
    from app.services.stack_resolver import HIDDEN_STATUSES, UNDELIVERABLE_STATUSES, StackResolver
    from src.grant_scopes import EVERYONE
    from src.repositories import data_packages_repo, user_group_members_repo, user_stack_subscriptions_repo
    from src.service_accounts import is_person

    packages = data_packages_repo()
    member_ids_by_package = memoized(("package_member_ids_bulk",), packages.list_member_ids_bulk)
    with_tables = {pid for pid, ids in member_ids_by_package.items() if ids}
    deliverable = {
        p["id"]
        for p in _admin_packages(
            memoized(("stack_registry_rows", str(ResourceType.DATA_PACKAGE)), lambda: packages.list(limit=100000))
        )
        if p["id"] in with_tables and (p.get("status") or "prod") not in HIDDEN_STATUSES | UNDELIVERABLE_STATUSES
    }
    people = {u["id"] for u in active_users if is_person(u)} - admin_members
    auto_membership = get_stack_auto_membership()
    member_ids = member_ids or {}
    live_grants = [g for g in grants if g["resource_id"] in deliverable]
    missing_groups = sorted(
        {g["group_id"] for g in live_grants if g.get("scope") != EVERYONE and g["group_id"] not in member_ids}
    )
    if missing_groups:
        member_ids = {**member_ids, **user_group_members_repo().list_active_member_ids_by_group(missing_groups)}
    subscribers: dict[str, list[str]] = {}
    if not auto_membership:
        subscribers = user_stack_subscriptions_repo().list_users_subscribed_to_many(
            "data_package",
            sorted({g["resource_id"] for g in live_grants if g.get("requirement") != "required"}),
        )

    candidates: set[str] = set()
    reaching_packages: set[str] = set()
    for grant in live_grants:
        if grant.get("scope") == EVERYONE:
            audience = set(people)
        else:
            audience = set(member_ids.get(grant["group_id"], ())) & people
        if grant.get("requirement") != "required" and not auto_membership:
            audience &= set(subscribers.get(grant["resource_id"], ()))
        if audience:
            candidates |= audience
            reaching_packages.add(grant["resource_id"])

    resolver = StackResolver()
    delivered = any(
        any(entry.id in deliverable for entry in resolver.stack(uid, ResourceType.DATA_PACKAGE))
        for uid in sorted(candidates)[:_DELIVERY_CONFIRMATIONS]
    )
    return {
        "delivers_to_person": delivered,
        "reached_people": len(candidates) if delivered else 0,
        "reached_packages": len(reaching_packages) if delivered else 0,
    }


def _area_access() -> dict:
    """Packages, the ones a group can actually reach, and the grants doing it."""
    from src.repositories import data_packages_repo

    packages = _admin_packages(memoized(("data_packages_list", None), data_packages_repo().list))
    grants = _data_package_grants()
    granted_ids = {g["resource_id"] for g in grants}
    shared = sum(1 for p in packages if p["id"] in granted_ids)
    return {
        "packages": len(packages),
        "shared": shared,
        "unshared": len(packages) - shared,
        "grants": len(grants),
        "groups_granted": len({g["group_id"] for g in grants}),
    }


def _safe(label: str, resolver) -> dict | None:
    """Run an area resolver, or log and return None. One broken backend must
    degrade the steps that read it, never the page."""
    try:
        return resolver()
    except Exception:
        logger.exception("admin journey: area %r failed to resolve", label)
        return None


# --- The six steps ---------------------------------------------------------
#
# `_step` builds one row. `detail` is the state of the world in a sentence
# ("11 tables registered"), `why` is why the step exists at all, and `health`
# is the gap this step owns — the number that says the step is done but not
# yet TRUE ("4 packages are shared with nobody").


def _step(
    key: str,
    title: str,
    *,
    done: bool,
    detail: str,
    why: str,
    href: str,
    cta: str,
    area: dict | None,
    done_cta: str | None = None,
    done_href: str | None = None,
    facts: list | None = None,
    health: dict | None = None,
    aside: dict | None = None,
) -> dict:
    failed = area is None
    return {
        "key": key,
        "title": title,
        # A step whose area is unreadable is neither done nor a safe place to
        # send someone: it renders as "could not be checked".
        "done": bool(done) and not failed,
        "failed": failed,
        "detail": detail if not failed else "Could not be checked — see the server log.",
        "why": why,
        "facts": facts or [],
        "health": health,
        "href": href,
        # `cta` is the verb while the step is open ("Connect a source"); once
        # it is done that verb is a lie about what the click will do, so a done
        # row shows the maintenance label instead ("Add another source").
        "cta": cta,
        "done_cta": done_cta or cta,
        # …and when the maintenance verb names a DIFFERENT place, the click has
        # to follow it: "Group tables" belongs on the Tables lens, "Manage
        # packages" on the Packages workspace. Sharing one href made the done
        # row's label a promise the click broke — the same defect the verify
        # step had with "Simulate a person".
        "done_href": done_href or href,
        "aside": aside,
    }


def _build_steps(data: dict | None, people: dict | None, access: dict | None) -> list[dict]:
    d = data or {}
    p = people or {}
    a = access or {}

    unpackaged = d.get("unpackaged", 0)
    uncovered = p.get("uncovered", 0)
    unshared = a.get("unshared", 0)
    unhealthy_sources = d.get("sources_unhealthy", 0)

    steps = [
        _step(
            "connect",
            "Connect a source",
            area=data,
            # `done` used to be `sources or tables` — a bare existence check,
            # and the only link in the chain without an integrity term beside
            # it. A connection whose token failed validation is a row, so the
            # step went green while nothing could be read; a hand-registered
            # table ticked it with no connection at all. Both now fail.
            done=bool(d.get("sources")) and not d.get("sources_unhealthy"),
            detail=(
                f"{d.get('sources', 0)} {_plural(d.get('sources', 0), 'source is', 'sources are')} connected."
                if d.get("sources")
                else "Keboola, BigQuery, Jira, or files you upload."
            ),
            why=(
                "A connection is this instance's credential for reading a system you already run. "
                "One connection can carry hundreds of tables, and you can add more sources later."
            ),
            facts=[{"n": d.get("sources", 0), "label": _plural(d.get("sources", 0), "source", "sources")}],
            # The fourth integrity term, beside `unpackaged`, `uncovered` and
            # `unshared`. Only speaks once a source exists: with none at all
            # the step is "not started", which is not a fault to report.
            health=(
                {
                    "level": "warn",
                    "text": (
                        f"{unhealthy_sources} "
                        f"{_plural(unhealthy_sources, 'source has', 'sources have')} no credential — "
                        f"{_plural(unhealthy_sources, 'it', 'they')} cannot read any table"
                    ),
                    "href": "/admin/data-sources",
                }
                if unhealthy_sources
                else ({"level": "ok", "text": "Every source has a credential."} if d.get("sources") else None)
            ),
            href="/admin/data-sources?add=1",
            cta="Connect a source",
            done_cta="Add another source",
        ),
        _step(
            "tables",
            "Choose the tables",
            area=data,
            done=bool(d.get("own_tables")),
            detail=(
                f"{d.get('own_tables', 0)} {_plural(d.get('own_tables', 0), 'table is', 'tables are')} registered."
                if d.get("own_tables")
                else "Nothing registered yet."
            ),
            why=(
                "A source can hold thousands of tables; only the ones you register here are managed — "
                "which is what keeps sync time, storage, and the analyst's catalog under control."
            ),
            facts=[{"n": d.get("own_tables", 0), "label": _plural(d.get("own_tables", 0), "table", "tables")}],
            href="/admin/data-sources?add=1",
            cta="Choose tables",
            done_cta="Add more tables",
            aside={"href": "/admin/tables", "label": "See every registered table"},
        ),
        _step(
            "package",
            "Group tables into packages",
            area=data,
            done=bool(d.get("packages_with_own_tables")),
            detail=(
                f"{d.get('packages_with_own_tables', 0)} "
                f"{_plural(d.get('packages_with_own_tables', 0), 'package holds', 'packages hold')} tables."
                if d.get("packages_with_own_tables")
                else "No package holds a table yet."
            ),
            why=(
                "A data package is the unit people receive — you grant packages, not tables. "
                "A table in no package can't be shared and can't be pulled, which is the dependency "
                "most instances discover late."
            ),
            facts=[
                {"n": d.get("packages", 0), "label": _plural(d.get("packages", 0), "package", "packages")},
            ],
            health=(
                {
                    "level": "warn",
                    "text": (
                        f"{unpackaged} {_plural(unpackaged, 'table is', 'tables are')} in no package — "
                        f"{_plural(unpackaged, 'it', 'they')} cannot reach anyone"
                    ),
                    "href": "/admin/tables",
                }
                if unpackaged
                else {"level": "ok", "text": "Every distributable table is in a package."}
            ),
            href="/admin/tables",
            cta="Group tables",
            done_cta="Manage packages",
            # Bundling happens on the Tables lens (that is where the tables
            # are); managing the packages themselves is the Packages
            # workspace's whole job.
            done_href="/admin/data-packages",
        ),
        _step(
            "people",
            "Get your people in",
            area=people,
            # One account is the admin who is reading this page. The step is
            # about the OTHER people — an instance nobody else can sign into
            # has not finished setup, however healthy its data is.
            done=p.get("people", 0) > 1,
            detail=(
                f"{p.get('people', 0)} {_plural(p.get('people', 0), 'person', 'people')} · "
                f"{p.get('groups', 0)} {_plural(p.get('groups', 0), 'group', 'groups')}."
                if p.get("people")
                else "Only your own account so far."
            ),
            why=(
                "Accounts appear when people sign in through your identity provider. "
                "Grants attach to GROUPS, not to people, so a group you grant once keeps working "
                "for everyone who joins it later."
            ),
            facts=[
                {"n": p.get("people", 0), "label": _plural(p.get("people", 0), "person", "people")},
                {"n": p.get("groups", 0), "label": _plural(p.get("groups", 0), "group", "groups")},
            ],
            health=(
                {
                    "level": "warn",
                    "text": (
                        f"{uncovered} {_plural(uncovered, 'person is', 'people are')} in no group "
                        "that holds a data package"
                    ),
                    "href": "/admin/access",
                }
                if uncovered
                else {"level": "ok", "text": "Everyone with an account can reach at least one package."}
            ),
            href="/admin/users",
            cta="Invite people",
            done_cta="Manage people",
            aside={"href": "/admin/access", "label": "Manage groups"},
        ),
        _step(
            "share",
            "Share packages with groups",
            area=access,
            done=bool(a.get("grants")),
            detail=(
                f"{a.get('shared', 0)} of {a.get('packages', 0)} "
                f"{_plural(a.get('packages', 0), 'package', 'packages')} shared with "
                f"{a.get('groups_granted', 0)} {_plural(a.get('groups_granted', 0), 'group', 'groups')}."
                if a.get("grants")
                else "No package is shared yet."
            ),
            why=(
                "This is the step that makes data reachable. Optional means the package shows in "
                "their Library and they add it themselves; Automatic lands in their workspace on the "
                "next sync — either way their next pull downloads the data."
            ),
            facts=[
                {"n": a.get("shared", 0), "label": "shared"},
                {"n": a.get("packages", 0), "label": "packages"},
            ],
            health=(
                {
                    "level": "warn",
                    "text": (
                        f"{unshared} {_plural(unshared, 'package is', 'packages are')} shared with nobody "
                        "— invisible to analysts"
                    ),
                    "href": "/admin/data-packages",
                }
                if unshared
                else {"level": "ok", "text": "Every package is shared with at least one group."}
            ),
            href="/admin/data-packages",
            cta="Share a package",
            done_cta="Manage sharing",
            aside={"href": "/admin/access", "label": "Edit access by group"},
        ),
    ]

    chain_ok = all(s["done"] for s in steps) and bool(p.get("delivers_to_person"))
    reached_people = p.get("reached_people", 0)
    reached_packages = p.get("reached_packages", 0)
    steps.append(
        _step(
            "verify",
            "Check what they'll see",
            # It reads all three areas, so any one of them being unreadable
            # makes this row a "could not be checked", never a green tick.
            area=(access if None not in (data, people, access) else None),
            done=chain_ok,
            detail=(
                f"{reached_packages} {_plural(reached_packages, 'package reaches', 'packages reach')} "
                f"{reached_people} {_plural(reached_people, 'person', 'people')} besides admins"
                f"{'.' if chain_ok else ' so far.'}"
                if p.get("delivers_to_person")
                else "No package has reached anyone besides admins yet."
            ),
            why=(
                "Open a person's page to see the instance exactly as their groups leave it — the packages, "
                "tools and library they get — before they tell you something is missing."
            ),
            facts=[{"n": reached_people, "label": "reached"}],
            href="/admin/users",
            cta="Check a person's access",
        )
    )
    from app.instance_config import feature_enabled

    if feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False):
        from src.repositories import resource_grants_repo

        holders = {g["group_id"] for g in resource_grants_repo().list_all(resource_type="data_app_authoring")}
        steps.append(
            _step(
                "builders",
                "Let a team build apps",
                area=access,
                done=bool(holders),
                detail=(
                    f"{len(holders)} {_plural(len(holders), 'group', 'groups')} may create and deploy apps."
                    if holders
                    else "Data apps are on, but no group may create or deploy one yet."
                ),
                why=(
                    "Anyone can open an app shared with them. Building one, pushing code and deploying it, "
                    "is a permission you give a group. Admins can always build."
                ),
                facts=[{"n": len(holders), "label": "groups"}],
                href="/admin/access?capability=data_app_authoring",
                cta="Choose a group",
                done_cta="Change who can build",
                done_href="/admin/access?capability=data_app_authoring",
            )
        )
    return steps


def resolve_journey() -> dict:
    """The guided setup chain for `/admin` — every count from existing repo
    reads, resolved inline (they are all COUNT/short-list shaped).

    Returns ``{"setup": {...}}`` where ``setup`` carries the ordered steps,
    the progress fraction, and a one-line summary for the graduated state.
    ``setup`` is None only when the whole build raised; individual steps whose
    area is unreadable survive as ``failed`` so a broken check never reads as
    a healthy chain.
    """
    try:
        data = _safe("data", _area_data)
        people = _safe("people", _area_people)
        access = _safe("access", _area_access)
        steps = _build_steps(data, people, access)

        # The first not-done, not-failed step is where the CTA belongs; later
        # steps stay CTA-less so the panel reads as a sequence rather than six
        # simultaneous alarms.
        current = next((s for s in steps if not s["done"] and not s["failed"]), None)
        for i, s in enumerate(steps, start=1):
            s["n"] = i
            s["current"] = s is current
            s["state"] = "done" if s["done"] else ("current" if s["current"] else "later")

        done_count = sum(1 for s in steps if s["done"])
        d, p, a = data or {}, people or {}, access or {}
        setup = {
            "steps": steps,
            "complete": done_count == len(steps),
            "done_count": done_count,
            "total": len(steps),
            "summary": (
                f"{p.get('people', 0)} {_plural(p.get('people', 0), 'person', 'people')} · "
                f"{d.get('tables', 0)} {_plural(d.get('tables', 0), 'table', 'tables')} in "
                f"{d.get('packages', 0)} {_plural(d.get('packages', 0), 'package', 'packages')} · "
                f"{a.get('shared', 0)} shared"
            ),
        }
    except Exception:
        logger.exception("admin journey: setup chain failed to resolve")
        setup = None
    return {"setup": setup}
