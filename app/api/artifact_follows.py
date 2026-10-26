from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.artifacts.access import effective_level, human_id, require_artifacts_enabled
from app.auth.dependencies import get_current_user, require_human_credential
from app.auth.session_binding import request_chat_session_id
from src.artifacts import feed, follows
from src.artifacts.errors import ArtifactError
from src.artifacts.identity import is_agent_credential
from src.audit_helpers import log_safe
from src.personal_agent.settings import suggest_timezones, valid_digest_time, valid_timezone

router = APIRouter(tags=["artifacts"], dependencies=[Depends(require_artifacts_enabled)])


class FollowCreate(BaseModel):
    artifact: str = Field(max_length=200, description="The artifact's id or share id.")


class FollowItem(BaseModel):
    artifact_id: str
    title: str | None = None
    url: str | None = None
    source: str
    state: str
    expires_at: datetime | None = None


class FollowsResponse(BaseModel):
    follows: list[FollowItem]
    count: int
    limit: int
    skipped: list[FollowItem]


class FeedEvent(BaseModel):
    event_id: str
    position: int
    kind: str
    audience: str
    artifact_id: str
    artifact_title: str | None = None
    artifact_url: str | None = None
    actor_user_id: str | None = None
    actor_agent_id: str | None = None
    thread_id: str | None = None
    comment_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class FeedResponse(BaseModel):
    events: list[FeedEvent]
    next_after: int


SettingSource = Literal["personal", "instance_default"]


class PersonalAgentSettings(BaseModel):
    auto_follow: bool
    digest_local_time: str = Field(description="Effective local time of the daily digest, HH:MM.")
    digest_local_time_source: SettingSource = Field(
        description="personal (you set it) or instance_default (the instance's default, followed live)."
    )
    timezone: str = Field(description="Effective IANA time zone of the daily digest.")
    timezone_source: SettingSource = Field(
        description="personal (you set it) or instance_default (the instance's default, followed live)."
    )
    backfill_state: str
    backfill_done_at: datetime | None = None
    paused: bool = False
    pause_reason: str | None = Field(
        default=None, description="Why the agent is not waking: user (you paused it) or budget (monthly cap reached)."
    )


class PersonalAgentSettingsUpdate(BaseModel):
    auto_follow: bool | None = None
    paused: bool | None = Field(default=None, description="Pause or resume the agent's autonomous wakes.")
    digest_local_time: str | None = Field(
        default=None, description="Local time of the daily digest, HH:MM; null goes back to the instance default."
    )
    timezone: str | None = Field(
        default=None, description="IANA time zone name, e.g. Europe/Prague; null goes back to the instance default."
    )


def _person(user: Any = Depends(get_current_user)) -> dict:
    from src.repositories import artifact_follows_repo

    artifact_follows_repo()
    if is_agent_credential(user):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "follow_requires_user_credential",
                "message": "follows and the event feed belong to a person, not to an agent credential",
            },
        )
    if not follows.feature_enabled():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "personal_artifact_agent_disabled",
                "message": "the personal artifact agent is switched off on this instance",
            },
        )
    from src.personal_agent.audience import audience_decision

    eligible, reason = audience_decision(human_id(user))
    if not eligible:
        raise _not_available(reason)
    return user


def _not_available(reason: str | None) -> HTTPException:
    from src.personal_agent.audience import refusal_code

    return HTTPException(
        status_code=409,
        detail={
            "error": refusal_code(reason),
            "reason": reason,
            "message": "the personal artifact agent is not available to you on this instance",
        },
    )


def _pause_state(user_id: str) -> tuple[bool, str | None]:
    from src.personal_agent import spend
    from src.repositories import personal_agents_repo

    binding = personal_agents_repo().get(user_id)
    if binding is not None and binding["state"] == "paused":
        return True, binding.get("paused_reason") or "user"
    if spend.month_state(user_id)["exhausted"]:
        return True, "budget"
    return False, None


def _settings_out(row: dict) -> dict:
    from src.personal_agent.digest import effective_schedule

    paused, reason = _pause_state(row["user_id"])
    return {
        "auto_follow": row["auto_follow"],
        **effective_schedule(row),
        "backfill_state": row["backfill_state"],
        "backfill_done_at": row["backfill_done_at"],
        "paused": paused,
        "pause_reason": reason,
    }


def _resolve_artifact(user: dict, reference: str) -> dict:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    artifact = repo.get(reference) or repo.get_by_share_id(reference)
    judged = {**user, "is_admin": False}
    if artifact is None or effective_level(judged, artifact) is None:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    return artifact


@router.get("/api/me/artifact-follows", response_model=FollowsResponse)
def list_follows(user: dict = Depends(_person)) -> dict:
    """The artifacts you follow, why, and what was not followed at the limit."""
    return feed.authorized_follows(user)


@router.post("/api/me/artifact-follows", status_code=201, response_model=FollowItem)
def add_follow(body: FollowCreate, user: dict = Depends(_person)) -> dict:
    """Follow an artifact by hand. This also clears an earlier unfollow."""
    artifact = _resolve_artifact(user, body.artifact)
    try:
        row = follows.follow_manual(human_id(user), str(artifact["id"]))
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    log_safe(user_id=human_id(user), action="artifact.follow.add", resource=str(artifact["id"]), params={})
    return {
        "artifact_id": artifact["id"],
        "title": artifact.get("title"),
        "url": feed.artifact_url(artifact),
        "source": row["source"],
        "state": row["state"],
        "expires_at": row["expires_at"],
    }


@router.delete("/api/me/artifact-follows/{artifact_id}", status_code=204)
def remove_follow(artifact_id: str, user: dict = Depends(_person)) -> None:
    """Unfollow an artifact. Events not yet delivered for it are cancelled and automatic following stays off for it."""
    from src.repositories import artifacts_repo

    found = artifacts_repo().get(artifact_id)
    readable = found is not None and effective_level({**user, "is_admin": False}, found) is not None
    changed = follows.unfollow(human_id(user), artifact_id, create=readable)
    log_safe(user_id=human_id(user), action="artifact.follow.remove", resource=artifact_id, params={"changed": changed})


@router.get("/api/me/artifact-events", response_model=FeedResponse)
def list_events(
    after: int = Query(0, ge=0, description="Return events positioned after this cursor."),
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(_person),
) -> dict:
    """Events on artifacts you follow (and mentions and shares addressed to you) after a cursor, minus your own actions."""
    return feed.authorized_feed(user, after=after, limit=limit)


@router.get("/api/me/personal-agent/settings", response_model=PersonalAgentSettings)
def get_settings(user: dict = Depends(_person)) -> dict:
    """Your personal artifact agent settings."""
    from src.repositories import personal_agent_settings_repo

    return _settings_out(personal_agent_settings_repo().get(human_id(user)))


@router.patch("/api/me/personal-agent/settings", response_model=PersonalAgentSettings)
def update_settings(body: PersonalAgentSettingsUpdate, user: dict = Depends(_person)) -> dict:
    """Change automatic following, the digest time or the time zone; null for either goes back to the instance default."""
    from src.repositories import personal_agent_settings_repo

    fields = body.model_dump(exclude_unset=True)
    if fields.get("auto_follow") is None:
        fields.pop("auto_follow", None)
    pause = fields.pop("paused", None)
    for name in ("digest_local_time", "timezone"):
        if name in fields:
            fields[name] = (fields[name] or "").strip() or None
    if fields.get("digest_local_time") is not None and not valid_digest_time(fields["digest_local_time"]):
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_digest_time", "message": "digest_local_time must be HH:MM, 00:00 to 23:59"},
        )
    if fields.get("timezone") is not None and not valid_timezone(fields["timezone"]):
        suggestions = suggest_timezones(fields["timezone"])
        message = "timezone must be an IANA name, e.g. Europe/Prague"
        if suggestions:
            message += f". Did you mean: {', '.join(suggestions)}?"
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_timezone", "message": message, "suggestions": suggestions},
        )
    if pause is not None:
        _set_pause(human_id(user), bool(pause))
    row = personal_agent_settings_repo().update(human_id(user), **fields)
    if pause is not None:
        fields["paused"] = pause
    log_safe(
        user_id=human_id(user),
        action="personal_agent.settings.update",
        resource=human_id(user),
        params={"fields": sorted(fields)},
    )
    return _settings_out(row)


def _set_pause(user_id: str, paused: bool) -> None:
    from src.personal_agent.provisioning import PersonalAgentUnavailable, ensure_personal_agent
    from src.repositories import personal_agents_repo

    try:
        binding = ensure_personal_agent(user_id)
    except PersonalAgentUnavailable as exc:
        raise _not_available(exc.reason) from exc
    repo = personal_agents_repo()
    if paused:
        repo.set_state(user_id, "paused", "user")
    elif binding["state"] == "paused":
        repo.set_state(user_id, "active")


class RuleItem(BaseModel):
    id: str
    version: int
    text: str
    source_message_id: str | None = None
    created_at: datetime
    state: str = Field(description="proposed (waiting for you to confirm it) or active.")
    action: str = Field(default="set", description="set, or remove for a proposed removal of the rule in replaces.")
    replaces: str | None = Field(default=None, description="The rule this one replaces, or the rule a removal targets.")


class RuleCreate(BaseModel):
    text: str = Field(max_length=10000, description="The standing rule, in plain words.")
    replaces: str | None = Field(default=None, description="Id of a rule this one replaces.")


class SpendState(BaseModel):
    period: str
    cap_usd: float
    settled_usd: float
    outstanding_usd: float
    unknown_count: int
    remaining_usd: float
    exhausted: bool


class BatchItem(BaseModel):
    id: str
    state: str
    defer_reason: str | None = None
    retry_at: datetime | None = None
    created_at: datetime
    finished_at: datetime | None = None
    events: int
    dispositions: dict[str, int]
    run_id: str | None = None


class DigestItemOut(BaseModel):
    id: str
    event_id: str | None = None
    summary: str
    created_at: datetime
    artifact_id: str
    artifact_title: str | None = None
    artifact_url: str | None = None


class SkippedEventOut(BaseModel):
    event_id: str
    kind: str | None = None
    created_at: datetime | None = None
    reported: bool
    artifact_id: str
    artifact_title: str | None = None
    artifact_url: str | None = None


class DigestOut(BaseModel):
    id: str
    local_date: date
    timezone: str
    state: str
    created_at: datetime
    delivered_at: datetime | None = None
    items: list[DigestItemOut]
    skipped: list[SkippedEventOut]
    unavailable_count: int = Field(description="Entries you can no longer see, shown only as a count.")


class MissedCreate(BaseModel):
    event_id: str = Field(max_length=200, description="The id of a change your agent judged unimportant.")


class MissedOut(BaseModel):
    event_id: str
    reported_at: datetime
    already_reported: bool


class PersonalAgentStatus(BaseModel):
    provisioned: bool
    agent_id: str | None = None
    state: str | None = None
    pause_reason: str | None = None
    checkpoint_position: int = 0
    spend: SpendState
    rules: list[RuleItem]
    batches: list[BatchItem]
    pending_digest_items: int = Field(description="Parked items waiting for the next digest.")
    missed_reports: int = Field(description="Changes you reported as missed.")


def _rule_out(row: dict) -> dict:
    return {
        "id": row["id"],
        "version": row["version"],
        "text": row["text"],
        "source_message_id": row["source_message_id"],
        "created_at": row["created_at"],
        "state": row["state"],
        "action": row["action"],
        "replaces": row["replaces_id"],
    }


def _batch_out(row: dict) -> dict:
    counts: dict[str, int] = {}
    for value in (row.get("dispositions") or {}).values():
        counts[str(value)] = counts.get(str(value), 0) + 1
    return {
        "id": row["id"],
        "state": row["state"],
        "defer_reason": row["defer_reason"],
        "retry_at": row["retry_at"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "events": len(row["event_positions"]),
        "dispositions": counts,
        "run_id": row["run_id"],
    }


def _refuse(exc: Any) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.code.replace("_", " ")})


BATCHES_SHOWN = 10


@router.get("/api/me/personal-agent", response_model=PersonalAgentStatus)
def get_personal_agent(user: dict = Depends(_person)) -> dict:
    """Your personal artifact agent: whether it wakes, this month's spend, your standing rules and its latest wakes."""
    from src.personal_agent import spend
    from src.repositories import (
        personal_agent_batches_repo,
        personal_agent_digests_repo,
        personal_agents_repo,
    )

    user_id = human_id(user)
    binding = personal_agents_repo().get(user_id)
    _paused, reason = _pause_state(user_id)
    return {
        "provisioned": binding is not None,
        "agent_id": binding["agent_id"] if binding else None,
        "state": binding["state"] if binding else None,
        "pause_reason": reason,
        "checkpoint_position": int(binding["checkpoint_position"]) if binding else 0,
        "spend": spend.month_state(user_id),
        "rules": _listed_rules(user_id),
        "batches": [_batch_out(row) for row in personal_agent_batches_repo().recent_for_user(user_id, BATCHES_SHOWN)],
        "pending_digest_items": personal_agent_digests_repo().pending_item_count(user_id),
        "missed_reports": personal_agent_digests_repo().missed_count(user_id),
    }


@router.get("/api/me/personal-agent/digests", response_model=list[DigestOut])
def list_digests(
    limit: int = Query(7, ge=1, le=30, description="How many of the latest digests to return."),
    user: dict = Depends(_person),
) -> list[dict]:
    """Your latest daily digests. Access is rechecked on every read; an entry you can no longer see is only counted."""
    from src.personal_agent import digest

    return digest.render_recent({**user, "id": human_id(user)}, limit)


@router.get("/api/me/personal-agent/digests/{digest_id}", response_model=DigestOut)
def get_digest(digest_id: str, user: dict = Depends(_person)) -> dict:
    """One daily digest of your personal agent, with access rechecked now."""
    from src.personal_agent import digest

    view = digest.render(digest_id, {**user, "id": human_id(user)})
    if view is None:
        raise HTTPException(status_code=404, detail={"error": "digest_not_found"})
    return view


@router.post("/api/me/personal-agent/missed", status_code=201, response_model=MissedOut)
def report_missed(body: MissedCreate, user: dict = Depends(_person)) -> dict:
    """Tell your personal agent it should have told you about a change it judged unimportant. Only for changes it judged for you."""
    from src.personal_agent import digest

    row = digest.report_missed(human_id(user), body.event_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "event_not_found"})
    log_safe(
        user_id=human_id(user),
        action="personal_agent.missed.report",
        resource=body.event_id,
        params={"already_reported": not row["created"]},
    )
    return {"event_id": row["event_id"], "reported_at": row["created_at"], "already_reported": not row["created"]}


def _listed_standing_instructions(user_id: str) -> list[dict]:
    from src.repositories import personal_agents_repo
    from src.standing_instructions import service

    binding = personal_agents_repo().get(user_id)
    if binding is None:
        return []
    agent_id = str(binding["agent_id"])
    return [
        {
            "id": item["id"],
            "version": 1,
            "text": item["text"],
            "source_message_id": None,
            "created_at": item["created_at"],
            "state": "active",
            "action": "set",
            "replaces_id": None,
        }
        for item in service.list_for(agent_id, user_id)
    ]


def _listed_rules(user_id: str) -> list[dict]:
    from src.repositories import personal_agent_rules_repo
    from src.standing_instructions import settings as standing_settings

    if standing_settings.enabled():
        return [_rule_out(row) for row in _listed_standing_instructions(user_id)]
    repo = personal_agent_rules_repo()
    return [_rule_out(row) for row in [*repo.live(user_id), *repo.proposed(user_id)]]


def _confirming_person(user: dict = Depends(require_human_credential)) -> dict:
    return _person(user)


@router.get("/api/me/personal-agent/rules", response_model=list[RuleItem])
def list_rules(user: dict = Depends(_person)) -> list[dict]:
    """Your standing rules for what your personal agent should tell you about, and the changes proposed to them that wait for you to confirm."""
    return _listed_rules(human_id(user))


@router.post("/api/me/personal-agent/rules", status_code=202, response_model=RuleItem)
def set_rule(body: RuleCreate, request: Request, user: dict = Depends(_person)) -> dict:
    """Propose a standing rule, or a replacement for one. Only from your own turn in a chat with your personal agent. The rule takes effect only when you confirm it outside the chat."""
    from src.personal_agent import rules

    try:
        row = rules.propose_rule(user, request_chat_session_id(request, user), body.text, body.replaces)
    except rules.RuleRefused as exc:
        raise _refuse(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="personal_agent.rule.set",
        resource=row["id"],
        params={"version": row["version"], "length": len(row["text"]), "replaces": body.replaces},
    )
    return _rule_out(row)


@router.delete("/api/me/personal-agent/rules/{rule_id}", status_code=204)
def remove_rule(rule_id: str, request: Request, user: dict = Depends(_person)) -> None:
    """Propose removing a standing rule. Only from your own turn in a chat with your personal agent. The rule stays in force until you confirm the removal outside the chat."""
    from src.personal_agent import rules

    try:
        row = rules.propose_removal(user, request_chat_session_id(request, user), rule_id)
    except rules.RuleRefused as exc:
        raise _refuse(exc) from exc
    log_safe(
        user_id=human_id(user), action="personal_agent.rule.remove", resource=row["id"], params={"target": rule_id}
    )


@router.post("/api/me/personal-agent/rules/{rule_id}/confirmation", response_model=RuleItem)
def confirm_rule(rule_id: str, user: dict = Depends(_confirming_person)) -> dict:
    """Confirm a proposed rule or removal so it takes effect. Refused to an agent session, an agent token and any credential that carries a chat session."""
    from src.personal_agent import rules

    try:
        row = rules.confirm_rule(user, rule_id)
    except rules.RuleRefused as exc:
        raise _refuse(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="personal_agent.rule.confirm",
        resource=row["id"],
        params={"version": row["version"], "action": row["action"]},
    )
    return _rule_out(row)


@router.post("/api/me/personal-agent/rules/{rule_id}/rejection", status_code=204)
def reject_rule(rule_id: str, user: dict = Depends(_confirming_person)) -> None:
    """Reject a proposed rule or removal. Refused to an agent session, an agent token and any credential that carries a chat session."""
    from src.personal_agent import rules

    try:
        rules.reject_rule(user, rule_id)
    except rules.RuleRefused as exc:
        raise _refuse(exc) from exc
    log_safe(user_id=human_id(user), action="personal_agent.rule.reject", resource=rule_id, params={})


__all__ = ["router"]
