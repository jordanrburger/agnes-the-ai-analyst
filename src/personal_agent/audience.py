from __future__ import annotations

import logging
from dataclasses import dataclass

from src.personal_agent.settings import feature_enabled, include_wins, setting

log = logging.getLogger(__name__)

SWITCH_OFF = "switch_off"
AUDIENCE = "audience"
SERVICE_ACCOUNT = "service_account"
DISABLED_CODE = "personal_artifact_agent_disabled"
NOT_AVAILABLE_CODE = "personal_artifact_agent_not_available"

_checked_group_names: set[str] = set()


def _report_unknown(configured: list[str]) -> None:
    pending = [name for name in configured if name.lower() not in _checked_group_names]
    if not pending:
        return
    try:
        from src.repositories import user_groups_repo

        known = {str(group["name"]).lower() for group in user_groups_repo().list_all()}
    except Exception:
        log.warning("personal agent audience: could not list groups", exc_info=True)
        return
    for name in pending:
        _checked_group_names.add(name.lower())
        if name.lower() not in known:
            log.warning("personal agent audience: group %r does not exist and is ignored", name)


@dataclass(frozen=True)
class AudienceFilter:
    include: frozenset[str]
    exclude: frozenset[str]
    include_wins: bool

    @property
    def everyone(self) -> bool:
        return not self.include and not self.exclude


def audience_filter() -> AudienceFilter:
    include_names: list[str] = setting("include_groups")
    exclude_names: list[str] = setting("exclude_groups")
    if include_names or exclude_names:
        _report_unknown([*include_names, *exclude_names])
    return AudienceFilter(
        include=frozenset(name.lower() for name in include_names),
        exclude=frozenset(name.lower() for name in exclude_names),
        include_wins=include_wins(),
    )


def _service_account(user_id: str) -> bool:
    if not user_id:
        return False
    from src.repositories import users_repo
    from src.request_memo import memoized_read
    from src.service_accounts import is_service_account

    key = str(user_id)
    repo = users_repo()
    return is_service_account(memoized_read(("user_row", key), lambda: repo.get_by_id(key), tables=("users",), on=repo))


def audience_decision(user_id: str) -> tuple[bool, str | None]:
    if not feature_enabled():
        return False, SWITCH_OFF
    return in_audience(user_id)


def in_audience(user_id: str) -> tuple[bool, str | None]:
    if _service_account(user_id):
        return False, SERVICE_ACCOUNT
    rule = audience_filter()
    if rule.everyone:
        return True, None
    from src.repositories import user_group_members_repo

    groups = (
        {str(name).lower() for name in user_group_members_repo().list_group_names_for_user(str(user_id))}
        if user_id
        else set()
    )
    included = bool(rule.include & groups)
    excluded = bool(rule.exclude & groups)
    if excluded and not (included and rule.include_wins):
        return False, AUDIENCE
    if rule.include and not included:
        return False, AUDIENCE
    return True, None


def personal_agent_eligible(user_id: str) -> bool:
    return audience_decision(user_id)[0]


def eligible_people(user_ids: list[str]) -> list[str]:
    return [user_id for user_id in user_ids if personal_agent_eligible(user_id)]


def refusal_code(reason: str | None) -> str:
    return DISABLED_CODE if reason == SWITCH_OFF else NOT_AVAILABLE_CODE
