from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

DOMAIN = "lumen-labs.example"
ALIAS_DOMAIN = "lumenlabs.example"
RECOVERY_DOMAIN = "recovery.lumen-labs.example"
COMPANY = "Lumen Labs"
TENANT_ID = "7c1f4b52-3a9e-4d0b-8c61-5e2f9a0b13d4"
GOOGLE_CUSTOMER_ID = "C03lumen1"
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)
_NAMESPACE = uuid.UUID("5b1c0f0e-7a52-4c53-9b3d-2f6a1d8e4c77")

FIRST_NAMES = [
    "Ada",
    "Boris",
    "Chiara",
    "Dmitri",
    "Elena",
    "Farid",
    "Greta",
    "Hugo",
    "Ines",
    "Jonas",
    "Katya",
    "Leon",
    "Mira",
]
LAST_NAMES = ["Hartwell", "Okafor", "Lindqvist", "Marchetti", "Novak"]

DEPARTMENTS = [
    ("engineering", "Engineering", "VP Engineering", ["Platform", "Applications", "Data"]),
    ("product", "Product", "VP Product", ["Design", "Research"]),
    ("sales", "Sales", "VP Sales", ["EMEA", "Americas"]),
    ("finance", "Finance", "Head of Finance", ["Accounting"]),
    ("people", "People", "Head of People", ["Talent"]),
    ("operations", "Operations", "Head of Operations", ["IT", "Facilities"]),
]
MEMBERS_PER_TEAM = [5, 5, 5, 4, 4, 4, 4, 4, 4, 4, 4]

AGENT_SPECS = [
    ("Ledger Bot", "finance-assistant", "accounting"),
    ("Recruiter Scout", "talent-sourcing", "talent"),
    ("Deploy Pilot", "release-assistant", "platform"),
    ("Pipeline Keeper", "data-quality", "data"),
    ("Deal Desk", "quote-assistant", "emea"),
    ("Research Digest", "research-summaries", "research"),
    ("Helpdesk Ally", "it-support", "it"),
    ("Onboarding Guide", "new-hire-assistant", "people"),
]


@dataclass
class Unit:
    id: str
    name: str
    parent: str | None


@dataclass
class Person:
    key: str
    employee_id: str
    first: str
    last: str
    title: str
    unit: str
    manager: str | None
    email: str
    hire_date: str
    aliases: list[str] = field(default_factory=list)
    status: str = "active"
    mail_override: str | None = None
    updated: datetime = BASE_TIME
    created: datetime = BASE_TIME
    deleted_at: datetime | None = None
    hr_end_date: str | None = None
    leave: bool = False
    wid_gen: int = 0
    hr_only: bool = False
    supervisor_by_employment: bool = False

    @property
    def name(self) -> str:
        return f"{self.first} {self.last}"

    @property
    def local(self) -> str:
        return self.email.split("@", 1)[0]

    @property
    def mail(self) -> str:
        return self.mail_override or self.email

    @property
    def entra_id(self) -> str:
        return str(uuid.uuid5(_NAMESPACE, f"entra:{self.key}"))

    @property
    def okta_id(self) -> str:
        digest = hashlib.sha256(f"okta:{self.key}".encode()).hexdigest()
        return "00u" + digest[:17]

    @property
    def google_id(self) -> str:
        digest = hashlib.sha256(f"google:{self.key}".encode()).hexdigest()
        return "1" + str(int(digest[:16], 16))[:20].zfill(20)

    @property
    def wid(self) -> str:
        return uuid.uuid5(_NAMESPACE, f"wid:{self.key}:{self.wid_gen}").hex

    @property
    def personio_id(self) -> str:
        return str(int(hashlib.sha256(f"personio:{self.key}".encode()).hexdigest()[:8], 16) % 9_000_000 + 1_000_000)

    @property
    def employment_id(self) -> str:
        return "e" + self.personio_id

    @property
    def alias_email(self) -> str:
        return f"{self.local}@{ALIAS_DOMAIN}"

    @property
    def recovery_email(self) -> str:
        return f"{self.local}@{RECOVERY_DOMAIN}"


@dataclass
class Agent:
    key: str
    name: str
    purpose: str
    owner: str
    unit: str


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def parse_time(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _slug(text: str) -> str:
    return text.lower().replace(" ", "-")


class World:
    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._last_tick = BASE_TIME
        self.units: dict[str, Unit] = {}
        self.people: dict[str, Person] = {}
        self.agents: list[Agent] = []
        self.changes: list[tuple[int, str, str]] = []
        self.change_fields: dict[int, frozenset[str] | None] = {}
        self.seq = 0
        self.hr_people: dict[str, Person] = {}
        self.listeners: list[Callable[[Person, str], None]] = []
        self._build()

    def today(self) -> str:
        return self._clock().astimezone(timezone.utc).strftime("%Y-%m-%d")

    def hr_workers(self) -> list[Person]:
        return [*self.people.values(), *self.hr_people.values()]

    def hr_find(self, ref: str) -> Person | None:
        found = self.find(ref)
        if found is not None:
            return found
        for person in self.hr_people.values():
            if ref in (person.key, person.employee_id, person.email, person.personio_id, person.wid):
                return person
        return None

    def hr_terminated(self, person: Person) -> bool:
        if person.status in ("disabled", "soft_deleted", "hard_deleted"):
            return True
        return bool(person.hr_end_date and person.hr_end_date <= self.today())

    def hr_future(self, person: Person) -> bool:
        return person.hire_date > self.today()

    def _tick(self) -> datetime:
        now = self._clock()
        if now <= self._last_tick:
            now = self._last_tick + timedelta(milliseconds=1)
        self._last_tick = now
        return now

    def _add_person(self, first: str, last: str, title: str, unit: str, manager: str | None) -> Person:
        index = len(self.people)
        key = f"lumen-{index + 1:03d}"
        email = f"{first}.{last}@{DOMAIN}".lower()
        person = Person(
            key=key,
            employee_id=f"LL-{index + 1:04d}",
            first=first,
            last=last,
            title=title,
            unit=unit,
            manager=manager,
            email=email,
            hire_date=(datetime(2022, 1, 3) + timedelta(days=index * 11)).strftime("%Y-%m-%d"),
            created=BASE_TIME,
            updated=BASE_TIME,
        )
        self.people[key] = person
        return person

    def _next_name(self) -> tuple[str, str]:
        index = len(self.people)
        return FIRST_NAMES[index % len(FIRST_NAMES)], LAST_NAMES[(index // len(FIRST_NAMES)) % len(LAST_NAMES)]

    def _build(self) -> None:
        self.units["root"] = Unit("root", COMPANY, None)
        first, last = self._next_name()
        ceo = self._add_person(first, last, "Chief Executive Officer", "root", None)
        team_index = 0
        for dept_id, dept_name, head_title, teams in DEPARTMENTS:
            self.units[dept_id] = Unit(dept_id, dept_name, "root")
            first, last = self._next_name()
            head = self._add_person(first, last, head_title, dept_id, ceo.key)
            for team in teams:
                team_id = _slug(team)
                self.units[team_id] = Unit(team_id, team, dept_id)
                first, last = self._next_name()
                lead = self._add_person(first, last, f"{team} Lead", team_id, head.key)
                for member in range(MEMBERS_PER_TEAM[team_index]):
                    first, last = self._next_name()
                    role = "Senior Specialist" if member % 2 == 0 else "Specialist"
                    self._add_person(first, last, f"{role}, {team}", team_id, lead.key)
                team_index += 1
        owners = {person.unit: person for person in self.people.values() if person.title.endswith("Lead")}
        for number, (name, purpose, unit) in enumerate(AGENT_SPECS, start=1):
            owner = owners.get(unit) or ceo
            self.agents.append(Agent(f"agent-{number:02d}", name, purpose, owner.key, unit))

    def unit_path(self, unit_id: str) -> list[Unit]:
        chain: list[Unit] = []
        current: str | None = unit_id
        while current and current != "root":
            unit = self.units[current]
            chain.append(unit)
            current = unit.parent
        return list(reversed(chain))

    def unit_of(self, person: Person) -> Unit:
        return self.units[person.unit]

    def division_of(self, person: Person) -> str:
        path = self.unit_path(person.unit)
        return path[0].name if path else COMPANY

    def org_unit_path(self, person: Person) -> str:
        return "/" + "/".join(unit.name for unit in self.unit_path(person.unit))

    def manager_of(self, person: Person) -> Person | None:
        return self.people.get(person.manager) if person.manager else None

    def find(self, ref: str) -> Person | None:
        if ref in self.people:
            return self.people[ref]
        lowered = ref.lower()
        for person in self.people.values():
            if lowered in (
                person.employee_id.lower(),
                person.email,
                person.entra_id,
                person.okta_id.lower(),
                person.google_id,
            ) or lowered in [alias.lower() for alias in person.aliases]:
                return person
        return None

    def members(self, unit_id: str) -> list[Person]:
        return [p for p in self.people.values() if p.unit == unit_id]

    def touch(self, person: Person, kind: str = "update", fields: tuple[str, ...] | None = None) -> None:
        now = self._tick()
        person.updated = now
        if kind in ("soft", "hard"):
            person.deleted_at = now
        self.seq += 1
        self.changes.append((self.seq, person.key, kind))
        for listener in list(self.listeners):
            listener(person, kind)
        self.change_fields[self.seq] = frozenset(fields) if fields else None

    def set_title(self, person: Person, title: str) -> None:
        person.title = title
        self.touch(person, fields=("title",))

    def disable(self, person: Person) -> None:
        person.status = "disabled"
        self.touch(person, fields=("status",))

    def suspend(self, person: Person) -> None:
        person.status = "suspended"
        self.touch(person, fields=("status",))

    def soft_delete(self, person: Person) -> None:
        person.status = "soft_deleted"
        self.touch(person, "soft")

    def hard_delete(self, person: Person) -> None:
        person.status = "hard_deleted"
        self.touch(person, "hard")

    def change_email(self, person: Person) -> str:
        old = person.email
        person.aliases.append(old)
        person.email = f"{person.first}.{person.last}-ng@{DOMAIN}".lower()
        self.touch(person, fields=("email",))
        return old

    def move_manager(self, person: Person, manager: Person) -> None:
        person.manager = manager.key
        self.touch(person, fields=("manager",))

    def rename_unit(self, unit_id: str, name: str) -> None:
        self.units[unit_id].name = name
        for person in self.members(unit_id):
            self.touch(person, fields=("unit",))

    def duplicate_email(self, person: Person, other: Person) -> None:
        person.mail_override = other.email
        self.touch(person, fields=("mail",))

    def hr_terminate(self, person: Person, date: str | None = None) -> None:
        person.hr_end_date = date or self.today()
        self.touch(person, "hr")

    def set_leave(self, person: Person, on: bool = True) -> None:
        person.leave = on
        self.touch(person, "hr")

    def rehire(self, person: Person) -> None:
        person.status = "active"
        person.hr_end_date = None
        person.deleted_at = None
        person.wid_gen += 1
        person.hire_date = self.today()
        self.touch(person, "hr")

    def add_future_hire(self, days: int = 30, manager: Person | None = None) -> Person:
        index = len(self.people) + len(self.hr_people)
        key = f"lumen-{index + 1:03d}"
        first, last = "Nova", "Ashgrove"
        boss = manager or next(iter(self.people.values()))
        hire = (self._clock() + timedelta(days=days)).strftime("%Y-%m-%d")
        person = Person(
            key=key,
            employee_id=f"LL-{index + 1:04d}",
            first=first,
            last=last,
            title="Specialist, Platform",
            unit="platform",
            manager=boss.key,
            email=f"{first}.{last}@{DOMAIN}".lower(),
            hire_date=hire,
            created=BASE_TIME,
            updated=BASE_TIME,
            hr_only=True,
        )
        self.hr_people[key] = person
        self.touch(person, "create")
        return person

    def start_future_hire(self, person: Person) -> None:
        person.hire_date = self.today()
        self.touch(person, "hr")
