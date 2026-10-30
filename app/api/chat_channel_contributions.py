from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.chat_channels import _channel_ctx, _person, require_channels_enabled
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import get_current_user
from src.audit_helpers import log_safe
from src.chat_channels import config as channel_config
from src.chat_channels import contributions as cc
from src.chat_channels import guard_rail_gate as gate
from src.repositories import chat_channel_contributions_pg as cpg
from src.repositories import chat_channel_contributions_repo, users_repo
from src.repositories import chat_channels_pg as pg
from src.request_memo import request_memo_scope

DISABLED_CODE = "channel_shared_context_disabled"
MANAGER_ROLES = (pg.ROLE_OWNER, pg.ROLE_MANAGER)
Kind = Literal[
    "mcp_connection",
    "skill",
    "plugin",
    "data_package",
    "table",
    "collection",
    "file",
    "memory_note",
    "instructions",
]


def require_shared_context_enabled() -> None:
    if channel_config.shared_context_enabled():
        return
    if channel_config.shared_context_switched_on():
        from src.repository_errors import RequiresPostgresBackend

        raise RequiresPostgresBackend("Contributed channels and Collaborative Sessions")
    raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})


router = APIRouter(
    prefix="/api/v1",
    tags=["chat-channels"],
    dependencies=[
        Depends(request_memo_scope),
        Depends(require_channels_enabled),
        Depends(require_agent_profiles_enabled),
        Depends(require_shared_context_enabled),
    ],
)


class ContributionToolOut(BaseModel):
    id: str
    name: str
    description: str = ""


class GuardRailIn(BaseModel):
    id: str | None = Field(default=None, max_length=100)
    text: str | None = Field(default=None, max_length=2000)
    enforce: list[str] | None = Field(default=None, max_length=10)


class GuardRailOut(BaseModel):
    guard_rail_id: str | None = None
    text: str
    enforce: list[str] = Field(default_factory=list)
    enforced: bool = False


class LibraryGuardRailOut(BaseModel):
    id: str
    text: str
    enforce: list[str] = Field(default_factory=list)
    enforced: bool = False
    created_at: datetime
    updated_at: datetime


class LibraryGuardRailListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[LibraryGuardRailOut]
    enforce_vocabulary: list[str]


class LibraryGuardRailBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    enforce: list[str] | None = Field(default=None, max_length=10)


class LibraryGuardRailUpdateBody(BaseModel):
    text: str | None = Field(default=None, max_length=2000)
    enforce: list[str] | None = Field(default=None, max_length=10)


class ContributionOut(BaseModel):
    id: str
    channel_id: str
    kind: str
    ref_id: str | None = None
    title: str
    body: str | None = None
    tools: list[ContributionToolOut] = Field(default_factory=list)
    table_count: int = 0
    collection_count: int = 0
    contributed_by_user_id: str
    contributed_by_name: str
    contributed_by_email: str | None = None
    status: str
    status_reason: str | None = None
    status_changed_by_user_id: str | None = None
    status_changed_at: datetime | None = None
    usable: bool
    unusable_reason: str | None = None
    provenance: str
    guard_rails: list[GuardRailOut] = Field(default_factory=list)
    mine: bool
    can_withdraw: bool
    can_remove: bool
    uses: int = 0
    turns_used: int = 0
    last_used_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ContextPolicyOut(BaseModel):
    allowed_kinds: list[str] | None = None
    contributors: str
    approval_required: bool
    updated_by_user_id: str | None = None
    updated_at: datetime | None = None


class ContextBlockOut(BaseModel):
    kind: str
    ref_id: str
    reason: str | None = None
    blocked_by_user_id: str
    created_at: datetime


class ChannelContextOut(BaseModel):
    source: Literal["server"] = "server"
    channel_id: str
    context_mode: str
    policy: ContextPolicyOut
    accepted_kinds: list[str]
    can_contribute: bool
    contribute_refusal: str | None = None
    can_manage: bool
    consent_text: str
    contributions: list[ContributionOut]
    blocks: list[ContextBlockOut]


class ContributionOptionsOut(BaseModel):
    source: Literal["server"] = "server"
    kind: str
    data: list[dict[str, Any]]


class ContributeBody(BaseModel):
    kind: Kind
    ref_id: str | None = Field(default=None, max_length=400)
    title: str | None = Field(default=None, max_length=400)
    body: str | None = Field(default=None, max_length=200_000)
    tools: list[str] | None = Field(default=None, max_length=200)
    guard_rails: list[GuardRailIn] | None = Field(default=None, max_length=20)
    consent: bool = False


class BatchItemIn(BaseModel):
    kind: Kind
    ref_id: str | None = Field(default=None, max_length=400)
    title: str | None = Field(default=None, max_length=400)
    body: str | None = Field(default=None, max_length=200_000)
    tools: list[str] | None = Field(default=None, max_length=200)


class BatchContributeBody(BaseModel):
    items: list[BatchItemIn] = Field(min_length=1, max_length=50)
    guard_rails: list[GuardRailIn] | None = Field(default=None, max_length=20)
    consent: bool = False


class ContributionListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ContributionOut]


class GuardRailsPutBody(BaseModel):
    guard_rails: list[GuardRailIn] = Field(default_factory=list, max_length=20)


class CopyContributionsBody(BaseModel):
    from_channel_id: str = Field(min_length=1, max_length=200)
    contribution_ids: list[str] | None = Field(default=None, max_length=200)
    consent: bool = False


class ContributionUpdateBody(BaseModel):
    title: str | None = Field(default=None, max_length=400)
    body: str | None = Field(default=None, max_length=200_000)
    tools: list[str] | None = Field(default=None, max_length=200)


class ContributionEndBody(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ContextPolicyBody(BaseModel):
    allowed_kinds: list[Kind] | None = None
    contributors: Literal["members", "managers"] = "members"
    approval_required: bool = False


class ContextBlockBody(BaseModel):
    kind: Kind
    ref_id: str = Field(min_length=1, max_length=400)
    reason: str | None = Field(default=None, max_length=500)


class SeatContextItemOut(BaseModel):
    id: str
    kind: str
    title: str
    contributed_by: str
    provenance: str
    summary: str | None = None
    tools: list[dict[str, Any]] | None = None
    tables: list[str] | None = None
    collections: list[str] | None = None
    read_with: str | None = None
    guard_rails: list[GuardRailOut] = Field(default_factory=list)


class SeatUnusableOut(BaseModel):
    id: str
    kind: str
    title: str
    contributed_by: str
    reason: str


class SeatContextOut(BaseModel):
    source: Literal["server"] = "server"
    channel_id: str
    data: list[SeatContextItemOut]
    unusable: list[SeatUnusableOut]


class SeatReadOut(BaseModel):
    id: str
    kind: str
    contributed_by: str
    text: str


class SeatCallBody(BaseModel):
    tool: str = Field(min_length=1, max_length=400)
    arguments: dict[str, Any] = Field(default_factory=dict)


class SeatCallOut(BaseModel):
    id: str
    tool: str
    contributed_by: str
    is_error: bool
    text: str


def _error(status: int, code: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


def _from(exc: cc.ContributionError) -> HTTPException:
    return _error(exc.status, exc.code, **exc.detail)


def _audit(user_id: str | None, action: str, channel_id: str, params: dict) -> None:
    log_safe(user_id=user_id, action=action, resource=f"chat_channel:{channel_id}", params=params)


def _contributed_ctx(channel_id: str, user: dict) -> tuple[dict, dict]:
    channel, member, _items = _channel_ctx(channel_id, user, require_readable=False)
    if not cc.is_contributed(channel):
        raise _error(409, "channel_not_contributed")
    return channel, member


def _require_open(channel: dict) -> None:
    if channel.get("archived_at") is not None:
        raise _error(409, "channel_archived")


def _require_manager(member: dict) -> None:
    if member["role"] not in MANAGER_ROLES:
        raise _error(403, "channel_role_required", required=sorted(MANAGER_ROLES))


def _contribute_refusal(member: dict, policy: dict) -> str | None:
    if policy.get("contributors") == cpg.CONTRIBUTORS_MANAGERS and member["role"] not in MANAGER_ROLES:
        return "contribution_requires_manager"
    return None


def _accepted_kinds(policy: dict, channel: dict) -> list[str]:
    return [k for k in cc.KINDS if cc.kind_allowed(k, policy, channel) is None]


def _contribution_view(r: cc.Resolved, user: dict, member: dict, uses: dict, emails: dict) -> dict:
    c = r.contribution
    mine = c["contributed_by_user_id"] == user["id"]
    live = c["status"] in cpg.LIVE_STATUSES
    use = uses.get(c["id"]) or {}
    return {
        "id": c["id"],
        "channel_id": c["channel_id"],
        "kind": c["kind"],
        "ref_id": c.get("ref_id"),
        "title": c["title"],
        "body": c.get("body") if live else None,
        "tools": [
            {
                "id": t["tool_id"],
                "name": t.get("exposed_name") or t.get("original_name") or t["tool_id"],
                "description": t.get("description") or "",
            }
            for t in r.tools
        ],
        "table_count": len(r.tables),
        "collection_count": len(r.collections),
        "contributed_by_user_id": c["contributed_by_user_id"],
        "contributed_by_name": r.contributor_name,
        "contributed_by_email": emails.get(c["contributed_by_user_id"]),
        "status": c["status"],
        "status_reason": c.get("status_reason"),
        "status_changed_by_user_id": c.get("status_changed_by_user_id"),
        "status_changed_at": c.get("status_changed_at"),
        "usable": r.usable,
        "unusable_reason": r.reason,
        "provenance": cc.provenance_line(r),
        "guard_rails": [cc.rail_view(rail) for rail in r.guard_rails],
        "mine": mine,
        "can_withdraw": live and mine,
        "can_remove": live and member["role"] in MANAGER_ROLES,
        "uses": int(use.get("uses") or 0),
        "turns_used": int(use.get("turns") or 0),
        "last_used_at": use.get("last_used_at"),
        "created_at": c["created_at"],
        "updated_at": c["updated_at"],
    }


def _emails(user_ids: set[str]) -> dict[str, str | None]:
    info = users_repo().get_info_by_ids(sorted(user_ids)) if user_ids else {}
    return {uid: (info.get(uid) or {}).get("email") for uid in user_ids}


def _views(items: list[cc.Resolved], user: dict, member: dict) -> list[dict]:
    repo = chat_channel_contributions_repo()
    uses = repo.use_summary(r.id for r in items)
    emails = _emails({r.contribution["contributed_by_user_id"] for r in items})
    return [_contribution_view(r, user, member, uses, emails) for r in items]


def _one(channel: dict, contribution_id: str) -> dict:
    row = chat_channel_contributions_repo().get(contribution_id)
    if row is None or row["channel_id"] != channel["id"]:
        raise _error(404, "contribution_not_found")
    return row


def _resolved(channel: dict, row: dict) -> cc.Resolved:
    from src.repositories import chat_channel_repo

    repo = chat_channel_contributions_repo()
    blocks = frozenset((b["kind"], b["ref_id"]) for b in repo.list_blocks(channel["id"]))
    members = chat_channel_repo().list_members(channel["id"])
    return cc.resolve_one(
        row,
        policy=repo.get_policy(channel["id"]),
        blocks=blocks,
        member_ids=frozenset(m["user_id"] for m in members),
        joined_at={m["user_id"]: m.get("joined_at") for m in members},
        guard_rails=cc.rails_with_doc(
            row, repo.guard_rails_for([row["id"]]).get(row["id"], []), cc.member_rail_docs(channel)
        ),
    )


def _rails_in(rails: list[GuardRailIn] | None) -> list[dict] | None:
    if rails is None:
        return None
    return [r.model_dump(exclude_none=True) for r in rails]


@router.get("/chat-channels/{channel_id}/context", response_model=ChannelContextOut)
def get_channel_context(channel_id: str, include_ended: bool = True, user: dict = Depends(_person)) -> dict:
    """The contributed context of a channel in `contributed` mode: the channel's context policy, every contribution with its contributor, stored status, live state (`usable`, `unusable_reason`, checked now exactly as at the agent's next use) and use counts, the blocked items, which kinds the channel accepts, whether the caller may contribute or manage, and the consent text a contributor agrees to. Ended contributions (withdrawn, removed, blocked, rejected) are listed for the audit trail without their content unless `include_ended=false`. `409 channel_not_contributed` on a Team channel."""
    channel, member = _contributed_ctx(channel_id, user)
    ctx = cc.effective_context(channel, include_ended=include_ended)
    policy = ctx.policy
    refusal = _contribute_refusal(member, policy)
    blocks = chat_channel_contributions_repo().list_blocks(channel_id)
    return {
        "source": "server",
        "channel_id": channel_id,
        "context_mode": channel["context_mode"],
        "policy": policy,
        "accepted_kinds": _accepted_kinds(policy, channel),
        "can_contribute": refusal is None and channel.get("archived_at") is None,
        "contribute_refusal": refusal or ("channel_archived" if channel.get("archived_at") is not None else None),
        "can_manage": member["role"] in MANAGER_ROLES,
        "consent_text": cc.CONSENT_TEXT,
        "contributions": _views(ctx.items, user, member),
        "blocks": blocks,
    }


@router.get("/chat-channels/{channel_id}/contribution-options", response_model=ContributionOptionsOut)
def get_contribution_options(channel_id: str, kind: Kind, user: dict = Depends(_person)) -> dict:
    """What the caller could contribute of one `kind` right now, for the "Add to channel" picker: tables, data packages and collections they can read without per-person rules; MCP sources visible to them with `signed_in` and the read-only tools they may use; Store skills and plugins they own or that are approved; their own memory notes; their recent chat uploads. Items already contributed or blocked are still listed; the contribute call answers for those."""
    _contributed_ctx(channel_id, user)
    try:
        data = cc.options_for(kind, user)
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    return {"source": "server", "kind": kind, "data": data}


@router.post("/chat-channels/{channel_id}/contributions", response_model=ContributionOut, status_code=201)
def contribute(channel_id: str, body: ContributeBody, user: dict = Depends(_person)) -> dict:
    """Contribute one of your own items to a channel in `contributed` mode. The item runs as you whenever any member makes the agent use it, so `consent: true` is required (`422 contribution_consent_required`; the text is `consent_text` of the context route). `ref_id` names the item (table, data package, collection, MCP source, Store skill or plugin, chat upload, memory note); `instructions` take `body` instead. For an `mcp_connection`, `tools` picks tool ids or names (default: every read-only tool you may use); tools that change something are refused (`422 contribution_tool_mutating`). Checked now and again at every use: you must hold the item (`422 contributor_lacks_item`, `contributor_not_signed_in`), it must not be per-person data (`422 contribution_personal_data`), text must not contain a secret (`422 contribution_contains_secret`), the channel and the instance must accept the kind (`422 contribution_kind_not_allowed`; a Collaborative Session never accepts memory notes or instructions, `reason: kind_not_lent_in_sessions`, and no channel accepts a memory note captured from a Personal Knowledge Repository, `reason: repository_derived_note`), the item must not be blocked (`422 contribution_blocked`). `409 contribution_duplicate` when the item is already in the channel, `409 contribution_limit_reached` at the limit. When the channel requires approval, a member's contribution starts `pending`."""
    channel, member = _contributed_ctx(channel_id, user)
    _require_open(channel)
    repo = chat_channel_contributions_repo()
    policy = repo.get_policy(channel_id)
    refusal = _contribute_refusal(member, policy)
    if refusal is not None:
        raise _error(403, refusal)
    if not body.consent:
        raise _error(422, "contribution_consent_required", consent_text=cc.CONSENT_TEXT)
    kind_reason = cc.kind_allowed(body.kind, policy, channel)
    if kind_reason is not None:
        raise _error(422, "contribution_kind_not_allowed", kind=body.kind, reason=kind_reason)
    if body.ref_id and repo.is_blocked(channel_id, body.kind, body.ref_id.strip()):
        raise _error(422, "contribution_blocked", kind=body.kind, id=body.ref_id)
    try:
        prepared = cc.prepare(
            kind=body.kind,
            ref_id=body.ref_id,
            title=body.title,
            body=body.body,
            tools=body.tools,
            contributor=user,
        )
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    try:
        rails = cc.resolve_rails(_rails_in(body.guard_rails), user)
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    status = (
        cpg.STATUS_PENDING
        if policy.get("approval_required") and member["role"] not in MANAGER_ROLES
        else cpg.STATUS_ACTIVE
    )
    try:
        row = repo.add(
            channel_id,
            contributed_by_user_id=user["id"],
            status=status,
            max_live=channel_config.max_contributions(),
            guard_rails=rails,
            **prepared,
        )
    except cpg.ContributionDuplicate as exc:
        raise _error(409, "contribution_duplicate", existing_id=exc.existing_id) from exc
    except cpg.ContributionLimitReached as exc:
        raise _error(409, "contribution_limit_reached", limit=exc.limit) from exc
    _audit(
        user["id"],
        "chat_channel.contribution_add",
        channel_id,
        {
            "contribution_id": row["id"],
            "kind": row["kind"],
            "ref_id": row.get("ref_id"),
            "status": row["status"],
            "tools": len(row["options"].get("tools") or []),
            "guard_rails": len(rails),
        },
    )
    return _views([_resolved(channel, row)], user, member)[0]


@router.get("/chat-channels/{channel_id}/contributions/{contribution_id}", response_model=ContributionOut)
def get_contribution(channel_id: str, contribution_id: str, user: dict = Depends(_person)) -> dict:
    """One contribution with its live state and use counts. The text of `instructions` is returned only while the contribution is live."""
    channel, member = _contributed_ctx(channel_id, user)
    row = _one(channel, contribution_id)
    return _views([_resolved(channel, row)], user, member)[0]


@router.patch("/chat-channels/{channel_id}/contributions/{contribution_id}", response_model=ContributionOut)
def update_contribution(
    channel_id: str, contribution_id: str, body: ContributionUpdateBody, user: dict = Depends(_person)
) -> dict:
    """The contributor changes the title, the text of `instructions` or the tool subset of an `mcp_connection` (same checks as contributing). `403 contribution_not_yours` for anyone else, `409 contribution_not_live` once it ended."""
    channel, member = _contributed_ctx(channel_id, user)
    _require_open(channel)
    row = _one(channel, contribution_id)
    if row["contributed_by_user_id"] != user["id"]:
        raise _error(403, "contribution_not_yours")
    if body.title is None and body.body is None and body.tools is None:
        raise _error(422, "nothing_to_update")
    try:
        prepared = cc.prepare(
            kind=row["kind"],
            ref_id=row.get("ref_id"),
            title=body.title if body.title is not None else row["title"],
            body=body.body if body.body is not None else row.get("body"),
            tools=body.tools if body.tools is not None else (row["options"].get("tools") or None),
            contributor=user,
        )
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    repo = chat_channel_contributions_repo()
    try:
        updated = repo.update_options(
            contribution_id,
            title=prepared["title"],
            body=prepared["body"],
            options=prepared["options"] if row["kind"] == cc.KIND_MCP else None,
        )
    except cpg.ContributionNotLive as exc:
        raise _error(409, "contribution_not_live", current_status=exc.status) from exc
    content_changed = (prepared["body"] or None) != (row.get("body") or None) or (
        row["kind"] == cc.KIND_MCP and prepared["options"] != row["options"]
    )
    if (
        content_changed
        and updated["status"] == cpg.STATUS_ACTIVE
        and repo.get_policy(channel_id).get("approval_required")
        and member["role"] not in MANAGER_ROLES
    ):
        try:
            updated = repo.set_status(
                contribution_id,
                status=cpg.STATUS_PENDING,
                reason="changed_after_approval",
                by_user_id=user["id"],
                only_from=(cpg.STATUS_ACTIVE,),
            )
        except cpg.ContributionNotLive as exc:
            raise _error(409, "contribution_not_live", current_status=exc.status) from exc
    _audit(
        user["id"],
        "chat_channel.contribution_update",
        channel_id,
        {"contribution_id": contribution_id, "kind": row["kind"]},
    )
    return _views([_resolved(channel, updated)], user, member)[0]


@router.delete("/chat-channels/{channel_id}/contributions/{contribution_id}", status_code=204)
def end_contribution(
    channel_id: str, contribution_id: str, reason: str | None = None, user: dict = Depends(_person)
) -> Response:
    """Its contributor withdraws a contribution, or an owner or manager removes it. It stops at the agent's next use; messages already posted stay. `403 contribution_not_yours` for a member who is neither, `409 contribution_not_live` when it already ended."""
    channel, member = _contributed_ctx(channel_id, user)
    row = _one(channel, contribution_id)
    mine = row["contributed_by_user_id"] == user["id"]
    if not mine and member["role"] not in MANAGER_ROLES:
        raise _error(403, "contribution_not_yours")
    status = cpg.STATUS_WITHDRAWN if mine else cpg.STATUS_REMOVED
    text = (reason or "").strip()[:500] or status
    try:
        chat_channel_contributions_repo().set_status(contribution_id, status=status, reason=text, by_user_id=user["id"])
    except cpg.ContributionNotLive as exc:
        raise _error(409, "contribution_not_live", current_status=exc.status) from exc
    _audit(
        user["id"],
        "chat_channel.contribution_withdraw" if mine else "chat_channel.contribution_remove",
        channel_id,
        {"contribution_id": contribution_id, "kind": row["kind"], "contributor_user_id": row["contributed_by_user_id"]},
    )
    return Response(status_code=204)


def _decide(channel_id: str, contribution_id: str, user: dict, approve: bool) -> dict:
    channel, member = _contributed_ctx(channel_id, user)
    _require_open(channel)
    _require_manager(member)
    row = _one(channel, contribution_id)
    try:
        updated = chat_channel_contributions_repo().set_status(
            contribution_id,
            status=cpg.STATUS_ACTIVE if approve else cpg.STATUS_REJECTED,
            reason=None if approve else "rejected",
            by_user_id=user["id"],
            only_from=(cpg.STATUS_PENDING,),
        )
    except cpg.ContributionNotLive as exc:
        raise _error(409, "contribution_not_pending", current_status=exc.status) from exc
    _audit(
        user["id"],
        "chat_channel.contribution_approve" if approve else "chat_channel.contribution_reject",
        channel_id,
        {"contribution_id": contribution_id, "kind": row["kind"], "contributor_user_id": row["contributed_by_user_id"]},
    )
    return _views([_resolved(channel, updated)], user, member)[0]


@router.post("/chat-channels/{channel_id}/contributions/{contribution_id}/approve", response_model=ContributionOut)
def approve_contribution(channel_id: str, contribution_id: str, user: dict = Depends(_person)) -> dict:
    """An owner or manager approves a `pending` contribution; the agent can use it from its next use. `409 contribution_not_pending` otherwise."""
    return _decide(channel_id, contribution_id, user, approve=True)


@router.post("/chat-channels/{channel_id}/contributions/{contribution_id}/reject", response_model=ContributionOut)
def reject_contribution(channel_id: str, contribution_id: str, user: dict = Depends(_person)) -> dict:
    """An owner or manager rejects a `pending` contribution. `409 contribution_not_pending` otherwise."""
    return _decide(channel_id, contribution_id, user, approve=False)


@router.put("/chat-channels/{channel_id}/context-policy", response_model=ContextPolicyOut)
def put_context_policy(channel_id: str, body: ContextPolicyBody, user: dict = Depends(_person)) -> dict:
    """Owners and managers set which kinds the channel accepts (`allowed_kinds`, null for every kind the instance allows), who may contribute (`members` or `managers`) and whether a member's contribution needs approval. Narrowing the kinds ends the live contributions of the kinds no longer allowed (status `blocked`, reason `kind_not_allowed`)."""
    channel, member = _contributed_ctx(channel_id, user)
    _require_open(channel)
    _require_manager(member)
    repo = chat_channel_contributions_repo()
    kinds = list(dict.fromkeys(body.allowed_kinds)) if body.allowed_kinds else None
    policy = repo.put_policy(
        channel_id,
        allowed_kinds=kinds,
        contributors=body.contributors,
        approval_required=body.approval_required,
        updated_by_user_id=user["id"],
    )
    ended = repo.end_kind(
        channel_id,
        [k for k in cc.KINDS if kinds and k not in kinds],
        reason=cc.REASON_KIND_CHANNEL,
        by_user_id=user["id"],
    )
    _audit(
        user["id"],
        "chat_channel.context_policy",
        channel_id,
        {
            "allowed_kinds": kinds,
            "contributors": body.contributors,
            "approval_required": body.approval_required,
            "ended_contributions": len(ended),
        },
    )
    return policy


@router.post("/chat-channels/{channel_id}/context-blocks", response_model=ContextBlockOut, status_code=201)
def add_context_block(channel_id: str, body: ContextBlockBody, user: dict = Depends(_person)) -> dict:
    """Owners and managers block one item (kind and id) in the channel: a live contribution of it ends (status `blocked`) and nobody can contribute it again until it is unblocked."""
    _channel, member = _contributed_ctx(channel_id, user)
    _require_manager(member)
    repo = chat_channel_contributions_repo()
    ref = body.ref_id.strip()
    ended = repo.add_block(channel_id, kind=body.kind, ref_id=ref, reason=body.reason, by_user_id=user["id"])
    _audit(
        user["id"],
        "chat_channel.context_block",
        channel_id,
        {"kind": body.kind, "ref_id": ref, "ended_contributions": [r["id"] for r in ended]},
    )
    block = next(b for b in repo.list_blocks(channel_id) if b["kind"] == body.kind and b["ref_id"] == ref)
    return block


@router.delete("/chat-channels/{channel_id}/context-blocks/{kind}/{ref_id}", status_code=204)
def remove_context_block(channel_id: str, kind: Kind, ref_id: str, user: dict = Depends(_person)) -> Response:
    """Owners and managers lift a block. Contributions that the block ended stay ended; the item can be contributed again."""
    _channel, member = _contributed_ctx(channel_id, user)
    _require_manager(member)
    if not chat_channel_contributions_repo().remove_block(channel_id, kind=kind, ref_id=ref_id):
        raise _error(404, "context_block_not_found")
    _audit(user["id"], "chat_channel.context_unblock", channel_id, {"kind": kind, "ref_id": ref_id})
    return Response(status_code=204)


def _seat(user: Any = Depends(get_current_user)) -> tuple[Any, dict]:
    from app.auth.session_principal import ChannelPrincipal
    from src.repositories import chat_channel_repo

    if not isinstance(user, ChannelPrincipal):
        raise _error(403, "channel_seat_only")
    channel = chat_channel_repo().get_channel(user.channel_id)
    if channel is None:
        raise _error(404, "channel_not_found")
    if not cc.is_contributed(channel):
        raise _error(409, "channel_not_contributed")
    return user, channel


def _seat_item(
    principal: Any, channel: dict, contribution_id: str, tool: str, arguments: dict | None = None
) -> cc.Resolved:
    ctx = cc.cached_context(channel)
    r = ctx.find(contribution_id)
    if r is None:
        row = chat_channel_contributions_repo().get(contribution_id)
        if row is None or row["channel_id"] != channel["id"]:
            raise _error(404, "contribution_not_found")
        r = _resolved(channel, row)
    if not r.usable:
        _audit(
            principal.actor_user_id,
            "chat_channel.contribution_use",
            channel["id"],
            {"contribution_id": r.id, "kind": r.kind, "turn_id": principal.turn_id, "refused": r.reason},
        )
        cc.record_call(
            r,
            channel_id=channel["id"],
            turn_id=principal.turn_id,
            actor_user_id=principal.actor_user_id,
            tool=tool,
            arguments=arguments,
            status="blocked",
            blocked_by=r.reason,
        )
        raise _error(409, "contribution_unusable", reason=r.reason, contributed_by=r.contributor_name)
    return r


@router.get("/channel-seat/context", response_model=SeatContextOut)
def seat_context(seat: tuple[Any, dict] = Depends(_seat)) -> dict:
    """For the channel's agent only (a seat token): the contributions it may use in this turn, each with its contributor, and the live ones it may not use with the reason. Checked at this moment."""
    _principal, channel = seat
    ctx = cc.cached_context(channel)
    return {
        "source": "server",
        "channel_id": channel["id"],
        "data": [cc.describe(r) for r in ctx.usable()],
        "unusable": [
            {
                "id": r.id,
                "kind": r.kind,
                "title": r.contribution["title"],
                "contributed_by": r.contributor_name,
                "reason": r.reason,
            }
            for r in ctx.items
            if not r.usable and r.contribution["status"] != cpg.STATUS_PENDING
        ],
    }


@router.get("/channel-seat/context/{contribution_id}", response_model=SeatReadOut)
def seat_read(
    contribution_id: str,
    item: str | None = Query(default=None, max_length=300),
    seat: tuple[Any, dict] = Depends(_seat),
) -> dict:
    """For the channel's agent only: read one contribution (instructions, a note, a skill or plugin's skills, a file's text, or how to use a data item or a connection), headed by its contributor. For a lent harness, without `item` it returns the index of what the member lent, and `item` reads one of its skills, `skill:<id>`, as the index lists them; `404 harness_item_not_found`, `422 harness_item_invalid`. A lent harness never carries memory notes, standing instructions or a Personal Knowledge Repository. In a Collaborative Session every read of a lent harness is first decided against the member's guard rails: `403 contribution_guard_rail` with `guard_rail_reason` is final, `409 contribution_guard_rail_pending` means the lender was asked (`question_id`, `lender`, `proposal`), `403 guard_rail_classifier_unavailable` when no decision could be made and the read is outside what the member lent. `409 contribution_unusable` with the reason when it stopped working."""
    principal, channel = seat
    tool = "channel_context_read"
    arguments = {"item": item} if item else {}
    r = _seat_item(principal, channel, contribution_id, tool, arguments)
    call = {
        "channel_id": channel["id"],
        "turn_id": principal.turn_id,
        "actor_user_id": principal.actor_user_id,
        "tool": tool,
        "arguments": arguments,
    }
    verdict = None
    try:
        if item or r.kind == cc.KIND_HARNESS:
            verdict = gate.decide(
                r,
                channel=channel,
                principal=principal,
                tool=tool,
                arguments=arguments or {"item": "index"},
                description=(
                    f"Read one of the skills the member lent: {item}."
                    if item
                    else "Read the index of what the member lent: their connections and read-only tools, how many "
                    "tables and collections, and the titles of their skills."
                ),
                mutating=False,
                how="read",
            )
        text = cc.read_content(r, item=item)
    except cc.ContributionError as exc:
        cc.record_call(
            r,
            **call,
            status=gate.call_status(exc),
            blocked_by=str(exc.detail.get("guard_rail_reason") or exc.detail.get("reason") or exc.code),
            **gate.record_fields(exc, None),
        )
        raise _from(exc) from exc
    cc.record_use(
        r, turn_id=principal.turn_id, actor_user_id=principal.actor_user_id, channel_id=channel["id"], how="read"
    )
    cc.record_call(r, **call, status="done", result=f"read {len(text)} characters", **gate.record_fields(None, verdict))
    return {"id": r.id, "kind": r.kind, "contributed_by": r.contributor_name, "text": text}


@router.post("/channel-seat/context/{contribution_id}/call", response_model=SeatCallOut)
async def seat_call(contribution_id: str, body: SeatCallBody, seat: tuple[Any, dict] = Depends(_seat)) -> dict:
    """For the channel's agent only: call one tool of a contributed connection or a lent harness, as its contributor (their grants, their sign-in, never an admin short-circuit). A contributed connection offers only the read-only tools its contributor picked. A lent harness offers only the read-only tools of the connections its member picked. A call that would change something, or a tool that deletes, grants, sends or administers, is refused before anything else (`403 contribution_guard_rail`). Every other call is decided against the member's guard rails (`403 contribution_guard_rail` with `guard_rail_reason` is final, `409 contribution_guard_rail_pending` means the lender was asked and carries `question_id`, `lender` and `proposal`); when no decision can be made, a read inside what the member lent goes ahead and anything else is refused with `403 guard_rail_classifier_unavailable`. `403 contribution_tool_not_shared`, `403 contribution_tool_refused` with the gate's reason, `409 contribution_unusable`."""
    import asyncio

    principal, channel = seat
    r = await asyncio.to_thread(_seat_item, principal, channel, contribution_id, body.tool, body.arguments)
    if r.kind not in (cc.KIND_MCP, cc.KIND_HARNESS):
        raise _error(422, "contribution_not_a_connection", kind=r.kind)
    call = {
        "channel_id": channel["id"],
        "turn_id": principal.turn_id,
        "actor_user_id": principal.actor_user_id,
        "tool": body.tool,
        "arguments": body.arguments,
    }
    tool = next(
        (t for t in r.tools if body.tool in (t.get("exposed_name"), t.get("original_name"), t.get("tool_id"))), None
    )
    mutating = tool is not None and not cc.tool_is_read_only(tool)
    verdict = None
    try:
        if tool is not None:
            verdict = await asyncio.to_thread(
                gate.decide,
                r,
                channel=channel,
                principal=principal,
                tool=body.tool,
                arguments=body.arguments,
                description=str(tool.get("description") or ""),
                mutating=mutating,
                how=f"tool:{body.tool}",
                precedent_key=str(tool.get("tool_id") or body.tool),
            )
        is_error, text = await cc.call_contributed_tool(r, body.tool, body.arguments, channel_id=channel["id"])
    except cc.ContributionError as exc:
        blocked_by = (
            exc.detail.get("guard_rail_reason") or exc.detail.get("guard_rail") or exc.detail.get("detail") or exc.code
        )
        await asyncio.to_thread(
            cc.record_call,
            r,
            **call,
            status=gate.call_status(exc),
            blocked_by=str(blocked_by),
            **gate.record_fields(exc, None),
        )
        raise _from(exc) from exc
    summary = text.split("\n\n", 1)[-1]
    await asyncio.to_thread(
        cc.record_call,
        r,
        **call,
        status="error" if is_error else "done",
        result=summary,
        **gate.record_fields(None, verdict),
    )
    await asyncio.to_thread(
        cc.record_use,
        r,
        turn_id=principal.turn_id,
        actor_user_id=principal.actor_user_id,
        channel_id=channel["id"],
        how=f"tool:{body.tool}",
    )
    return {"id": r.id, "tool": body.tool, "contributed_by": r.contributor_name, "is_error": is_error, "text": text}


def _library_view(rail: dict) -> dict:
    view = cc.rail_view(rail)
    return {**view, "id": rail["id"], "created_at": rail["created_at"], "updated_at": rail["updated_at"]}


def _own_rail(rail_id: str, user: dict) -> dict:
    rail = chat_channel_contributions_repo().get_guard_rail(rail_id)
    if rail is None or rail["user_id"] != user["id"] or rail.get("retired_at") is not None:
        raise _error(404, "guard_rail_not_found", id=rail_id)
    return rail


@router.get("/me/guard-rails", response_model=LibraryGuardRailListOut)
def list_my_guard_rails(user: dict = Depends(_person)) -> dict:
    """Your guard rail library: the rules you wrote for what you share into contributed channels, newest first. `enforced` says whether Agnes enforces a rule mechanically (`enforce: ["read_only"]`) or the agent follows it."""
    rails = chat_channel_contributions_repo().list_guard_rails(user["id"])
    return {
        "source": "server",
        "data": [_library_view(r) for r in rails],
        "enforce_vocabulary": sorted(cc.ENFORCE_VOCABULARY),
    }


@router.post("/me/guard-rails", response_model=LibraryGuardRailOut, status_code=201)
def create_my_guard_rail(body: LibraryGuardRailBody, user: dict = Depends(_person)) -> dict:
    """Save a guard rail to your library. Without `enforce` the server suggests it from the text ("read only", "never create, change or delete" give `read_only`). The same text and enforcement saved twice returns the existing entry. `422 guard_rail_invalid`, `422 guard_rail_contains_secret`."""
    try:
        text = cc.clean_rail_text(body.text)
        enforce = cc.clean_enforce(body.enforce, text)
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    rail = chat_channel_contributions_repo().create_guard_rail(user["id"], text=text, enforce=enforce)
    log_safe(
        user_id=user["id"], action="guard_rail.create", resource=f"guard_rail:{rail['id']}", params={"enforce": enforce}
    )
    return _library_view(rail)


@router.patch("/me/guard-rails/{rail_id}", response_model=LibraryGuardRailOut)
def update_my_guard_rail(rail_id: str, body: LibraryGuardRailUpdateBody, user: dict = Depends(_person)) -> dict:
    """Edit a guard rail in your library. Items you already shared keep the guard rails they were shared with; change those per item."""
    rail = _own_rail(rail_id, user)
    if body.text is None and body.enforce is None:
        raise _error(422, "nothing_to_update")
    try:
        text = cc.clean_rail_text(body.text) if body.text is not None else rail["text"]
        enforce = cc.clean_enforce(body.enforce, text) if body.enforce is not None else None
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    updated = chat_channel_contributions_repo().update_guard_rail(
        rail_id, text=text if body.text is not None else None, enforce=enforce
    )
    log_safe(user_id=user["id"], action="guard_rail.update", resource=f"guard_rail:{rail_id}", params={})
    return _library_view(updated)


@router.delete("/me/guard-rails/{rail_id}", status_code=204)
def retire_my_guard_rail(rail_id: str, user: dict = Depends(_person)) -> Response:
    """Retire a guard rail from your library. Items already shared with it keep it."""
    _own_rail(rail_id, user)
    chat_channel_contributions_repo().retire_guard_rail(rail_id)
    log_safe(user_id=user["id"], action="guard_rail.retire", resource=f"guard_rail:{rail_id}", params={})
    return Response(status_code=204)


def _share(
    channel: dict,
    member: dict,
    user: dict,
    items: list[dict],
    *,
    rails: list[dict] | None,
    consent: bool,
    audit_action: str = "chat_channel.contribution_add",
    audit_extra: dict | None = None,
) -> list[dict]:
    _require_open(channel)
    repo = chat_channel_contributions_repo()
    policy = repo.get_policy(channel["id"])
    refusal = _contribute_refusal(member, policy)
    if refusal is not None:
        raise _error(403, refusal)
    if not consent:
        raise _error(422, "contribution_consent_required", consent_text=cc.CONSENT_TEXT)
    prepared_items = []
    for index, item in enumerate(items):
        kind_reason = cc.kind_allowed(item["kind"], policy, channel)
        if kind_reason is not None:
            raise _error(422, "contribution_kind_not_allowed", kind=item["kind"], reason=kind_reason, index=index)
        ref = (item.get("ref_id") or "").strip() or None
        if ref and repo.is_blocked(channel["id"], item["kind"], ref):
            raise _error(422, "contribution_blocked", kind=item["kind"], id=ref, index=index)
        try:
            prepared = cc.prepare(
                kind=item["kind"],
                ref_id=item.get("ref_id"),
                title=item.get("title"),
                body=item.get("body"),
                tools=item.get("tools"),
                contributor=user,
            )
        except cc.ContributionError as exc:
            raise _error(exc.status, exc.code, index=index, **exc.detail) from exc
        if "guard_rails" in item:
            prepared["guard_rails"] = item["guard_rails"]
        prepared_items.append(prepared)
    status = (
        cpg.STATUS_PENDING
        if policy.get("approval_required") and member["role"] not in MANAGER_ROLES
        else cpg.STATUS_ACTIVE
    )
    try:
        rows = repo.add_many(
            channel["id"],
            prepared_items,
            contributed_by_user_id=user["id"],
            status=status,
            max_live=channel_config.max_contributions(),
            guard_rails=rails or [],
        )
    except cpg.ContributionDuplicate as exc:
        raise _error(409, "contribution_duplicate", existing_id=exc.existing_id, index=exc.index) from exc
    except cpg.ContributionLimitReached as exc:
        raise _error(409, "contribution_limit_reached", limit=exc.limit) from exc
    for row in rows:
        _audit(
            user["id"],
            audit_action,
            channel["id"],
            {
                "contribution_id": row["id"],
                "kind": row["kind"],
                "ref_id": row.get("ref_id"),
                "status": row["status"],
                **(audit_extra or {}),
            },
        )
    return rows


@router.post("/chat-channels/{channel_id}/contributions/batch", response_model=ContributionListOut, status_code=201)
def contribute_batch(channel_id: str, body: BatchContributeBody, user: dict = Depends(_person)) -> dict:
    """One share action: several of your items at once, all under the same guard rails. `guard_rails` takes entries from your library (`{"id": ...}`) or new ones (`{"text": ..., "enforce": [...]}`), which are saved to your library. Every item is checked first; either all are shared or none, and a refusal names the failing item by `index` with the same codes as a single contribution. `consent: true` is required."""
    channel, member = _contributed_ctx(channel_id, user)
    try:
        rails = cc.resolve_rails(_rails_in(body.guard_rails), user)
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    rows = _share(
        channel,
        member,
        user,
        [i.model_dump() for i in body.items],
        rails=rails,
        consent=body.consent,
        audit_extra={"batch": len(body.items), "guard_rails": len(rails)},
    )
    resolved = [_resolved(channel, row) for row in rows]
    return {"source": "server", "data": _views(resolved, user, member)}


@router.put("/chat-channels/{channel_id}/contributions/{contribution_id}/guard-rails", response_model=ContributionOut)
def put_contribution_guard_rails(
    channel_id: str, contribution_id: str, body: GuardRailsPutBody, user: dict = Depends(_person)
) -> dict:
    """The contributor replaces the guard rails of their item (library entries by `id` or new texts). In a channel that requires approval, removing or changing a guard rail sends a member's item back to `pending`; adding guard rails never does. `403 contribution_not_yours` for anyone else."""
    channel, member = _contributed_ctx(channel_id, user)
    _require_open(channel)
    row = _one(channel, contribution_id)
    if row["contributed_by_user_id"] != user["id"]:
        raise _error(403, "contribution_not_yours")
    repo = chat_channel_contributions_repo()
    try:
        rails = cc.resolve_rails(_rails_in(body.guard_rails), user)
    except cc.ContributionError as exc:
        raise _from(exc) from exc
    before = {
        (r["text"], tuple(r.get("enforce") or []))
        for r in repo.guard_rails_for([contribution_id]).get(contribution_id, [])
    }
    after = {(r["text"], tuple(r.get("enforce") or [])) for r in rails}
    try:
        repo.set_contribution_guard_rails(contribution_id, rails)
    except cpg.ContributionNotLive as exc:
        raise _error(409, "contribution_not_live", current_status=exc.status) from exc
    updated = repo.get(contribution_id)
    if (
        not before <= after
        and updated["status"] == cpg.STATUS_ACTIVE
        and repo.get_policy(channel_id).get("approval_required")
        and member["role"] not in MANAGER_ROLES
    ):
        updated = repo.set_status(
            contribution_id,
            status=cpg.STATUS_PENDING,
            reason="guard_rails_loosened",
            by_user_id=user["id"],
            only_from=(cpg.STATUS_ACTIVE,),
        )
    _audit(
        user["id"],
        "chat_channel.guard_rails_update",
        channel_id,
        {"contribution_id": contribution_id, "guard_rails": len(rails), "status": updated["status"]},
    )
    return _views([_resolved(channel, updated)], user, member)[0]


def copy_own_contributions(
    target: dict, member: dict, user: dict, from_channel_id: str, contribution_ids: list[str] | None, *, consent: bool
) -> list[dict]:
    from src.chat_channels import rules
    from src.repositories import chat_channel_repo

    source = chat_channel_repo().get_channel(from_channel_id)
    if source is None or rules.channel_member(from_channel_id, user["id"]) is None:
        raise _error(404, "channel_not_found", id=from_channel_id)
    if not cc.is_contributed(source):
        raise _error(409, "channel_not_contributed", id=from_channel_id)
    repo = chat_channel_contributions_repo()
    mine = [
        c
        for c in repo.list_for_channel(from_channel_id)
        if c["contributed_by_user_id"] == user["id"]
        and c["status"] == cpg.STATUS_ACTIVE
        and c["kind"] != cc.KIND_HARNESS
    ]
    if contribution_ids is not None:
        wanted = set(contribution_ids)
        missing = sorted(wanted - {c["id"] for c in mine})
        if missing:
            raise _error(404, "contribution_not_found", ids=missing)
        mine = [c for c in mine if c["id"] in wanted]
    if not mine:
        return []
    rails = repo.guard_rails_for(c["id"] for c in mine)
    items = [
        {
            "kind": c["kind"],
            "ref_id": c.get("ref_id"),
            "title": c["title"],
            "body": c.get("body"),
            "tools": (c["options"].get("tools") or None) if c["kind"] == cc.KIND_MCP else None,
            "guard_rails": rails.get(c["id"], []),
        }
        for c in mine
    ]
    return _share(
        target,
        member,
        user,
        items,
        rails=None,
        consent=consent,
        audit_action="chat_channel.contribution_copy",
        audit_extra={"from_channel_id": from_channel_id},
    )


@router.post("/chat-channels/{channel_id}/contributions/copy", response_model=ContributionListOut, status_code=201)
def copy_contributions(channel_id: str, body: CopyContributionsBody, user: dict = Depends(_person)) -> dict:
    """ "Same as in #x": share your own live contributions from another contributed channel you belong to into this one, each with its guard rails (`contribution_ids` to pick, default all of yours). Each is checked again as a new contribution; other members' contributions are never copied. All or none, with the batch codes."""
    channel, member = _contributed_ctx(channel_id, user)
    rows = copy_own_contributions(
        channel, member, user, body.from_channel_id, body.contribution_ids, consent=body.consent
    )
    resolved = [_resolved(channel, row) for row in rows]
    return {"source": "server", "data": _views(resolved, user, member)}


class SuggestItemIn(BaseModel):
    kind: Kind
    ref_id: str | None = Field(default=None, max_length=400)
    tools: list[str] | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=20_000)


class GuardRailSuggestBody(BaseModel):
    text: str | None = Field(default=None, max_length=4000)
    markdown: str | None = Field(default=None, max_length=50_000)
    channel_id: str | None = Field(default=None, max_length=200)
    items: list[SuggestItemIn] | None = Field(default=None, max_length=20)
    contribution_id: str | None = Field(default=None, max_length=200)


class GuardRailSuggestionOut(BaseModel):
    text: str
    reason: str = ""
    enforce: list[str] = Field(default_factory=list)
    enforced: bool = False
    library_id: str | None = None


class GuardRailSuggestionsOut(BaseModel):
    source: Literal["server"] = "server"
    suggestions: list[GuardRailSuggestionOut]


@router.post("/me/guard-rails/suggest", response_model=GuardRailSuggestionsOut)
def suggest_guard_rails(body: GuardRailSuggestBody, user: dict = Depends(_person)) -> dict:
    """ "Suggest guard rails with Agnes": up to 5 proposed guard rails (`text`, `reason`, `enforce`, `enforced`, `library_id` when it matches a library entry) for what you are sharing. Input: your own words (`text`) and/or an uploaded Markdown file's content (`markdown`), the items being shared (`items`, as in a batch) or one of your contributions (`contribution_id`, with `channel_id`). With `channel_id` the model also knows your role and what the channel accepts. Items are checked like a share before any model call (`422` with `index`). Nothing is saved; add the ones you want through `/me/guard-rails` or the item's guard rails. `409 llm_not_configured`, `502 llm_failed`, `422 suggestion_input_required`."""
    from src.chat_channels import guard_rail_suggestions as gs

    channel = None
    member = None
    contribution = None
    current: list[str] = []
    accepted: list[str] | None = None
    if body.channel_id:
        channel, member = _contributed_ctx(body.channel_id, user)
        accepted = _accepted_kinds(chat_channel_contributions_repo().get_policy(body.channel_id), channel)
    if body.contribution_id:
        if channel is None:
            raise _error(422, "channel_id_required")
        contribution = _one(channel, body.contribution_id)
        if contribution["contributed_by_user_id"] != user["id"]:
            raise _error(403, "contribution_not_yours")
        current = [
            r["text"]
            for r in chat_channel_contributions_repo().guard_rails_for([contribution["id"]]).get(contribution["id"], [])
        ]
    try:
        suggestions = gs.suggest(
            user=user,
            text=body.text,
            markdown=body.markdown,
            channel=channel,
            role=member["role"] if member else None,
            accepted_kinds=accepted,
            items=[i.model_dump() for i in body.items or []],
            contribution=contribution,
            current_rails=current,
        )
    except gs.SuggestionError as exc:
        raise _error(exc.status, exc.code, **exc.detail) from exc
    log_safe(
        user_id=user["id"],
        action="guard_rail.suggest",
        resource=f"chat_channel:{channel['id']}" if channel else f"user:{user['id']}",
        params={
            "items": len(body.items or []),
            "contribution_id": body.contribution_id,
            "suggestions": len(suggestions),
            "markdown": bool(body.markdown),
        },
    )
    return {"source": "server", "suggestions": suggestions}
