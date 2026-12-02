from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from app.api.people_gate import acting_user_id, require_people, sees_private_agents
from app.api.people_models import (
    PeopleGroupDetail,
    PeopleGroupList,
    JobDescriptionIn,
    DirectoryChanges,
    DirectoryRoute,
    JobDescriptionOut,
    PeopleSearchResponse,
    RoleAddressAnswer,
    ReportingLines,
    UnitTree,
)
from app.auth.access import is_admin_session
from app.auth.agent_management import require_person_credential
from app.auth.dependencies import get_current_user
from app.cursor import decode_offset, offset_envelope
from src.audit_helpers import log_safe
from src.directory.absences import RANGE_DAYS_MAX
from src.people import changes as people_changes
from src.people import groups as people_groups
from src.people import roles as people_roles
from src.people import route as people_route
from src.people import search as people_search
from src.people import tree as people_tree
from src.people.text import split_path
from src.repositories import job_descriptions_repo, users_repo

router = APIRouter(prefix="/api/directory", tags=["directory"])


def _caller(user: Any) -> dict[str, Any]:
    if isinstance(user, dict):
        return user
    acting = acting_user_id(user)
    if not acting:
        return {}
    return users_repo().get_by_id(acting) or {}


def _job_description(user_id: str, row: dict[str, Any] | None) -> dict[str, Any]:
    if row is None:
        return {"user_id": user_id, "text": "", "responsibilities": [], "help_counts_hidden": False, "updated_at": None}
    return {
        "user_id": user_id,
        "text": row.get("text") or "",
        "responsibilities": list(row.get("responsibilities") or []),
        "help_counts_hidden": bool(row.get("help_counts_hidden")),
        "updated_at": row.get("updated_at"),
    }


def _away_range(start: date | None, end: date | None) -> tuple[date, date] | None:
    if start is None and end is None:
        return None
    if start is None or end is None or end < start or (end - start).days > RANGE_DAYS_MAX:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "away_range_invalid",
                "message": f"Give both away_from and away_to, with away_to on or after away_from and at most {RANGE_DAYS_MAX} days later.",
            },
        )
    return start, end


@router.get("/people", response_model=PeopleSearchResponse)
def search_people(
    q: str = Query(default="", max_length=200, description="Words to find in a name, title, unit or Responsibility."),
    view: list[Literal["everyone", "my_unit", "leads", "agents", "operations", "coverage", "away"]] = Query(
        default_factory=lambda: ["everyone"],
        description="Repeat it to keep the rows of several views at once (`leads`, `agents`, `operations`, `coverage`, `away`), each row naming the ones it matches in `matched_views`; `everyone` and `my_unit` do not combine (`422 people_view_not_combinable`). `my_unit` keeps your own unit and below it; `leads` keeps managers; `agents` keeps the agents you may run or own; `operations` keeps people who were asked by agents in the last 7 days, most questions first; `coverage` keeps the people and agents with a gap in who covers them; `away` keeps the people who are away today.",
    ),
    unit: str = Query(default="", max_length=4000, description="A unit path with ` / ` between the levels."),
    include_agents: bool = Query(default=False, description="Also list the agents you may run or own."),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    away_from: date | None = Query(
        default=None, description="With `away_to`, the first day of a range: each person row carries `absences`."
    ),
    away_to: date | None = Query(
        default=None, description="With `away_from`, the last day of the range, at most 366 days after it."
    ),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Find colleagues by name, email, title, unit or Responsibility. Every word of `q` must appear (case and accents do not matter); people whose Responsibility matched come first, with `matched_responsibility` naming the line. Everyone in the imported directory is listed, plus every active account the directory does not know (`in_directory: false`). `view=my_unit` keeps your unit and the units below it and answers `view_unavailable: "not_in_directory"` when the directory does not know you; `view=leads` keeps the people someone reports to; `view=agents` keeps only agents. `view_counts` says how many match in each view. `include_agents=true` adds the agents you may run or own (another person's drafts never), each with the person accountable for it and the agent it sits under; a person's `agent_count` counts only their ready agents you may run; an agent session, which is a restriction of its person, gets no agent rows and `agent_count` 0. Members of the groups named in `people.hidden_groups` are left out. Each person row carries `status` (`active`; `deactivated`: the account is deactivated, shown as No longer active, with no Responsibilities; `not_reported`: the directory sync provider stopped reporting them and no import or admin edit supplies them, with `not_reported_by` and `not_reported_since`); nobody is hidden for it; an agent row has `status` null. Each person row also carries `away`: the absence they are away for today, else the first one that starts within the next 14 days, from the approved absences the directory imports (`view=away` keeps the people away today, and `view_counts.away` counts them). With `away_from` and `away_to` (both, ISO dates, at most 366 days apart) each person row also carries `absences`, their approved absences that overlap that range, overlapping and back-to-back ones joined, and `view=away` and `view_counts.away` then mean away at any time in that range: use it for who is away next week or during a holiday period. A person shows at most 50 absences, earliest first, and `absences_truncated` says when there are more; ask for a shorter range for the rest. One of the two alone, a range that ends before it starts or a longer one answers `422 away_range_invalid`; a value that is not a date gets the usual `422` validation error. It describes the organization and grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    away_range = _away_range(away_from, away_to)
    offset = decode_offset(cursor)
    try:
        found = people_search.search(
            _caller(user),
            q=q,
            views=view,
            unit=split_path(unit) or None,
            include_agents=include_agents,
            agents_visible=isinstance(user, dict),
            admin=sees_private_agents(user),
            limit=limit,
            offset=offset,
            away_range=away_range,
        )
    except people_search.ViewNotCombinable as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "people_view_not_combinable",
                "message": "everyone and my_unit work alone; combine only leads, agents, operations, coverage and away.",
            },
        ) from exc
    rows = found.pop("items")
    found.pop("limit", None)
    found.pop("offset", None)
    return {**offset_envelope(rows, total=found.pop("total"), offset=offset), **found}


@router.get("/units", response_model=UnitTree)
def get_units(
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """The company's units as a tree, from the imported directory: each unit's path, how many people sit in it or below it, and how many ready agents sit in it or below it (an agent sits in its own unit, else its parent agent's, else its owner's). The agent count covers only the ready agents you may run (an admin whose admin rights are active sees all) and names none, so it matches what the search lists. An agent-led unit (`kind: agent_led`, with `unit_id`, its `lead` agent and the `accountable` person, the lead's owner) sits under its lead's unit; `lead` is null when the lead is an agent you may not see (another person's draft or an agent not shared with you), so only its owner, the people it is shared with and admins learn its name; its members are the agents under its lead, so its `member_count` is always 0 and its agents count toward the units above it. Members of the groups named in `people.hidden_groups` are not counted. It grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    caller = _caller(user)
    return people_search.unit_tree(str(caller.get("id") or ""), admin=sees_private_agents(user))


@router.get("/route", response_model=DirectoryRoute)
def get_route(
    topic: str = Query(
        min_length=1, max_length=200, description="What you need handled, in a few words: an area, a task, a question."
    ),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Who handles something: the Responsibilities of people and agents are matched against `topic` the way the People search ranks them. `answers_for` is the best matching active person with `why` (the Responsibility line) and `source` (their own Job Description and when it was saved); `can_do_now` is a ready agent you may run whose Responsibility matched, else a ready agent of that person you may run, with the person accountable for it; `backup` is the backup of that agent, else the person's backup from their agents, with `after_hours`, the working hours without an answer after which a question to the owner goes to the backup (`people.handover_after_hours`, default 4); `escalation` is up to three active people up the manager line, members of `people.hidden_groups` left out; `sources` says where each fact comes from. When no Responsibility matched, `answers_for` is null and `near` lists people whose title or unit matched, so the answer can say it does not know. It describes the organization and grants nothing; an agent session sees the agents its person may run only through the person's own sign-in, so `can_do_now` is null for it. While the People section is switched off it answers `409 people_disabled`."""
    return people_route.route(topic.strip(), _caller(user), agents_visible=isinstance(user, dict))


_ROLE_STATUS = {"role_unknown": 400, "role_unresolved": 404, "role_ambiguous": 409}


@router.get("/resolve", response_model=RoleAddressAnswer)
def get_resolve(
    address: str = Query(
        min_length=1,
        max_length=300,
        description="`lead:<unit path>` (levels joined with ` / ` or `/`), `manager:<email>` or `responsible:<topic>`.",
    ),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Who holds a role right now. `lead:<unit path>` is the person placed exactly in that unit who reports to someone outside it (with several, the one with the most reports inside it); `manager:<email>` is that person's manager in the directory; `responsible:<topic>` is whom `GET /api/directory/route` says answers for the topic. The answer carries `person`, `why` and `since`: when the directory row that makes them hold the role was last written (for `lead` their own row, for `manager` the report's row, for `responsible` their Job Description), which is the best the data allows and not a hire or promotion date. Refusals: `400 role_unknown` (not an address), `404 role_unresolved` (nobody active holds it; members of `people.hidden_groups` are never returned), `409 role_ambiguous` (`candidates` names the people who tie). While the People section is switched off it answers `409 people_disabled`."""
    try:
        return people_roles.resolve(address, _caller(user))
    except people_roles.RoleRefused as refusal:
        detail: dict[str, Any] = {"error": refusal.code, "message": refusal.message}
        if refusal.candidates:
            detail["candidates"] = refusal.candidates
        raise HTTPException(status_code=_ROLE_STATUS[refusal.code], detail=detail) from refusal


@router.get("/changes", response_model=DirectoryChanges)
def get_changes(
    since: datetime | None = Query(
        default=None, description="Only changes at or after this time; the last 7 days when left out."
    ),
    limit: int = Query(default=100, ge=1, le=500),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """What changed in the directory since a time, newest first: who `joined`, `left`, `moved` unit, changed `manager` or `title`, with the `before` and `after` values and the `source` that caused it. It answers `limit` entries at a time with `has_more` and `next_cursor`; pass `next_cursor` back as `cursor` with the same `since` to read the older ones (entries stamped at the same moment page independently). An admin whose admin rights are active also sees `agent_orphaned` rows: agents whose owner was deactivated in the period (`after` names the agent), and `group_joined` and `group_left` rows: an account entered or left a unit group because of a directory change (`after` or `before` names the group, `source` the directory source that caused it). Members of `people.hidden_groups` are left out, and a hidden member named as a manager (`before`, `after` of a `manager` entry, `manager_email` of a `joined` one) is null. Names follow the account first, then the directory. A change is logged where the directory's effective values change, so it starts when this log was introduced. While the People section is switched off it answers `409 people_disabled`."""
    start = since or datetime.now(UTC) - timedelta(days=7)
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    rows, next_cursor = people_changes.changes(start, limit, admin=is_admin_session(user), cursor=cursor)
    return {"since": start, "data": rows, "has_more": next_cursor is not None, "next_cursor": next_cursor}


def _group_not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "error": "people_group_not_found",
            "message": "No group with that id is shown in People. List the groups you can see with GET /api/directory/groups or agnes directory groups.",
        },
    )


@router.get("/groups", response_model=PeopleGroupList)
def list_people_groups(
    q: str = Query("", max_length=200, description="Words to find in a group's label, Group Key or description."),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """List the groups the People section shows, by label, each with its origin, description and `member_count`. Everyone signed in may read it. Never shown: the Everyone group, service-account groups, and the Super Admin and other protected groups to anyone but a super admin. Groups named in `people.unlisted_groups` are shown only to an admin with admin rights active, with `unlisted: true`. Members of `people.hidden_groups` and deactivated accounts are left out of the counts. It describes the organization and grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    offset = decode_offset(cursor)
    rows, total = people_groups.list_groups(people_groups.viewer_of(user), q=q, limit=limit, offset=offset)
    return offset_envelope(rows, total=total, offset=offset)


@router.get("/groups/{group_id}", response_model=PeopleGroupDetail)
def get_people_group(
    group_id: str = Path(min_length=1, max_length=200),
    q: str = Query("", max_length=200, description="Words to find in a member's name, email, title or unit path."),
    limit: int = Query(
        people_groups.MEMBERS_PAGE,
        ge=1,
        le=people_groups.MEMBERS_MAX,
        description="Members per page: 100 when left out, up to 2,000 in one call.",
    ),
    cursor: str | None = Query(default=None, description="`members.next_cursor` of the previous page."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Read one group and a page of its members, sorted by name, each with title, unit, `status` and `has_photo`: 100 members per page unless `limit` asks for up to 2,000, so one call can return a group of up to 2,000 people whole. Everyone signed in may read it. Members of `people.hidden_groups` and deactivated accounts are left out of the members and of `member_count`. A group in `people.unlisted_groups` answers only to an admin with admin rights active (`unlisted: true`); an unlisted group for anyone else, a group that is never shown (Everyone, service accounts, protected groups for non-super-admins) and an unknown id all answer `404 people_group_not_found`, so a hidden group cannot be probed. It describes the organization and grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    offset = decode_offset(cursor)
    try:
        row, members, total = people_groups.group_page(
            group_id, people_groups.viewer_of(user), q=q, limit=limit, offset=offset
        )
    except people_groups.PeopleGroupNotFound as exc:
        raise _group_not_found() from exc
    return {**row, "members": offset_envelope(members, total=total, offset=offset)}


_LENS_GROUPS_MAX = 8


@router.get("/reporting-lines", response_model=ReportingLines)
def get_reporting_lines(
    root: str = Query(
        default="",
        max_length=400,
        description="Start from this person (email or `person:<email>`) or agent (`agent:<id>`); the top of the company when empty.",
    ),
    depth: int = Query(
        default=1,
        ge=0,
        le=people_tree.DEPTH_MAX,
        description="How many levels below the start to include; 0 is the start alone.",
    ),
    focus: str = Query(
        default="",
        max_length=400,
        description="Also include the chain from the start down to this person or agent, their peers and their direct reports.",
    ),
    include_agents: bool = Query(default=False, description="Also place the agents you may run or own."),
    roots_offset: int = Query(
        default=0,
        ge=0,
        description="Without `root`, skip this many nodes at the top of the company; each answer holds at most 50 of them.",
    ),
    highlight: list[
        Literal["my_unit", "leads", "agents", "needs_fixing", "operations", "coverage", "access_group", "away"]
    ] = Query(
        default_factory=list,
        description="Mark the nodes of one or more views and count them under every node; repeat it to light up several at once, and a node matching any of them is marked once, with `highlight_lenses` naming the ones it matches (`my_unit` does not combine with others): `my_unit` (people in your unit and below, as the people search counts them), `leads` (people someone reports to), `agents` (the agents you may see; places agents), `needs_fixing` (admins with admin rights active: directory problems an admin can fix), `operations` (people agents asked in the last 7 days; each node carries `operations_count`), `coverage` (agents without a backup, people whose Responsibilities have no backup or who are the only holder of a topic; each node carries `coverage_reason`; places the agents you may see), `access_group` (the people in the group named by `access_group`), `away` (people who are away today, from the approved absences the directory imports).",
    ),
    unit: str = Query(
        default="",
        max_length=4000,
        description="A unit path with ` / ` between the levels: narrows `highlight` to that unit and below, or, without `highlight`, marks that unit's nodes.",
    ),
    access_group: list[str] = Query(
        default_factory=list,
        description="With `highlight=access_group`, the id of the group to light up; repeat it for up to 8 groups, which light up together. Find ids with `GET /api/directory/groups`.",
    ),
    reveal: bool = Query(
        default=False,
        description="Also include the path from the start to each match, 200 matches at a time in tree order.",
    ),
    reveal_offset: int = Query(default=0, ge=0, description="With `reveal`, skip this many matches."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Reporting Lines as one tree, served a branch at a time. Each node is a person or an agent with a stable `id`, its display name, title, unit, `parent_id`, how many direct reports it has (`children_count`), how many people and agents sit below it at any depth (`descendants_count`) and whether this answer includes all of its direct reports (`children_included`). The tree holds the people in the directory; someone with an account but no directory row is not a node and is counted in `outside_directory_count`. Without `root` the answer starts at the top of the company: everyone without a manager, with a manager the directory does not list, or in a manager loop (their own manager included), each with `root_reason`; nobody in the directory is lost and nothing loops. The top comes 50 at a time, largest branch first, with `roots_total`; ask for the next ones with `roots_offset`. An empty directory answers `directory_empty: true` and no nodes. `viewer_outside_directory` says the caller is not in the tree; a `focus` on the caller is then ignored instead of answering 404. `depth` levels below the start are included. `focus` adds the chain from the start down to that person, their peers and their direct reports, so one call opens "where do I sit". Expand a branch with `root` set to its node and `depth=1`. `include_agents=true` places the agents you may run or own under the agent they sit under, else under the person accountable for them, with the same naming rules as search; an agent session gets no agent nodes. Members of the groups named in `people.hidden_groups` are left out. Each person node carries `status`, `not_reported_by` and `not_reported_since` as in search (`active`, `deactivated`, `not_reported`) and `has_photo`, true when a photo can exist for them, so the page asks for a photo only for those; an agent node has `status` null and `has_photo` false. A person node also carries `away`, as in search: the absence they are away for today, else the first one that starts within the next 14 days. `highlight` marks one view's nodes (`highlight_match`), counts them under every node (`highlight_below`, whether or not the branch is open) and in the tree (`highlight_total`); repeated, it lights up several views at once, a node matching any of them is marked and counted once and `highlight_lenses` names the ones it matches, and `my_unit` with another answers `422 reporting_lines_highlight_not_combinable`; `unit` narrows it to a unit and below, or alone marks that unit's nodes; `access_group` lights up the members of one group, or of up to 8 groups together when repeated (`access_group` is the id; members of `people.hidden_groups` and deactivated accounts are left out; a person in several groups counts once) and answers `422 reporting_lines_access_group_required` without an id, `422 reporting_lines_access_group_too_many` above 8 groups, `422 reporting_lines_access_group_without_lens` with an id but no `access_group` among the highlights, and the `404 people_group_not_found` of the group page for a group you may not see; `needs_fixing` adds `fix_reason` and is refused with `403 reporting_lines_highlight_forbidden` without admin rights active, `agents` from an agent session answers `409 reporting_lines_agents_unavailable` and `my_unit` for someone the directory does not place answers `409 reporting_lines_view_unavailable`; `reveal=true` also opens the path to each match, 200 at a time (`highlight_revealed`, `reveal_offset`). An unknown `root` or `focus` answers `404 reporting_lines_node_not_found`; a `focus` outside `root` answers `422 reporting_lines_focus_outside_root`. It describes the organization and grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    group_ids = list(dict.fromkeys(g.strip() for g in access_group if g.strip()))
    if len(group_ids) > _LENS_GROUPS_MAX or any(len(g) > 200 for g in group_ids):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "reporting_lines_access_group_too_many",
                "message": f"Light up at most {_LENS_GROUPS_MAX} groups at once, each id up to 200 characters.",
            },
        )
    if "access_group" in highlight and not group_ids:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "reporting_lines_access_group_required",
                "message": "Pick the group to light up: pass its id as access_group; find it with GET /api/directory/groups.",
            },
        )
    if group_ids and "access_group" not in highlight:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "reporting_lines_access_group_without_lens",
                "message": "access_group only works with highlight=access_group; add it or leave access_group out.",
            },
        )
    group_members = None
    if group_ids:
        viewer = people_groups.viewer_of(user)
        try:
            group_members = frozenset().union(*(people_groups.group_member_emails(g, viewer) for g in group_ids))
        except people_groups.PeopleGroupNotFound as exc:
            raise _group_not_found() from exc
    try:
        return people_tree.reporting_lines(
            _caller(user),
            root=root.strip() or None,
            depth=depth,
            focus=focus.strip() or None,
            include_agents=include_agents,
            agents_visible=isinstance(user, dict),
            admin=sees_private_agents(user),
            roots_offset=roots_offset,
            highlights=highlight,
            unit=split_path(unit) or None,
            reveal=reveal,
            reveal_offset=reveal_offset,
            fixer=is_admin_session(user),
            group_members=group_members,
        )
    except people_tree.HighlightRefused as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message}) from exc
    except people_tree.TreeNodeNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "reporting_lines_node_not_found",
                "message": f"Nobody in the reporting lines matches {exc.param} {exc.value!r}; find them with a directory search.",
                "param": exc.param,
                "value": exc.value,
            },
        ) from exc
    except people_tree.FocusOutsideRoot as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "reporting_lines_focus_outside_root",
                "message": "The focus is not under that root; leave out root to open their line from the top.",
            },
        ) from exc


@router.get("/me/job-description", response_model=JobDescriptionOut)
def get_my_job_description(
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Your own Job Description: the Markdown text, your Responsibilities and whether your help counts are hidden from your card. Empty when you have not written one. While the People section is switched off it answers `409 people_disabled`."""
    user_id = str(_caller(user).get("id") or "")
    return _job_description(user_id, job_descriptions_repo().get(user_id))


@router.put("/me/job-description", response_model=JobDescriptionOut)
def put_my_job_description(
    body: JobDescriptionIn,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_people),
) -> dict:
    """Replace your own Job Description: Markdown text (up to 20,000 characters), up to 20 Responsibilities (a line of up to 120 characters, an optional note and cadence) and `help_counts_hidden` to keep how many people you helped off your card. Everyone signed in reads it on your card and finds you by its Responsibilities. Only a person can write it, in the web UI, with their own token or through their own connector; an agent run answers 403. While the People section is switched off it answers `409 people_disabled`."""
    user_id = str(user.get("id") or "")
    responsibilities = [r.model_dump(exclude_none=True) for r in body.responsibilities]
    row = job_descriptions_repo().upsert(
        user_id, text=body.text, responsibilities=responsibilities, help_counts_hidden=body.help_counts_hidden
    )
    log_safe(
        user_id=user_id,
        action="directory.job_description_update",
        resource=f"user:{user_id}",
        params={"chars": len(body.text), "responsibilities": len(responsibilities)},
    )
    return _job_description(user_id, row)
