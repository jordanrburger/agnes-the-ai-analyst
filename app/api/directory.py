from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.people_gate import acting_user_id, people_viewer, require_people, sees_private_agents
from app.api.people_models import (
    AWAY_DESCRIPTION,
    AgentRefOut,
    AlsoOwnsItem,
    AwayOut,
    PersonColleagueOut,
    PersonGroupOut,
    CapabilityOut,
    EscalationStepOut,
    PersonAgent,
    NOT_REPORTED_BY_DESCRIPTION,
    NOT_REPORTED_SINCE_DESCRIPTION,
    STATUS_DESCRIPTION,
    PersonRefOut,
    PersonStatus,
    Responsibility,
    UnitAgent,
    UnitCoverageGap,
    UnitLead,
    UnitLeadAgent,
    UnitOperations,
    UnitOwnedItem,
    UnitResponsibility,
)
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal
from src.audit_helpers import log_safe
from src.directory import resolve
from src.directory.absences import away_by_email
from src.people.cards import colleagues_of, enrich
from src.people.groups import person_groups, viewer_of
from src.people.hidden import hidden_people, is_hidden
from src.people.switch import people_enabled
from src.repositories import RequiresPostgresBackend, directory_repo, use_pg
from src.user_identity import normalize_email

router = APIRouter(prefix="/api/directory", tags=["directory"])


def require_directory() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("directory")
    if not resolve.directory_enabled():
        raise HTTPException(
            status_code=409,
            detail={"error": "directory_disabled", "message": "the directory is switched off on this instance"},
        )


class DirectoryPersonCard(BaseModel):
    email: str
    user_id: str | None = None
    name: str | None = None
    in_directory: bool = Field(description="Whether an imported source knows this person.")
    unit: str | None = None
    unit_path: list[str] | None = Field(
        default=None, description="The units from the top of the company down to the person's own."
    )
    manager_email: str | None = None
    title: str | None = None
    source: str | None = None
    updated_at: datetime | None = None
    status: PersonStatus = Field(default="active", description=STATUS_DESCRIPTION)
    not_reported_by: str | None = Field(default=None, description=NOT_REPORTED_BY_DESCRIPTION)
    not_reported_since: datetime | None = Field(default=None, description=NOT_REPORTED_SINCE_DESCRIPTION)
    field_sources: dict[str, str] | None = Field(
        default=None,
        description="Which source each known field came from (`unit`, `manager_email`, `title`, `name`): an import's name, `admin` or a `sync:` provider; `name` is `account` when the person's own account name is the one shown. Absent while the People section is off.",
    )


class DirectoryPerson(DirectoryPersonCard):
    manager: DirectoryPersonCard | None = None
    reports: list[DirectoryPersonCard] = Field(
        default_factory=list, description="The people whose manager this person is."
    )
    job_description: str | None = Field(default=None, description="Their Job Description, in Markdown.")
    job_description_updated_at: datetime | None = None
    responsibilities: list[Responsibility] = Field(default_factory=list)
    agents: list[PersonAgent] = Field(
        default_factory=list, description="Their agents you may run or own; drafts only on your own card."
    )
    private_agent_count: int | None = Field(
        default=None,
        description="Their ready agents you cannot see. Present only on your own card and for an admin with admin rights active; null for everyone else, so nobody learns that a colleague has private or draft agents.",
    )
    helped_count: int | None = Field(
        default=None, description="How many people confirmed their help in the last 90 days; null when hidden."
    )
    backup: PersonRefOut | None = Field(default=None, description="The backup of most of their agents.")
    escalation: list[EscalationStepOut] = Field(default_factory=list)
    colleagues: list[PersonColleagueOut] = Field(
        default_factory=list,
        description="The people with the same manager, not the person: at most 20, active accounts only, members of `people.hidden_groups` left out.",
    )
    also_owns: list[AlsoOwnsItem] = Field(default_factory=list)
    ask_agent: AgentRefOut | None = Field(
        default=None, description="A ready agent of theirs you may run through a group grant."
    )
    is_self: bool = False
    hidden_from_listing: bool = Field(
        default=False,
        description="On your own card: an admin keeps your group out of the People listing and other people's search.",
    )
    capabilities: list[CapabilityOut] = Field(
        default_factory=list, description="Their Capabilities you may see; on your own card also the proposed ones."
    )
    groups: list[PersonGroupOut] = Field(
        default_factory=list,
        description="The groups they belong to, by label: never Everyone, service-account groups, groups in `people.unlisted_groups` (an admin with admin rights active sees those, marked `unlisted`) or, outside a super admin session, the Super Admin and protected groups.",
    )
    away: AwayOut | None = Field(default=None, description=AWAY_DESCRIPTION)


PEOPLE_ONLY_PERSON_FIELDS = frozenset(
    {
        "job_description",
        "job_description_updated_at",
        "responsibilities",
        "agents",
        "private_agent_count",
        "helped_count",
        "backup",
        "escalation",
        "colleagues",
        "also_owns",
        "ask_agent",
        "is_self",
        "hidden_from_listing",
        "capabilities",
        "groups",
        "away",
        "field_sources",
        "status",
        "not_reported_by",
        "not_reported_since",
    }
)
_CARD_PEOPLE_ONLY = {"field_sources", "status", "not_reported_by", "not_reported_since"}
_UNIT_PEOPLE_ONLY = (
    "lead",
    "agent_count",
    "agents",
    "responsibility_count",
    "responsibilities",
    "operations",
    "coverage",
    "owned",
    "owned_hidden_count",
)


class DirectoryUnit(BaseModel):
    unit: str
    unit_path: list[str]
    sub_units: list[str] = Field(description="The units directly below this one, from the paths of its members.")
    member_count: int = Field(description="Everyone in this unit or below it, the same count the Units tree shows.")
    direct_member_count: int | None = Field(
        default=None,
        description="The people whose own unit this is, as many as `direct_members` lists. Absent while the People section is off.",
    )
    direct_members: list[DirectoryPersonCard] = Field(
        default_factory=list,
        description="The people whose own unit this is; the people of the sub-units are not listed. Absent while the People section is off, when `members` lists them.",
    )
    members: list[DirectoryPersonCard] = Field(
        default_factory=list,
        description="The people whose own unit this is, present only while the People section is off; with it on they are in `direct_members`.",
    )
    lead: UnitLead | None = Field(
        default=None,
        description="With the People section on: the unit's derived lead, the person placed in the unit whose manager is outside it (the one with most reports inside it when several; `person` is null and `candidates` lists them on a tie). Null when nobody qualifies.",
    )
    lead_agent: UnitLeadAgent | None = Field(
        default=None,
        description="With the People section on: for a unit an agent leads, that lead agent; such a unit has no people, and its `sub_units` are the agent-led units directly below it.",
    )
    agent_count: int | None = Field(
        default=None,
        description="With the People section on: ready agents you may see whose unit is this one or below it.",
    )
    agents: list[UnitAgent] | None = Field(default=None, description="With the People section on: those agents.")
    responsibility_count: int | None = Field(
        default=None,
        description="With the People section on: all Responsibilities of the unit's people (`responsibilities` holds the first 100).",
    )
    responsibilities: list[UnitResponsibility] | None = Field(
        default=None,
        description="With the People section on: the Responsibilities from the Job Descriptions of everyone in the unit or below it.",
    )
    operations: UnitOperations | None = Field(
        default=None,
        description="With the People section on: agent questions addressed to the unit's people in the last 7 days.",
    )
    coverage: list[UnitCoverageGap] | None = Field(
        default=None,
        description="With the People section on: gaps in who covers the unit: agents without a backup, agents whose owner is deactivated (admins with admin rights active), people whose Responsibilities have no backup, and topics only one person holds.",
    )
    owned: list[UnitOwnedItem] | None = Field(
        default=None,
        description="With the People section on: artifacts, data apps, Metric Owner metrics, decision and curated domains the unit's people own and you may open.",
    )
    owned_hidden_count: int | None = Field(
        default=None,
        description="With the People section on: artifacts and data apps they own that you may not open, counted and not named.",
    )


def _person_not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "error": "directory_person_not_found",
            "message": "Nobody with that email is in the directory or has an account.",
        },
    )


def _caller_email(user: Any) -> str:
    if isinstance(user, AgentPrincipal):
        return str((user.caller_email if user.caller_user_id else user.owner_email) or "")
    return str((user or {}).get("email") or "") if isinstance(user, dict) else ""


def _is_self(card: dict[str, Any], user: Any) -> bool:
    caller_id = acting_user_id(user)
    if caller_id and card.get("user_id") == caller_id:
        return True
    caller_email = normalize_email(_caller_email(user))
    return bool(caller_email) and normalize_email(card.get("email")) == caller_email


def _subject(card: dict[str, Any]) -> dict[str, str]:
    if card.get("user_id"):
        return {"target_user_id": str(card["user_id"])}
    email = normalize_email(card.get("email"))
    return {"target_email_sha256": hashlib.sha256(email.encode("utf-8")).hexdigest()[:16]} if email else {}


def _main_shape_person(found: dict[str, Any]) -> JSONResponse:
    shaped = DirectoryPerson.model_validate(found).model_dump(
        mode="json",
        exclude={
            **dict.fromkeys(PEOPLE_ONLY_PERSON_FIELDS, True),
            "manager": _CARD_PEOPLE_ONLY,
            "reports": {"__all__": _CARD_PEOPLE_ONLY},
        },
    )
    return JSONResponse(shaped)


def _main_shape_unit(found: dict[str, Any]) -> JSONResponse:
    unit = DirectoryUnit.model_validate(found)
    shaped = unit.model_dump(
        mode="json", exclude={"direct_member_count", "direct_members", "members", *_UNIT_PEOPLE_ONLY}
    )
    shaped["members"] = [card.model_dump(mode="json", exclude=_CARD_PEOPLE_ONLY) for card in unit.direct_members]
    return JSONResponse(shaped)


@router.get("/person", response_model=DirectoryPerson)
def get_directory_person(
    email: str | None = Query(default=None, max_length=320, description="Whose card; your own when left out."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_directory),
) -> dict:
    """Where one person sits in the company, as the imported directory has it: their unit and the units above it, their manager, their title, and the people who report to them. Without `email` it is your own card. Someone with an account but no directory row answers with `in_directory: false` and empty fields; an email nobody has answers 404. Use it to tell whom to escalate to or who is in the same unit; it says nothing about what anyone may access. With the People section on, a card with an account also carries their Job Description and Responsibilities, the agents of theirs you may run (another person's drafts and private agents are not shown, nor counted for anyone but them and an admin with admin rights active, who see `private_agent_count`), how many people confirmed their help in the last 90 days unless they hid it, their backup, whom to escalate to, what else they own and the groups they belong to (`groups`, each with its label and origin; Everyone and service-account groups are never listed, a group in `people.unlisted_groups` only to an admin with admin rights active, who sees it marked `unlisted`, and the Super Admin and protected groups only to a super admin); an agent session gets the card its person gets, and an agent shared with you lists only the agents both you and its owner may run, with no `ask_agent` and nobody's proposed Capabilities; with it off those fields are absent from the answer, not empty. With it on, a member of a group the admin keeps out of the People listing (`people.hidden_groups`) answers 404 to everyone else, agents included, and their own card says `hidden_from_listing: true`; the `reports` list leaves hidden members out, and a hidden member as `manager` is left out (`manager` and `manager_email` are null) on everyone's card but the person's own, so a report's own card still names whom they report to, and an admin with admin rights active sees it too; the helped count is null while Capabilities or `capabilities.help_counts` are off. With the People section on, the card also carries `away`: the absence they are away for today, else the first one that starts within the next 14 days, from the approved absences the directory imports, without any reason or type of leave. With Capabilities on, a card with an account lists their declared, confirmed and stale Capabilities, confirmed first; their own card also lists the proposed ones they may accept or dismiss. With the People section on, Every person (a card, its manager and reports, a search row, a unit member, a reporting-lines node) carries `status`: `active`, `deactivated` (an account that is deactivated: No longer active, no Responsibilities) or `not_reported` (the directory sync provider stopped reporting them and no import or admin edit supplies them), the latter with `not_reported_by` (the provider's name) and `not_reported_since`; nobody is hidden or deleted for it. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    wanted = (email or "").strip() or _caller_email(user)
    found = resolve.person(wanted)
    if found is None:
        raise _person_not_found()
    people_on = people_enabled()
    if people_on:
        hidden = hidden_people()
        if is_hidden(found, hidden):
            if not _is_self(found, user):
                raise _person_not_found()
            found["hidden_from_listing"] = True
        found["away"] = away_by_email([found["email"]]).get(normalize_email(found["email"]))
        found["reports"] = [r for r in found.get("reports") or [] if not is_hidden(r, hidden)]
        manager = found.get("manager")
        if manager and is_hidden(manager, hidden) and not _is_self(found, user):
            if not (isinstance(user, dict) and sees_private_agents(user)):
                found["manager"] = None
                found["manager_email"] = None
        if isinstance(user, (dict, AgentPrincipal)):
            viewer = people_viewer(user)
            found = enrich(
                found,
                viewer.caller,
                admin=sees_private_agents(user),
                visible_agents=viewer.visible_agents,
                subject=user,
            )
        else:
            found["colleagues"] = colleagues_of(found, hidden)
            found["groups"] = person_groups(found, viewer_of(user))
    log_safe(
        user_id=(user or {}).get("id") if isinstance(user, dict) else None,
        action="directory.person_read",
        resource="directory",
        params=_subject(found),
    )
    return found if people_on else _main_shape_person(found)


@router.get(
    "/people/{person}/photo",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}}, 304: {"description": "The photo has not changed."}},
)
def get_person_photo(
    request: Request,
    person: str = Path(min_length=1, max_length=320, description="The person's email or directory person id."),
    user: Any = Depends(get_current_user),
    _people: None = Depends(require_people),
) -> Response:
    """A person's photo, fetched from the identity provider that reports them (Microsoft Entra ID through Graph `/users/{id}/photo/$value`, which needs `ProfilePhoto.Read.All`; Google Workspace through `thumbnailPhotoUrl`; Okta has no photo) and served through here so a browser never needs the provider. The answer is the image with an `ETag`, cached privately for an hour; send `If-None-Match` to get `304`. Fetched photos are kept in the database for six hours and a provider that has none is not asked again for 24 hours or until the provider reports a different photo, so a page of many people does not call the provider for each one; at most four provider calls run at once per server process, each stopping after 5 seconds and 512 KB, and a photo that cannot be fetched just now answers `404` with `Cache-Control: no-store` and is asked for again after a minute. `{person}` is an email or a directory person id. `404 directory_photo_not_found` when the person has no photo or no provider can give it, and `404 directory_person_not_found` for an unknown person or one the admin keeps out of the People listing (`people.hidden_groups`). While the People section is off it answers `409 people_disabled`, and while Directory sync is off it answers `404 directory_photo_not_found` without calling a provider."""
    from app.auth.directory_sync import photos
    from src.directory.sync import directory_sync_enabled

    repo = directory_repo()
    found = repo.resolve_person(person.strip())
    if found is None:
        raise _person_not_found()
    card = {"email": found["primary_email"], "user_id": found.get("user_id")}
    hidden = hidden_people()
    if is_hidden(card, hidden) and not _is_self(card, user):
        raise _person_not_found()
    try:
        photo = photos.load(found["id"], repo.photo_sources(found["id"])) if directory_sync_enabled() else None
    except photos.Unavailable:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "directory_photo_not_found",
                "message": "The identity provider could not give this photo just now; try again in a minute.",
            },
            headers={"Cache-Control": "no-store"},
        ) from None
    if photo is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "directory_photo_not_found",
                "message": "No identity provider has a photo for this person.",
            },
        )
    headers = {"ETag": f'"{photo.etag}"', "Cache-Control": "private, max-age=3600"}
    wanted = {t.strip().removeprefix("W/").strip('"') for t in request.headers.get("If-None-Match", "").split(",")}
    if photo.etag in wanted:
        return Response(status_code=304, headers=headers)
    return Response(content=photo.content, media_type=photo.content_type, headers=headers)


@router.get("/unit", response_model=DirectoryUnit, response_model_exclude={"members"})
def get_directory_unit(
    name: str = Query(
        min_length=1,
        max_length=4000,
        description="The unit's name as the directory spells it, or its path with ` / ` between the levels.",
    ),
    responsibilities: str = Query(
        default="",
        max_length=200,
        description="With the People section on: only the Responsibilities containing every one of these words, searched across all of them; `responsibility_count` then counts the matches.",
    ),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_directory),
) -> dict:
    """One unit of the company: its place in the tree, the units directly below it, how many people sit in it or below it (`member_count`, the count the Units tree shows), how many have it as their own unit (`direct_member_count`) and those people (`direct_members`; the people of the sub-units are not listed). The directory records no lead for a unit of people; with the People section on the answer derives one (`lead`). `name` is the unit's name, or its path from the top with ` / ` between the levels (`Engineering / Operations`) when the same name exists in more than one branch; a bare name that matches several branches answers `409 directory_unit_ambiguous` with the paths to choose from. A name that itself contains ` / ` is tried as a literal unit name first. A person imported with a unit but no path is counted and listed where the People section's Units tree puts them: under the only branch with that name, else in the deepest unit its branches share, else in no unit. A name no imported row carries answers 404. It describes the organization; it grants nothing. With the People section on, `direct_members`, `direct_member_count`, `member_count` and `sub_units` leave out the members of groups the admin keeps out of the People listing (`people.hidden_groups`). With the People section on, each of `direct_members` carries `status` (`active`, `deactivated` or `not_reported`, with `not_reported_by` and `not_reported_since`) as on a person card; with it off the answer keeps its earlier shape, the people whose own unit it is under `members`, without `direct_member_count` and `direct_members`. With the People section on the answer also carries the unit's home, everyone in the unit or below it: `lead` (derived: the person placed in the unit whose manager is outside it, the one with most reports inside it when several, `person: null` with `candidates` on a tie), `agent_count` and `agents` (ready agents you may see whose unit is this one or below it), `responsibilities` (from the Job Descriptions, the first 100, `responsibility_count` all), `operations` (agent questions addressed to them in the last 7 days and the median answer time), `coverage` (agents without a backup, agents whose owner is deactivated for admins with admin rights active, people whose Responsibilities have no backup, topics only one person holds) and `owned` (artifacts, data apps, Metric Owner metrics, decision and curated domains they own that you may open; `owned_hidden_count` counts the artifacts and data apps you may not). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    from app.api.people import _caller

    people_on = people_enabled()
    found = resolve.unit(name, frozenset(hidden_people()) if people_on else frozenset())
    if found is None and people_on:
        from src.people import unit_home

        found = unit_home.agent_led_unit(name, str(_caller(user).get("id") or ""), admin=sees_private_agents(user))
    if found is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "directory_unit_not_found",
                "message": "No imported person carries a unit with that name.",
            },
        )
    if "ambiguous" in found:
        paths = [" / ".join(path) for path in found["ambiguous"]]
        raise HTTPException(
            status_code=409,
            detail={
                "error": "directory_unit_ambiguous",
                "message": f"Several units have that name; name one by its path: {'; '.join(paths)}.",
                "paths": found["ambiguous"],
            },
        )
    if people_on:
        from src.people import unit_home

        found.update(
            unit_home.build(
                found["unit_path"],
                _caller(user),
                admin=sees_private_agents(user),
                agents_visible=isinstance(user, dict),
                subject=user,
                responsibilities_query=responsibilities,
            )
        )
    log_safe(
        user_id=(user or {}).get("id") if isinstance(user, dict) else None,
        action="directory.unit_read",
        resource="directory",
    )
    return found if people_on else _main_shape_unit(found)
