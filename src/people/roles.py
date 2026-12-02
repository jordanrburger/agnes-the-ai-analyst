from __future__ import annotations

from typing import Any

from src.directory import resolve as directory_resolve
from src.directory.names import display_name, with_directory_names
from src.people import place
from src.people.hidden import hidden_people, is_hidden
from src.people.text import PATH_JOIN, split_path
from src.people.units import lead_of
from src.repositories import directory_repo, users_repo
from src.user_identity import normalize_email

KINDS = ("lead", "manager", "responsible")


class RoleRefused(Exception):
    def __init__(self, code: str, message: str, candidates: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.candidates = candidates or []


def _active(account: dict[str, Any] | None) -> bool:
    return account is not None and account.get("active") is not False and account.get("deactivated_at") is None


def _answer(address: str, kind: str, person: dict[str, Any], since: Any, why: str) -> dict[str, Any]:
    return {"address": address, "kind": kind, "person": person, "since": since, "why": why}


def _checked(address: str, email: str, hidden: dict[str, str]) -> dict[str, Any]:
    account = users_repo().get_by_email_ci(email)
    if not _active(account) or account is None:
        raise RoleRefused("role_unresolved", f"{address}: nobody active holds this role.")
    ref = place.person_ref(email, account["id"], display_name(account.get("name"), None))
    if is_hidden(ref, hidden):
        raise RoleRefused("role_unresolved", f"{address}: nobody active holds this role.")
    with_directory_names([ref])
    return ref


def _lead(address: str, rest: str, hidden: dict[str, str]) -> dict[str, Any]:
    path = split_path(rest)
    if not path:
        raise RoleRefused(
            "role_unknown", f"{address}: name a unit after `lead:`, for example `lead:Finance / Controlling`."
        )
    found = lead_of(path, directory_resolve.members(path, frozenset(hidden)))
    if found is None:
        raise RoleRefused("role_unresolved", f"{address}: nobody active leads {PATH_JOIN.join(path)}.")
    if found["person"] is None:
        raise RoleRefused("role_ambiguous", f"{address}: {found['why']}", found["candidates"])
    ref = found["person"]
    if not ref.get("user_id") or is_hidden(ref, hidden):
        raise RoleRefused("role_unresolved", f"{address}: nobody active leads {PATH_JOIN.join(path)}.")
    attributes = directory_repo().attributes_by_email([ref["email"]]).get(ref["email"]) or {}
    return _answer(address, "lead", ref, attributes.get("updated_at"), f"Leads {PATH_JOIN.join(path)}. {found['why']}")


def _manager(address: str, rest: str, hidden: dict[str, str]) -> dict[str, Any]:
    email = normalize_email(rest)
    if not email or "@" not in email:
        raise RoleRefused("role_unknown", f"{address}: name a person's email after `manager:`.")
    subject = users_repo().get_by_email_ci(email)
    if is_hidden({"email": email, "user_id": subject["id"] if subject else None}, hidden):
        raise RoleRefused("role_unresolved", f"{address}: the directory lists no manager for {email}.")
    attributes = directory_repo().attributes_by_email([email]).get(email) or {}
    manager = normalize_email(attributes.get("manager_email"))
    if not manager:
        raise RoleRefused("role_unresolved", f"{address}: the directory lists no manager for {email}.")
    ref = _checked(address, manager, hidden)
    return _answer(
        address, "manager", ref, attributes.get("updated_at"), f"Is the manager of {email} in the directory."
    )


def _responsible(address: str, rest: str, caller: dict[str, Any]) -> dict[str, Any]:
    topic = rest.strip()
    if not topic:
        raise RoleRefused("role_unknown", f"{address}: name a topic after `responsible:`.")
    from src.people import route as people_route

    answers = people_route.route(topic, caller, agents_visible=False)["answers_for"]
    if answers is None:
        raise RoleRefused("role_unresolved", f"{address}: nobody has a Responsibility matching {topic!r}.")
    return _answer(address, "responsible", answers["person"], answers["source"].get("updated_at"), answers["why"])


def syntax_problem(address: Any) -> str | None:
    if not isinstance(address, str):
        return "a role address is text such as lead:Finance / Controlling"
    prefix, separator, rest = address.strip().partition(":")
    if not separator or prefix.strip().lower() not in KINDS or not rest.strip():
        return f"{address!r} is not a role address: use lead:<unit path>, manager:<email> or responsible:<topic>"
    return None


def resolve(address: str, caller: dict[str, Any]) -> dict[str, Any]:
    text = (address or "").strip()
    prefix, separator, rest = text.partition(":")
    kind = prefix.strip().lower()
    if not separator or kind not in KINDS:
        raise RoleRefused(
            "role_unknown",
            f"{text!r} is not a role address: use lead:<unit path>, manager:<email> or responsible:<topic>.",
        )
    hidden = hidden_people()
    if kind == "lead":
        return _lead(text, rest, hidden)
    if kind == "manager":
        return _manager(text, rest, hidden)
    return _responsible(text, rest, caller)
