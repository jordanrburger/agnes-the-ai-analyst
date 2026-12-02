from __future__ import annotations

import logging
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_serializer
from starlette.concurrency import run_in_threadpool

from app.agent_looks import AgentAvatarLook, avatars_enabled, builtin_looks, keyword_look
from app.agent_templates import BUILTIN_PREFIX, list_builtins, load_builtin, template_fields
from app.auth.access import granted_store_entity_ids, is_user_admin, require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_session_or_user_pat, require_session_token
from src.grant_scopes import EVERYONE_TARGET_ID
from src.repositories import store_entities_repo

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agent-templates",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

_LIST_LIMIT = 1000
NAME_MAX = 100
DESCRIPTION_MAX = 500
TEXT_MAX = 500
SOURCE_AGENT_KEY = "source_agent"
TEMPLATE_CATEGORIES = ("Finance", "Sales", "Customer success", "Support", "Data quality", "Leadership", "General")
DEFAULT_SCHEDULE_PROMPT = "Do your scheduled run now."


class AgentTemplateItem(BaseModel):
    id: str
    name: str
    description: str | None = None
    owner_name: str | None = None
    access: Literal["private", "groups", "everyone", "in_review", "builtin"]
    used_count: int = 0
    category: str | None = None
    schedule_text: str | None = None
    shared_with: list[str] = Field(default_factory=list, description="Names of the groups that can use it.")
    waiting_for: list[str] = Field(
        default_factory=list, description="Groups whose share waits for an admin. Empty while everyone can use it."
    )
    declined_for: list[str] = Field(
        default_factory=list, description="Groups an admin declined. Empty while everyone can use it."
    )
    source_agent_id: str | None = None
    source_agent_name: str | None = None
    pending_review: bool = False
    review_blocked: bool = Field(
        default=False,
        description="True when the store's review flagged this template. It stays until an admin resolves it; deleting it is refused with quarantined_owner_cannot_delete.",
    )
    avatar: AgentAvatarLook | None = Field(
        default=None,
        description="The glass-bot look an agent made from this template starts with. Present only while the avatar switch is on.",
    )

    @model_serializer(mode="wrap")
    def _omit_unset_avatar(self, handler):
        data = handler(self)
        if self.avatar is None:
            data.pop("avatar", None)
        return data


class AgentTemplateSection(BaseModel):
    key: Literal["team", "mine", "builtin"]
    templates: list[AgentTemplateItem]


class AgentTemplatesResponse(BaseModel):
    sections: list[AgentTemplateSection]
    categories: list[str] = Field(default_factory=lambda: list(TEMPLATE_CATEGORIES))
    share_approval_required: bool = False


class SuggestedSchedule(BaseModel):
    cadence: str
    text: str
    prompt: str


class SuggestedData(BaseModel):
    name: str
    package_id: str


class AgentTemplateDetail(AgentTemplateItem):
    section: Literal["team", "mine", "builtin"]
    instructions: str = ""
    role: str | None = None
    tone: str | None = None
    greeting: str | None = None
    suggested_schedule: SuggestedSchedule | None = None
    suggested_data: list[SuggestedData] = Field(default_factory=list)
    suggested_data_names: list[str] = Field(default_factory=list)
    source_agent_state: Literal["linked", "never_linked", "gone"] | None = None
    presets: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Built-in templates only: the connections (by catalogue slug), connection mode and "
            "schedules (clock times in the owner's time zone) that creating an agent from it applies in one step."
        ),
    )


def _plugin_doc(entity_id: str) -> str | None:
    from app.api.store import _entity_dir

    agents_dir = _entity_dir(entity_id) / "plugin" / "agents"
    docs = sorted(agents_dir.glob("*.md")) if agents_dir.is_dir() else []
    if not docs:
        return None
    try:
        return docs[0].read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def template_doc(entity_id: str) -> dict[str, Any]:
    from app.api.store import _parse_frontmatter

    text = _plugin_doc(entity_id)
    if text is None:
        return {**template_fields(""), SOURCE_AGENT_KEY: None}
    front = _parse_frontmatter(text) or {}
    return {**template_fields(text), SOURCE_AGENT_KEY: str(front.get(SOURCE_AGENT_KEY) or "").strip() or None}


def template_source_agent_id(entity_id: str) -> str | None:
    return template_doc(entity_id)[SOURCE_AGENT_KEY]


def live_source_agent(entity: dict[str, Any], agent_id: str | None = None) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    agent_id = agent_id if agent_id is not None else template_source_agent_id(entity["id"])
    if not agent_id:
        return None
    agent = agents_repo().get_by_id(agent_id)
    if not agent or agent.get("deleted_at") or agent.get("owner_user_id") != entity["owner_user_id"]:
        return None
    return agent


def _review_pending(entity_id: str) -> bool:
    from src.repositories import store_submissions_repo

    latest = store_submissions_repo().latest_for_entity(entity_id)
    return bool(latest and latest.get("status") in ("pending_inline", "pending_llm"))


def _review_blocked(entity: dict[str, Any]) -> bool:
    from app.api.store import entity_has_adverse_verdict

    if entity.get("visibility_status") in ("approved", "archived"):
        return False
    return entity_has_adverse_verdict(entity["id"])


def schedule_text(cadence: str, text: str = "") -> str:
    from src.scheduler import describe_schedule, is_valid_schedule

    if text:
        return text
    return describe_schedule(cadence) if cadence and is_valid_schedule(cadence) else cadence


class ShareView:
    def __init__(self, entity_ids: list[str], owner_id: str | None) -> None:
        from app.services.library_sharing import (
            pending_share_group_ids_by_resource,
            recently_rejected_group_ids_by_resource,
            share_group_ids_by_resource,
        )
        from app.auth.group_sources import group_labels
        from src.repositories import user_groups_repo

        self.owner_view = owner_id is not None
        self.grants = share_group_ids_by_resource("store_entity")
        self.pending = pending_share_group_ids_by_resource("store_entity", entity_ids) if owner_id else {}
        self.declined = (
            recently_rejected_group_ids_by_resource("store_entity", entity_ids, requested_by=owner_id)
            if owner_id
            else {}
        )
        try:
            self.names = {g["id"]: group_labels.group_label(g) or g["id"] for g in user_groups_repo().list_all()}
        except Exception:
            self.names = {}

    def _named(self, ids: set[str]) -> list[str]:
        everyone = ["Everyone"] if EVERYONE_TARGET_ID in ids else []
        return everyone + sorted((self.names.get(g, g) for g in ids if g != EVERYONE_TARGET_ID), key=str.casefold)

    def fields(self, entity: dict[str, Any]) -> dict[str, Any]:
        granted = set(self.grants.get(entity["id"], set()))
        if entity.get("visibility_status") == "approved":
            granted.add(EVERYONE_TARGET_ID)
        waiting = self.pending.get(entity["id"], set()) - granted
        declined = self.declined.get(entity["id"], set()) - granted - waiting
        if EVERYONE_TARGET_ID in granted:
            waiting, declined = set(), set()
            access = "everyone"
        elif granted:
            access = "groups"
        elif waiting:
            access = "in_review"
        else:
            access = "private"
        if not self.owner_view:
            return {"access": access, "shared_with": [], "waiting_for": [], "declined_for": []}
        return {
            "access": access,
            "shared_with": self._named(granted),
            "waiting_for": self._named(waiting),
            "declined_for": self._named(declined),
        }


def template_item(
    entity: dict[str, Any],
    shares: ShareView,
    owner_names: dict[str, str | None],
    doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    doc = doc if doc is not None else template_doc(entity["id"])
    avatar = (
        {
            "avatar": keyword_look(
                entity["id"],
                name=entity.get("title") or entity["name"],
                role=doc.get("role"),
                description=entity.get("description"),
                instructions=doc.get("instructions"),
            )
        }
        if avatars_enabled()
        else {}
    )
    return {
        **avatar,
        "id": entity["id"],
        "name": entity.get("title") or entity["name"],
        "description": entity.get("description") or None,
        "owner_name": owner_names.get(entity["owner_user_id"]) or entity.get("owner_username"),
        "used_count": int(entity.get("install_count") or 0),
        "category": doc.get("category") or None,
        "schedule_text": schedule_text(doc.get("suggested_schedule") or "", doc.get("suggested_schedule_text") or "")
        or None,
        **shares.fields(entity),
    }


def own_template_item(entity: dict[str, Any], shares: ShareView, owner_names: dict[str, str | None]) -> dict[str, Any]:
    doc = template_doc(entity["id"])
    source = live_source_agent(entity, doc[SOURCE_AGENT_KEY] or "")
    return {
        **template_item(entity, shares, owner_names, doc),
        "source_agent_id": source["id"] if source else None,
        "source_agent_name": source.get("name") if source else None,
        "pending_review": _review_pending(entity["id"]),
        "review_blocked": _review_blocked(entity),
    }


def _builtin_avatar(builtin_id: str, b: dict[str, Any]) -> dict[str, Any]:
    if not avatars_enabled():
        return {}
    look = builtin_looks().get(builtin_id) or keyword_look(
        builtin_id, name=b.get("title") or b["slug"], description=b.get("description"), role=b.get("role")
    )
    return {"avatar": look}


def builtin_item(b: dict[str, Any]) -> dict[str, Any]:
    builtin_id = f"{BUILTIN_PREFIX}{b['slug']}"
    return {
        **_builtin_avatar(builtin_id, b),
        "id": builtin_id,
        "name": b["title"] or b["slug"],
        "description": b["description"] or None,
        "owner_name": None,
        "access": "builtin",
        "used_count": 0,
        "category": b.get("category") or None,
        "schedule_text": schedule_text(b.get("suggested_schedule") or "", b.get("suggested_schedule_text") or "")
        or None,
    }


def _by_name(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda i: (i["name"].casefold(), i["id"]))


@router.get("", response_model=AgentTemplatesResponse)
def list_agent_templates(user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True))):
    """Every agent template you can start an agent from, in three sections.

    ``team`` holds templates other people shared with one of your groups or
    with everyone, ``mine`` the ones you saved, ``builtin`` the ones that come
    with the instance. Your own templates carry who can use them
    (``shared_with``), shares still waiting for an admin (``waiting_for``) and
    shares an admin declined (``declined_for``). ``share_approval_required``
    says whether sharing a template with a new group waits for an admin.
    """
    from app.api.store import _resolve_owner_displays, granted_entity_readable
    from app.services.library_sharing import share_approval_required

    uid = user["id"]
    repo = store_entities_repo()
    granted = granted_store_entity_ids(uid)
    others, _ = repo.list(
        type="agent",
        visibility_status=["approved"],
        include_ids=sorted(granted),
        exclude_owner_user_id=uid,
        limit=_LIST_LIMIT,
    )
    others = [
        e
        for e in others
        if e.get("visibility_status") == "approved"
        or (e.get("visibility_status") == "hidden" and granted_entity_readable(e))
    ]
    own, _ = repo.list(type="agent", owner_user_id=uid, limit=_LIST_LIMIT)
    own = [e for e in own if e.get("visibility_status") != "archived"]
    owners = _resolve_owner_displays(e["owner_user_id"] for e in [*others, *own])
    team_view = ShareView([e["id"] for e in others], None)
    own_view = ShareView([e["id"] for e in own], uid)
    return {
        "sections": [
            {"key": "team", "templates": _by_name([template_item(e, team_view, owners) for e in others])},
            {"key": "mine", "templates": _by_name([own_template_item(e, own_view, owners) for e in own])},
            {"key": "builtin", "templates": _by_name([builtin_item(b) for b in list_builtins()])},
        ],
        "categories": list(TEMPLATE_CATEGORIES),
        "share_approval_required": share_approval_required("store_entity") and not is_user_admin(uid),
    }


def _matching_package(packages: list[dict[str, Any]], wanted: str) -> dict[str, Any] | None:
    key = wanted.casefold()
    return next(
        (
            p
            for p in packages
            if key in {str(p.get("id") or "").casefold(), str(p.get("slug") or "").casefold()}
            or key == str(p.get("name") or "").strip().casefold()
        ),
        None,
    )


def _data_matches(names: list[str], user_id: str) -> list[tuple[str, dict[str, Any] | None, bool]] | None:
    from src.agent_scope_intersection import writer_can_access_item
    from src.repositories import data_packages_repo

    try:
        packages = data_packages_repo().list(limit=500)
        admin = is_user_admin(user_id)
    except Exception:
        logger.warning("agent templates: could not read data packages", exc_info=True)
        return None
    out: list[tuple[str, dict[str, Any] | None, bool]] = []
    for wanted in names:
        match = _matching_package(packages, wanted)
        if match is None:
            out.append((wanted, None, False))
            continue
        try:
            reachable = admin or writer_can_access_item(user_id, "data_package", match["id"])
        except Exception:
            reachable = False
        out.append((wanted, match, reachable))
    return out


def _offered(matches: list[tuple[str, dict[str, Any] | None, bool]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for wanted, match, reachable in matches:
        if match is None or not reachable or any(o["package_id"] == match["id"] for o in out):
            continue
        out.append({"name": match.get("name") or wanted, "package_id": match["id"]})
    return out


def offered_data(names: list[str], user_id: str) -> list[dict[str, str]]:
    if not names:
        return []
    return _offered(_data_matches(names, user_id) or [])


def offered_and_gaps(names: list[str], user_id: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    if not names:
        return [], []
    matches = _data_matches(names, user_id) or []
    gaps = [
        {"name": wanted, "state": "missing" if match is None else "no_access"}
        for wanted, match, reachable in matches
        if not reachable
    ]
    return _offered(matches), gaps


def suggested_schedule(doc: dict[str, Any]) -> dict[str, str] | None:
    from src.scheduler import is_valid_schedule

    cadence = (doc.get("suggested_schedule") or "").strip()
    if not cadence or not is_valid_schedule(cadence):
        return None
    return {
        "cadence": cadence,
        "text": schedule_text(cadence, doc.get("suggested_schedule_text") or ""),
        "prompt": doc.get("suggested_schedule_prompt") or DEFAULT_SCHEDULE_PROMPT,
    }


def _content_fields(doc: dict[str, Any], user_id: str) -> dict[str, Any]:
    return {
        "instructions": doc.get("instructions") or "",
        "role": doc.get("role") or None,
        "tone": doc.get("tone") or None,
        "greeting": doc.get("greeting") or None,
        "suggested_schedule": suggested_schedule(doc),
        "suggested_data": offered_data(doc.get("suggested_data") or [], user_id),
        "suggested_data_names": list(doc.get("suggested_data") or []),
    }


def _readable_template(template_id: str, user: dict) -> dict[str, Any]:
    from app.api.store import admin_reads_entity, granted_entity_readable

    entity = None if template_id.startswith(BUILTIN_PREFIX) else store_entities_repo().get(template_id)
    if not entity or entity.get("type") != "agent" or entity.get("visibility_status") == "archived":
        raise _template_err(404, "template_not_found", "Template not found")
    uid = user["id"]
    if (
        entity["owner_user_id"] != uid
        and entity.get("visibility_status") != "approved"
        and not (entity["id"] in granted_store_entity_ids(uid) and granted_entity_readable(entity))
        and not admin_reads_entity(entity, user)
    ):
        raise _template_err(404, "template_not_found", "Template not found")
    return entity


@router.get("/{template_id}", response_model=AgentTemplateDetail)
def get_agent_template(
    template_id: str,
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
):
    """One agent template with what it would give a new agent.

    Readable by its owner, by the groups it is shared with, by everyone when
    it is shared with everyone, and by admins; built-in templates
    (``builtin:<slug>``) are readable by all. Anyone else gets 404
    ``template_not_found``. Besides the list fields it returns the
    instructions, role, tone and greeting, a suggested schedule (``cadence``
    in the schedule syntax, readable ``text`` and the run ``prompt``) when the
    template has one, and ``suggested_data``: the data packages it works best
    with that exist here and that you can use. ``source_agent_state`` (owner
    only) says whether Update from agent can work: ``linked``,
    ``never_linked`` (saved before templates remembered their agent) or
    ``gone`` (that agent was deleted).
    """
    from app.api.store import _resolve_owner_displays

    uid = user["id"]
    if template_id.startswith(BUILTIN_PREFIX):
        builtin = load_builtin(template_id[len(BUILTIN_PREFIX) :])
        if builtin is None:
            raise _template_err(404, "template_not_found", "Template not found")
        return {
            **builtin_item(builtin),
            "section": "builtin",
            **_content_fields(builtin, uid),
            "presets": builtin.get("presets") or None,
        }
    entity = _readable_template(template_id, user)
    mine = entity["owner_user_id"] == uid
    shares = ShareView([entity["id"]], uid if mine else None)
    owners = _resolve_owner_displays([entity["owner_user_id"]])
    doc = template_doc(entity["id"])
    if not mine:
        return {**template_item(entity, shares, owners, doc), "section": "team", **_content_fields(doc, uid)}
    item = own_template_item(entity, shares, owners)
    state = "linked" if item["source_agent_id"] else ("gone" if doc[SOURCE_AGENT_KEY] else "never_linked")
    return {**item, "section": "mine", **_content_fields(doc, uid), "source_agent_state": state}


def _slug_for(name: str, owner_id: str) -> str:
    import re

    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not base or not base[0].isalpha():
        base = f"agent-{base}".strip("-")
    base = base[:56].rstrip("-")
    repo = store_entities_repo()
    candidate, n = base, 1
    while repo.get_by_owner_and_name(owner_id, candidate, exclude_archived=True):
        n += 1
        candidate = f"{base}-{n}"
    return candidate


_FRONT_KEYS = (
    "role",
    "tone",
    "greeting",
    "category",
    "suggested_schedule",
    "suggested_schedule_text",
    "suggested_schedule_prompt",
)


def render_template(slug: str, title: str, description: str, fields: dict[str, Any], source_agent: str | None) -> str:
    import yaml

    front: dict[str, str] = {"name": slug, "description": description, "title": title}
    for key in _FRONT_KEYS:
        value = str(fields.get(key) or "").strip()
        if value:
            front[key] = value
    data = ", ".join(n for n in (fields.get("suggested_data") or []) if n)
    if data:
        front["suggested_data"] = data
    if source_agent:
        front[SOURCE_AGENT_KEY] = source_agent
    dumped = yaml.safe_dump(front, default_flow_style=False, allow_unicode=True, sort_keys=False)
    return f"---\n{dumped}---\n\n{(fields.get('instructions') or '').strip()}\n"


def template_markdown(
    agent: dict[str, Any], slug: str, title: str, description: str, extra: dict[str, Any] | None = None
) -> str:
    fields = {**(extra or {}), "instructions": agent.get("system_prompt") or ""}
    for key in ("role", "tone", "greeting"):
        fields[key] = agent.get(key) or ""
    return render_template(slug, title, description, fields, str(agent["id"]) if agent.get("id") else None)


def _template_err(status_code: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def _own_template(template_id: str, user: dict) -> dict[str, Any]:
    entity = None if template_id.startswith(BUILTIN_PREFIX) else store_entities_repo().get(template_id)
    if (
        not entity
        or entity.get("type") != "agent"
        or entity.get("owner_user_id") != user["id"]
        or entity.get("visibility_status") == "archived"
    ):
        raise _template_err(404, "template_not_found", "Template not found")
    return entity


def validated_description(description: str) -> str:
    from src.store_guardrails.content_check import _min_desc_chars

    text = description.strip()
    min_description = _min_desc_chars()
    if len(text) < min_description:
        raise _template_err(
            400,
            "template_description_too_short",
            f"the description needs at least {min_description} characters",
            min=min_description,
        )
    if len(text) > DESCRIPTION_MAX:
        raise _template_err(
            400,
            "template_description_too_long",
            f"the description can have at most {DESCRIPTION_MAX} characters",
            max=DESCRIPTION_MAX,
        )
    return text


def _validate_name_encoding(name: str) -> None:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        raise _template_err(400, "template_invalid_name", "the template name must be valid Unicode") from None


def _validated_name(name: str) -> str:
    text = name.strip()
    if not text:
        raise _template_err(400, "template_name_required", "the template needs a name")
    if len(text) > NAME_MAX:
        raise _template_err(
            400, "template_name_too_long", f"the name can have at most {NAME_MAX} characters", max=NAME_MAX
        )
    _validate_name_encoding(text)
    return text


def validated_instructions(text: str) -> str:
    from src.store_guardrails.content_check import _min_body_chars

    body = text.strip()
    min_body = _min_body_chars()
    if len(body) < min_body:
        raise _template_err(
            400,
            "template_instructions_too_short",
            f"the instructions need at least {min_body} characters",
            min=min_body,
        )
    return body


def _validated_short(field: str, value: str) -> str:
    text = " ".join(value.split())
    if len(text) > TEXT_MAX:
        raise _template_err(
            400,
            f"template_{field}_too_long",
            f"the {field.replace('_', ' ')} can have at most {TEXT_MAX} characters",
            max=TEXT_MAX,
        )
    return text


def _validated_category(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    for category in TEMPLATE_CATEGORIES:
        if category.casefold() == text.casefold():
            return category
    raise _template_err(
        400, "template_category_unknown", "pick one of the template categories", valid=list(TEMPLATE_CATEGORIES)
    )


def _validated_schedule(value: str) -> str:
    from src.scheduler import is_valid_schedule

    text = value.strip()
    if text and not is_valid_schedule(text):
        raise _template_err(
            400,
            "template_schedule_invalid",
            'use "daily 07:00", "every 2h" or "cron 0 7 * * 1" (times are UTC)',
        )
    return text


def _own_item(entity_id: str, user: dict) -> dict[str, Any]:
    from app.api.store import _resolve_owner_displays

    entity = store_entities_repo().get(entity_id)
    return own_template_item(entity, ShareView([entity_id], user["id"]), _resolve_owner_displays([user["id"]]))  # type: ignore[arg-type]


def _audit_template(actor: str, action: str, entity_id: str, params: dict | None = None) -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=actor, action=action, resource=f"store_entity:{entity_id}", params=params)


class EditAgentTemplateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    role: str | None = None
    tone: str | None = None
    greeting: str | None = None
    category: str | None = Field(default=None, description="One of the template categories; empty clears it.")
    suggested_schedule: str | None = Field(
        default=None, description='Schedule syntax ("daily 07:00", "every 2h", "cron 0 7 * * 1"); empty clears it.'
    )
    suggested_schedule_prompt: str | None = None
    suggested_data: list[str] | None = Field(
        default=None, description="Names of data packages it works best with; empty list clears them."
    )


_CONTENT_FIELDS = (
    "instructions",
    "role",
    "tone",
    "greeting",
    "category",
    "suggested_schedule",
    "suggested_schedule_prompt",
    "suggested_data",
)


def _content_changes(payload: EditAgentTemplateRequest) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    if payload.instructions is not None:
        changes["instructions"] = validated_instructions(payload.instructions)
    for key in ("role", "tone", "greeting", "suggested_schedule_prompt"):
        value = getattr(payload, key)
        if value is not None:
            changes[key] = _validated_short(key, value)
    if payload.category is not None:
        changes["category"] = _validated_category(payload.category)
    if payload.suggested_schedule is not None:
        changes["suggested_schedule"] = _validated_schedule(payload.suggested_schedule)
        changes["suggested_schedule_text"] = ""
        if not changes["suggested_schedule"]:
            changes["suggested_schedule_prompt"] = ""
    if payload.suggested_data is not None:
        changes["suggested_data"] = [
            _validated_short("data_name", n) for n in payload.suggested_data if n and n.strip()
        ][:20]
    return changes


@router.patch("/{template_id}", response_model=AgentTemplateItem)
async def edit_agent_template(
    template_id: str,
    payload: EditAgentTemplateRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Edit your own agent template.

    Owner only: anyone else gets 404, as do built-in and deleted templates.
    Send only what changes. The name is 1-100 characters and the description
    has the store's minimum length (``template_description_too_short`` with
    ``min``) and at most 500 characters; renaming or describing it is a
    metadata-only edit. Changing the instructions (which have the store's
    minimum length, ``template_instructions_too_short``), role, tone,
    greeting, category (``template_category_unknown``), suggested schedule
    (``template_schedule_invalid``), its run prompt or the suggested data
    saves a new version of the template; ``pending_review`` is true while the
    store still checks it, and until then people starting from the template
    get the previous version. Refused with 409 ``prior_version_pending``
    while an earlier change is still being checked. Agents already made from
    the template do not change.
    """
    from app.api.store import UpdateFromMarkdownBody, update_entity, update_entity_from_markdown

    entity = _own_template(template_id, user)
    title = _validated_name(payload.name) if payload.name is not None else None
    description = validated_description(payload.description) if payload.description is not None else None
    changes = _content_changes(payload)
    if title is None and description is None and not changes:
        return _own_item(entity["id"], user)
    if title is not None or description is not None:
        await update_entity(
            entity["id"],
            background_tasks,
            request,
            file=None,
            name=None,
            type=None,
            description=description,
            category=None,
            video_url=None,
            title=title,
            tagline=None,
            photo=None,
            access=None,
            user=user,
            conn=conn,
        )
    if changes:
        current = await run_in_threadpool(lambda: store_entities_repo().get(entity["id"])) or entity
        doc = template_doc(entity["id"])
        fields = {key: doc.get(key) for key in (*_FRONT_KEYS, "instructions", "suggested_data")}
        fields.update(changes)
        current_title = current.get("title") or current["name"]
        current_description = current.get("description") or current_title
        await update_entity_from_markdown(
            entity["id"],
            UpdateFromMarkdownBody(
                name=current["name"],
                description=current_description,
                skill_md=render_template(
                    current["name"], current_title, current_description, fields, doc[SOURCE_AGENT_KEY]
                ),
            ),
            background_tasks,
            request,
            user=user,
            conn=conn,
        )
    _audit_template(
        user["id"],
        "agent_template.edit",
        entity["id"],
        {"renamed": title is not None, "fields": sorted(k for k in changes if k in _CONTENT_FIELDS)},
    )
    return _own_item(entity["id"], user)


class UpdateFromAgentRequest(BaseModel):
    agent_id: str | None = Field(
        default=None,
        max_length=128,
        description="One of your own agents to copy from instead, which the template then remembers as its agent.",
    )


@router.post("/{template_id}/update-from-agent", response_model=AgentTemplateItem)
async def update_agent_template_from_agent(
    template_id: str,
    background_tasks: BackgroundTasks,
    request: Request,
    payload: UpdateFromAgentRequest | None = Body(default=None),
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Copy the role, instructions, tone and greeting again from the agent this template was saved from.

    Owner only (404 otherwise). Refused with 409 ``source_agent_missing``
    when that agent was deleted, belongs to someone else now, or the
    template was saved before templates remembered their agent. Send
    ``agent_id`` to copy from another of your own agents instead; the template
    remembers it as its agent from then on, which is how a template saved
    before templates remembered their agent gets one. An ``agent_id`` that is
    not one of your agents answers 404 ``agent_not_found``. The
    template's category, suggested schedule and suggested data stay. The new
    text is a new version of the template and goes through the store's
    checks like any other edit: ``pending_review`` in the response is true
    while it waits, and until then people starting from the template still
    get the previous version. Agents already made from the template do not
    change.
    """
    from app.api.store import UpdateFromMarkdownBody, update_entity_from_markdown
    from src.store_guardrails.content_check import _min_body_chars

    entity = _own_template(template_id, user)
    doc = template_doc(entity["id"])
    chosen = (payload.agent_id or "").strip() if payload else ""
    agent = live_source_agent(entity, chosen or doc[SOURCE_AGENT_KEY] or "")
    if agent is None and chosen:
        raise _template_err(404, "agent_not_found", "no agent of yours has that id")
    if agent is None:
        raise _template_err(409, "source_agent_missing", "the agent this template was saved from no longer exists")
    min_body = _min_body_chars()
    if len((agent.get("system_prompt") or "").strip()) < min_body:
        raise _template_err(
            400,
            "template_instructions_too_short",
            f"the instructions need at least {min_body} characters",
            min=min_body,
        )
    title = entity.get("title") or entity["name"]
    description = entity.get("description") or title
    kept = {
        key: doc.get(key)
        for key in (
            "category",
            "suggested_schedule",
            "suggested_schedule_text",
            "suggested_schedule_prompt",
            "suggested_data",
        )
    }
    await update_entity_from_markdown(
        entity["id"],
        UpdateFromMarkdownBody(
            name=entity["name"],
            description=description,
            skill_md=template_markdown(agent, entity["name"], title, description, kept),
        ),
        background_tasks,
        request,
        user=user,
        conn=conn,
    )
    _audit_template(
        user["id"],
        "agent_template.update_from_agent",
        entity["id"],
        {"agent_id": agent["id"], "relinked": agent["id"] != doc[SOURCE_AGENT_KEY]},
    )
    return _own_item(entity["id"], user)


@router.delete("/{template_id}", status_code=204)
async def delete_agent_template(
    template_id: str,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Delete your own agent template.

    Owner only (404 otherwise). The template is archived the way the store
    archives an item: it disappears from every template list and nobody can
    start a new agent from it, while agents already made from it keep working
    unchanged. Share requests still waiting for an admin are withdrawn.
    """
    from app.api.store import delete_entity
    from app.services.library_sharing import withdraw_pending_shares

    entity = _own_template(template_id, user)
    await delete_entity(entity["id"], hard=False, user=user, conn=conn)
    try:
        withdraw_pending_shares("store_entity", entity["id"])
    except Exception:
        logger.warning("agent templates: could not withdraw waiting shares of %s", entity["id"], exc_info=True)
    _audit_template(user["id"], "agent_template.delete", entity["id"])
