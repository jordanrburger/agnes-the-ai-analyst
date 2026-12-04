from __future__ import annotations

import logging
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.chat.profiles import live_profile
from src.corporate_memory.allocation import (
    AGENT,
    ORGANISATION,
    PERSONAL,
    REPOSITORY,
    RulesBudget,
    allocate,
    greedy,
    quota,
    tokens_for,
)
from src.memory_rules import (
    AGENT_NOTES_FILENAME,
    AGENT_NOTES_PATH,
    RULES_DIR,
    USER_NOTES_PATH,
    WRITER_SANDBOX,
    item_identity,
    note_line,
    render_agent_notes,
    render_personal_notes,
    render_rule_files,
)

logger = logging.getLogger(__name__)

PRIVATE_ORIGINS: frozenset[str] = frozenset({"session", "user_pat", "slack_dm", "teams_dm"})


@dataclass(frozen=True)
class SessionMemory:
    budget: RulesBudget
    organisation: list[dict] | None = None
    personal: list[dict] | None = None
    agent: list[dict] = field(default_factory=list)
    recipe: str = ""
    subject: Any = None
    notes_agent: dict | None = None
    pages: dict | None = None


def _budget() -> RulesBudget:
    from app.instance_config import get_memory_rules_budget

    return get_memory_rules_budget()


def _as_utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _started_before(notes: list[dict], as_of: datetime | None) -> list[dict]:
    if as_of is None:
        return notes
    cutoff = _as_utc(as_of)
    return [note for note in notes if note.get("activated_at") is None or _as_utc(note["activated_at"]) <= cutoff]


def note_tokens(note: Mapping) -> int:
    return tokens_for(f"{note_line(note)}\n")


def organisation_tokens(item: Mapping) -> int:
    block = f"---\n## {item.get('title') or ''}\n{item_identity(dict(item))}\n{item.get('content') or ''}\n"
    return tokens_for(block)


def within_share(notes: Sequence[Mapping], scope: str, budget: RulesBudget | None = None) -> list:
    return greedy(list(notes), note_tokens, quota(budget or _budget(), scope))


def _agent_row(agent_id: str) -> dict | None:
    from src.repositories import agents_repo

    return agents_repo().get_by_id(agent_id, include_managed=True)


def _person(session: Any, owner: dict | None) -> dict | None:
    if owner is not None:
        return dict(owner)
    email = getattr(session, "user_email", None)
    if not email:
        return None
    from src.repositories import users_repo

    row = users_repo().get_by_email(email)
    return dict(row) if row else None


def _private_hop(session: Any, person_id: str) -> bool:
    from app.chat.agent_profile import memory_audience_is_public, memory_reader_ids
    from src.source_access.session_origin import effective_origin

    agent_id = getattr(session, "agent_id", None)
    return bool(
        not getattr(session, "memory_off", False)
        and not getattr(session, "channel_thread_id", None)
        and not memory_audience_is_public(session)
        and effective_origin(session) in PRIVATE_ORIGINS
        and memory_reader_ids(session) == [person_id]
        and (not agent_id or personal_allowed_on(_agent_row(str(agent_id)), person_id))
    )


def is_private_conversation(session: Any, person_id: str) -> bool:
    from src.repositories import chat_session_repo
    from src.standing_instructions.resolver import MAX_DELEGATION_HOPS

    current = session
    for _ in range(MAX_DELEGATION_HOPS + 1):
        if current is None or not _private_hop(current, person_id):
            return False
        parent_id = getattr(current, "delegated_from", None)
        if not parent_id:
            return True
        current = chat_session_repo().get_session(str(parent_id))
    return False


def personal_allowed_on(agent: Mapping | None, person_id: str) -> bool:
    return bool(
        agent and agent.get("deleted_at") is None and person_id and str(agent.get("owner_user_id") or "") == person_id
    )


def personal_notes_agent(session: Any, owner: dict | None) -> dict | None:
    from app.chat.user_memory import chat_user_memory_available, personal_mode

    if session is None or live_profile(session) or not getattr(session, "agent_id", None):
        return None
    person = _person(session, owner)
    person_id = str(person.get("id") or "") if person else ""
    if not person_id or not chat_user_memory_available():
        return None
    try:
        agent = _agent_row(str(session.agent_id))
    except Exception:
        logger.exception("session memory: agent lookup failed")
        return None
    if not personal_allowed_on(agent, person_id) or not is_private_conversation(session, person_id):
        return None
    if personal_mode(person_id) == "off":
        return None
    return agent


def _personal_notes(person_id: str, as_of: datetime | None) -> list[dict]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo
    from src.sharepoint_access.manifest import readable_agent_memories, reader_scopes

    notes = memory_notes_repo().list_active(reader=MemoryReader.notebook_of_user(person_id))
    return _started_before(readable_agent_memories(reader_scopes([person_id]), notes), as_of)


def repository_derived(note: Mapping) -> bool:
    from src.corporate_memory.scope_moves import PERSONAL_REPO

    return note.get("source_kind") == PERSONAL_REPO


def repository_capture_on() -> bool:
    from app.switches import switch_value
    from src.knowledge_repository.settings import feature_enabled

    return bool(switch_value("knowledge_repository_capture")) and feature_enabled()


def _repository_session(session: Any) -> str | None:
    from src.repositories import use_pg
    from src.source_access.session_audience import REPOSITORY_FULL_ORIGINS
    from src.source_access.session_origin import effective_origin

    session_id = getattr(session, "id", None)
    if not session_id or not use_pg() or not repository_capture_on():
        return None
    origin = effective_origin(session)
    return str(session_id) if origin in REPOSITORY_FULL_ORIGINS and origin in PRIVATE_ORIGINS else None


def claim_for_repository_notes(session: Any, person_id: str) -> bool:
    from src.source_access.refusals import SourceAccessRefusal
    from src.source_access.session_audience import claim_private_for_repository

    session_id = _repository_session(session)
    if session_id is None:
        return False
    try:
        claim_private_for_repository(session_id, person_id)
    except SourceAccessRefusal:
        return False
    except Exception:
        logger.exception("session memory: session %s could not be claimed private", session_id)
        return False
    return True


def received_repository_notes(session: Any, person_id: str) -> bool:
    from src.source_access.session_audience import may_read_repository, repository_touched

    session_id = _repository_session(session)
    if session_id is None:
        return False
    try:
        return repository_touched(session_id) and may_read_repository(session_id, person_id)
    except Exception:
        logger.exception("session memory: could not read whether session %s may hold repository notes", session_id)
        return False


def _without_repository_notes(notes: list[dict]) -> list[dict]:
    return [note for note in notes if not repository_derived(note)]


def _agent_notes_apply(session: Any, agent: Mapping | None) -> bool:
    from app.chat.artifact_chat import is_artifact_bound
    from src.agent_action_policy import is_action_mode_session

    return bool(
        agent
        and not agent.get("is_default")
        and agent.get("deleted_at") is None
        and not is_action_mode_session(session)
        and not is_artifact_bound(session)
        and not getattr(session, "channel_thread_id", None)
    )


def _agent_notes(session: Any, agent: dict) -> list[dict]:
    from app.chat.agent_profile import active_memories_for_readers, memory_audience_is_public, memory_reader_ids

    return active_memories_for_readers(
        agent, memory_reader_ids(session), shared_only=memory_audience_is_public(session)
    )


def organisation_subject(session: Any, owner: dict | None) -> Any:
    from app.auth.scoring_identity import session_is_scoring
    from app.chat.session_identity import content_principal, narrows_the_caller

    if session is None or not getattr(session, "user_email", None):
        return None
    if getattr(session, "agent_id", None) or session_is_scoring(session):
        if owner is None:
            return None
        principal = content_principal(session, owner)
        return principal if narrows_the_caller(principal, owner) else owner
    return _person(session, owner)


def _organisation_bundle(subject: Any, as_of: datetime | None) -> dict | None:
    from app.api.memory import build_agent_bundle

    if subject is None:
        return None
    try:
        return build_agent_bundle(subject, None, now=as_of, ranked_only=True)
    except Exception:
        logger.exception("session memory: organisation items could not be selected")
        return None


def select_session_memory(session: Any, owner: dict | None = None) -> SessionMemory:
    budget = _budget()
    as_of = getattr(session, "started_at", None)
    subject = organisation_subject(session, owner)
    bundle = _organisation_bundle(subject, as_of)
    organisation = None if bundle is None else list(bundle.get("approved") or [])
    pages = bundle.get("pages") if bundle is not None and isinstance(bundle.get("pages"), dict) else None
    index_entry: dict = {"pages_index": True}
    notes_agent = personal_notes_agent(session, owner) if budget.total > 0 else None
    personal: list[dict] | None = None
    recipe = ""
    if notes_agent is not None:
        person_id = str(notes_agent["owner_user_id"])
        try:
            personal = _personal_notes(person_id, as_of)
        except Exception:
            logger.exception("session memory: personal notes could not be read")
            notes_agent = None
        if notes_agent is not None and notes_agent.get("is_default"):
            from app.chat.user_memory import personal_mode
            from app.chat.user_memory_rules import personal_recipe

            recipe = personal_recipe(personal_mode(person_id))
    agent_notes: list[dict] = []
    agent_id = getattr(session, "agent_id", None)
    if agent_id and session is not None:
        try:
            agent = notes_agent if notes_agent and str(notes_agent.get("id")) == str(agent_id) else _agent_row(agent_id)
            if agent is not None and _agent_notes_apply(session, agent):
                agent_notes = _agent_notes(session, dict(agent))
        except Exception:
            logger.exception("session memory: agent notes could not be read")
            agent_notes = []
    costs: dict[int, int] = {id(index_entry): int((pages or {}).get("token_estimate") or 0)}
    for item in organisation or []:
        costs[id(item)] = organisation_tokens(item)
    for note in [*(personal or []), *agent_notes]:
        costs[id(note)] = note_tokens(note)
    typed = _without_repository_notes(personal or [])
    derived = [note for note in personal or [] if repository_derived(note)] if repository_capture_on() else []
    company = [index_entry, *(organisation or [])] if pages is not None else organisation or []
    ranked = {ORGANISATION: company, PERSONAL: typed, AGENT: agent_notes, REPOSITORY: derived}
    picks = allocate(budget, ranked, lambda entry: costs[id(entry)])
    owner_id = str(notes_agent["owner_user_id"]) if notes_agent is not None else ""
    if picks.get(REPOSITORY) and not claim_for_repository_notes(session, owner_id):
        picks = allocate(budget, {**ranked, REPOSITORY: []}, lambda entry: costs[id(entry)])
    if not any(entry is index_entry for entry in picks[ORGANISATION]):
        pages = None
    picks[ORGANISATION] = [entry for entry in picks[ORGANISATION] if entry is not index_entry]
    chosen = {id(note) for note in [*picks[PERSONAL], *picks.get(REPOSITORY, [])]}
    return SessionMemory(
        budget=budget,
        organisation=None if organisation is None else picks[ORGANISATION],
        personal=None if notes_agent is None else [note for note in personal or [] if id(note) in chosen],
        agent=picks[AGENT],
        recipe=recipe,
        subject=subject,
        notes_agent=notes_agent,
        pages=pages,
    )


def personal_notes_unbudgeted(session: Any, owner: dict | None = None) -> list[dict]:
    notes_agent = personal_notes_agent(session, _person(session, owner))
    if notes_agent is None:
        return []
    return _received_personal_notes(session, str(notes_agent["owner_user_id"]))


def _received_personal_notes(session: Any, person_id: str) -> list[dict]:
    notes = _personal_notes(person_id, None)
    if received_repository_notes(session, person_id):
        return notes
    return _without_repository_notes(notes)


def selection_for(session: Any, owner: dict | None = None) -> SessionMemory:
    return select_session_memory(session, _person(session, owner))


def delivered_refs(selection: SessionMemory) -> list[tuple[str, int]]:
    refs = [(item["id"], item["revision"]) for item in selection.organisation or [] if "revision" in item]
    paged = [(str(ref[0]), int(ref[1])) for ref in (selection.pages or {}).get("refs") or [] if len(ref) == 2]
    return list(dict.fromkeys([*refs, *paged]))


def organisation_rule_files(selection: SessionMemory, decisions: Mapping | None = None) -> dict[str, str] | None:
    if selection.organisation is None:
        return None
    return render_rule_files(
        [], selection.organisation, writer=WRITER_SANDBOX, decisions=decisions, pages=selection.pages
    )


def note_files(selection: SessionMemory) -> dict[str, str]:
    files: dict[str, str] = {}
    if selection.personal is not None:
        files[USER_NOTES_PATH] = render_personal_notes(selection.personal, recipe=selection.recipe)
    rendered = render_agent_notes(selection.agent)
    if rendered is not None:
        files[AGENT_NOTES_PATH] = rendered
    return files


def session_memory_members(
    session: Any, owner: dict | None, decisions: Mapping | None = None, *, selection: SessionMemory | None = None
) -> dict[str, bytes]:
    chosen = selection or select_session_memory(session, owner)
    rules = organisation_rule_files(chosen, decisions) or {}
    members = {f"{RULES_DIR}/{name}": text.encode("utf-8") for name, text in rules.items()}
    members.update({path: text.encode("utf-8") for path, text in note_files(chosen).items()})
    if chosen.notes_agent is not None and chosen.notes_agent.get("is_default"):
        from app.services.memory_auto_default_notify import notify_memory_auto_default

        notify_memory_auto_default(chosen.notes_agent)
    return members


def write_agent_notes(session: Any, session_dir: Path, owner: dict | None = None) -> int:
    try:
        selection = selection_for(session, owner)
        rendered = render_agent_notes(selection.agent)
        claude_dir = session_dir / ".claude"
        if rendered is None:
            if claude_dir.is_dir() and not claude_dir.is_symlink():
                (claude_dir / "rules" / AGENT_NOTES_FILENAME).unlink(missing_ok=True)
            return 0
        if claude_dir.is_symlink():
            claude_dir.unlink()
            shared = session_dir.parent.parent / "workspace" / ".claude"
            if session_dir.parent.name == "sessions" and shared.is_dir() and not shared.is_symlink():
                shutil.copytree(shared, claude_dir, ignore=shutil.ignore_patterns(AGENT_NOTES_FILENAME))
        (claude_dir / "rules").mkdir(parents=True, exist_ok=True)
        (claude_dir / "rules" / AGENT_NOTES_FILENAME).write_text(rendered, encoding="utf-8")
        return len(selection.agent)
    except Exception:
        logger.exception(
            "agent notes were not written for session %s; spawn continues without them", getattr(session, "id", None)
        )
        return 0


NOTE_ORIGIN_LABELS: Mapping[str, str] = {PERSONAL: "your note", AGENT: "agent note"}


def own_credential(request: Any, user: Any) -> bool:
    from app.auth.dependencies import is_person_token_payload
    from app.auth.session_binding import request_chat_session_id
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.service_accounts import is_person

    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not is_person(user):
        return False
    return bool(
        is_person_token_payload(getattr(request.state, "token_payload", None))
        and not request_chat_session_id(request, user)
    )


def _readable_person(user: Any) -> str | None:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.source_access.principal import is_view_as

    if not isinstance(user, dict) or isinstance(user, PRINCIPAL_TYPES) or not user.get("id") or is_view_as(user):
        return None
    return str(user["id"])


def _own_person_id(user: Any) -> str | None:
    from app.chat.user_memory import chat_user_memory_available, personal_mode

    person_id = _readable_person(user)
    if person_id is None or not chat_user_memory_available() or personal_mode(person_id) == "off":
        return None
    return person_id


def searchable_notes(user: Any, *, chat_session_id: str | None, own: bool) -> dict[str, list[dict]]:
    from src.repositories import chat_session_repo

    if _readable_person(user) is None:
        return {}
    if not chat_session_id:
        person_id = _own_person_id(user) if own else None
        return {PERSONAL: _personal_notes(person_id, None)} if person_id else {}
    session = chat_session_repo().get_session(str(chat_session_id))
    if session is None or str(getattr(session, "user_email", "") or "") != str(user.get("email") or ""):
        return {}
    found: dict[str, list[dict]] = {}
    notes_agent = personal_notes_agent(session, user)
    if notes_agent is not None:
        found[PERSONAL] = _received_personal_notes(session, str(notes_agent["owner_user_id"]))
    agent_id = getattr(session, "agent_id", None)
    agent = _agent_row(str(agent_id)) if agent_id else None
    if agent is not None and _agent_notes_apply(session, agent):
        found[AGENT] = _agent_notes(session, dict(agent))
    return found


def personal_bundle(user: Any, *, own: bool) -> dict | None:
    person_id = _own_person_id(user) if own else None
    if person_id is None:
        return None
    notes = within_share(_without_repository_notes(_personal_notes(person_id, None)), PERSONAL)
    return {"notes": len(notes), "text": render_personal_notes(notes)}
