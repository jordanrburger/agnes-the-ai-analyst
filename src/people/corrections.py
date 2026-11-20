from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from src.directory.names import display_name, with_directory_names
from src.people.place import person_ref
from src.people.text import PATH_JOIN, split_path
from src.repositories import directory_repo, users_repo
from src.service_accounts import is_person
from src.user_identity import normalize_email

REPORTS_PER_DAY = 10
REPORT_WINDOW = timedelta(hours=24)
EMAIL_ADDRESS = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+")
FIELDS = ("manager", "unit", "title", "name", "other")


class CorrectionNotApplicable(Exception):
    pass


class CorrectionManagerRefused(Exception):
    def __init__(self, error: str, message: str) -> None:
        super().__init__(message)
        self.error = error
        self.message = message


def check_manager(about_email: str, proposed: str) -> None:
    manager = normalize_email(proposed)
    if manager == normalize_email(about_email):
        raise CorrectionManagerRefused(
            "correction_manager_is_self", f"{manager} cannot be their own manager, so this report cannot be applied."
        )
    if not known_person(manager):
        raise CorrectionManagerRefused(
            "correction_manager_unknown",
            f"Nobody with the email {manager} is in the directory or has an account, so it cannot become a manager.",
        )


def current_value(field: str, attrs: dict[str, Any] | None) -> str | None:
    if not attrs:
        return None
    if field == "manager":
        return attrs.get("manager_email")
    if field == "title":
        return attrs.get("title")
    if field == "name":
        return attrs.get("name")
    if field == "unit":
        path = attrs.get("unit_path") or []
        return PATH_JOIN.join(path) if path else attrs.get("unit")
    return None


def current_source(field: str, attrs: dict[str, Any] | None) -> str | None:
    if not attrs:
        return None
    column = CORRECTED_FIELD.get(field)
    return ((attrs.get("filled_from") or {}).get(column) if column else None) or attrs.get("source")


def _account_ref(user_id: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    account = users_repo().get_by_id(user_id)
    if account is None:
        return {"email": "", "user_id": user_id, "name": None}
    return person_ref(account.get("email"), account.get("id"), account.get("name"))


def _email_ref(email: str) -> dict[str, Any]:
    account = users_repo().get_by_email_ci(email)
    return person_ref(email, account.get("id") if account else None, account.get("name") if account else None)


def _joined_ref(user_id: str | None, email: str | None, name: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    return person_ref(email, user_id, name) if email is not None else {"email": "", "user_id": user_id, "name": None}


def correction_out(row: dict[str, Any], attrs: dict[str, Any] | None = None) -> dict[str, Any]:
    if attrs is None:
        attrs = directory_repo().get(row["about_email"])
    if row.get("_joined"):
        reporter = _joined_ref(row["reporter_user_id"], row.get("reporter_email"), row.get("reporter_name"))
        about = person_ref(row["about_email"], row.get("about_user_id"), row.get("about_name"))
        decided_by = _joined_ref(row.get("decided_by"), row.get("decider_email"), row.get("decider_name"))
        confirmed_by = _joined_ref(row.get("confirmed_by"), row.get("confirmer_email"), row.get("confirmer_name"))
    else:
        reporter = _account_ref(row["reporter_user_id"])
        about = _email_ref(row["about_email"])
        decided_by = _account_ref(row.get("decided_by"))
        confirmed_by = _account_ref(row.get("confirmed_by"))
    current = current_value(row["field"], attrs)
    manager = row["field"] == "manager"
    proposed_email = normalize_email(row["proposed"]) if manager and "@" in row["proposed"] else ""
    return {
        "id": row["id"],
        "reporter": reporter or person_ref(None, row["reporter_user_id"], None),
        "about": about,
        "field": row["field"],
        "current": current,
        "current_source": current_source(row["field"], attrs),
        "proposed": row["proposed"],
        "current_manager": _email_ref(normalize_email(current)) if manager and current else None,
        "proposed_manager": _email_ref(proposed_email) if proposed_email else None,
        "note": row.get("note"),
        "state": row["state"],
        "decided_by": decided_by,
        "decided_at": row.get("decided_at"),
        "confirmed_by": confirmed_by,
        "confirmed_at": row.get("confirmed_at"),
        "created_at": row["created_at"],
    }


def with_names(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with_directory_names(
        item.get(key)
        for item in items
        for key in ("reporter", "about", "decided_by", "confirmed_by", "current_manager", "proposed_manager")
    )
    return items


def account_name(email: str) -> str | None:
    account = users_repo().get_by_email_ci(email)
    return display_name(account.get("name"), None) if account else None


def is_email_address(value: str) -> bool:
    return EMAIL_ADDRESS.fullmatch(normalize_email(value)) is not None


def known_person(email: str) -> bool:
    return directory_repo().get(email) is not None or users_repo().get_by_email_ci(email) is not None


def reportable_person(email: str, *, may_see_hidden: bool) -> bool:
    account = users_repo().get_by_email_ci(email)
    if directory_repo().get(email) is None and account is None:
        return False
    if may_see_hidden:
        return True
    from src.people.hidden import hidden_people, is_hidden

    return not is_hidden({"email": email, "user_id": (account or {}).get("id")}, hidden_people())


def report_window_start(now: datetime) -> datetime:
    return now - REPORT_WINDOW


CORRECTED_FIELD = {"manager": "manager_email", "title": "title", "unit": "unit", "name": "name"}


def applied_attributes(field: str, proposed: str, attrs: dict[str, Any] | None) -> dict[str, Any]:
    values: dict[str, Any] = {
        "unit": (attrs or {}).get("unit"),
        "unit_path": (attrs or {}).get("unit_path"),
        "manager_email": (attrs or {}).get("manager_email"),
        "title": (attrs or {}).get("title"),
        "name": (attrs or {}).get("name"),
    }
    if field == "manager":
        manager = normalize_email(proposed)
        if not is_email_address(manager):
            raise CorrectionNotApplicable("the proposed manager is not an email address")
        values["manager_email"] = manager
    elif field == "title":
        values["title"] = proposed.strip()
    elif field == "name":
        name = proposed.strip()
        if not name:
            raise CorrectionNotApplicable("the proposed name is empty")
        values["name"] = name
    elif field == "unit":
        parts = split_path(proposed)
        if not parts:
            raise CorrectionNotApplicable("the proposed unit is empty")
        values["unit"] = parts[-1]
        values["unit_path"] = parts if len(parts) > 1 else None
    else:
        raise CorrectionNotApplicable("a correction about something else is applied by hand, not here")
    return values


def manager_account(about_email: str) -> dict[str, Any] | None:
    attrs = directory_repo().get(about_email)
    manager_email = normalize_email((attrs or {}).get("manager_email"))
    if not manager_email or manager_email == normalize_email(about_email):
        return None
    linked = directory_repo().resolve_person(manager_email)
    account = users_repo().get_by_id(linked["user_id"]) if linked and linked.get("user_id") else None
    if account is None:
        account = users_repo().get_by_email_ci(manager_email)
    return account if active_person_ref(account) is not None else None


def active_person_ref(account: dict[str, Any] | None) -> dict[str, Any] | None:
    if account is None or account.get("deactivated_at") is not None or account.get("active") is False:
        return None
    if not is_person(account):
        return None
    return person_ref(account.get("email"), account.get("id"), account.get("name"))
