from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy.exc import IntegrityError

from app.resource_types import ResourceType
from src.chat_channels import config as channel_config
from src.chat_channels import contributions as cc

logger = logging.getLogger(__name__)

GUARD_RAILS_MAX_CHARS = 10_000
INVITEES_MAX = 20
INVITE_MESSAGE_MAX_CHARS = 2000
GOAL_MAX_CHARS = 2000
RETRY_ARGUMENTS_MAX_CHARS = 1500
IMPORTED_MESSAGE_MAX_CHARS = 20_000
IMPORTED_MESSAGES_MAX = 2000
SESSION_TOOLS = ("claude_code", "codex")
NOTE_MEMBER_JOINED = "member_joined"
NOTE_MEMBER_LEFT = "member_left"
NOTE_MEMBER_REMOVED = "member_removed"
MEMBER_NOTES = (NOTE_MEMBER_JOINED, NOTE_MEMBER_LEFT, NOTE_MEMBER_REMOVED)
SYSTEM_THREADS_MAX = 2**31 - 1
PAGE = 500
ARTIFACT_EDITOR_LEVEL = "manage"

CONSENT_TEXT = (
    "Accepting lends what you pick to this session: the connections you tick (only their tools that read), the "
    "data you can read if you tick it, and your Store skills if you tick them. "
    "Every use runs as you, with your own access, and is checked against your guard rails first; if that check "
    "cannot run, the use is refused. Everyone who is or later becomes a member reads the "
    "main session, so what the session's agent gets through your harness can appear there, and every member can read "
    "your guard rails. You can change your guard rails at any time and leave at any "
    "time: your harness stops at once, what was already said stays."
)


class CollaborativeError(Exception):
    def __init__(self, status: int, code: str, **detail: Any) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail


def _repo() -> Any:
    from src.repositories import collaborative_sessions_repo

    return collaborative_sessions_repo()


def _channels() -> Any:
    from src.repositories import chat_channel_repo

    return chat_channel_repo()


def _chat_allowed(user_id: str) -> bool:
    from app.auth.access import can_access

    return bool(can_access(user_id, ResourceType.CHAT.value, "chat", None))


def clean_guard_rails(markdown: Any) -> str:
    from src.store_guardrails.static_scan import secret_findings

    if not isinstance(markdown, str) or not markdown.strip():
        raise CollaborativeError(422, "guard_rails_required")
    text = cc._clean(markdown)
    if len(text) > GUARD_RAILS_MAX_CHARS:
        raise CollaborativeError(422, "guard_rails_too_long", limit=GUARD_RAILS_MAX_CHARS)
    if secret_findings(text):
        raise CollaborativeError(422, "guard_rails_contains_secret")
    return text


def default_guard_rails(title: str) -> str:
    return f"Only for work on this session's goal: «{title}»."


def sharing_rules_of(user_id: str) -> str | None:
    try:
        from src.agent_exchanges.settings import enabled

        if not enabled():
            return None
        from src.repositories import agent_exchanges_repo

        policy = agent_exchanges_repo().policy_get(user_id) or {}
    except Exception:
        logger.warning("sharing rules unreadable for a guard rail draft", exc_info=True)
        return None
    return str(policy.get("rules") or "").strip() or None


def _clean_line(text: str | None, limit: int) -> str | None:
    if not text:
        return None
    cleaned = " ".join(cc._clean(text).split())
    return cleaned[:limit] or None


def resolve_invitees(refs: list[str], *, caller: dict) -> list[dict]:
    from src.repositories import users_repo

    if len(refs) > INVITEES_MAX:
        raise CollaborativeError(422, "too_many_invitees", limit=INVITEES_MAX)
    users = users_repo()
    out: list[dict] = []
    seen: set[str] = set()
    for ref in refs:
        key = (ref or "").strip()
        if not key:
            continue
        person = users.get_by_email(key) or users.get_by_email_ci(key) if "@" in key else users.get_by_id(key)
        if person is None or not bool(person.get("active", True)):
            raise CollaborativeError(422, "invitee_not_found", invitee=key)
        if person["id"] == caller["id"]:
            raise CollaborativeError(422, "invitee_is_you", invitee=key)
        if not _chat_allowed(person["id"]):
            raise CollaborativeError(422, "invitee_lacks_chat", invitee=key)
        if person["id"] in seen:
            continue
        seen.add(person["id"])
        out.append(person)
    return out


def _holds_sharepoint_content(conversation_id: str) -> bool:
    from src.sharepoint_access.dependencies import managed_session_files, session_files

    if not conversation_id:
        return False
    try:
        if managed_session_files([conversation_id]):
            return True
        files = session_files([conversation_id])
    except Exception:
        logger.warning("promotion: SharePoint reads of %s could not be checked", conversation_id, exc_info=True)
        return True
    return bool(files.files) or bool(files.unknown)


def _not_promotable(conversation: Any) -> str | None:
    if getattr(conversation, "channel_thread_id", None):
        return "channel_seat"
    if getattr(conversation, "agent_thread", None):
        return "agent_conversation"
    if getattr(conversation, "delegated_from", None):
        return "delegated"
    if getattr(conversation, "ephemeral", False):
        return "ephemeral"
    if getattr(conversation, "private_since", None) or getattr(conversation, "knowledge_repository_touched_at", None):
        return "private"
    if _holds_sharepoint_content(str(getattr(conversation, "id", "") or "")):
        return "sharepoint_content"
    return None


def _promotable_conversation(conversation_id: str, user: dict) -> Any:
    from src.repositories import chat_session_repo

    conversation = chat_session_repo().get_session(conversation_id)
    if conversation is None or str(conversation.user_email or "").lower() != str(user.get("email") or "").lower():
        raise CollaborativeError(404, "conversation_not_found")
    reason = _not_promotable(conversation)
    if reason:
        raise CollaborativeError(409, "conversation_not_promotable", reason=reason)
    return conversation


def _session_source(session: dict | None) -> str | None:
    if not session:
        return None
    tool = str(session.get("tool") or "")
    session_id = str(session.get("session_id") or "").strip()
    if tool not in SESSION_TOOLS or not session_id:
        raise CollaborativeError(422, "session_invalid")
    return f"{tool}:{session_id}"


def _session_messages(session: dict | None) -> list[Any]:
    from types import SimpleNamespace

    if not session:
        return []
    return [
        SimpleNamespace(role=m.get("role"), content=str(m.get("text") or "")[:IMPORTED_MESSAGE_MAX_CHARS])
        for m in (session.get("messages") or [])[:IMPORTED_MESSAGES_MAX]
    ]


def _conversation_messages(conversation_id: str) -> list[Any]:
    from src.repositories import chat_message_repo

    repo = chat_message_repo()
    rows: list[Any] = []
    after: str | None = None
    while True:
        page = repo.list_messages(conversation_id, after_id=after, limit=PAGE)
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        after = page[-1].id


def _import_rows(messages: list[Any], *, owner_id: str, agent_id: str) -> list[dict]:
    from src.repositories.chat_channels_pg import AUTHOR_AGENT, AUTHOR_PERSON

    rows: list[dict] = []
    for message in messages:
        body = cc._clean(str(getattr(message, "content", "") or ""))
        if not body:
            continue
        role = getattr(message, "role", None)
        if role == "user":
            rows.append({"author_kind": AUTHOR_PERSON, "author_user_id": owner_id, "body": body})
        elif role == "assistant":
            rows.append({"author_kind": AUTHOR_AGENT, "agent_id": agent_id, "body": body})
    return rows


def _engine_tools() -> bool:
    from app.chat.manager import get_current_chat_manager

    manager = get_current_chat_manager()
    provider = getattr(manager, "_provider", None)
    return getattr(provider, "provides_own_credentials", False) is True


def _session_agent(conversation: Any, user: dict) -> dict:
    from src.chat_channels import rules
    from src.repositories import agents_repo

    agents = agents_repo()
    agent_id = getattr(conversation, "agent_id", None)
    agent = agents.get_by_id(agent_id) if agent_id else None
    if (
        agent is not None
        and agent.get("deleted_at") is None
        and rules.agent_unavailable_code(agent["id"]) is None
        and rules.user_may_run_agent(user["id"], agent["id"])
    ):
        return agent
    default = agents.get_or_create_default(user["id"])
    if not bool(default.get("allow_in_channels")):
        raise CollaborativeError(403, "agent_not_allowed_in_channels", agent_slug=default.get("slug"))
    rules.prime_agents({default["id"]: default})
    if default.get("deleted_at") is not None or not rules.user_is_active(str(default.get("owner_user_id") or "")):
        raise CollaborativeError(409, "collaborative_session_agent_unavailable")
    return default


def _own_harness(channel: dict, user: dict) -> dict | None:
    from src.repositories import chat_channel_contributions_repo

    for row in chat_channel_contributions_repo().list_for_channel(channel["id"]):
        if row["kind"] == cc.KIND_HARNESS and row["contributed_by_user_id"] == user["id"]:
            return row
    return None


def _require_room_for_harness(channel: dict, user: dict) -> None:
    from src.repositories import chat_channel_contributions_repo

    if _own_harness(channel, user) is not None:
        return
    live = len(chat_channel_contributions_repo().list_for_channel(channel["id"]))
    if live >= channel_config.max_contributions():
        raise CollaborativeError(409, "contribution_limit_reached", limit=channel_config.max_contributions())


def lend_harness(channel: dict, user: dict, scope: dict | None = None) -> dict:
    from src.repositories import chat_channel_contributions_pg as cpg
    from src.repositories import chat_channel_contributions_repo

    repo = chat_channel_contributions_repo()
    own = _own_harness(channel, user)
    if own is not None:
        return own
    try:
        return repo.add(
            channel["id"],
            kind=cc.KIND_HARNESS,
            ref_id=None,
            title=f"{cc.display_name(user)}'s harness"[: cc.TITLE_MAX_CHARS],
            body=None,
            options={"scope": cc.normalize_scope(scope)},
            contributed_by_user_id=user["id"],
            status=cpg.STATUS_ACTIVE,
            max_live=channel_config.max_contributions(),
        )
    except cpg.ContributionLimitReached as exc:
        raise CollaborativeError(409, "contribution_limit_reached", limit=exc.limit) from exc
    except IntegrityError:
        own = _own_harness(channel, user)
        if own is None:
            raise
        return own


def _own_member_session(channel: dict, user: dict) -> dict | None:
    for thread in _channels().list_threads(channel["id"], include_closed=True):
        if thread.get("member_session_user_id") == user["id"]:
            return thread
    return None


def ensure_member_session(channel: dict, user: dict) -> dict:
    own = _own_member_session(channel, user)
    if own is not None:
        return own
    title = channel_config.normalize_title(f"{cc.display_name(user)}'s session") or "Member session"
    try:
        return _channels().create_thread(
            channel["id"],
            title=title,
            started_by_user_id=user["id"],
            max_open=SYSTEM_THREADS_MAX,
            member_session_user_id=user["id"],
        )
    except IntegrityError:
        own = _own_member_session(channel, user)
        if own is None:
            raise
        return own


def session_artifact(channel: dict) -> dict | None:
    from src.repositories import artifacts_repo

    artifact_id = channel.get("artifact_id")
    if not artifact_id:
        return None
    return artifacts_repo().get(str(artifact_id))


def set_session_artifact(channel: dict, artifact_id: str) -> bool:
    return bool(_channels().set_artifact(channel["id"], artifact_id))


def _artifact_grantor(channel: dict, artifact: dict) -> dict | None:
    from src.repositories import users_repo

    owner_id = str(artifact.get("owner_user_id") or "")
    if not owner_id or _channels().get_member(channel["id"], owner_id) is None:
        return None
    return users_repo().get_by_id(owner_id)


def _audit_artifact_access(
    actor_id: str, artifact_id: str, channel_id: str, *, added: str | None, removed: str | None
) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor_id,
        action="artifact.share.update",
        resource=f"artifact:{artifact_id}",
        params={
            "user_ids": [added] if added else [],
            "removed_user_ids": [removed] if removed else [],
            "levels": {added: ARTIFACT_EDITOR_LEVEL} if added else {},
            "collaborative_session_id": channel_id,
        },
    )


def grant_artifact_access(channel: dict, user: dict) -> bool:
    from app.api.sharing import add_artifact_user_grant
    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo

    try:
        artifact = session_artifact(channel)
        if artifact is None or str(artifact.get("owner_user_id")) == str(user["id"]):
            return False
        if at_least(effective_level({"id": user["id"]}, artifact), ARTIFACT_EDITOR_LEVEL):
            return False
        held = next((g for g in artifacts_repo().user_grants_for(artifact["id"]) if g["user_id"] == user["id"]), None)
        grantor = _artifact_grantor(channel, artifact)
        if grantor is None:
            logger.warning(
                "collaborative session %s: the owner of artifact %s is not a member, no editor access for %s",
                channel.get("id"),
                artifact["id"],
                user["id"],
            )
            return False
        diff = add_artifact_user_grant(artifact["id"], user["id"], ARTIFACT_EDITOR_LEVEL, actor=grantor)
    except Exception:
        logger.warning(
            "collaborative session %s: editor access to its artifact failed for %s",
            channel.get("id"),
            user.get("id"),
            exc_info=True,
        )
        return False
    if not (diff.added or diff.raised):
        return False
    _repo().record_artifact_grant(channel["id"], user["id"], artifact["id"], held["level"] if held else None)
    _audit_artifact_access(grantor["id"], artifact["id"], channel["id"], added=user["id"], removed=None)
    return True


def grant_artifact_access_to_members(channel: dict) -> list[str]:
    granted: list[str] = []
    for member in _channels().list_members(channel["id"]):
        if grant_artifact_access(channel, {"id": member["user_id"]}):
            granted.append(member["user_id"])
    return granted


def _revoke_on_trashed_artifact(artifact_id: str, user_id: str, previous_level: str | None, owner: dict) -> Any:
    from app.api.sharing import _artifact_reach_lock
    from src.artifacts.events import enqueue_sequencer, record_share_events
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    with _artifact_reach_lock("artifact", artifact_id):
        end_state = {g["user_id"]: g["level"] for g in repo.user_grants_for(artifact_id) if g["user_id"] != user_id}
        if previous_level:
            end_state[user_id] = previous_level
        with repo.engine.begin() as conn:
            diff = repo.replace_user_grants(conn, artifact_id, end_state, actor_id=owner["id"])
            record_share_events(conn, artifact_id, diff, owner)
            repo.bump_share_generation(conn, artifact_id)
    enqueue_sequencer()
    return diff


def revoke_artifact_access(channel: dict, user_id: str) -> bool:
    from app.api.sharing import SetSharesRequest, ShareUser, _locked_validate_and_write_shares
    from src.repositories import artifacts_repo, users_repo

    try:
        artifact = session_artifact(channel)
        if artifact is None or str(artifact.get("owner_user_id")) == str(user_id):
            return False
        record = _repo().get_artifact_grant(channel["id"], user_id, artifact["id"])
        if record is None:
            return False
        grants = artifacts_repo().user_grants_for(artifact["id"])
        held = next((g for g in grants if g["user_id"] == user_id), None)
        if held is None or held["level"] != ARTIFACT_EDITOR_LEVEL:
            return False
        owner = users_repo().get_by_id(str(artifact["owner_user_id"]))
        if artifact.get("status") == "trashed":
            diff = _revoke_on_trashed_artifact(artifact["id"], user_id, record.get("previous_level"), owner)
        else:
            keep = [ShareUser(email=g["email"], level=g["level"]) for g in grants if g["user_id"] != user_id]
            if record.get("previous_level"):
                keep.append(ShareUser(email=held["email"], level=record["previous_level"]))
            _result, diff = _locked_validate_and_write_shares(
                "artifact", artifact["id"], SetSharesRequest(users=keep), None, owner, False
            )
        if diff is None or not (diff.removed or diff.lowered):
            return False
        _repo().take_artifact_grant(channel["id"], user_id, artifact["id"])
        _audit_artifact_access(owner["id"], artifact["id"], channel["id"], added=None, removed=user_id)
    except Exception:
        logger.warning(
            "collaborative session %s: removing editor access to its artifact failed for %s",
            channel.get("id"),
            user_id,
            exc_info=True,
        )
        raise CollaborativeError(503, "artifact_access_not_revoked", user_id=user_id) from None
    return True


def revoke_artifact_access_of_members(channel: dict) -> None:
    for member in _channels().list_members(channel["id"]):
        revoke_artifact_access(channel, member["user_id"])


def _notify_invited(channel: dict, inviter: dict, person: dict, invitation: dict) -> None:
    from app.notifications import clip_text, publish_notification
    from src.artifacts.share_notify import send_user_chat

    inviter_name = cc.display_name(inviter)
    title = cc._clean(str(channel.get("name") or ""))
    url = f"/chat?channel={channel['id']}&channel_thread={channel.get('main_thread_id') or ''}"
    payload: dict[str, Any] = {
        "kind": "collaborative_session_invitation",
        "title": clip_text(f"{inviter_name} invites you to «{title}»", 200),
        "url": url,
        "event_key": f"collaborative_session_invitation:{invitation['id']}",
        "target_type": "chat_channel",
        "target_id": channel["id"],
    }
    if invitation.get("message"):
        payload["body"] = clip_text(str(invitation["message"]), 500)
    try:
        publish_notification(person["id"], payload)
    except Exception:
        logger.warning("collaborative session invitation notice failed for %s", invitation["id"], exc_info=True)
    send_user_chat(
        person["id"],
        f"{inviter_name} invites you to the Collaborative Session «{title}» in Agnes. "
        "Open Agnes to read the invitation and accept it with your guard rails.",
    )


def invite(channel: dict, inviter: dict, people: list[dict], message: str | None) -> list[dict]:
    from src.repositories.collaborative_sessions_pg import INVITATION_PENDING

    repo = _repo()
    members = {m["user_id"] for m in _channels().list_members(channel["id"])}
    pending = {i["user_id"] for i in repo.list_invitations(channel["id"], pending_only=True)}
    for person in people:
        if person["id"] in members:
            raise CollaborativeError(409, "already_member", invitee=person.get("email") or person["id"])
        if person["id"] in pending:
            raise CollaborativeError(409, "already_invited", invitee=person.get("email") or person["id"])
    if not people:
        return []
    from src.chat_channels import guard_rail_drafts

    drafts = guard_rail_drafts.draft_guard_rails(
        owner=inviter,
        invitees=people,
        title=cc._clean(str(channel.get("name") or "")),
        goal=str(channel.get("description") or ""),
        message=message,
        channel_id=channel["id"],
    )
    try:
        rows = repo.create_invitations(
            channel["id"],
            [p["id"] for p in people],
            invited_by_user_id=inviter["id"],
            message=_clean_line(message, INVITE_MESSAGE_MAX_CHARS),
            drafts=drafts,
        )
    except IntegrityError as exc:
        raise CollaborativeError(409, "already_invited") from exc
    by_user = {row["user_id"]: row for row in rows if row["status"] == INVITATION_PENDING}
    for person in people:
        row = by_user.get(person["id"])
        if row is not None:
            _notify_invited(channel, inviter, person, row)
    return rows


def promote(
    user: dict,
    *,
    conversation_id: str | None,
    title: str,
    goal: str | None,
    invitees: list[str],
    message: str | None,
    guard_rails: str,
    artifact_id: str | None,
    consent: bool,
    session: dict | None = None,
    scope: dict | None = None,
) -> dict:
    from src.repositories.chat_channel_contributions_pg import MODE_CONTRIBUTED
    from src.repositories.collaborative_sessions_pg import KIND_COLLABORATIVE

    if not consent:
        raise CollaborativeError(422, "contribution_consent_required")
    if conversation_id and session:
        raise CollaborativeError(422, "promote_source_ambiguous")
    conversation = _promotable_conversation(conversation_id, user) if conversation_id else None
    source = conversation_id or _session_source(session)
    if source:
        existing = _repo().get_by_conversation(source)
        if existing is not None:
            raise _already_promoted(existing, user)
    rails = clean_guard_rails(guard_rails)
    name = channel_config.normalize_name(title)
    if not name:
        raise CollaborativeError(422, "title_required")
    goal_text = _clean_line(goal, GOAL_MAX_CHARS) or name
    people = resolve_invitees(invitees, caller=user)
    messages = _conversation_messages(conversation_id) if conversation_id else _session_messages(session)
    artifact = (artifact_id or "").strip() or None
    if artifact:
        from app.chat.artifact_state_notes import chat_artifact_ids

        if conversation is None or artifact not in chat_artifact_ids(messages, engine=_engine_tools()):
            raise CollaborativeError(422, "artifact_not_in_conversation", artifact_id=artifact)
        _require_artifact_editable(artifact, user)
    agent = _session_agent(conversation, user)
    channels = _channels()
    try:
        channel = channels.create_channel(
            name=name,
            description=goal_text[: channel_config.DESCRIPTION_MAX_CHARS],
            agent_id=agent["id"],
            created_by_user_id=user["id"],
            scope_items=[],
            context_mode=MODE_CONTRIBUTED,
            kind=KIND_COLLABORATIVE,
            source_conversation_id=source,
            artifact_id=artifact,
        )
    except IntegrityError as exc:
        existing = _repo().get_by_conversation(source) if source else None
        if existing is None:
            raise
        raise _already_promoted(existing, user) from exc
    try:
        main = channels.create_thread(
            channel["id"],
            title=channel_config.normalize_title(name) or "Main session",
            started_by_user_id=user["id"],
            max_open=SYSTEM_THREADS_MAX,
        )
        channels.set_main_thread(channel["id"], main["id"])
        imported = channels.import_messages(
            main["id"],
            _import_rows(messages, owner_id=user["id"], agent_id=agent["id"]),
            conversation_id=source or "",
        )
        _repo().put_member_guard_rails(channel["id"], user["id"], rails)
        lend_harness(channel, user, scope)
        ensure_member_session(channel, user)
        channel = channels.get_channel(channel["id"]) or channel
        if artifact:
            grant_artifact_access(channel, user)
        invitations = invite(channel, user, people, message)
    except Exception:
        logger.warning("promotion of %s failed half-way; archiving %s", source, channel["id"], exc_info=True)
        try:
            channels.archive_channel(channel["id"])
        except Exception:
            logger.warning("could not archive the half-built session %s", channel["id"], exc_info=True)
        raise
    return {"channel": channel, "imported": imported, "invitations": invitations}


def _require_artifact_editable(artifact_id: str, user: dict) -> None:
    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or not at_least(effective_level({"id": user["id"]}, artifact), ARTIFACT_EDITOR_LEVEL):
        raise CollaborativeError(422, "artifact_not_editable", artifact_id=artifact_id)


def _already_promoted(existing: dict, user: dict) -> CollaborativeError:
    if str(existing.get("created_by_user_id")) == str(user["id"]):
        return CollaborativeError(409, "conversation_already_promoted", collaborative_session_id=existing["id"])
    return CollaborativeError(409, "conversation_already_promoted")


def _invitation_for(invitation_id: str, user: dict, *, session_id: str) -> tuple[dict, dict]:
    repo = _repo()
    invitation = repo.get_invitation(invitation_id)
    if invitation is None or invitation["user_id"] != user["id"] or invitation["channel_id"] != session_id:
        raise CollaborativeError(404, "invitation_not_found")
    channel = _channels().get_channel(invitation["channel_id"])
    if channel is None or not cc.is_collaborative(channel):
        raise CollaborativeError(404, "invitation_not_found")
    return invitation, channel


def _current_status(invitation: dict) -> str:
    fresh = _repo().get_invitation(invitation["id"])
    return str((fresh or invitation)["status"])


def accept(
    invitation_id: str,
    user: dict,
    *,
    session_id: str,
    guard_rails: str | None,
    consent: bool,
    scope: dict | None = None,
) -> dict:
    from src.repositories import chat_channels_pg as pg
    from src.repositories.collaborative_sessions_pg import INVITATION_ACCEPTED, INVITATION_PENDING

    invitation, channel = _invitation_for(invitation_id, user, session_id=session_id)
    if invitation["status"] != INVITATION_PENDING:
        raise CollaborativeError(409, "invitation_not_pending", current_status=invitation["status"])
    if not consent:
        raise CollaborativeError(422, "contribution_consent_required")
    if channel.get("archived_at") is not None:
        raise CollaborativeError(409, "channel_archived")
    draft = invitation.get("drafted_guard_rails") or default_guard_rails(cc._clean(str(channel.get("name") or "")))
    rails = clean_guard_rails(guard_rails if guard_rails is not None else draft)
    if not _chat_allowed(user["id"]):
        raise CollaborativeError(422, "member_lacks_chat")
    _require_room_for_harness(channel, user)
    if _repo().answer_invitation(invitation_id, status=INVITATION_ACCEPTED) is None:
        raise CollaborativeError(409, "invitation_not_pending", current_status=_current_status(invitation))
    channels = _channels()
    try:
        channels.add_member(
            channel["id"],
            user["id"],
            role=pg.ROLE_MEMBER,
            added_by_user_id=invitation["invited_by_user_id"],
            max_members=channel_config.max_members(),
        )
    except (pg.MemberLimitReached, pg.ChannelArchived) as exc:
        _repo().reopen_invitation(invitation_id, from_status=INVITATION_ACCEPTED)
        if isinstance(exc, pg.MemberLimitReached):
            raise CollaborativeError(409, "member_limit_reached", limit=exc.limit) from exc
        raise CollaborativeError(409, "channel_archived") from exc
    _repo().put_member_guard_rails(channel["id"], user["id"], rails)
    lend_harness(channel, user, scope)
    ensure_member_session(channel, user)
    grant_artifact_access(channel, user)
    if channel.get("main_thread_id"):
        try:
            channels.post_system_message(channel["main_thread_id"], body=f"{NOTE_MEMBER_JOINED}:{user['id']}")
        except Exception:
            logger.warning("member joined note failed for %s", channel["id"], exc_info=True)
    return channels.get_channel(channel["id"]) or channel


def note_member_gone(channel: dict, user_id: str, *, left: bool) -> None:
    if not channel.get("main_thread_id"):
        return
    kind = NOTE_MEMBER_LEFT if left else NOTE_MEMBER_REMOVED
    try:
        _channels().post_system_message(channel["main_thread_id"], body=f"{kind}:{user_id}")
    except Exception:
        logger.warning("member gone note failed for %s", channel["id"], exc_info=True)


def member_note_subject(body: str) -> str | None:
    kind, sep, subject = str(body).partition(":")
    return subject if sep and kind in MEMBER_NOTES and subject else None


def decline(invitation_id: str, user: dict, *, session_id: str) -> dict:
    from src.repositories.collaborative_sessions_pg import INVITATION_DECLINED, INVITATION_PENDING

    invitation, _channel = _invitation_for(invitation_id, user, session_id=session_id)
    if invitation["status"] != INVITATION_PENDING:
        raise CollaborativeError(409, "invitation_not_pending", current_status=invitation["status"])
    answered = _repo().answer_invitation(invitation_id, status=INVITATION_DECLINED)
    if answered is None:
        raise CollaborativeError(409, "invitation_not_pending", current_status=_current_status(invitation))
    return answered


def cancel_invitation(channel: dict, invitation_id: str, user: dict, *, manager: bool) -> dict:
    from src.repositories.collaborative_sessions_pg import INVITATION_CANCELLED, INVITATION_PENDING

    repo = _repo()
    invitation = repo.get_invitation(invitation_id)
    if invitation is None or invitation["channel_id"] != channel["id"]:
        raise CollaborativeError(404, "invitation_not_found")
    if not manager and invitation["invited_by_user_id"] != user["id"]:
        raise CollaborativeError(403, "channel_role_required", required=["owner", "manager"])
    if invitation["status"] != INVITATION_PENDING:
        raise CollaborativeError(409, "invitation_not_pending", current_status=invitation["status"])
    answered = repo.answer_invitation(invitation_id, status=INVITATION_CANCELLED)
    if answered is None:
        raise CollaborativeError(409, "invitation_not_pending", current_status=invitation["status"])
    return answered


def my_scope(channel: dict, user: dict) -> dict:
    own = _own_harness(channel, user)
    return cc.harness_scope(own.get("options") if own else None)


def my_guard_rails(channel: dict, user: dict) -> dict | None:
    row = _repo().get_member_guard_rails(channel["id"], user["id"])
    return {**row, "scope": my_scope(channel, user)} if row else None


def put_scope(channel: dict, user: dict, scope: dict) -> dict:
    from src.repositories import chat_channel_contributions_repo

    own = _own_harness(channel, user)
    if own is None:
        raise CollaborativeError(404, "harness_not_found")
    options = {**(own.get("options") or {}), "scope": cc.normalize_scope(scope)}
    chat_channel_contributions_repo().update_options(own["id"], title=None, body=None, options=options)
    return options["scope"]


def put_guard_rails(channel: dict, user: dict, markdown: str, scope: dict | None = None) -> dict:
    row = _repo().put_member_guard_rails(channel["id"], user["id"], clean_guard_rails(markdown))
    applied = put_scope(channel, user, scope) if scope is not None else my_scope(channel, user)
    return {**row, "scope": applied}


def _person_view(user_id: str, info: dict) -> dict:
    row = info.get(user_id) or {}
    return {"user_id": user_id, "name": row.get("name"), "email": row.get("email")}


def harness_view(r: cc.Resolved) -> dict:
    a = r.asset
    sources = a.get("sources") or {}
    return {
        "contribution_id": r.id,
        "usable": r.usable,
        "unusable_reason": r.reason,
        "summary": cc.harness_summary(r) if r.usable else None,
        "connections": [
            {
                "id": sid,
                "name": str(source.get("name") or sid),
                "tools": sum(1 for t in r.tools if t.get("source_id") == sid),
            }
            for sid, source in sources.items()
        ],
        "tables": len(r.tables),
        "collections": len(r.collections),
        "skills": len(a.get("skills") or []),
        "scope": cc.harness_scope(r.contribution.get("options")),
    }


HARNESS_USES_MAX = 200


def harness_uses(channel: dict, user: dict, *, limit: int) -> list[dict]:
    from src.chat_channels.guard_rail_gate import request_summary
    from src.repositories import chat_channel_contributions_repo, users_repo

    rows = chat_channel_contributions_repo().tool_calls_by_contributor(
        channel["id"], user["id"], limit=max(1, min(limit, HARNESS_USES_MAX))
    )
    askers = {str(r["actor_user_id"]) for r in rows if r.get("actor_user_id")}
    info = {uid: users_repo().get_by_id(uid) or {} for uid in askers}
    return [
        {
            "id": row["id"],
            "tool": row["tool"],
            "request": request_summary(row["tool"], row.get("arguments")),
            "status": row["status"],
            "decision": row.get("classifier_decision"),
            "reason": row.get("classifier_reason") or row.get("blocked_by"),
            "asker": _person_view(str(row["actor_user_id"]), info) if row.get("actor_user_id") else None,
            "turn_id": row.get("turn_id"),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def invitation_views(channel: dict, rows: list[dict], *, viewer_id: str, info: dict | None = None) -> list[dict]:
    from src.repositories import users_repo

    if info is None:
        ids = {r["user_id"] for r in rows} | {r["invited_by_user_id"] for r in rows}
        info = users_repo().get_info_by_ids(sorted(ids)) if ids else {}
    return [
        {
            "id": r["id"],
            "session_id": channel["id"],
            **_person_view(r["user_id"], info),
            "invited_by": _person_view(r["invited_by_user_id"], info),
            "message": r.get("message"),
            "drafted_guard_rails": r.get("drafted_guard_rails") if r["user_id"] == viewer_id else None,
            "status": r["status"],
            "created_at": r["created_at"],
            "answered_at": r.get("answered_at"),
        }
        for r in rows
    ]


def detail_view(channel: dict, user: dict, *, imported_messages: int | None = None) -> dict:
    from src.repositories import agents_repo, users_repo
    from src.repositories.chat_channel_contributions_pg import LIVE_STATUSES
    from src.repositories.collaborative_sessions_pg import INVITATION_CANCELLED

    channels = _channels()
    members = channels.list_members(channel["id"])
    invitations = [i for i in _repo().list_invitations(channel["id"]) if i["status"] != INVITATION_CANCELLED]
    ids = {m["user_id"] for m in members} | {i["user_id"] for i in invitations}
    ids |= {i["invited_by_user_id"] for i in invitations}
    info = users_repo().get_info_by_ids(sorted(ids)) if ids else {}
    docs = _repo().guard_rails_for_channel(channel["id"])
    ctx = cc.effective_context(channel)
    harnesses = {
        r.contribution["contributed_by_user_id"]: r
        for r in ctx.items
        if r.kind == cc.KIND_HARNESS and r.contribution["status"] in LIVE_STATUSES
    }
    threads = channels.list_threads(channel["id"], include_closed=True)
    member_threads = {t["member_session_user_id"]: t["id"] for t in threads if t.get("member_session_user_id")}
    agent = agents_repo().get_by_id(channel["agent_id"]) or {}
    member_views = []
    for m in members:
        doc = docs.get(m["user_id"])
        r = harnesses.get(m["user_id"])
        member_views.append(
            {
                **_person_view(m["user_id"], info),
                "role": m["role"],
                "joined_at": m["joined_at"],
                "member_session_thread_id": member_threads.get(m["user_id"]) if m["user_id"] == user["id"] else None,
                "guard_rails": {"markdown": doc["markdown"], "updated_at": doc["updated_at"]} if doc else None,
                "harness": harness_view(r) if r is not None else None,
            }
        )
    return {
        "id": channel["id"],
        "title": channel["name"],
        "goal": channel["description"],
        "agent": {"id": channel["agent_id"], "slug": agent.get("slug"), "name": agent.get("name")},
        "my_role": next((m["role"] for m in members if m["user_id"] == user["id"]), "member"),
        "main_thread_id": channel.get("main_thread_id"),
        "my_member_session_thread_id": member_threads.get(user["id"]),
        "artifact_id": channel.get("artifact_id"),
        "source_conversation_id": channel.get("source_conversation_id"),
        "consent_text": CONSENT_TEXT,
        "imported_messages": imported_messages,
        "members": member_views,
        "invitations": invitation_views(channel, invitations, viewer_id=user["id"], info=info),
        "created_at": channel["created_at"],
        "archived": channel.get("archived_at") is not None,
    }


def list_view(user: dict, *, conversation_id: str | None) -> dict:
    from src.repositories import users_repo
    from src.repositories.chat_channels_pg import ROLE_OWNER

    channels = _channels()
    repo = _repo()
    rows = repo.list_for_user(user["id"], conversation_id=(conversation_id or "").strip() or None)
    ids = [c["id"] for c in rows]
    pending = repo.pending_invitations_for_channels(ids)
    last = repo.last_activity(ids)
    unread: dict[str, int] = {}
    for state in channels.read_state(user["id"], channel_ids=ids) if ids else []:
        if not state["closed"]:
            unread[state["channel_id"]] = unread.get(state["channel_id"], 0) + int(state["unread"])
    owners: dict[str, str] = {}
    counts: dict[str, int] = {}
    my_threads: dict[str, str | None] = {}
    for c in rows:
        members = channels.list_members(c["id"])
        counts[c["id"]] = len(members)
        owner = next((m["user_id"] for m in members if m["role"] == ROLE_OWNER), None)
        if owner:
            owners[c["id"]] = owner
        my_threads[c["id"]] = next(
            (
                t["id"]
                for t in channels.list_threads(c["id"], include_closed=True)
                if t.get("member_session_user_id") == user["id"]
            ),
            None,
        )
    invitations = repo.list_pending_for_user(user["id"])
    people = set(owners.values()) | {i["invited_by_user_id"] for i in invitations}
    info = users_repo().get_info_by_ids(sorted(people)) if people else {}
    sessions = [
        {
            "id": c["id"],
            "title": c["name"],
            "goal": c["description"],
            "owner": _person_view(owners[c["id"]], info) if c["id"] in owners else None,
            "my_role": c.get("my_role") or "member",
            "member_count": counts[c["id"]],
            "pending_invitations": pending.get(c["id"], 0),
            "main_thread_id": c.get("main_thread_id"),
            "my_member_session_thread_id": my_threads.get(c["id"]),
            "unread": unread.get(c["id"], 0),
            "last_activity_at": last.get(c["id"]),
            "artifact_id": c.get("artifact_id"),
            "source_conversation_id": c.get("source_conversation_id"),
            "created_at": c["created_at"],
            "archived": c.get("archived_at") is not None,
        }
        for c in rows
    ]
    invites = [
        {
            "id": i["id"],
            "session_id": i["channel_id"],
            "title": i["channel_name"],
            "goal": i["channel_description"],
            "invited_by": _person_view(i["invited_by_user_id"], info),
            "message": i.get("message"),
            "drafted_guard_rails": i.get("drafted_guard_rails"),
            "consent_text": CONSENT_TEXT,
            "created_at": i["created_at"],
        }
        for i in invitations
    ]
    return {
        "source": "server",
        "sessions": sessions,
        "invitations": invites,
        "my_sharing_rules": sharing_rules_of(user["id"]),
    }


def question_view(row: dict, info: dict, *, viewer_id: str) -> dict:
    request = row.get("request") or {}
    asked_by_viewer = row.get("asker_user_id") == viewer_id
    return {
        "id": row["id"],
        "session_id": row["channel_id"],
        "lender": _person_view(row["lender_user_id"], info),
        "asker": _person_view(row["asker_user_id"], info) if row.get("asker_user_id") else None,
        "contribution_id": row.get("contribution_id"),
        "turn_id": row.get("turn_id"),
        "thread_id": row.get("thread_id") if asked_by_viewer else None,
        "tool": request.get("tool"),
        "arguments": request.get("arguments") or {},
        "description": request.get("description"),
        "mutating": bool(request.get("mutating")),
        "asking_message": request.get("asking_message"),
        "reason": row.get("reason"),
        "proposal": row.get("proposal"),
        "status": row["status"],
        "note": row.get("note"),
        "decided_by": request.get("decided_by"),
        "overturned": bool(request.get("overturned")),
        "created_at": row["created_at"],
        "answered_at": row.get("answered_at"),
    }


def list_questions(channel: dict, user: dict, *, status: str | None, mine_only: bool) -> list[dict]:
    from src.repositories import chat_channel_contributions_repo, users_repo

    statuses = (status,) if status else None
    rows = chat_channel_contributions_repo().list_questions(
        channel["id"],
        lender_user_id=user["id"] if mine_only else None,
        involving_user_id=None if mine_only else user["id"],
        statuses=statuses,
        include_decided=True,
    )
    ids = {r["lender_user_id"] for r in rows} | {r["asker_user_id"] for r in rows if r.get("asker_user_id")}
    info = users_repo().get_info_by_ids(sorted(ids)) if ids else {}
    return [question_view(r, info, viewer_id=user["id"]) for r in rows]


def answer_question(channel: dict, user: dict, question_id: str, *, decision: str, note: str | None) -> dict:
    from src.repositories import chat_channel_contributions_repo, users_repo
    from src.repositories.collaborative_sessions_pg import QUESTION_ALLOWED, QUESTION_OPEN, QUESTION_REFUSED

    repo = chat_channel_contributions_repo()
    question = repo.get_question(question_id)
    if question is None or question["channel_id"] != channel["id"] or question["lender_user_id"] != user["id"]:
        raise CollaborativeError(404, "question_not_found")
    if decision not in ("allow", "refuse"):
        raise CollaborativeError(422, "decision_invalid", allowed=["allow", "refuse"])
    cleaned = _clean_line(note, INVITE_MESSAGE_MAX_CHARS)
    if question["status"] != QUESTION_OPEN:
        from src.chat_channels.guard_rail_gate import DECIDED_BY_CLASSIFIER

        request = question.get("request") or {}
        refused_by_function = (
            question["status"] == QUESTION_REFUSED
            and request.get("decided_by") == DECIDED_BY_CLASSIFIER
            and not request.get("overturned")
        )
        if not (refused_by_function and decision == "allow"):
            raise CollaborativeError(409, "question_not_open", question_status=question["status"])
        overturned = repo.overturn_refusal(question_id, note=cleaned)
        if overturned is None:
            raise CollaborativeError(409, "question_not_open", question_status=_question_status_now(question))
        ids = {overturned["lender_user_id"]} | (
            {overturned["asker_user_id"]} if overturned.get("asker_user_id") else set()
        )
        return question_view(overturned, users_repo().get_info_by_ids(sorted(ids)), viewer_id=user["id"])
    status = QUESTION_ALLOWED if decision == "allow" else QUESTION_REFUSED
    answered = repo.answer_question_and_close_calls(
        question_id,
        status=status,
        note=cleaned,
        call_status="done" if decision == "allow" else "blocked",
        call_note=f"{decision}ed by {cc.display_name(user)}" + (f": {cleaned}" if cleaned else ""),
    )
    if answered is None:
        raise CollaborativeError(409, "question_not_open", question_status=_question_status_now(question))
    ids = {answered["lender_user_id"]} | ({answered["asker_user_id"]} if answered.get("asker_user_id") else set())
    info = users_repo().get_info_by_ids(sorted(ids))
    return question_view(answered, info, viewer_id=user["id"])


def _question_status_now(question: dict) -> str:
    from src.repositories import chat_channel_contributions_repo

    return (chat_channel_contributions_repo().get_question(question["id"]) or question)["status"]


def retry_text(question: dict, decision: str, note: str | None) -> str:
    asker = (question.get("asker") or {}).get("name") or "the asker"
    tool = question.get("tool") or "the call"
    if question.get("overturned"):
        text = (
            f"Guard rail answer: the decision function refused the use of my {tool} for {asker}'s request; "
            "I allow it anyway and take responsibility for it"
        )
        if note:
            text += f" ({note})"
        return text + ". " + _retry_instruction(question)
    verb = "allowed" if decision == "allow" else "refused"
    text = f"Guard rail answer: I {verb} the use of my {tool} for {asker}'s request"
    if note:
        text += f" ({note})"
    text += ". " + (
        _retry_instruction(question) if decision == "allow" else "Do not retry it; tell them it was refused."
    )
    return text


def _retry_instruction(question: dict) -> str:
    arguments = question.get("arguments") or {}
    if not arguments:
        return "Go ahead and retry it."
    shown = json.dumps(arguments, ensure_ascii=False, sort_keys=True)[:RETRY_ARGUMENTS_MAX_CHARS]
    return f"Go ahead and retry it with exactly these arguments, so my answer covers it: {shown}"
