from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from src.google_chat import client
from src.google_chat.client import GoogleChatError
from src.google_chat.secrets import StoredKey, UnreadableServiceAccountKey, enabled, stored_key

log = logging.getLogger(__name__)

Status = Literal["sent", "not_linked", "failed"]
PersonState = Literal["ready", "not_configured", "opted_out", "not_reachable"]
SENT: Status = "sent"
NOT_LINKED: Status = "not_linked"
FAILED: Status = "failed"
NOT_LINKED_REASONS = frozenset(
    {
        "disabled",
        "not_configured",
        "opted_out",
        "inactive",
        "not_in_directory",
        "inactive_in_workspace",
        "dm_not_found",
    }
)
DM_MISSING_FOR = timedelta(minutes=5)
REVERIFY_AFTER = timedelta(hours=1)
MAX_CHARS = 4000


@dataclass(frozen=True)
class Result:
    status: Status
    reason: str

    @property
    def sent(self) -> bool:
        return self.status == SENT


class _Ineligible(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _result(reason: str) -> Result:
    if reason == SENT:
        return Result(SENT, SENT)
    return Result(NOT_LINKED if reason in NOT_LINKED_REASONS else FAILED, reason)


def sanitize(text: str) -> str:
    from src.personal_agent.delivery import neutralize_foreign_links, own_hosts

    clean = neutralize_foreign_links(str(text), own_hosts()).replace("<", "‹").replace(">", "›")
    return clean[:MAX_CHARS]


def opted_in(user_id: str) -> bool:
    from src.repositories import user_preferences_repo

    return bool(user_preferences_repo().get_google_chat_notifications(user_id))


def eligibility(user_id: str) -> tuple[str, StoredKey | None, str]:
    from src.repositories import RequiresPostgresBackend, users_repo

    if not enabled():
        return "disabled", None, ""
    try:
        key = stored_key()
    except UnreadableServiceAccountKey:
        return "key_invalid", None, ""
    if key is None:
        return "not_configured", None, ""
    try:
        if not opted_in(user_id):
            return "opted_out", key, ""
    except RequiresPostgresBackend:
        return "not_configured", None, ""
    user = users_repo().get_by_id(user_id)
    if user is None or user.get("active") is False:
        return "inactive", key, ""
    email = str(user.get("email") or "").strip()
    if not email:
        return "not_in_directory", key, ""
    return "", key, email


def send_dm(user_id: str, text: str, *, request_id: str | None = None, rebind: bool = False) -> Result:
    try:
        reason, key, email = eligibility(user_id)
    except Exception:
        log.warning("google chat: eligibility check failed for %s", user_id, exc_info=True)
        return Result(FAILED, "unavailable")
    if reason or key is None:
        return _result(reason or "not_configured")
    try:
        return _result(_deliver(user_id, email, key, sanitize(text), request_id or f"agnes-{uuid4().hex}", rebind))
    except _Ineligible as exc:
        return _result(exc.reason)
    except GoogleChatError as exc:
        log.warning("google chat: send to %s failed: %s (%s)", user_id, exc.reason, exc)
        return _result(exc.reason)
    except Exception:
        log.warning("google chat: send to %s failed", user_id, exc_info=True)
        return Result(FAILED, "unavailable")


def _deliver(user_id: str, email: str, key: StoredKey, text: str, request_id: str, rebind: bool) -> str:
    from src.repositories import google_chat_bindings_repo

    repo = google_chat_bindings_repo()
    if rebind:
        repo.delete(user_id)
    binding = repo.get(user_id)
    if (
        binding is None
        or binding["email"] != email.casefold()
        or binding["key_fingerprint"] != key.fingerprint
        or binding["verified_at"] <= datetime.now(UTC) - REVERIFY_AFTER
    ):
        binding = _bind(repo, user_id, email, key, binding)
    chat_token = client.access_token(key, client.CHAT_SCOPE)
    space = binding.get("space") or _find_space(repo, binding, chat_token, bypass_cache=rebind)
    if client.create_message(chat_token, space, text, request_id):
        return SENT
    repo.clear_space(binding)
    space = _find_space(repo, {**binding, "space": None, "dm_missing_until": None}, chat_token, bypass_cache=True)
    if client.create_message(chat_token, space, text, request_id):
        return SENT
    repo.clear_space(binding)
    return "chat_forbidden"


def _bind(repo: Any, user_id: str, email: str, key: StoredKey, previous: dict[str, Any] | None) -> dict[str, Any]:
    token = client.access_token(key, client.DIRECTORY_SCOPE)
    person = client.directory_user(token, email)
    if person is None:
        raise _Ineligible("not_in_directory")
    if person.get("suspended") or person.get("archived"):
        raise _Ineligible("inactive_in_workspace")
    wanted = email.casefold()
    addresses = {str(person.get("primaryEmail") or "").casefold()}
    for entry in person.get("emails") or []:
        if isinstance(entry, dict) and entry.get("address"):
            addresses.add(str(entry["address"]).casefold())
    if wanted not in addresses:
        raise GoogleChatError("identity_mismatch", "the directory user does not carry the Agnes email address")
    directory_id = str(person.get("id") or "")
    if not client.DIRECTORY_ID.match(directory_id):
        raise GoogleChatError("rejected", "the directory user has no numeric id")
    if previous is not None and previous["email"] == wanted and previous["directory_id"] != directory_id:
        log.warning(
            "google chat: the Workspace user for %s changed from %s to %s; keeping the old binding until an admin "
            "rebinds it",
            user_id,
            previous["directory_id"],
            directory_id,
        )
        raise GoogleChatError("identity_mismatch", "the Workspace user for this email changed")
    bound = repo.upsert(user_id, directory_id=directory_id, email=wanted, key_fingerprint=key.fingerprint)
    if bound is None:
        raise GoogleChatError("identity_mismatch", "the Workspace user for this email changed")
    return bound


def _find_space(repo: Any, binding: dict[str, Any], chat_token: str, *, bypass_cache: bool) -> str:
    now = datetime.now(UTC)
    missing_until = binding.get("dm_missing_until")
    if not bypass_cache and missing_until is not None and missing_until > now:
        raise _Ineligible("dm_not_found")
    space = client.find_direct_message(chat_token, str(binding["directory_id"]))
    if space is None:
        if not repo.mark_dm_missing(binding, now + DM_MISSING_FOR):
            raise GoogleChatError("unavailable", "the binding changed while the direct message was looked up")
        raise _Ineligible("dm_not_found")
    if not repo.set_space(binding, space):
        raise GoogleChatError("unavailable", "the binding changed while the direct message was looked up")
    return space


def status_for(user_id: str) -> PersonState | None:
    if not enabled():
        return None
    try:
        reason, _key, _email = eligibility(user_id)
    except Exception:
        log.warning("google chat: status check failed for %s", user_id, exc_info=True)
        return "not_reachable"
    if reason in ("not_configured", "key_invalid"):
        return "not_configured"
    if reason == "opted_out":
        return "opted_out"
    if reason:
        return "not_reachable"
    try:
        from src.repositories import google_chat_bindings_repo

        binding = google_chat_bindings_repo().get(user_id)
    except Exception:
        return "ready"
    missing_until = binding.get("dm_missing_until") if binding is not None else None
    if (
        binding is not None
        and missing_until is not None
        and not binding.get("space")
        and missing_until > datetime.now(UTC)
    ):
        return "not_reachable"
    return "ready"
