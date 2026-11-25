from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from app.auth.group_sources import entra_config
from app.auth.group_sources.apply import admin_report_from_member_groups
from app.auth.group_sources.entra_client import EntraGroup, EntraUser, GraphClient, GraphNotFound, GraphUnavailable
from app.auth.group_sources.entra_config import EntraConfig
from app.auth.group_sources.group_labels import entra_description
from app.auth.group_sources.types import AdminGroupReport, ExternalGroup, FetchResult, Groups, Unavailable, UserGone
from app.auth.microsoft_group_sync import MICROSOFT_SYNC_SENTINEL
from src.directory.sync import ListedUser, ListingError, listing_error, people_wanted
from src.entra_identity import entra_group_name

logger = logging.getLogger(__name__)

SOURCE = "microsoft_sync"
ADDED_BY = MICROSOFT_SYNC_SENTINEL
ADOPTED_CREATORS = frozenset({MICROSOFT_SYNC_SENTINEL, "system:sharepoint-acl-sync"})
SSO_PROVIDER_TYPE = "entra_oidc"

_lock = threading.Lock()
_factory: Callable[[str, str, str], GraphClient] | None = None
_clients: dict[tuple, GraphClient] = {}
_directory_clients: dict[tuple, GraphClient] = {}


@dataclass(frozen=True)
class ProbeGroup:
    id: str
    name: str
    mirrored: bool


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    error_code: str
    entra_user_id: str
    login: str
    groups: tuple[ProbeGroup, ...]
    admin_group: AdminGroupReport | None = None


def _close(clients: dict[tuple, GraphClient]) -> None:
    for client in clients.values():
        client.close()
    clients.clear()


def _close_all_clients() -> None:
    _close(_clients)
    _close(_directory_clients)


def set_client_factory(factory: Callable[[str, str, str], GraphClient] | None) -> None:
    global _factory
    with _lock:
        _factory = factory
        _close_all_clients()


def reset_clients() -> None:
    with _lock:
        _close_all_clients()


def _secret_fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()[:16]


def _client(cfg: EntraConfig, secret: str) -> GraphClient:
    key = (cfg.tenant_id, cfg.client_id, _secret_fingerprint(secret))
    with _lock:
        client = _clients.get(key)
        if client is None:
            _close(_clients)
            build = _factory or GraphClient
            client = build(cfg.tenant_id, cfg.client_id, secret)
            _clients[key] = client
        return client


def directory_client(cfg: EntraConfig, secret: str) -> GraphClient:
    from src.directory.sync import source_settings

    endpoints = source_settings("entra")
    if not endpoints.base_url and not endpoints.login_url:
        return _client(cfg, secret)
    key = (cfg.tenant_id, cfg.client_id, _secret_fingerprint(secret), endpoints.base_url, endpoints.login_url)
    with _lock:
        client = _directory_clients.get(key)
        if client is None:
            _close(_directory_clients)
            build = _factory or GraphClient
            client = build(cfg.tenant_id, cfg.client_id, secret)
            client.set_endpoints(endpoints.base_url, endpoints.login_url)
            _directory_clients[key] = client
        return client


def configured() -> bool:
    cfg = entra_config.load()
    return cfg.enabled and cfg.complete


def _label(group: EntraGroup) -> str:
    return (group.mail or group.display_name or group.id).strip()


def _mirrored(cfg: EntraConfig, group: EntraGroup) -> bool:
    return _label(group).lower().startswith(cfg.group_prefix.lower())


def _description(group: EntraGroup) -> str:
    return entra_description(_label(group), group.id)


def _external_group(group: EntraGroup) -> ExternalGroup:
    return ExternalGroup(key=entra_group_name(group.id), label=_description(group))


def _sso_identity(user_id: str) -> tuple[str, str] | None:
    from src.repositories import RequiresPostgresBackend, user_external_identities_repo

    try:
        identity = user_external_identities_repo().get_by_user_id(user_id)
    except RequiresPostgresBackend:
        return None
    if not identity or identity.get("provider_type") != SSO_PROVIDER_TYPE:
        return None
    return str(identity.get("tenant_id") or "").lower(), str(identity.get("subject") or "")


def _oid_from_sign_in(user_id: str, tenant_id: str) -> str | None:
    identity = _sso_identity(user_id)
    if identity is None or identity[0] != tenant_id or not identity[1]:
        return None
    return identity[1]


def _signs_in_elsewhere(user_id: str, state: dict, tenant_id: str) -> bool:
    bound_tenant = str(state.get("external_tenant") or "").lower()
    if bound_tenant and bound_tenant != tenant_id:
        return True
    identity = _sso_identity(user_id)
    return identity is not None and identity[0] != tenant_id


def note_sign_in(user_id: str, claims: dict, email: str) -> None:
    from src.repositories import RequiresPostgresBackend, group_sync_state_repo
    from src.repositories.group_sync_state_pg import BindingConflictError

    object_id = str(claims.get("oid") or "").strip().lower()
    tenant_id = str(claims.get("tid") or "").strip().lower()
    if not object_id or not tenant_id:
        return
    try:
        repo = group_sync_state_repo()
    except RequiresPostgresBackend:
        return
    try:
        current = repo.get(user_id, SOURCE) or {}
        if (current.get("external_id"), current.get("external_tenant")) == (object_id, tenant_id):
            return
        repo.link(user_id, SOURCE, external_id=object_id, external_tenant=tenant_id, login_at_link=email)
    except BindingConflictError:
        logger.warning("entra group source: user %s signed in with an Entra identity bound to another account", user_id)
    except Exception:
        logger.warning("entra group source: could not record the Entra identity of user %s", user_id, exc_info=True)


def _person_from(record: dict) -> tuple[ListedUser | None, ListingError | None]:
    from app.auth.group_sources import entra_people

    try:
        return entra_people.listed_from(record, full=True), None
    except (KeyError, TypeError):
        return None, ListingError("bad_response")


def _read_person(client: GraphClient, object_id: str) -> tuple[ListedUser | None, ListingError | None]:
    try:
        return _person_from(client.get_listing_record(object_id))
    except GraphUnavailable as exc:
        return None, listing_error("entra", exc.code, exc.detail)
    except GraphNotFound:
        return None, None


def _read_user(
    client: GraphClient, object_id: str, wanted: bool
) -> tuple[EntraUser, ListedUser | None, ListingError | None]:
    if not wanted:
        return client.get_user(object_id), None, None
    try:
        record = client.get_listing_record(object_id)
    except GraphUnavailable as exc:
        return client.get_user(object_id), None, listing_error("entra", exc.code, exc.detail)
    try:
        entra_user = GraphClient.user_from(record)
    except (KeyError, TypeError):
        return client.get_user(object_id), None, ListingError("bad_response")
    return (entra_user, *_person_from(record))


def fetch(user_id: str, email: str) -> FetchResult:
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BindingConflictError

    cfg = entra_config.load()
    secret = entra_config.client_secret() if cfg.enabled and cfg.complete else None
    if not secret:
        return Unavailable("not_configured")
    repo = group_sync_state_repo()
    state = repo.get(user_id, SOURCE) or {}
    bound_id = state.get("external_id") if state.get("external_tenant") == cfg.tenant_id else None
    wanted = people_wanted("entra")
    person: ListedUser | None = None
    person_error: ListingError | None = None
    try:
        client = _client(cfg, secret)
        if bound_id is None:
            known_id = _oid_from_sign_in(user_id, cfg.tenant_id)
            if known_id is None:
                hits = client.find_by_login(email)
                if not hits:
                    return UserGone()
                if len(hits) > 1:
                    return Unavailable("ambiguous_login")
                entra_user = hits[0]
            else:
                try:
                    entra_user, person, person_error = _read_user(client, known_id, wanted)
                except GraphNotFound:
                    return UserGone()
            try:
                repo.link(
                    user_id,
                    SOURCE,
                    external_id=entra_user.id,
                    external_tenant=cfg.tenant_id,
                    login_at_link=entra_user.user_principal_name or email,
                )
            except BindingConflictError:
                return Unavailable("binding_conflict")
            if wanted and known_id is None:
                person, person_error = _read_person(client, entra_user.id)
        else:
            try:
                entra_user, person, person_error = _read_user(client, bound_id, wanted)
            except GraphNotFound:
                return UserGone(conflict=bool(client.find_by_login(email)))
        if not entra_user.account_enabled:
            return UserGone()
        try:
            groups = client.list_groups(entra_user.id)
        except GraphNotFound:
            return UserGone()
    except GraphUnavailable as exc:
        return Unavailable(exc.code)
    return Groups(
        tuple(_external_group(g) for g in groups if _mirrored(cfg, g)), person=person, person_error=person_error
    )


def _ensure_group(group: ExternalGroup) -> dict | None:
    from src.repositories import user_groups_repo

    groups = user_groups_repo()
    row = groups.get_by_name(group.key) or groups.ensure(group.key, description=group.label, created_by=ADDED_BY)
    if row is None or row.get("created_by") not in ADOPTED_CREATORS:
        logger.warning("entra group source: group %s was not created by a directory sync; skipped", group.key)
        return None
    return row


def sign_in_admin_group(user_id: str) -> str | None:
    from src.repositories import RequiresPostgresBackend, group_sync_state_repo

    cfg = entra_config.load()
    if not (cfg.enabled and cfg.admin_group):
        return None
    try:
        state = group_sync_state_repo().get(user_id, SOURCE) or {}
    except RequiresPostgresBackend:
        return None
    if _signs_in_elsewhere(user_id, state, cfg.tenant_id):
        return None
    return cfg.admin_group


def _apply(user_id: str, email: str) -> str:
    from app.auth.directory_sync import person
    from app.auth.group_sources.apply import apply_fetch
    from src.repositories import group_sync_state_repo

    repo = group_sync_state_repo()
    cfg = entra_config.load()
    if _signs_in_elsewhere(user_id, repo.get(user_id, SOURCE) or {}, cfg.tenant_id):
        repo.record(user_id, SOURCE, "other_tenant", applied=False)
        return "other_tenant"
    started = repo.db_now()
    admin_key = entra_group_name(cfg.admin_group) if cfg.admin_group else None
    result = fetch(user_id, email)
    outcome = apply_fetch(SOURCE, ADDED_BY, user_id, result, started, ensure=_ensure_group, admin_key=admin_key)
    if (
        outcome == "applied"
        and isinstance(result, Groups)
        and (result.person is not None or result.person_error is not None)
    ):
        person.hand_over("entra", partial(person.known, result), proves_permission=True, read_at=started)
    return outcome


def _held_rows(user_id: str) -> list[dict]:
    from src.repositories import user_group_members_repo

    return [
        row for row in user_group_members_repo().list_groups_with_meta_for_user(user_id) if row.get("source") == SOURCE
    ]


def _synced_names(user_id: str) -> set[str]:
    return {row["name"] for row in _held_rows(user_id)}


def _state():
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BoundGroupSyncState

    return BoundGroupSyncState(group_sync_state_repo(), SOURCE)


def _eligible(user_id: str, state: dict | None) -> bool:
    from app.auth.group_resync import has_verified_sign_in

    if state and state.get("external_id"):
        return True
    if has_verified_sign_in(user_id):
        return True
    return bool(_held_rows(user_id))


def spec():
    from app.auth.group_resync import SourceSpec

    return SourceSpec(
        name=SOURCE,
        label="entra-group",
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


def probe(login: str, *, cfg: EntraConfig | None = None) -> ProbeResult:
    cfg = cfg or entra_config.load()
    secret = entra_config.client_secret() if cfg.complete else None
    if not secret:
        return ProbeResult(False, "not_configured", "", login, ())
    try:
        client = _client(cfg, secret)
        hits = client.find_by_login(login)
        if not hits:
            return ProbeResult(False, "user_not_found", "", login, ())
        if len(hits) > 1:
            return ProbeResult(False, "ambiguous_login", "", login, ())
        entra_user = hits[0]
        if not entra_user.account_enabled:
            return ProbeResult(False, "account_disabled", entra_user.id, login, ())
        groups = client.list_groups(entra_user.id)
    except GraphUnavailable as exc:
        return ProbeResult(False, exc.code, "", login, ())
    except GraphNotFound:
        return ProbeResult(False, "user_not_found", "", login, ())
    mine = tuple(ProbeGroup(g.id, _label(g), _mirrored(cfg, g)) for g in groups)
    report = (
        admin_report_from_member_groups(cfg.admin_group, ((g.id, g.name, g.mirrored) for g in mine))
        if cfg.admin_group
        else None
    )
    return ProbeResult(True, "", entra_user.id, entra_user.user_principal_name or login, mine, admin_group=report)
