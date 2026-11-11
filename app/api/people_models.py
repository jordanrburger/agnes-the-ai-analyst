from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator


class PersonRefOut(BaseModel):
    email: str
    user_id: str | None = None
    name: str | None = None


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


class AlsoOwnsItem(BaseModel):
    kind: Literal["metric", "decision_domain", "curated_domain"]
    id: str
    name: str
    href: str | None = None


class AgentAccountability(BaseModel):
    owner: PersonRefOut
    backup: PersonRefOut | None = None
    parent: AgentRefOut | None = None
    unit_path: list[str] | None = None
    unit_source: Literal["agent", "parent", "owner"] | None = None
    escalation: list[EscalationStepOut] = Field(default_factory=list)
    children: list[AgentRefOut] = Field(default_factory=list)
    trust: str | None = None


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
    title: str | None = None
    unit: str | None = None
    unit_path: list[str] | None = None
    manager: PersonRefOut | None = None
    accountable: PersonRefOut | None = None
    under: AgentRefOut | None = None
    responsibilities: list[Responsibility] = Field(default_factory=list)
    matched_responsibility: int | None = Field(
        default=None, description="The index of the Responsibility the query matched, when one did."
    )
    agent_count: int = 0
    agent: PeopleAgentFacts | None = None


class PeopleSearchResponse(BaseModel):
    items: list[PeopleSearchRow]
    total: int
    limit: int
    offset: int
    directory_empty: bool = Field(description="No directory source has been imported yet.")
    view_unavailable: Literal["not_in_directory"] | None = None


class UnitNode(BaseModel):
    name: str
    unit_path: list[str]
    member_count: int = Field(description="Everyone in this unit or below it.")
    agent_count: int = Field(description="Ready agents whose unit is this one or one below it.")
    children: list[UnitNode] = Field(default_factory=list)


class UnitTree(BaseModel):
    units: list[UnitNode]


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
