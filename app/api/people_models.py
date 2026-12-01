from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator


PersonStatus = Literal["active", "deactivated", "not_reported"]
STATUS_DESCRIPTION = "`active`; `deactivated` (the person has an account and it is deactivated: shown as No longer active, with no Responsibilities or Capabilities); `not_reported` (their directory sync provider stopped reporting them and no import or admin edit supplies them: Not reported by ‹provider› since ‹date›). Nobody is hidden or deleted for either."
NOT_REPORTED_BY_DESCRIPTION = "With `status: not_reported`, the display name of the identity provider that stopped reporting them (Okta, Microsoft Entra ID or Google Workspace)."
NOT_REPORTED_SINCE_DESCRIPTION = "With `status: not_reported`, when the provider stopped reporting them."
AWAY_DESCRIPTION = "The absence the person is away for today, else the first one that starts within the next 14 days, from the approved absences the directory imports; overlapping and back-to-back absences are joined. Null when there is none. Never carries a reason or a type of leave."


class AwayOut(BaseModel):
    start_date: date = Field(description="The first day away.")
    end_date: date = Field(
        description="The last day away; the person is back the day after, or that afternoon with `end_half_day`."
    )
    start_half_day: bool = Field(default=False, description="The absence starts at midday on `start_date`.")
    end_half_day: bool = Field(default=False, description="The absence ends at midday on `end_date`.")
    today: bool = Field(description="The person is away today; false for an absence that is still to come.")


class AbsenceOut(BaseModel):
    start_date: date = Field(description="The first day away.")
    end_date: date = Field(description="The last day away.")
    start_half_day: bool = Field(default=False, description="The absence starts at midday on `start_date`.")
    end_half_day: bool = Field(default=False, description="The absence ends at midday on `end_date`.")


class PersonRefOut(BaseModel):
    email: str
    user_id: str | None = None
    name: str | None = None


class PersonColleagueOut(PersonRefOut):
    title: str | None = None


class AgentRefOut(BaseModel):
    id: str
    name: str


class EscalationStepOut(BaseModel):
    role: Literal["owner", "backup", "manager"]
    person: PersonRefOut


class Responsibility(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    cadence: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None

    @field_validator("note", "cadence")
    @classmethod
    def _empty_is_none(cls, value: str | None) -> str | None:
        return value or None


class AgentResponsibility(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    proposed_by_agent: bool = Field(
        description="The agent proposed it; the card reads `proposed by the agent, approved by ‹owner›`."
    )
    approved_by: PersonRefOut | None = None
    approved_at: datetime | None = None


GroupOrigin = Literal["google", "okta", "microsoft", "keboola", "agnes", "directory"]


class PersonGroupOut(BaseModel):
    id: str
    label: str
    origin: GroupOrigin = Field(
        description="Where the group comes from: `google` (Google Workspace), `okta`, `microsoft` (Microsoft Entra ID), `keboola`, `directory` (a unit group that follows a unit of the directory) or `agnes`."
    )
    unlisted: bool = Field(
        default=False,
        description="Set only for an admin with admin rights active: the group is in `people.unlisted_groups`.",
    )
    unit_path: list[str] | None = Field(
        default=None, description="For a unit group, the unit it follows as a path from the top; otherwise null."
    )
    include_below: bool | None = Field(
        default=None, description="For a unit group, whether units below that unit count; otherwise null."
    )


class PeopleGroupRow(PersonGroupOut):
    name: str = Field(description="The Group Key.")
    description: str | None = None
    member_count: int = Field(
        description="Active people in the group, without members of `people.hidden_groups` and deactivated accounts."
    )


class PeopleGroupList(BaseModel):
    data: list[PeopleGroupRow]
    has_more: bool
    next_cursor: str | None = None
    total: int


class PeopleGroupMember(BaseModel):
    email: str
    user_id: str | None = None
    name: str | None = None
    in_directory: bool
    title: str | None = None
    unit: str | None = None
    unit_path: list[str] | None = None
    status: PersonStatus = Field(description=STATUS_DESCRIPTION)
    not_reported_by: str | None = Field(default=None, description=NOT_REPORTED_BY_DESCRIPTION)
    not_reported_since: datetime | None = Field(default=None, description=NOT_REPORTED_SINCE_DESCRIPTION)
    has_photo: bool


class PeopleGroupMembers(BaseModel):
    data: list[PeopleGroupMember]
    has_more: bool
    next_cursor: str | None = None
    total: int


class PeopleGroupDetail(PeopleGroupRow):
    members: PeopleGroupMembers


class AlsoOwnsItem(BaseModel):
    kind: Literal["metric", "decision_domain", "curated_domain"]
    id: str
    name: str
    href: str | None = None


class UnitLead(BaseModel):
    person: PersonRefOut | None = Field(
        default=None, description="The unit's lead, or null when several people tie (see `candidates`)."
    )
    why: str
    candidates: list[PersonRefOut] = Field(default_factory=list)


class UnitLeadAgent(BaseModel):
    id: str
    name: str


class UnitAgent(BaseModel):
    id: str
    name: str
    role: str | None = None
    owner: PersonRefOut | None = None


class UnitResponsibility(BaseModel):
    person: PersonRefOut
    text: str
    note: str | None = None
    cadence: str | None = None


class UnitOperations(BaseModel):
    questions: int = Field(description="Agent questions addressed to the unit's people in the last 7 days.")
    people_asked: int
    median_answer_seconds: float | None = Field(
        default=None, description="Median time from asking to answer for the answered ones; null when none were."
    )


class UnitCoverageGap(BaseModel):
    reason: Literal["agent_no_backup", "owner_deactivated", "no_backup", "only_holder"]
    detail: str | None = None
    person: PersonRefOut | None = None
    agent: AgentRefOut | None = None


class UnitOwnedItem(BaseModel):
    kind: Literal["artifact", "data_app", "metric", "decision_domain", "curated_domain"]
    id: str
    name: str
    href: str | None = None


class AgentAccountability(BaseModel):
    owner: PersonRefOut
    backup: PersonRefOut | None = None
    parent: AgentRefOut | None = None
    unit_path: list[str] | None = None
    unit_source: Literal["agent", "parent", "owner", "agent_led"] | None = None
    escalation: list[EscalationStepOut] = Field(default_factory=list)
    children: list[AgentRefOut] = Field(default_factory=list)
    trust: str | None = None
    leads_unit: AgentLedUnitRef | None = Field(default=None, description="The Agent-led Unit this agent leads.")


class PeopleAgentFacts(BaseModel):
    description: str | None = None
    role: str | None = None
    status: Literal["draft", "ready"]
    trust: str | None = None
    needs: Literal["you", "owner"] | None = None


class PeopleSearchRow(BaseModel):
    kind: Literal["person", "agent"]
    key: str = Field(description="A person's normalized email, or an agent's id.")
    name: str | None = None
    email: str | None = None
    user_id: str | None = None
    in_directory: bool
    status: PersonStatus | None = Field(default=None, description=STATUS_DESCRIPTION + " Null on an agent row.")
    not_reported_by: str | None = Field(default=None, description=NOT_REPORTED_BY_DESCRIPTION)
    not_reported_since: datetime | None = Field(default=None, description=NOT_REPORTED_SINCE_DESCRIPTION)
    title: str | None = None
    unit: str | None = None
    unit_path: list[str] | None = None
    manager: PersonRefOut | None = None
    accountable: PersonRefOut | None = None
    under: AgentRefOut | None = None
    responsibilities: list[AgentResponsibility | Responsibility] = Field(
        default_factory=list,
        description="A person's Job Description Responsibilities, or an agent's Responsibilities with who proposed and who approved each.",
    )
    matched_responsibility: int | None = Field(
        default=None, description="The index of the Responsibility the query matched, when one did."
    )
    agent_count: int = 0
    agent: PeopleAgentFacts | None = None
    capabilities: list[CapabilityOut] = Field(
        default_factory=list,
        description="Their confirmed, declared and stale Capabilities you may see, confirmed first, at most five.",
    )
    matched_capability: int | None = Field(
        default=None, description="The index into capabilities of the one the query matched, when one did."
    )
    operations_count: int | None = Field(
        default=None,
        description="With `view=operations`, how many agent questions were addressed to them in the last 7 days.",
    )
    matched_views: list[Literal["leads", "agents", "operations", "coverage", "away"]] = Field(
        default_factory=list,
        description="The views asked for in `view` that this row matches, in a fixed order; empty with `everyone` or `my_unit`.",
    )
    coverage_reason: Literal["agent_no_backup", "owner_deactivated", "no_backup", "only_holder"] | None = Field(
        default=None, description="With `view=coverage`, the gap; see `coverage_reason` of the reporting lines."
    )
    coverage_detail: str | None = Field(
        default=None, description="With `coverage_reason=only_holder`, the Capability only they hold."
    )
    away: AwayOut | None = Field(default=None, description=AWAY_DESCRIPTION + " Null on an agent row.")
    absences: list[AbsenceOut] | None = Field(
        default=None,
        description="With `away_from` and `away_to`, the person's approved absences that overlap that range, overlapping and back-to-back ones joined, earliest first and at most 50; an empty list when they have none. Null without a range and on an agent row.",
    )
    absences_truncated: bool | None = Field(
        default=None,
        description="With `away_from` and `away_to`, true when the person has more than 50 absences in that range and `absences` shows the first 50; ask for a shorter range for the rest. Null without a range.",
    )


class PeopleViewCounts(BaseModel):
    everyone: int
    my_unit: int | None = None
    leads: int
    agents: int
    operations: int | None = None
    coverage: int | None = Field(
        default=None, description="Only counted while `view=coverage`; null in every other view."
    )
    away: int = Field(
        default=0,
        description="People who are away today; with `away_from` and `away_to`, people away at any time in that range.",
    )


class PeopleSearchResponse(BaseModel):
    data: list[PeopleSearchRow]
    views: list[str] = Field(
        default_factory=list,
        description="The views this answer applied, in a fixed order; with several, a row is kept when it matches any of them.",
    )
    has_more: bool
    next_cursor: str | None = None
    total: int
    directory_empty: bool = Field(description="No directory source has been imported yet.")
    view_unavailable: Literal["not_in_directory"] | None = None
    view_counts: PeopleViewCounts | None = Field(
        default=None,
        description="How many match the search in each view: people for `everyone`, `my_unit` (null when the directory does not know you) and `leads`, agents you may run or own for `agents`.",
    )


class UnitNode(BaseModel):
    name: str
    unit_path: list[str]
    member_count: int = Field(description="Everyone in this unit or below it.")
    agent_count: int = Field(
        description="Ready agents you may run whose unit is this one or one below it; an admin with admin rights active counts all."
    )
    children: list[UnitNode] = Field(default_factory=list)
    kind: Literal["people", "agent_led"] = Field(
        default="people", description="An Agent-led Unit's members are the agents under its lead agent."
    )
    unit_id: str | None = Field(default=None, description="The Agent-led Unit's id; null for a people unit.")
    lead: AgentRefOut | None = Field(
        default=None,
        description="An Agent-led Unit's lead agent; null on a unit of people, which has no lead, and on an Agent-led Unit whose lead is an agent you may not see.",
    )
    accountable: PersonRefOut | None = Field(
        default=None,
        description="The person who answers for an Agent-led Unit: its lead agent's owner; null on a unit of people.",
    )


class UnitTree(BaseModel):
    units: list[UnitNode]


class ReportingLinesAgent(BaseModel):
    status: Literal["draft", "ready"]
    needs: Literal["you", "owner"] | None = None
    accountable: PersonRefOut | None = Field(default=None, description="The person who answers for the agent.")
    leads_unit: AgentLedUnitRef | None = Field(default=None, description="The Agent-led Unit this agent leads.")


class ReportingLinesNode(BaseModel):
    id: str = Field(
        description="`person:<email>` or `agent:<id>`; stable across calls, and accepted as `root` or `focus`."
    )
    kind: Literal["person", "agent"]
    name: str | None = Field(
        default=None,
        description="The person's name: their account's, else the directory's; null when neither has one, so show the email. An agent's name.",
    )
    email: str | None = None
    user_id: str | None = None
    status: PersonStatus | None = Field(default=None, description=STATUS_DESCRIPTION + " Null on an agent node.")
    not_reported_by: str | None = Field(default=None, description=NOT_REPORTED_BY_DESCRIPTION)
    not_reported_since: datetime | None = Field(default=None, description=NOT_REPORTED_SINCE_DESCRIPTION)
    has_photo: bool = Field(
        default=False,
        description="Whether a photo can exist for this person: directory sync is on, an identity provider that holds photos (Microsoft Entra ID or Google Workspace) reports them, and no check in the last 24 hours found none. False on an agent node and on anyone only an import or an admin edit knows, so ask for `/api/directory/people/{person}/photo` only when it is true.",
    )
    title: str | None = Field(default=None, description="A person's title; an agent's role.")
    unit: str | None = None
    unit_path: list[str] | None = None
    parent_id: str | None = Field(
        default=None, description="Whom this node reports to (a person) or sits under (an agent); null at the top."
    )
    root_reason: Literal["no_manager", "manager_not_listed", "manager_cycle", "accountable_not_listed"] | None = Field(
        default=None,
        description="Why a node is at the top: no manager, a manager the directory does not list, a manager loop (a person who is their own manager included), or an agent whose accountable person is not in the directory. Null below the top.",
    )
    level: int = Field(description="How far below the top of the company it sits; 0 at the top.")
    children_count: int = Field(description="Its direct reports, and agents under it when agents are included.")
    descendants_count: int = Field(description="Everyone below it, at any depth.")
    children_included: bool = Field(description="Whether all of its direct reports are in this answer.")
    reports_count: int | None = Field(
        default=None,
        description="On a person node, how many people report to them directly; agents are not reports. Null on an agent node.",
    )
    agent_count: int | None = Field(
        default=None,
        description="On a person node with `include_agents=true`, how many ready agents they are accountable for that you may see, at any depth and under any agent, counted like the agents on their card (all of their own agents on your own node). Null without `include_agents` and on an agent node.",
    )
    agent: ReportingLinesAgent | None = None
    highlight_match: bool = Field(
        default=False, description="With `highlight` or `unit`, this node matches; false without either."
    )
    highlight_below: int = Field(
        default=0,
        description="With `highlight` or `unit`, how many matching nodes sit below this one at any depth, whether or not this answer includes them; 0 without either.",
    )
    highlight_lenses: list[
        Literal["my_unit", "leads", "agents", "operations", "coverage", "access_group", "away", "needs_fixing"]
    ] = Field(
        default_factory=list,
        description="The highlights asked for in `highlight` that this node matches, in a fixed order; empty when it matches none.",
    )
    fix_reason: (
        Literal[
            "manager_not_listed",
            "manager_cycle",
            "deactivated",
            "not_reported",
            "no_manager",
            "accountable_not_listed",
        ]
        | None
    ) = Field(
        default=None,
        description="With `highlight=needs_fixing`, why this node needs fixing: a manager the directory does not list (not one left out by `people.hidden_groups`), a manager loop, a deactivated account, a person the directory sync provider stopped reporting, a person alone at the top with no manager and nobody under them, or an agent whose accountable person is not in the directory. Null otherwise.",
    )
    operations_count: int | None = Field(
        default=None,
        description="With `highlight=operations`, how many agent questions were addressed to this person in the last 7 days. Null otherwise.",
    )
    coverage_reason: Literal["agent_no_backup", "owner_deactivated", "no_backup", "only_holder"] | None = Field(
        default=None,
        description="With `highlight=coverage`, the gap: an agent without a backup (`agent_no_backup`) or whose owner is deactivated (`owner_deactivated`, admins with admin rights active), a person whose Responsibilities have no backup (`no_backup`), or the only person holding a topic (`only_holder`). Null otherwise.",
    )
    coverage_detail: str | None = Field(
        default=None, description="With `coverage_reason=only_holder`, the Capability only this person holds."
    )
    away: AwayOut | None = Field(default=None, description=AWAY_DESCRIPTION + " Null on an agent node.")


class ReportingLines(BaseModel):
    highlights: list[str] = Field(
        default_factory=list,
        description="The highlights this answer applied, in a fixed order; empty without `highlight`.",
    )
    nodes: list[ReportingLinesNode] = Field(
        description="The nodes of this answer, each after its parent, siblings in name order."
    )
    root_ids: list[str] = Field(
        description="The topmost nodes of this answer: from the top, a page of the top of the company, largest branch first, then by name, plus the top of the `focus` chain."
    )
    roots_total: int = Field(
        description="How many nodes sit at the top of the whole tree; page through them with `roots_offset`."
    )
    focus_id: str | None = None
    total: int = Field(description="Everyone in the whole tree, agents included when asked for.")
    outside_directory_count: int = Field(
        description="People you may see who have an account but no row in the directory; they are not in the tree."
    )
    directory_empty: bool = Field(description="The directory has no rows, so the tree has no nodes.")
    viewer_outside_directory: bool = Field(
        default=False,
        description="You are not in the tree; a `focus` on yourself is then dropped and the answer starts at the top.",
    )
    highlight_total: int = Field(
        default=0,
        description="With `highlight` or `unit`, how many nodes match in the whole tree you may see, or under `root` when given.",
    )
    highlight_revealed: int = Field(
        default=0,
        description="With `reveal=true`, how many matches this answer opened the path to (at most 200; ask for the next ones with `reveal_offset`).",
    )


class PersonAgent(BaseModel):
    id: str
    name: str
    description: str | None = None
    role: str | None = None
    status: Literal["draft", "ready"]
    trust: str | None = None
    under: str | None = Field(default=None, description="The id of the agent this one sits under.")
    unit_path: list[str] | None = None
    shared_group_count: int = 0
    mine: bool = False
    needs: Literal["you", "owner"] | None = None


class JobDescriptionIn(BaseModel):
    text: str = Field(default="", max_length=20000, description="Markdown.")
    responsibilities: list[Responsibility] = Field(default_factory=list, max_length=20)
    help_counts_hidden: bool = False


class JobDescriptionOut(BaseModel):
    user_id: str
    text: str = ""
    responsibilities: list[Responsibility] = Field(default_factory=list)
    help_counts_hidden: bool = False
    updated_at: datetime | None = None


class AgentLedUnitRef(BaseModel):
    id: str
    name: str
    unit_path: list[str] = Field(description="The units from the top of the company down to this one.")
    agent_count: int = Field(description="Ready agents under the lead agent, at any depth.")


CapabilityState = Literal["proposed", "declared", "confirmed", "stale", "retired", "dismissed"]


class CapabilityTopic(BaseModel):
    id: str
    name: str | None = None


class CapabilityHolder(BaseModel):
    kind: Literal["person", "agent"]
    person: PersonRefOut | None = None
    agent: AgentRefOut | None = None
    accountable: PersonRefOut = Field(description="The person themself, or the agent's owner.")


class CapabilityOut(BaseModel):
    id: str
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    state: CapabilityState
    holder: CapabilityHolder
    topic: CapabilityTopic | None = Field(
        default=None, description="The Conversation Topic it was proposed from; only its holder sees it."
    )
    confirmations: int = Field(
        default=0, description="Distinct people who confirmed work behind it in the last 180 days."
    )
    kinds: list[str] = Field(
        default_factory=list, description="The evidence kinds behind the confirmations; only its holder sees them."
    )
    last_evidence_at: datetime | None = None
    holder_agreed_at: datetime | None = Field(
        default=None,
        description="When the holder declared or accepted it. This is the holder's own word, not a confirmation; `confirmations` counts the people who received the work.",
    )
    mine: bool = Field(default=False, description="You hold it, or you own the agent that does.")


class CapabilityIn(BaseModel):
    name: str
    description: str | None = None
    topic_id: str | None = None
    agent_id: str | None = Field(default=None, description="Declare it for one of your agents instead of yourself.")


class CapabilityUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    topic_id: str | None = None
    accept: bool = Field(default=False, description="Accept a proposed Capability as your own.")


class CapabilityList(BaseModel):
    data: list[CapabilityOut]
    has_more: bool
    next_cursor: str | None = None
    total: int


class CapabilityEvidenceAsk(BaseModel):
    evidence_key: str
    kind: str
    holder: CapabilityHolder
    occurred_at: datetime
    summary: str = Field(description="What happened, built from the kind and the holder, never from its content.")
    href: str | None = Field(default=None, description="The work itself, when you may open it.")
    state: Literal["open", "confirmed", "declined"]
    choices: list[CapabilityOut] = Field(
        default_factory=list, description="The holder's declared, confirmed and stale Capabilities."
    )
    suggested_capability_id: str | None = None


class CapabilityEvidenceDecision(BaseModel):
    capability_id: str | None = None


class RouteSource(BaseModel):
    by: Literal["self"] = Field(description="Who wrote the line: the person themselves, in their Job Description.")
    updated_at: datetime | None = Field(default=None, description="When their Job Description was last saved.")


class RouteAnswersFor(BaseModel):
    person: PersonRefOut
    title: str | None = None
    why: str = Field(description="The Responsibility that matched, as `Responsibility: <line>`.")
    source: RouteSource


class RouteCanDoNow(BaseModel):
    agent: AgentRefOut = Field(description="A ready agent you may run.")
    accountable: PersonRefOut = Field(description="The person accountable for that agent.")


class RouteBackup(BaseModel):
    person: PersonRefOut
    after_hours: int = Field(description="Working hours without an answer before a question goes to this person.")


class RouteNear(BaseModel):
    person: PersonRefOut
    title: str | None = None
    unit: str | None = None


class DirectoryRoute(BaseModel):
    topic: str
    answers_for: RouteAnswersFor | None = Field(
        default=None, description="Who answers for the topic; null when no Responsibility matched."
    )
    can_do_now: RouteCanDoNow | None = Field(
        default=None, description="An agent you may run that can take it now; null when none fits."
    )
    backup: RouteBackup | None = None
    escalation: list[PersonRefOut] = Field(
        default_factory=list, description="Up to three active people up the manager line, hidden people left out."
    )
    sources: dict[str, str] = Field(
        default_factory=dict, description="Where each fact comes from, by the key it answers."
    )
    near: list[RouteNear] = Field(
        default_factory=list,
        description="With no matching Responsibility: people whose title or unit matched, so the answer can say it does not know.",
    )


class RoleAddressAnswer(BaseModel):
    address: str
    kind: Literal["lead", "manager", "responsible"]
    person: PersonRefOut
    since: datetime | None = Field(
        default=None,
        description="When the directory row that makes them hold the role was last written (lead: their own row; manager: the report's row; responsible: their Job Description).",
    )
    why: str


class DirectoryChangeOut(BaseModel):
    email: str
    name: str | None = None
    kind: Literal["joined", "left", "moved", "manager", "title", "agent_orphaned", "group_joined", "group_left"]
    before: Any | None = None
    after: Any | None = None
    source: str | None = None
    at: datetime


class DirectoryChanges(BaseModel):
    since: datetime
    data: list[DirectoryChangeOut]
    has_more: bool
    next_cursor: str | None = None


UnitNode.model_rebuild()
AgentAccountability.model_rebuild()
PeopleSearchRow.model_rebuild()
ReportingLinesAgent.model_rebuild()
