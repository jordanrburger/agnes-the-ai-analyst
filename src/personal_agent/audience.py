from __future__ import annotations

import logging

from src.personal_agent.settings import feature_enabled, setting

log = logging.getLogger(__name__)

SWITCH_OFF = "switch_off"
AUDIENCE = "audience"
DISABLED_CODE = "personal_artifact_agent_disabled"
NOT_AVAILABLE_CODE = "personal_artifact_agent_not_available"

_checked_group_names: set[str] = set()


def _report_unknown(configured: list[str]) -> None:
    pending = [name for name in configured if name.casefold() not in _checked_group_names]
    if not pending:
        return
    try:
        from src.repositories import user_groups_repo

        known = {str(group["name"]).casefold() for group in user_groups_repo().list_all()}
    except Exception:
        log.warning("personal agent audience: could not list groups", exc_info=True)
        return
    for name in pending:
        _checked_group_names.add(name.casefold())
        if name.casefold() not in known:
            log.warning("personal agent audience: group %r does not exist and is ignored", name)


def audience_decision(user_id: str) -> tuple[bool, str | None]:
    if not feature_enabled():
        return False, SWITCH_OFF
    include_names: list[str] = setting("include_groups")
    exclude_names: list[str] = setting("exclude_groups")
    if not include_names and not exclude_names:
        return True, None
    _report_unknown([*include_names, *exclude_names])
    include = {name.casefold() for name in include_names}
    exclude = {name.casefold() for name in exclude_names}
    from src.repositories import user_group_members_repo

    groups = (
        {str(name).casefold() for name in user_group_members_repo().list_group_names_for_user(str(user_id))}
        if user_id
        else set()
    )
    included = bool(include & groups)
    excluded = bool(exclude & groups)
    if excluded and not (included and setting("group_precedence") == "include"):
        return False, AUDIENCE
    if include and not included:
        return False, AUDIENCE
    return True, None


def personal_agent_eligible(user_id: str) -> bool:
    return audience_decision(user_id)[0]


def eligible_people(user_ids: list[str]) -> list[str]:
    return [user_id for user_id in user_ids if personal_agent_eligible(user_id)]


def refusal_code(reason: str | None) -> str:
    return DISABLED_CODE if reason == SWITCH_OFF else NOT_AVAILABLE_CODE
