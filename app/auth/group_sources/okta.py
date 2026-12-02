from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from dataclasses import dataclass, field
from functools import partial

from app.auth.group_sources import okta_config
from app.auth.group_sources.apply import admin_report_from_member_groups, owned_ensure
from app.auth.group_sources.okta_client import GROUPS_SCOPE, OktaClient, OktaMember, OktaNotFound, OktaUnavailable
from app.auth.group_sources.okta_client import SCOPE as USERS_SCOPE
from app.auth.group_sources.okta_config import OktaConfig
from app.auth.group_sources.group_labels import OKTA_ADDED_BY as ADDED_BY
from app.auth.group_sources.types import (
    AdminGroupReport,
    ExternalGroup,
    FetchResult,
    Groups,
    Unavailable,
    UserGone,
)
from src.directory.sync import ListedUser, ListingError, people_wanted

SOURCE = "okta_sync"
GONE_STATUSES = frozenset({"SUSPENDED", "DEPROVISIONED"})
LISTED_GROUPS_SWITCH = "okta_groups_upfront"

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_factory: Callable[[str, str, str], OktaClient] | None = None
_clients: dict[tuple, OktaClient] = {}
_retired: list[OktaClient] = []
_directory_clients: dict[tuple, OktaClient] = {}
_directory_retired: list[OktaClient] = []
_RETRY_SECONDS = 60


@dataclass
class _GroupData:
    name: str = ""
    by_address: dict[str, str] = field(default_factory=dict)
    ids: frozenset[str] = frozenset()
    gone: frozenset[str] = frozenset()
    loaded: bool = False
    attempted_at: float = 0.0
    read_at: float = 0.0
    error: str = ""
    member_count: int = 0
    people: dict[str, ListedUser] | None = None


_membership: dict[str, _GroupData] = {}
_listing: dict = {}


@dataclass(frozen=True)
class ProbeGroup:
    id: str
    name: str
    type: str
    mirrored: bool


@dataclass(frozen=True)
class GroupReport:
    id: str
    name: str
    member_count: int
    error_code: str


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    error_code: str
    okta_user_id: str
    login: str
    groups: tuple[ProbeGroup, ...]
    group_reports: tuple[GroupReport, ...] = ()
    discovery_path: str = ""
    listing_error: str = ""
    admin_group: AdminGroupReport | None = None


def _retire(clients: dict[tuple, OktaClient], retired: list[OktaClient]) -> None:
    for client in retired:
        client.close()
    retired[:] = clients.values()
    clients.clear()


def _discard_clients() -> None:
    _retire(_clients, _retired)
    _membership.clear()
    _listing.clear()


def _discard_every_client() -> None:
    _discard_clients()
    _retire(_directory_clients, _directory_retired)


def _close_all_clients() -> None:
    _discard_every_client()
    _discard_every_client()


def set_client_factory(factory: Callable[[str, str, str], OktaClient] | None) -> None:
    global _factory
    with _lock:
        _factory = factory
        _close_all_clients()


def reset_clients() -> None:
    with _lock:
        _discard_every_client()


def _client(cfg: OktaConfig, signing_key: str) -> OktaClient:
    from app.auth.group_sources import okta_keys

    key = (cfg.domain, cfg.client_id, okta_keys.public_jwk(signing_key)["kid"], cfg.group_centric)
    with _lock:
        client = _clients.get(key)
        if client is None:
            _discard_clients()
            build = _factory or OktaClient
            client = build(cfg.domain, cfg.client_id, signing_key)
            _clients[key] = client
        if cfg.group_centric:
            client.set_scope(GROUPS_SCOPE)
        return client


def directory_client(cfg: OktaConfig, signing_key: str) -> OktaClient:
    from app.auth.group_sources import okta_keys
    from src.directory.sync import source_settings

    base_url = source_settings("okta").base_url
    if not cfg.group_centric and not base_url:
        return _client(cfg, signing_key)
    key = (cfg.domain, cfg.client_id, okta_keys.public_jwk(signing_key)["kid"], base_url)
    with _lock:
        client = _directory_clients.get(key)
        if client is None:
            _retire(_directory_clients, _directory_retired)
            build = _factory or OktaClient
            client = build(cfg.domain, cfg.client_id, signing_key)
            if base_url:
                client.set_base_url(base_url)
            client.set_scope(USERS_SCOPE)
            _directory_clients[key] = client
        return client


def configured() -> bool:
    cfg = okta_config.load()
    return cfg.enabled and cfg.complete


def _mirrored(cfg: OktaConfig, name: str, group_type: str) -> bool:
    return group_type != "BUILT_IN" and name.lower().startswith(cfg.group_prefix.lower())


def _read_group(client: OktaClient, group_id: str, name: str, *, people: bool = False) -> _GroupData:
    data = _membership.setdefault(group_id, _GroupData())
    data.attempted_at = time.monotonic()
    try:
        members = client.list_group_members(group_id)
    except OktaNotFound:
        _refuse(data, "group_not_found")
        return data
    except OktaUnavailable as exc:
        if exc.code == "role_missing":
            _refuse(data, "group_forbidden")
        else:
            data.error = exc.code
        return data
    active = [m for m in members if m.status not in GONE_STATUSES]
    data.by_address = {addr: m.id for m in active for addr in (m.login, m.email) if addr}
    data.ids = frozenset(m.id for m in active)
    data.gone = frozenset(m.id for m in members if m.status in GONE_STATUSES)
    data.member_count = len(active)
    data.people = _profiles(members) if people else None
    data.read_at = data.attempted_at
    data.loaded = True
    data.error = ""
    if name:
        data.name = name
    elif data.name in ("", group_id):
        try:
            data.name = client.get_group_name(group_id)
        except (OktaUnavailable, OktaNotFound):
            data.name = group_id
    return data


def _profiles(members: list[OktaMember]) -> dict[str, ListedUser]:
    from app.auth.group_sources import okta_people

    return {m.id: okta_people.listed_from(m.raw) for m in members}


def _refuse(data: _GroupData, code: str) -> None:
    data.loaded = False
    data.by_address = {}
    data.ids = frozenset()
    data.gone = frozenset()
    data.member_count = 0
    data.people = None
    data.error = code


def _discover(cfg: OktaConfig, client: OktaClient, now: float, force: bool) -> None:
    from app.auth.group_resync import RESYNC_INTERVAL_SECONDS

    key = (cfg.group_prefix, cfg.groups)
    if _listing.get("key") != key:
        _listing.clear()
    if "at" in _listing and not force:
        wait = _RETRY_SECONDS if _listing.get("error") else RESYNC_INTERVAL_SECONDS
        if now - _listing["at"] < wait:
            return
    _listing["at"] = now
    _listing["key"] = key
    if not cfg.group_prefix:
        _listing.update(error="", path="fallback", groups={gid: "" for gid in cfg.groups})
        return
    try:
        found = client.list_groups_by_prefix(cfg.group_prefix)
    except OktaUnavailable as exc:
        _listing["error"] = "group_listing_forbidden" if exc.code == "role_missing" else exc.code
        if cfg.groups:
            _listing.update(path="fallback", groups={gid: "" for gid in cfg.groups})
        elif _listing.get("path") != "discovery":
            _listing.pop("groups", None)
        return
    _listing.update(error="", path="discovery", groups={g.id: g.name for g in found})


def _group_data(
    cfg: OktaConfig, client: OktaClient, *, force: bool = False, people: bool = False
) -> list[tuple[str, _GroupData]]:
    from app.auth.group_resync import RESYNC_INTERVAL_SECONDS

    now = time.monotonic()
    with _lock:
        _discover(cfg, client, now, force)
        if not _listing.get("groups"):
            raise OktaUnavailable(_listing.get("error") or "no_groups_found")
        rows = []
        for group_id, name in _listing["groups"].items():
            data = _membership.get(group_id)
            wait = RESYNC_INTERVAL_SECONDS if data is not None and data.loaded and not data.error else _RETRY_SECONDS
            unread = people and data is not None and data.loaded and not data.error and data.people is None
            if force or data is None or unread or now - data.attempted_at >= wait:
                data = _read_group(client, group_id, name, people=people)
            rows.append((group_id, data))
        return rows


def mirrored_people(cfg: OktaConfig, signing_key: str) -> list[ListedUser]:
    rows = _group_data(cfg, _client(cfg, signing_key), people=True)
    read = [data.people for _, data in rows if data.loaded and data.people is not None]
    if not read:
        raise OktaUnavailable(next((data.error for _, data in rows if data.error), "no_groups_found"))
    found: dict[str, ListedUser] = {}
    for profiles in read:
        for okta_id, person in profiles.items():
            found.setdefault(okta_id, person)
    return list(found.values())


def _create_listed_groups(rows: list[tuple[str, _GroupData]]) -> None:
    from app.switches import switch_value

    if switch_value(LISTED_GROUPS_SWITCH) is not True:
        return
    with _lock:
        listed_at = _listing.get("at")
        if listed_at is None or _listing.get("created_at") == listed_at:
            return
        _listing["created_at"] = listed_at
    ensure = owned_ensure(SOURCE, ADDED_BY)
    for gid, data in rows:
        if not data.loaded:
            continue
        try:
            ensure(ExternalGroup(key=f"okta:{gid}", label=data.name or gid))
        except Exception:
            logger.warning("okta: listed group %s could not be created", gid, exc_info=True)


def _held_groups(user_id: str) -> dict[str, str]:
    from src.repositories import user_group_members_repo

    return {
        row["name"]: row.get("description") or ""
        for row in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if row.get("source") == SOURCE
    }


def _last_seen_gone(rows: list[tuple[str, _GroupData]], okta_id: str) -> bool:
    gone_at = max((data.read_at for _, data in rows if data.loaded and okta_id in data.gone), default=None)
    active_at = max((data.read_at for _, data in rows if data.loaded and okta_id in data.ids), default=None)
    return gone_at is not None and (active_at is None or gone_at >= active_at)


def _fetch_from_groups(cfg: OktaConfig, signing_key: str, user_id: str, email: str) -> FetchResult:
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BindingConflictError

    wanted = people_wanted("okta")
    since = time.monotonic()
    try:
        rows = _group_data(cfg, _client(cfg, signing_key), people=wanted)
    except OktaUnavailable as exc:
        return Unavailable(exc.code)
    _create_listed_groups(rows)
    repo = group_sync_state_repo()
    state = repo.get(user_id, SOURCE) or {}
    bound_id = state.get("external_id") if state.get("external_tenant") == cfg.domain else None
    address = email.strip().lower()
    candidates = {data.by_address[address] for _, data in rows if address in data.by_address}
    okta_id = bound_id
    if bound_id is None:
        if len(candidates) > 1:
            return Unavailable("ambiguous_login")
        okta_id = next(iter(candidates), None)
        if okta_id is not None:
            try:
                repo.link(user_id, SOURCE, external_id=okta_id, external_tenant=cfg.domain, login_at_link=address)
            except BindingConflictError:
                return Unavailable("binding_conflict")
    elif _last_seen_gone(rows, bound_id):
        return UserGone()
    elif bound_id not in {i for _, data in rows for i in data.ids} and candidates - {bound_id}:
        return UserGone(conflict=True)
    held = _held_groups(user_id)
    groups = []
    for gid, data in rows:
        key = f"okta:{gid}"
        if data.loaded:
            if okta_id is not None and okta_id in data.ids:
                groups.append(ExternalGroup(key=key, label=data.name or gid))
        elif key in held:
            groups.append(ExternalGroup(key=key, label=held[key] or data.name or gid))
    if not wanted:
        return Groups(tuple(groups))
    listed, age = _group_person(rows, okta_id, since)
    return Groups(tuple(groups), person=listed, person_age=age)


def _group_person(
    rows: list[tuple[str, _GroupData]], okta_id: str | None, since: float
) -> tuple[ListedUser | None, float]:
    if okta_id is None:
        return None, 0.0
    found = [data for _, data in rows if data.loaded and data.people is not None and okta_id in data.ids]
    if not found:
        return None, 0.0
    newest = max(found, key=lambda data: data.read_at)
    return (newest.people or {}).get(okta_id), max(0.0, since - newest.read_at)


def _user_groups(groups: tuple[ExternalGroup, ...], raw: dict | None) -> Groups:
    from app.auth.group_sources import okta_people

    if raw is None:
        return Groups(groups)
    try:
        return Groups(groups, person=okta_people.listed_from(raw))
    except (KeyError, TypeError):
        return Groups(groups, person_error=ListingError("bad_response"))


def fetch(user_id: str, email: str) -> FetchResult:
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BindingConflictError

    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.enabled and cfg.complete else None
    if not signing_key:
        return Unavailable("not_configured")
    if cfg.group_centric:
        return _fetch_from_groups(cfg, signing_key, user_id, email)
    repo = group_sync_state_repo()
    state = repo.get(user_id, SOURCE) or {}
    bound_id = state.get("external_id") if state.get("external_tenant") == cfg.domain else None
    try:
        client = _client(cfg, signing_key)
        if bound_id is None:
            hits = client.find_by_login(email)
            if not hits:
                return UserGone() if client.can_see_users() else Unavailable("role_missing")
            if len(hits) > 1:
                return Unavailable("ambiguous_login")
            okta_user = hits[0]
            try:
                repo.link(
                    user_id,
                    SOURCE,
                    external_id=okta_user.id,
                    external_tenant=cfg.domain,
                    login_at_link=okta_user.login,
                )
            except BindingConflictError:
                return Unavailable("binding_conflict")
        else:
            try:
                okta_user = client.get_user(bound_id)
            except OktaNotFound:
                if not client.can_see_users():
                    return Unavailable("role_missing")
                return UserGone(conflict=bool(client.find_by_login(email)))
        if okta_user.status in GONE_STATUSES:
            return UserGone()
        try:
            groups = client.list_groups(okta_user.id)
        except OktaNotFound:
            return UserGone() if client.can_see_users() else Unavailable("role_missing")
    except OktaUnavailable as exc:
        return Unavailable(exc.code)
    return _user_groups(
        tuple(ExternalGroup(key=f"okta:{g.id}", label=g.name) for g in groups if _mirrored(cfg, g.name, g.type)),
        okta_user.raw if people_wanted("okta") else None,
    )


def _apply(user_id: str, email: str) -> str:
    from app.auth.directory_sync import person
    from app.auth.group_sources.apply import apply_fetch
    from src.repositories import group_sync_state_repo

    cfg = okta_config.load()
    started = group_sync_state_repo().db_now()
    admin_key = f"okta:{cfg.admin_group}" if cfg.admin_group else None
    result = fetch(user_id, email)
    outcome = apply_fetch(SOURCE, ADDED_BY, user_id, result, started, admin_key=admin_key)
    if (
        outcome == "applied"
        and isinstance(result, Groups)
        and (result.person is not None or result.person_error is not None)
    ):
        person.hand_over(
            "okta",
            partial(person.known, result),
            proves_permission=not cfg.group_centric,
            read_at=started - timedelta(seconds=result.person_age),
        )
    return outcome


def _synced_names(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        row["name"]
        for row in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if row.get("source") == SOURCE
    }


def _state():
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BoundGroupSyncState

    return BoundGroupSyncState(group_sync_state_repo(), SOURCE)


def _eligible(user_id: str, state: dict | None) -> bool:
    from app.auth.group_resync import has_verified_sign_in

    return has_verified_sign_in(user_id)


def spec():
    from app.auth.group_resync import SourceSpec

    return SourceSpec(
        name=SOURCE,
        label="okta-group",
        configured=configured,
        state=_state,
        eligible=_eligible,
        ineligible_outcome="not_eligible",
        apply=_apply,
        synced_names=_synced_names,
        audited_outcomes=frozenset({"applied", "user_gone", "conflict"}),
        audit_params=lambda trigger, added, removed, outcome: {
            "source": SOURCE,
            "trigger": trigger,
            "added": added,
            "removed": removed,
            "outcome": outcome,
        },
    )


def probe(login: str, *, cfg: OktaConfig | None = None) -> ProbeResult:
    cfg = cfg or okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.complete else None
    if not signing_key:
        return ProbeResult(False, "not_configured", "", login, ())
    if cfg.group_centric:
        return _probe_groups(cfg, signing_key, login)
    try:
        client = _client(cfg, signing_key)
        hits = client.find_by_login(login)
        if not hits:
            code = "user_not_found" if client.can_see_users() else "role_missing"
            return ProbeResult(False, code, "", login, ())
        if len(hits) > 1:
            return ProbeResult(False, "ambiguous_login", "", login, ())
        groups = client.list_groups(hits[0].id)
    except OktaUnavailable as exc:
        return ProbeResult(False, exc.code, "", login, ())
    except OktaNotFound:
        return ProbeResult(False, "user_not_found", "", login, ())
    mine = tuple(ProbeGroup(g.id, g.name, g.type, _mirrored(cfg, g.name, g.type)) for g in groups)
    report = (
        admin_report_from_member_groups(cfg.admin_group, ((g.id, g.name, g.mirrored) for g in mine))
        if cfg.admin_group
        else None
    )
    return ProbeResult(True, "", hits[0].id, hits[0].login, mine, admin_group=report)


def _probe_groups(cfg: OktaConfig, signing_key: str, login: str) -> ProbeResult:
    try:
        rows = _group_data(cfg, _client(cfg, signing_key), force=True)
    except OktaUnavailable as exc:
        return ProbeResult(False, exc.code, "", login, (), listing_error=_listing.get("error", ""))
    reports = tuple(GroupReport(gid, data.name or gid, data.member_count, data.error) for gid, data in rows)
    address = login.strip().lower()
    mine = tuple(
        ProbeGroup(gid, data.name or gid, "OKTA_GROUP", True)
        for gid, data in rows
        if data.loaded and address in data.by_address
    )
    readable = any(data.loaded for _, data in rows)
    code = "" if readable else next((r.error_code for r in reports if r.error_code), "no_groups_found")
    return ProbeResult(
        readable,
        code,
        "",
        address,
        mine,
        reports,
        _listing.get("path", ""),
        _listing.get("error", ""),
        _admin_report_per_group(cfg, rows, {g.id for g in mine}),
    )


def _admin_report_per_group(
    cfg: OktaConfig, rows: list[tuple[str, _GroupData]], member_of: set[str]
) -> AdminGroupReport | None:
    if not cfg.admin_group:
        return None
    data = next((d for gid, d in rows if gid == cfg.admin_group), None)
    if data is None:
        return AdminGroupReport(cfg.admin_group, "", None, False, False, "admin_group_not_read")
    return AdminGroupReport(
        cfg.admin_group,
        data.name or cfg.admin_group,
        data.member_count if data.loaded else None,
        data.loaded,
        cfg.admin_group in member_of,
        data.error,
    )
