from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from src.wallet.refusals import Refusal, WalletRefused

if TYPE_CHECKING:
    from app.api.wallet_caller import WalletCaller
    from src.repositories.wallet_access_pg import SharingResult
    from src.wallet.control_audit import ControlAudit

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SharingSpec:
    everyone: bool
    group_ids: frozenset[str]


@dataclass(frozen=True)
class AuthorizationBasis:
    kind: str
    group_ids: frozenset[str]


class AccessDenied(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _repo() -> Any:
    from src.repositories import wallet_access_repo

    return wallet_access_repo()


def _groups(user_id: str) -> frozenset[str]:
    from app.auth.access import _user_group_ids

    return frozenset(_user_group_ids(user_id))


def _user_active(user_id: str) -> bool:
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    return bool(user) and bool(user.get("active", True))


def _is_person(user_id: str) -> bool:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    return is_person(users_repo().get_by_id(user_id))


def is_manager(access: dict, caller: WalletCaller) -> bool:
    if caller.agent_id is not None:
        return caller.agent_id == access["buying_agent_id"] and caller.funding_user_id == access["funding_user_id"]
    return caller.human and caller.user_id == access["funding_user_id"]


def parse_sharing(values: Iterable[str]) -> SharingSpec:
    everyone = False
    groups: set[str] = set()
    for value in values:
        if value == "self":
            continue
        if value == "everyone":
            everyone = True
            continue
        group_id = value.removeprefix("group:") if value.startswith("group:") else ""
        if group_id and group_id == group_id.strip():
            groups.add(group_id)
            continue
        raise ValueError(f"invalid sharing value: {value!r}")
    return SharingSpec(everyone=everyone, group_ids=frozenset(groups))


def check_reach(funding_user_id: str, spec: SharingSpec) -> None:
    if spec.group_ids and not spec.group_ids <= _groups(funding_user_id):
        raise WalletRefused(Refusal.sharing_beyond_reach)


def _sharing_outcome(result: SharingResult) -> SharingResult:
    if not result.ok:
        raise WalletRefused(Refusal(result.refusal or Refusal.access_not_found))
    return result


def set_sharing(access_id: str, spec: SharingSpec, caller: WalletCaller) -> SharingResult:
    repo = _repo()
    access = repo.get_access(access_id)
    if access is None:
        raise WalletRefused(Refusal.access_not_found)
    if not is_manager(access, caller):
        raise WalletRefused(Refusal.not_access_manager)
    funding_user_id = access["funding_user_id"]
    if not _user_active(funding_user_id):
        raise WalletRefused(Refusal.sharing_beyond_reach)
    return _sharing_outcome(
        repo.apply_sharing(
            access_id,
            spec_everyone=spec.everyone,
            spec_group_ids=spec.group_ids,
            by=caller.user_id,
            actor="manager",
            lock=False,
            reach_group_ids=_groups(funding_user_id),
        )
    )


def finance_narrow(access_id: str, spec: SharingSpec, by: str, *, audit: ControlAudit | None = None) -> SharingResult:
    return _sharing_outcome(
        _repo().apply_sharing(
            access_id,
            spec_everyone=spec.everyone,
            spec_group_ids=spec.group_ids,
            by=by,
            actor="finance",
            lock=True,
            reach_group_ids=None,
            audit=audit,
        )
    )


def finance_unlock(access_id: str, *, audit: ControlAudit | None = None) -> bool:
    return bool(_repo().unlock_sharing(access_id, audit=audit))


def finance_revoke(access_id: str, by: str, reason: str, *, audit: ControlAudit | None = None) -> bool:
    from src.wallet import access_provision

    revoked = bool(_repo().revoke(access_id, by, reason, audit=audit))
    try:
        access_provision.sync_projection(access_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("purchased access projection sync after revoke failed (%s)", type(exc).__name__)
    return revoked


def _check_state(access: dict, now: datetime) -> None:
    status = access["status"]
    if status == "revoked":
        raise AccessDenied("access_revoked")
    expires_at = access.get("expires_at")
    if status == "expired" or (status == "active" and expires_at is not None and expires_at <= now):
        raise AccessDenied("access_expired")
    if status != "active" or not _user_active(access["funding_user_id"]):
        raise AccessDenied("access_not_active")


def _scope_ids(caller: WalletCaller) -> Any:
    from app.api.mcp_policy import connection_scope_ids

    return connection_scope_ids(caller.authority)


@dataclass(frozen=True)
class _Lookups:
    groups: Callable[[str], frozenset[str]]
    is_person: Callable[[str], bool]
    scope_ids: Callable[[WalletCaller], Any]


_DIRECT = _Lookups(
    groups=lambda user_id: _groups(user_id),
    is_person=lambda user_id: _is_person(user_id),
    scope_ids=lambda caller: _scope_ids(caller),
)


def _memoized() -> _Lookups:
    scope: list[Any] = []

    def scope_once(caller: WalletCaller) -> Any:
        if not scope:
            scope.append(_scope_ids(caller))
        return scope[0]

    return _Lookups(groups=functools.cache(_groups), is_person=functools.cache(_is_person), scope_ids=scope_once)


def _share_basis(access: dict, caller: WalletCaller, lookups: _Lookups = _DIRECT) -> AuthorizationBasis:
    if access["share_everyone"] and lookups.is_person(str(caller.funding_user_id)):
        return AuthorizationBasis("everyone", frozenset())
    access_groups = frozenset(access.get("group_ids") or ())
    if access_groups:
        candidates = lookups.groups(str(caller.funding_user_id)) & access_groups
        shared = candidates & lookups.groups(access["funding_user_id"]) if candidates else frozenset()
        if shared:
            return AuthorizationBasis("group", shared)
    raise AccessDenied("access_not_shared_with_you")


def _reach_basis(access: dict, caller: WalletCaller, lookups: _Lookups = _DIRECT) -> AuthorizationBasis:
    if is_manager(access, caller):
        return AuthorizationBasis("owner", frozenset())
    if not caller.funding_user_id:
        raise AccessDenied("caller_unresolved")
    basis = _share_basis(access, caller, lookups)
    if caller.agent_id is not None:
        scope = lookups.scope_ids(caller)
        if scope is not None and access["mcp_source_id"] not in scope:
            raise AccessDenied("connection_not_in_scope")
    return basis


def reachable_accesses(accesses: Iterable[dict], caller: WalletCaller) -> list[tuple[dict, bool]]:
    lookups = _memoized()
    kept: list[tuple[dict, bool]] = []
    for access in accesses:
        try:
            basis = _reach_basis(access, caller, lookups)
        except AccessDenied:
            continue
        kept.append((access, basis.kind == "owner"))
    return kept


def within_reach(access: dict, caller: WalletCaller) -> bool:
    try:
        _reach_basis(access, caller)
    except AccessDenied:
        return False
    return True


def authorize_call(
    access: dict, caller: WalletCaller, now: datetime, *, finance_test: bool = False
) -> AuthorizationBasis:
    _check_state(access, now)
    if finance_test:
        if caller.agent_id is not None or not caller.human:
            raise AccessDenied("caller_unresolved")
        return AuthorizationBasis("finance", frozenset())
    return _reach_basis(access, caller)


def usable_accesses(caller: WalletCaller, adapter: str | None = None, now: datetime | None = None) -> list[dict]:
    from src.wallet.access_adapters import ADAPTERS, adapter_for

    keys = [adapter_for(adapter).key] if adapter is not None else list(ADAPTERS)
    moment = now or datetime.now(UTC)
    repo = _repo()
    usable: list[tuple[bool, datetime, dict]] = []
    for key in keys:
        for access in repo.list_accesses(adapter=key, statuses={"active"}):
            try:
                basis = authorize_call(access, caller, moment)
            except AccessDenied:
                continue
            row = dict(access)
            row["authorization"] = {"kind": basis.kind, "group_ids": sorted(basis.group_ids)}
            usable.append((basis.kind == "owner", access["expires_at"] or moment, row))
    usable.sort(key=lambda item: (not item[0], -item[1].timestamp(), item[2]["id"]))
    return [row for _owner, _expires, row in usable]
