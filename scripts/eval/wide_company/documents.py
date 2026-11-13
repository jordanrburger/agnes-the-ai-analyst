from __future__ import annotations

import random
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from scripts.eval.corpus_helpers.vocab import slugify
from scripts.eval.wide_company.world import EVERYONE, FISCAL_YEARS, TEAMS, Fact, World, date_in

TARGET_DOCUMENTS = 5000
DOC_LENGTH_RANGE = (1300, 2400)
DRAFT_CONTRACTS = 120
DRAFT_PRICE_LIST_SHARE = 0.1
TRIAL_MENTION_SHARE = 0.15
MONEY_RELATIONS = frozenset({"price", "yearly_cost", "budget", "sales", "incident_cost"})
DATE_RELATIONS = frozenset({"started", "closed", "incident_date"})
NOTE_RELATIONS = (
    "uses",
    "price",
    "tier",
    "employees",
    "country",
    "supplies",
    "yearly_cost",
    "budget",
    "status",
    "lead",
    "team",
    "certification",
    "sales",
    "region",
    "incident_cost",
)
NOTE_AUDIENCES = ((EVERYONE, 60), ("Finance", 15), ("Ops", 15), ("Support", 5), ("Sales", 5))
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
FILLER = (
    "The {team} team walked through the open actions and agreed to revisit the labelling wording next quarter.",
    "Nothing in this section changes the standard routing for {subject}, and the usual reviewers stay in place.",
    "Colleagues asked that the shared folder be tidied before the next season's handover begins in earnest.",
    "A short follow-up with {team} will confirm who keeps the sign-off sheet once the summer rota starts.",
    "The group noted that travel for site visits should be booked early, since the autumn fairs fill up quickly.",
    "Feedback from the shop floor was broadly positive, though staff asked for clearer care instructions on tags.",
    "It was agreed that photographs for the catalogue will be retaken in natural light wherever that is practical.",
    "The {team} team will circulate the template again so that everyone records comments in the same place.",
    "Any questions about {subject} should go through the regular channel rather than by private message.",
    "The packaging working group is still comparing carton sizes and will report back when the samples arrive.",
    "People raised the usual concern about meeting length, and the chair promised a tighter agenda next time.",
    "A reminder went out that safety briefings are compulsory for anyone visiting the distribution centre.",
    "The notes from the previous session were accepted without changes and filed with the other records.",
    "Translation of the customer leaflets remains on track, with the remaining languages due after the holidays.",
    "The {team} team thanked the warehouse crew for covering the extra shifts during the stock count.",
    "Further detail on {subject} sits with the owning team, who can share background on request.",
    "Attendees agreed the training calendar should move online so that regional staff can see it without asking.",
    "The display fixtures for the spring windows were discussed, and a mock-up will be shared in due course.",
    "Nobody objected to moving the weekly check-in, so the invitation will be updated by the end of the day.",
    "The sustainability newsletter needs one more story, and volunteers were asked to speak to {team} directly.",
    "Customer service mentioned a rise in questions about returns labels, which the web team will look into.",
    "The office move does not affect this work, although some shared printers will be unavailable for a while.",
    "The review of supplier onboarding forms continues, with a simpler version expected some time next season.",
    "Everyone was encouraged to read the updated style guide before drafting any new material about {subject}.",
    "Two people will shadow the {team} team next month so that the handover notes stay useful to newcomers.",
    "A question about archive retention was parked until the records owner is back from leave.",
    "The team reviewed how samples are logged and agreed that the paper sheet can finally be retired.",
    "The conference stand needs refreshing, and a small group will gather ideas over the coming weeks.",
    "Some colleagues suggested pairing new starters with a mentor, and {team} will test that on a small scale.",
    "The meeting closed with thanks to those who prepared the materials on {subject} at short notice.",
)


@dataclass
class Rendered:
    id: str
    title: str
    doc_type: str
    audience: str
    date: str
    status: str
    text: str
    states: dict[str, str] = field(default_factory=dict)

    def index_row(self, base: str) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "doc_type": self.doc_type,
            "audience": self.audience,
            "date": self.date,
            "status": self.status,
            "path": f"{base}/{self.id}.md",
        }


def _trim(value: int, divisor: int) -> str:
    return format((Decimal(value) / divisor).normalize(), "f")


def money_forms(value: int) -> list[str]:
    plain = f"{value:,}"
    forms = [f"${plain}", f"USD {plain}", f"{plain} USD", f"${value}"]
    if value >= 10_000 and value % 100 == 0:
        forms.append(f"${_trim(value, 1000)}k")
    if value >= 1_000_000 and value % 1000 == 0:
        forms += [f"${_trim(value, 1_000_000)}M", f"{_trim(value, 1_000_000)} million USD"]
    return forms


def date_forms(value: str) -> list[str]:
    day = date.fromisoformat(value)
    month = MONTHS[day.month - 1]
    return [value, f"{day.day} {month} {day.year}", f"{month} {day.day}, {day.year}"]


def period_forms(year: str) -> list[str]:
    return [f"FY{year}", f"FY{year[2:]}", f"fiscal {year}"]


def value_forms(fact: Fact) -> list[str]:
    if fact.relation in MONEY_RELATIONS:
        return money_forms(int(fact.value))
    if fact.relation in DATE_RELATIONS:
        return date_forms(str(fact.value))
    if fact.relation == "employees":
        return [f"{int(fact.value):,}", str(fact.value)]
    return [str(fact.value)]


def term_pattern(terms: list[str]) -> re.Pattern[str]:
    ordered = sorted(set(terms), key=len, reverse=True)
    alternatives = "|".join(re.escape(t) for t in ordered)
    return re.compile(rf"(?<![\w.,$])(?:{alternatives})(?!\w|[.,]\d)", re.IGNORECASE)


def entity_terms(world: World, entity_id: str) -> list[str]:
    entity = world.entities[entity_id]
    return [*entity.aliases, *entity.former]


class Renderer:
    def __init__(self, world: World) -> None:
        self.world = world
        self.rng = random.Random(f"wide-documents:{world.seed}")
        self.documents: list[Rendered] = []
        self.ids: set[str] = set()
        self.by_relation: dict[str, list[Fact]] = defaultdict(list)
        self.by_subject: dict[tuple[str, str], list[Fact]] = defaultdict(list)
        for fact in world.facts.values():
            self.by_relation[fact.relation].append(fact)
            self.by_subject[(fact.relation, fact.subject)].append(fact)

    def alias(self, entity_id: str, when: str) -> str:
        entity = self.world.entities[entity_id]
        if entity.renamed_on and when < entity.renamed_on and entity.former:
            return entity.former[0]
        if entity.type == "product" and self.rng.random() > 0.2:
            return entity.name
        return self.rng.choice(entity.aliases)

    def value(self, fact: Fact) -> str:
        return self.rng.choice(value_forms(fact))

    def period(self, year: str) -> str:
        return self.rng.choice(period_forms(year))

    def _filler(self, subject: str, target: int, used: int) -> list[str]:
        paragraphs: list[str] = []
        while used < target:
            sentences = self.rng.sample(FILLER, self.rng.randint(2, 4))
            team = self.rng.choice(TEAMS)
            paragraph = " ".join(s.format(team=team, subject=subject) for s in sentences)
            paragraphs.append(paragraph)
            used += len(paragraph) + 2
        return paragraphs

    def emit(
        self,
        title: str,
        doc_type: str,
        audience: str,
        when: str,
        blocks: list[str],
        states: dict[str, str],
        *,
        subject: str,
        status: str = "final",
    ) -> Rendered:
        slug = slugify(title)
        doc_id = slug
        suffix = 1
        while doc_id in self.ids:
            suffix += 1
            doc_id = f"{slug}-{suffix}"
        self.ids.add(doc_id)
        banner = "Status: DRAFT, not approved. Figures below are provisional." if status == "draft" else "Status: Final"
        head = f"# {title}\n\nDate: {when}\nOwner: {self.rng.choice(TEAMS)}\n{banner}"
        used = len(head) + sum(len(b) + 2 for b in blocks)
        filler = self._filler(subject, self.rng.randint(*DOC_LENGTH_RANGE), used)
        mixed = list(blocks)
        for paragraph in filler:
            mixed.insert(self.rng.randint(0, len(mixed)), paragraph)
        document = Rendered(
            id=doc_id,
            title=title,
            doc_type=doc_type,
            audience=audience,
            date=when,
            status=status,
            text="\n\n".join([head, *mixed]) + "\n",
            states=states,
        )
        self.documents.append(document)
        return document

    def statement(self, fact: Fact, when: str) -> tuple[str, str]:
        subject = self.alias(fact.subject, when)
        relation = fact.relation
        rng = self.rng
        if fact.object:
            target = self.alias(fact.object, when)
            line = {
                "uses": rng.choice((f"The {subject} uses {target}.", f"{target} is a material in the {subject}.")),
                "supplies": rng.choice((f"{subject} supplies {target} to us.", f"{target} is bought from {subject}.")),
                "lead": f"{target} leads {subject}.",
                "member": f"{target} works on {subject}.",
                "evaluated_material": f"{subject} evaluated {target}.",
                "evaluated_supplier": f"{subject} evaluated {target} as a supplier.",
                "incident_product": f"Incident {subject} concerns the {target}.",
            }[relation]
            return line, target
        value = self.value(fact)
        period = self.period(fact.period) if fact.period else ""
        if relation == "yearly_cost":
            material = self.alias(str(fact.qualifier), when)
            line = rng.choice(
                (
                    f"For {period}, {subject} charges {value} a year for {material}.",
                    f"The yearly cost of {material} from {subject} in {period} is {value}.",
                )
            )
        else:
            line = {
                "category": f"The {subject} belongs to the {value} category.",
                "price": rng.choice(
                    (f"The {subject} lists at {value} in {period}.", f"{period} list price of the {subject}: {value}.")
                ),
                "country": f"{subject} is based in {value}.",
                "employees": rng.choice(
                    (f"{subject} employs {value} people.", f"Headcount at {subject} stands at {value}.")
                ),
                "tier": f"{subject} is rated {value} as of {fact.valid_from}.",
                "started": f"{subject} started on {value}.",
                "budget": rng.choice((f"The budget for {subject} is {value}.", f"{subject} has a budget of {value}.")),
                "status": f"{subject} is {value}.",
                "closed": f"{subject} closed on {value}.",
                "reason": f"{subject} ended because {value}.",
                "team": f"{subject} is in the {value} team.",
                "certification": f"{subject} holds the {value} certification.",
                "region": f"{subject} is in the {value} region.",
                "sales": rng.choice(
                    (f"{subject} sold {value} in {period}.", f"{period} sales at {subject} were {value}.")
                ),
                "rating": f"{subject} was rated {value} out of 5 in {period}.",
                "incident_date": f"Incident {subject} was logged on {value}.",
                "incident_cost": f"Incident {subject} cost {value}.",
                "incident_defect": f"Incident {subject} was caused by {value}.",
            }[relation]
        return line, value

    def _facts_block(self, facts: list[Fact], when: str, states: dict[str, str]) -> list[str]:
        blocks = []
        for fact in facts:
            line, surface = self.statement(fact, when)
            states[fact.id] = surface
            blocks.append(line)
        return blocks

    def _supplier_documents(self) -> None:
        for entity in self.world.of_type("supplier"):
            tiers = sorted(self.by_subject[("tier", entity.id)], key=lambda f: f.valid_from or "")
            when = str(tiers[0].valid_from)
            facts = [*self.by_subject[("country", entity.id)], *self.by_subject[("employees", entity.id)], tiers[0]]
            states: dict[str, str] = {}
            blocks = self._facts_block(facts, when, states)
            label = entity.former[0] if entity.former else entity.name
            self.emit(f"Supplier profile: {label}", "supplier_profile", EVERYONE, when, blocks, states, subject=label)
            for later in tiers[1:]:
                review = str(later.valid_from)
                states = {}
                blocks = self._facts_block([later], review, states)
                self.emit(
                    f"Supplier review {review[:7]}: {entity.name}",
                    "supplier_review",
                    EVERYONE,
                    review,
                    blocks,
                    states,
                    subject=entity.name,
                )
            if entity.renamed_on and entity.former:
                line = f"{entity.former[0]} now trades as {entity.name}, effective {entity.renamed_on}."
                self.emit(
                    f"Supplier name change: {entity.name}",
                    "supplier_notice",
                    EVERYONE,
                    entity.renamed_on,
                    [line],
                    {},
                    subject=entity.name,
                )

    def _spec_sheets(self) -> None:
        materials = self.world.of_type("material")
        for entity in self.world.of_type("product"):
            uses = self.by_subject[("uses", entity.id)]
            category = self.by_subject[("category", entity.id)][0]
            when = str(category.valid_from)
            states = {category.id: str(category.value)}
            sku = entity.aliases[1]
            blocks = [
                f"The {entity.name} (SKU {sku}) belongs to the {category.value} category.",
                "\n".join(
                    ["| Product | Material |", "|---|---|"]
                    + [f"| {entity.name} | {self._table_material(f, when, states)} |" for f in uses]
                ),
            ]
            if len(entity.aliases) > 2:
                blocks.append(f"Internally the team calls it the {entity.aliases[2]}.")
            if self.rng.random() < TRIAL_MENTION_SHARE:
                used = {f.object for f in uses}
                trial = self.rng.choice([m for m in materials if m.id not in used])
                blocks.append(f"{trial.name} was trialled for the {entity.name} and not adopted.")
            self.emit(f"Spec sheet: {entity.name}", "spec_sheet", EVERYONE, when, blocks, states, subject=entity.name)

    def _table_material(self, fact: Fact, when: str, states: dict[str, str]) -> str:
        surface = self.alias(str(fact.object), when)
        states[fact.id] = surface
        return surface

    def _price_lists(self) -> None:
        by_category: dict[str, list[str]] = defaultdict(list)
        for fact in self.by_relation["category"]:
            by_category[str(fact.value)].append(fact.subject)
        for category, products in sorted(by_category.items()):
            for year in FISCAL_YEARS:
                when = f"{int(year) - 1}-12-{self.rng.randint(1, 28):02d}"
                period = self.period(year)
                states: dict[str, str] = {}
                rows = ["| Product | List price |", "|---|---|"]
                draft = ["| Product | List price |", "|---|---|"]
                for product in sorted(products):
                    fact = next(f for f in self.by_subject[("price", product)] if f.period == year)
                    surface = self.value(fact)
                    states[fact.id] = surface
                    rows.append(f"| {self.alias(product, when)} | {surface} |")
                    draft.append(f"| {self.world.name(product)} | ${int(fact.value) + self.rng.randrange(5, 60, 5)} |")
                title = f"{period} price list: {category}"
                self.emit(title, "price_list", EVERYONE, when, ["\n".join(rows)], states, subject=category)
                if self.rng.random() < DRAFT_PRICE_LIST_SHARE:
                    self.emit(
                        f"{title} (draft)",
                        "price_list",
                        EVERYONE,
                        when,
                        ["\n".join(draft)],
                        {},
                        subject=category,
                        status="draft",
                    )

    def _contracts(self) -> None:
        contracts = sorted(self.by_relation["supplies"], key=lambda f: f.id)
        drafts = set(self.rng.sample(range(len(contracts)), DRAFT_CONTRACTS))
        for number, fact in enumerate(contracts):
            material = str(fact.object)
            when = str(fact.valid_from)
            supplier = self.world.name(fact.subject)
            material_name = self.world.name(material)
            costs = [f for f in self.by_subject[("yearly_cost", fact.subject)] if f.qualifier == material]
            first = {}
            for cost in sorted(costs, key=lambda f: f.valid_from or "", reverse=True):
                first[cost.period] = cost
            states: dict[str, str] = {fact.id: material_name}
            rows = ["| Supplier | Material | Year | Yearly cost |", "|---|---|---|---|"]
            draft = list(rows)
            for period in FISCAL_YEARS:
                cost = first[period]
                surface = self.value(cost)
                states[cost.id] = surface
                rows.append(
                    f"| {self.alias(fact.subject, when)} | {material_name} | {self.period(period)} | {surface} |"
                )
                wrong = int(cost.value) + self.rng.randrange(5_000, 120_000, 500)
                draft.append(f"| {supplier} | {material_name} | {self.period(period)} | ${wrong:,} |")
            opening = f"This contract records that {self.alias(fact.subject, when)} supplies {material_name} to us."
            title = f"Supply contract: {supplier} for {material_name}"
            self.emit(title, "contract", "Finance", when, [opening, "\n".join(rows)], states, subject=supplier)
            if number in drafts:
                self.emit(
                    f"{title} (draft)",
                    "contract",
                    "Finance",
                    when,
                    ["\n".join(draft)],
                    {},
                    subject=supplier,
                    status="draft",
                )
            ordered = sorted(costs, key=lambda f: f.valid_from or "")
            for later in ordered:
                earlier = [
                    c for c in ordered if c.period == later.period and (c.valid_from or "") < (later.valid_from or "")
                ]
                if not earlier:
                    continue
                review = str(later.valid_from)
                surface = self.value(later)
                states = {later.id: surface}
                line = (
                    f"Amendment: for {self.period(str(later.period))}, the yearly cost of {material_name} from "
                    f"{self.alias(fact.subject, review)} is {surface}, replacing the earlier figure of "
                    f"{self.value(earlier[-1])}."
                )
                self.emit(
                    f"Contract amendment {review[:7]}: {supplier} for {material_name}",
                    "contract_amendment",
                    "Finance",
                    review,
                    [line],
                    states,
                    subject=supplier,
                )

    def _store_reviews(self) -> None:
        for entity in self.world.of_type("store"):
            region = self.by_subject[("region", entity.id)][0]
            for year in FISCAL_YEARS:
                when = f"{int(year) + 1}-02-{self.rng.randint(1, 28):02d}"
                facts = [
                    region,
                    *[f for f in self.by_subject[("sales", entity.id)] if f.period == year],
                    *[f for f in self.by_subject[("rating", entity.id)] if f.period == year],
                ]
                states: dict[str, str] = {}
                blocks = self._facts_block(facts, when, states)
                self.emit(
                    f"Store review {self.period(year)}: {entity.name}",
                    "store_review",
                    "Ops",
                    when,
                    blocks,
                    states,
                    subject=entity.name,
                )

    def _project_briefs(self) -> None:
        relations = (
            "started",
            "budget",
            "status",
            "closed",
            "reason",
            "lead",
            "member",
            "evaluated_material",
            "evaluated_supplier",
        )
        for entity in self.world.of_type("project"):
            facts = [f for r in relations for f in self.by_subject[(r, entity.id)]]
            started = str(self.by_subject[("started", entity.id)][0].value)
            closed = self.by_subject[("closed", entity.id)]
            when = str(closed[0].value) if closed else started
            states: dict[str, str] = {}
            blocks = self._facts_block(facts, when, states)
            self.emit(
                f"Project brief: {entity.name}",
                "project_brief",
                facts[0].audience,
                when,
                blocks,
                states,
                subject=entity.name,
            )

    def _staff_profiles(self) -> None:
        for entity in self.world.of_type("staff"):
            facts = [*self.by_subject[("team", entity.id)], *self.by_subject[("certification", entity.id)]]
            when = str(facts[0].valid_from)
            states: dict[str, str] = {}
            blocks = self._facts_block(facts, when, states)
            self.emit(
                f"Staff profile: {entity.name}", "staff_profile", EVERYONE, when, blocks, states, subject=entity.name
            )

    def _incident_reports(self) -> None:
        relations = ("incident_product", "incident_date", "incident_cost", "incident_defect")
        for entity in self.world.of_type("incident"):
            facts = [f for r in relations for f in self.by_subject[(r, entity.id)]]
            when = str(self.by_subject[("incident_date", entity.id)][0].value)
            states: dict[str, str] = {}
            blocks = self._facts_block(facts, when, states)
            self.emit(
                f"Incident report {entity.name}",
                "incident_report",
                "Support",
                when,
                blocks,
                states,
                subject=entity.name,
            )

    def _meeting_notes(self, count: int) -> None:
        audiences = [a for a, _ in NOTE_AUDIENCES]
        weights = [w for _, w in NOTE_AUDIENCES]
        pools: dict[str, list[Fact]] = defaultdict(list)
        for relation in NOTE_RELATIONS:
            for fact in sorted(self.by_relation[relation], key=lambda f: f.id):
                pools[fact.audience].append(fact)
        for number in range(count):
            audience = self.rng.choices(audiences, weights=weights)[0]
            pool = pools[audience] or pools[EVERYONE]
            facts = self.rng.sample(pool, self.rng.randint(3, 6))
            floor = max(str(f.valid_from or "2021-01-15") for f in facts)
            when = max(floor, date_in(self.rng, 2022, 2025))
            states: dict[str, str] = {}
            blocks = self._facts_block(facts, when, states)
            title = f"Meeting notes {when} no. {number + 1}"
            self.emit(title, "meeting_notes", audience, when, blocks, states, subject="this topic")

    def render(self) -> list[Rendered]:
        self._supplier_documents()
        self._spec_sheets()
        self._price_lists()
        self._contracts()
        self._store_reviews()
        self._project_briefs()
        self._staff_profiles()
        self._incident_reports()
        remaining = TARGET_DOCUMENTS - len(self.documents)
        if remaining < 0:
            raise ValueError(f"{len(self.documents)} documents before the notes, over the target {TARGET_DOCUMENTS}")
        self._meeting_notes(remaining)
        return sorted(self.documents, key=lambda d: d.id)


def render_documents(world: World) -> list[Rendered]:
    return Renderer(world).render()
