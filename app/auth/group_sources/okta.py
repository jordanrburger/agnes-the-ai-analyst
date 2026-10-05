from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from app.auth.group_sources import okta_config
from app.auth.group_sources.okta_client import OktaClient, OktaNotFound, OktaUnavailable
from app.auth.group_sources.okta_config import OktaConfig
from app.auth.group_sources.types import ExternalGroup, FetchResult, Groups, Unavailable, UserGone

SOURCE = "okta_sync"
ADDED_BY = "system:okta-sync"
GONE_STATUSES = frozenset({"SUSPENDED", "DEPROVISIONED"})

_lock = threading.Lock()
_factory: Callable[[str, str, str], OktaClient] | None = None
_clients: dict[tuple[str, str, str], OktaClient] = {}
_retired: list[OktaClient] = []


@dataclass(frozen=True)
class ProbeGroup:
    id: str
    name: str
    type: str
    mirrored: bool


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    error_code: str
    okta_user_id: str
    login: str
    groups: tuple[ProbeGroup, ...]


def _discard_clients() -> None:
    for client in _retired:
        client.close()
    _retired[:] = _clients.values()
    _clients.clear()


def _close_all_clients() -> None:
    _discard_clients()
    _discard_clients()


def set_client_factory(factory: Callable[[str, str, str], OktaClient] | None) -> None:
    global _factory
    with _lock:
        _factory = factory
        _close_all_clients()


def reset_clients() -> None:
    with _lock:
        _discard_clients()


def _client(cfg: OktaConfig, signing_key: str) -> OktaClient:
    from app.auth.group_sources import okta_keys

    key = (cfg.domain, cfg.client_id, okta_keys.public_jwk(signing_key)["kid"])
    with _lock:
        client = _clients.get(key)
        if client is None:
            _discard_clients()
            build = _factory or OktaClient
            client = build(cfg.domain, cfg.client_id, signing_key)
            _clients[key] = client
        return client


def configured() -> bool:
    cfg = okta_config.load()
    return cfg.enabled and cfg.complete


def _mirrored(cfg: OktaConfig, name: str, group_type: str) -> bool:
    return group_type != "BUILT_IN" and name.lower().startswith(cfg.group_prefix.lower())


def fetch(user_id: str, email: str) -> FetchResult:
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BindingConflictError

    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.enabled and cfg.complete else None
    if not signing_key:
        return Unavailable("not_configured")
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
    return Groups(
        tuple(ExternalGroup(key=f"okta:{g.id}", label=g.name) for g in groups if _mirrored(cfg, g.name, g.type))
    )


def _apply(user_id: str, email: str) -> str:
    from app.auth.group_sources.apply import apply_fetch
    from src.repositories import group_sync_state_repo

    started = group_sync_state_repo().db_now()
    return apply_fetch(SOURCE, ADDED_BY, user_id, fetch(user_id, email), started)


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
    return ProbeResult(
        True,
        "",
        hits[0].id,
        hits[0].login,
        tuple(ProbeGroup(g.id, g.name, g.type, _mirrored(cfg, g.name, g.type)) for g in groups),
    )
