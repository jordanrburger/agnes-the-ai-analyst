from __future__ import annotations

import threading

from app.auth.group_sources import okta, okta_config, okta_keys
from app.auth.group_sources.okta_client import OktaClient, OktaNotFound, OktaProfile, OktaUnavailable
from app.auth.group_sources.okta_config import OktaConfig
from src.directory.sync import MISSING_SCOPE, ProfileGone, ProfileUnavailable, ReadResult, clean_profile

_lock = threading.Lock()
_clients: dict[tuple[str, str, str], OktaClient] = {}
_built_with: list[object] = [None]


def _close_clients() -> None:
    for client in _clients.values():
        client.close()
    _clients.clear()


def reset_clients() -> None:
    with _lock:
        _close_clients()


def _profile_client(cfg: OktaConfig, signing_key: str) -> OktaClient:
    if not cfg.group_centric:
        return okta._client(cfg, signing_key)
    key = (cfg.domain, cfg.client_id, okta_keys.public_jwk(signing_key)["kid"])
    factory = okta._factory
    with _lock:
        if factory is not _built_with[0]:
            _close_clients()
            _built_with[0] = factory
        client = _clients.get(key)
        if client is None:
            _close_clients()
            build = factory or OktaClient
            client = build(cfg.domain, cfg.client_id, signing_key)
            _clients[key] = client
        return client


def _okta_id(client: OktaClient, user_id: str, email: str, domain: str) -> str | ReadResult:
    from src.repositories import group_sync_state_repo

    state = group_sync_state_repo().get(user_id, okta.SOURCE) or {}
    if state.get("external_id") and state.get("external_tenant") == domain:
        return str(state["external_id"])
    hits = client.find_by_login(email)
    if not hits:
        return ProfileGone()
    if len(hits) > 1:
        return ProfileUnavailable("ambiguous_login")
    return hits[0].id


def _manager(client: OktaClient, profile: OktaProfile) -> str | None:
    if "@" in profile.manager_id:
        return profile.manager_id
    if profile.manager_id:
        try:
            boss = client.get_profile(profile.manager_id)
        except OktaNotFound:
            return None
        return boss.email or boss.login or None
    if "@" in profile.manager:
        return profile.manager
    return None


def read(user_id: str, email: str) -> ReadResult:
    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.enabled and cfg.complete else None
    if not signing_key:
        return ProfileUnavailable("not_configured")
    try:
        client = _profile_client(cfg, signing_key)
        okta_id = _okta_id(client, user_id, email, cfg.domain)
        if not isinstance(okta_id, str):
            return okta_id
        try:
            profile = client.get_profile(okta_id)
        except OktaNotFound:
            return ProfileGone()
        if profile.status in okta.GONE_STATUSES:
            return ProfileGone()
        manager = _manager(client, profile)
    except OktaUnavailable as exc:
        return ProfileUnavailable(exc.code, MISSING_SCOPE["okta"] if exc.code == "scope_not_granted" else None)
    return clean_profile(
        profile.id,
        unit_path=[profile.department] if profile.department else None,
        manager=manager,
        title=profile.title,
        name=profile.display_name,
    )
