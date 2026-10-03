# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "reportlab>=4.2",
#     "python-docx>=1.1",
#     "python-pptx>=1.0",
#     "openpyxl>=3.1",
#     "pillow>=10.1",
#     "pyarrow>=15",
#     "matplotlib>=3.8",
#     "numpy>=1.26",
#     "pypdf>=5",
#     "pyyaml>=6",
# ]
# ///
from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import re
import shutil
import struct
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from email.message import EmailMessage
from email.policy import default as email_default_policy
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont

CORPUS_DIR = Path(__file__).resolve().parent
DOCS_DIR = CORPUS_DIR / "documents"
TAB_DIR = CORPUS_DIR / "tabular"
MANIFEST = CORPUS_DIR / "manifest.yaml"
OWN_SECTIONS = ("documents", "tabular")
SEED = 20260930
FIXED_DT = datetime(2026, 10, 1, 8, 0, 0, tzinfo=UTC)
FIXED_NAIVE = FIXED_DT.replace(tzinfo=None)
ZIP_DT = (2026, 10, 1, 8, 0, 0)
MAX_FILE_BYTES = 1024 * 1024
MAX_QUESTIONS = 3
MAX_TOTAL_BYTES = 15 * 1024 * 1024
FONT_DIR = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
FONT_REGULAR = FONT_DIR / "DejaVuSans.ttf"
FONT_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"
FONT_MONO = FONT_DIR / "DejaVuSansMono.ttf"

REGIONS = ["North", "South", "East", "West", "Central", "Online"]
REGION_REVENUE = {
    "North": 3_960_000,
    "South": 2_840_000,
    "East": 2_510_000,
    "West": 3_120_000,
    "Central": 2_270_000,
    "Online": 3_720_000,
}
REGION_GROWTH = {"North": "8.4", "South": "5.1", "East": "11.2", "West": "9.7", "Central": "3.8", "Online": "27.9"}
PRODUCT_REVENUE = {"Kestrel Forecast": 9_870_000, "Kestrel Pulse": 5_410_000, "Kestrel Ingest": 3_140_000}
MONTH_REVENUE = {"July": 5_860_000, "August": 5_940_000, "September": 6_620_000}


class Tokens:
    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)
        self._used: set[int] = set()

    def new(self, prefix: str) -> str:
        while True:
            number = self._rng.randint(1000, 9999)
            if number not in self._used:
                self._used.add(number)
                return f"{prefix}-{number}"


TOKENS = Tokens(SEED)


@dataclass
class Fact:
    template: str
    question: str
    expect: str
    where: str = "body"
    prefix: str = "KESTREL"
    token: str = ""

    def __post_init__(self) -> None:
        self.token = TOKENS.new(self.prefix)

    @property
    def text(self) -> str:
        return self.template.format(t=self.token)


def cs_fact(template: str, question: str, expect: str, where: str = "body") -> Fact:
    return Fact(template, question, expect, where, prefix="POSTOLKA")


EN_OPENERS = [
    "During the review,",
    "In practice,",
    "As a rule,",
    "For the next cycle,",
    "Since the migration,",
    "Where possible,",
    "In most weeks,",
    "Before each release,",
    "After the last incident,",
    "By default,",
    "When in doubt,",
    "For new starters,",
    "Across all regions,",
    "Historically,",
    "Going forward,",
    "At the end of each sprint,",
    "Once a quarter,",
    "Without exception,",
]
EN_SUBJECTS = [
    "the platform team",
    "the data engineering group",
    "the account team",
    "the support rota",
    "the finance office",
    "the product trio",
    "the on-call engineer",
    "the analytics guild",
    "the security working group",
    "the Prague engineering hub",
    "the Lisbon sales office",
    "the release captain",
    "the customer success lead",
    "the people team",
]
EN_VERBS = [
    "reviews",
    "documents",
    "tracks",
    "prioritises",
    "validates",
    "owns",
    "publishes",
    "reconciles",
    "monitors",
    "escalates",
    "signs off on",
    "archives",
    "tests",
    "measures",
    "revisits",
    "summarises",
]
EN_OBJECTS = {
    "ops": [
        "the ingest backlog",
        "failed Hopper jobs",
        "the alert thresholds in Beacon",
        "the Ledger snapshots",
        "the certificate inventory",
        "the runbook index",
        "queue latency on the ingest workers",
        "the capacity report",
        "the paging schedule",
        "the change calendar",
        "the dead-letter queue",
        "the rollback plan",
    ],
    "data": [
        "the data dictionary",
        "schema changes in Ledger",
        "column descriptions in Atlas",
        "the freshness checks",
        "the lineage graph",
        "late-arriving events",
        "the deduplication rules",
        "the partitioning scheme",
        "the quality scorecard",
        "type changes in upstream feeds",
    ],
    "sales": [
        "the pipeline forecast",
        "renewal risks",
        "the pilot success criteria",
        "open commercial questions",
        "the stakeholder map",
        "the mutual action plan",
        "discount requests",
        "reference calls",
        "expansion opportunities",
        "the executive summary for the customer",
    ],
    "people": [
        "the onboarding checklist",
        "the travel policy",
        "learning budgets",
        "the office handbook",
        "team rituals",
        "the feedback cycle",
        "role descriptions",
        "hiring plans",
        "the mentoring pairs",
        "wellbeing guidance",
    ],
    "finance": [
        "the revenue bridge",
        "the cost baseline",
        "billing exceptions",
        "the cash forecast",
        "accrued commissions",
        "cloud spend by team",
        "vendor contracts",
        "the budget variance",
        "deferred revenue",
        "the quarterly close checklist",
    ],
    "product": [
        "the roadmap",
        "customer feedback themes",
        "the beta cohort",
        "usage analytics",
        "the design review notes",
        "the launch checklist",
        "open research questions",
        "the pricing experiments",
        "accessibility findings",
        "the deprecation schedule",
    ],
    "security": [
        "access reviews",
        "the asset register",
        "vendor risk assessments",
        "security awareness training",
        "the incident log",
        "encryption settings",
        "privileged roles",
        "the data processing register",
        "audit evidence",
        "retention exceptions",
    ],
}
EN_PURPOSES = [
    "so that nobody is surprised at quarter end",
    "before the customer notices anything",
    "to keep the handover clean",
    "and records the outcome in the tracker",
    "with a short written summary",
    "so the next shift can pick it up",
    "to keep costs predictable",
    "in line with the data retention policy",
    "and shares the result in the weekly digest",
    "without touching production data",
    "and links the evidence in the ticket",
    "so that decisions stay traceable",
    "with the relevant owner in copy",
    "and flags anything unusual early",
]
EN_STANDALONE = {
    "ops": [
        "Every alert should point to a runbook section that explains the first safe action.",
        "A change that cannot be rolled back needs a written plan and a second reviewer.",
        "Quiet hours are respected unless a customer-facing service is degraded.",
        "The handover note lists open incidents, pending changes and anything that looked odd.",
        "Dashboards are useful only when someone is accountable for reading them.",
        "Automation is preferred over manual steps, but the manual steps stay documented.",
    ],
    "data": [
        "A column without a description is treated as a defect, not as a nice-to-have.",
        "Upstream teams are told about breaking changes before they ship, not after.",
        "Every dataset in Ledger has a named owner and a documented refresh schedule.",
        "Derived tables are rebuilt from source rather than patched by hand.",
        "Business definitions live in the glossary so that dashboards agree with each other.",
        "Null handling is explicit in every transformation that feeds a customer report.",
    ],
    "sales": [
        "The customer's own words are quoted in the notes wherever they matter.",
        "Commercial commitments are only made in writing and after internal review.",
        "The account team keeps the mutual action plan current after every meeting.",
        "Success criteria are agreed with the customer before a pilot starts.",
        "Open questions get an owner and a date before the meeting ends.",
        "Expansion conversations start from measured outcomes, not from feature lists.",
    ],
    "people": [
        "Managers hold a short one-to-one with each report at least every other week.",
        "New colleagues are encouraged to ask questions in the open channels.",
        "Documentation is part of the work, not something that happens afterwards.",
        "Teams agree their working agreements together and revisit them when they change.",
        "Feedback is specific, timely and delivered with care.",
        "Everyone is expected to take their full holiday allowance each year.",
    ],
    "finance": [
        "Figures in this report are unaudited and may be restated after the annual audit.",
        "Revenue is recognised over the subscription term in line with company policy.",
        "Currency effects are shown separately so that underlying growth stays visible.",
        "Cost allocations follow the same method as in the previous quarter.",
        "One-off items are excluded from the adjusted figures and listed in the appendix.",
        "The finance office reconciles billing and bookings before each board meeting.",
    ],
    "product": [
        "Features are released behind flags and opened gradually to the beta cohort.",
        "Every roadmap item is tied to a customer problem stated in plain language.",
        "Usability sessions are recorded with consent and summarised within a week.",
        "Deprecations are announced at least one full release ahead.",
        "The product trio decides scope; the whole team decides how to build it.",
        "Pricing changes are tested with a small group of accounts before a general rollout.",
    ],
    "security": [
        "Access is granted for a purpose and removed when the purpose ends.",
        "Security questions from customers are answered by the working group, not ad hoc.",
        "Shared accounts are not permitted for any production system.",
        "Suspicious messages are reported rather than deleted.",
        "Encryption is enabled for data at rest and in transit on every managed service.",
        "Exceptions to this policy are time-limited and recorded in the register.",
    ],
}

CS_OPENERS = [
    "Zpravidla",
    "V praxi",
    "V příštím cyklu",
    "Od migrace",
    "Kde je to možné,",
    "Ve většině týdnů",
    "Před každým vydáním",
    "Po posledním incidentu",
    "Ve výchozím stavu",
    "V případě pochybností",
    "Pro nové kolegy",
    "Jednou za čtvrtletí",
    "Na konci každého sprintu",
]
CS_SUBJECTS = [
    "tým platformy",
    "datový tým",
    "obchodní tým",
    "služba podpory",
    "finanční oddělení",
    "produktový tým",
    "pražská pobočka",
    "bezpečnostní skupina",
    "vedoucí směny",
    "správce účtu",
    "personální oddělení",
]
CS_VERBS = [
    "kontroluje",
    "dokumentuje",
    "sleduje",
    "upřednostňuje",
    "ověřuje",
    "spravuje",
    "zveřejňuje",
    "odsouhlasuje",
    "monitoruje",
    "eskaluje",
    "archivuje",
    "testuje",
    "vyhodnocuje",
    "aktualizuje",
]
CS_OBJECTS = [
    "frontu ingestních úloh",
    "neúspěšné úlohy v Hopperu",
    "prahové hodnoty upozornění",
    "snímky datového skladu",
    "rejstřík provozních postupů",
    "týdenní přehled kapacit",
    "požadavky zákazníků",
    "smluvní podmínky",
    "datový slovník",
    "měsíční vyúčtování",
    "plán vydání",
    "přístupová oprávnění",
    "zálohy databáze",
    "zpětnou vazbu od zákazníků",
    "rozpočet pobočky",
    "školicí plán",
]
CS_PURPOSES = [
    ", aby nikoho nepřekvapil konec čtvrtletí",
    " dřív, než si něčeho všimne zákazník",
    ", aby předávka směny proběhla hladce",
    " a výsledek zapíše do evidence",
    " a připojí krátké písemné shrnutí",
    ", aby na práci mohla navázat další směna",
    ", aby náklady zůstaly předvídatelné",
    " v souladu se směrnicí o uchovávání dat",
    " a výsledek sdílí v týdenním přehledu",
    " bez zásahu do produkčních dat",
    " a odkaz na podklady vloží do úkolu",
]
CS_STANDALONE = [
    "Každé upozornění musí odkazovat na část provozního postupu s prvním bezpečným krokem.",
    "Změna, kterou nelze vrátit, potřebuje písemný plán a druhého posuzovatele.",
    "Dokumentace je součástí práce, nikoli něčím, co se dělá až potom.",
    "Otevřené otázky dostanou vlastníka a termín ještě před koncem schůzky.",
    "Sloupec bez popisu považujeme za chybu, nikoli za drobnost.",
    "Obchodní závazky přijímáme pouze písemně a po interní kontrole.",
    "Přístup se uděluje k určitému účelu a po jeho skončení se odebírá.",
    "Noví kolegové se mohou kdykoli ptát v otevřených kanálech.",
    "Čísla v této zprávě nejsou auditovaná a mohou být po ročním auditu upravena.",
    "Každá datová sada ve skladu Ledger má jmenovitého vlastníka a plán obnovy.",
    "Zpětnou vazbu dáváme konkrétně, včas a s ohledem na druhé.",
    "Podezřelé zprávy hlásíme bezpečnostní skupině, nemažeme je.",
]


class Prose:
    def __init__(self, seed: int, lang: str = "en") -> None:
        self.rng = random.Random(seed)
        self.lang = lang

    def sentence(self, topic: str) -> str:
        if self.lang == "cs":
            if self.rng.random() < 0.25:
                return self.rng.choice(CS_STANDALONE)
            opener = self.rng.choice(CS_OPENERS)
            text = (
                f"{opener} {self.rng.choice(CS_SUBJECTS)} {self.rng.choice(CS_VERBS)} "
                f"{self.rng.choice(CS_OBJECTS)}{self.rng.choice(CS_PURPOSES)}."
            )
            return text[0].upper() + text[1:]
        if self.rng.random() < 0.3:
            return self.rng.choice(EN_STANDALONE[topic])
        objects = EN_OBJECTS[topic] + EN_OBJECTS[self.rng.choice(list(EN_OBJECTS))]
        text = (
            f"{self.rng.choice(EN_OPENERS)} {self.rng.choice(EN_SUBJECTS)} {self.rng.choice(EN_VERBS)} "
            f"{self.rng.choice(objects)} {self.rng.choice(EN_PURPOSES)}."
        )
        return text[0].upper() + text[1:]

    def paragraph(self, topic: str, lo: int = 4, hi: int = 7) -> str:
        out: list[str] = []
        while len(out) < self.rng.randint(lo, hi):
            candidate = self.sentence(topic)
            if candidate not in out:
                out.append(candidate)
        return " ".join(out)

    def paragraphs(self, topic: str, count: int) -> list[str]:
        return [self.paragraph(topic) for _ in range(count)]

    def with_fact(self, topic: str, fact_text: str) -> str:
        parts = [self.sentence(topic) for _ in range(self.rng.randint(3, 5))]
        parts.insert(self.rng.randint(1, len(parts)), fact_text)
        return " ".join(parts)


def words(text: str) -> int:
    return len(re.findall(r"\w+", text))


@dataclass
class Built:
    path: Path
    fmt: str
    lang: str
    facts: list[Fact]
    title: str = ""
    extra: dict = field(default_factory=dict)


BUILT: list[Built] = []
TABULAR: list[dict] = []


def register(path: Path, fmt: str, lang: str, facts: list[Fact], title: str = "", **extra: object) -> None:
    BUILT.append(Built(path, fmt, lang, facts, title, dict(extra)))


def normalize_zip(path: Path, *, stored_first: str | None = None, core_xml: str | None = None) -> None:
    with zipfile.ZipFile(path) as src:
        members = [(info.filename, src.read(info.filename)) for info in src.infolist()]
    if stored_first:
        members.sort(key=lambda item: item[0] != stored_first)
    stamp = FIXED_DT.strftime("%Y-%m-%dT%H:%M:%SZ")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as dst:
        for name, data in members:
            if core_xml and name == core_xml:
                text = data.decode("utf-8")
                for tag in ("dcterms:created", "dcterms:modified"):
                    text = re.sub(rf"<{tag}([^>]*)>[^<]*</{tag}>", rf"<{tag}\1>{stamp}</{tag}>", text)
                text = re.sub(r"<cp:lastPrinted>[^<]*</cp:lastPrinted>", "", text)
                data = text.encode("utf-8")
            info = zipfile.ZipInfo(name, date_time=ZIP_DT)
            info.create_system = 0
            info.external_attr = 0
            if name == stored_first:
                info.compress_type = zipfile.ZIP_STORED
                dst.writestr(info, data)
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(info, data, compresslevel=6)
    path.write_bytes(buf.getvalue())


def write_zip(path: Path, members: list[tuple[str, bytes]], *, stored_first: str | None = None) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as dst:
        for name, data in members:
            info = zipfile.ZipInfo(name, date_time=ZIP_DT)
            info.create_system = 0
            info.external_attr = 0
            if name == stored_first:
                info.compress_type = zipfile.ZIP_STORED
                dst.writestr(info, data)
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(info, data, compresslevel=6)
    path.write_bytes(buf.getvalue())


def font(size: int, *, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    source = FONT_MONO if mono else FONT_BOLD if bold else FONT_REGULAR
    return ImageFont.truetype(str(source), size)


@dataclass
class MdDoc:
    name: str
    title: str
    owner: str
    topic: str
    target: int
    tags: list[str]
    sections: list[tuple[str, str, str]]
    facts: list[tuple[int, Fact]]
    related: list[str]
    lang: str = "en"
    updated: str = "2026-09-01"


def md_table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def md_code(lang: str, body: str) -> str:
    return f"```{lang}\n{body.strip()}\n```"


EN_MD: list[MdDoc] = [
    MdDoc(
        "handbook-company-overview",
        "Kestrel Analytics company overview",
        "people team",
        "people",
        1400,
        ["handbook", "company"],
        [
            (
                "Who we are",
                "Kestrel Analytics builds forecasting and reporting software for retailers and distributors.",
                "",
            ),
            (
                "What we sell",
                "Three products share one platform: Kestrel Forecast, Kestrel Pulse and Kestrel Ingest.",
                md_table(
                    ["Product", "What it does", "Primary buyer"],
                    [
                        ["Kestrel Forecast", "Demand forecasts per store and product", "Planning"],
                        ["Kestrel Pulse", "Dashboards and scheduled reports", "Operations"],
                        ["Kestrel Ingest", "Managed pipelines into the Ledger warehouse", "Data teams"],
                    ],
                ),
            ),
            (
                "Where we work",
                (
                    "The company has its headquarters in Port Almere, an engineering hub in Prague and a sales office"
                    " in Lisbon."
                ),
                "",
            ),
            ("How we work together", "Most collaboration is written and asynchronous by default.", ""),
            ("Our customers", "Our largest account is Northwind Outfitters, an outdoor retail chain.", ""),
        ],
        [
            (
                0,
                Fact(
                    "Kestrel Analytics was founded in Port Almere in 2014, and the founding charter is filed under"
                    " record {t}.",
                    "In which year was Kestrel Analytics founded?",
                    "2014",
                ),
            ),
            (
                3,
                Fact(
                    "Policy note {t}: the company-wide core collaboration hours run from 10:00 to 15:00 Port Almere"
                    " time.",
                    "What are the core collaboration hours at Kestrel Analytics?",
                    "10:00 to 15:00",
                ),
            ),
            (
                2,
                Fact(
                    "Headcount record {t}: Kestrel Analytics employed 212 people at the end of June 2026.",
                    "How many people did Kestrel Analytics employ at the end of June 2026?",
                    "212",
                ),
            ),
        ],
        ["handbook-engineering-onboarding", "glossary", "account-plan-northwind-outfitters"],
    ),
    MdDoc(
        "handbook-engineering-onboarding",
        "Engineering onboarding",
        "Tomas Reyes",
        "people",
        1800,
        ["handbook", "engineering", "onboarding"],
        [
            ("Before your first day", "Your laptop is shipped to your home address a week before you start.", ""),
            (
                "Your first week",
                "The first week is about access, context and one small change.",
                md_table(
                    ["Day", "Focus", "Outcome"],
                    [
                        ["Monday", "Accounts and tooling", "You can build the platform locally"],
                        ["Tuesday", "Architecture walkthrough", "You know how Hopper, Ledger and Pulse connect"],
                        ["Wednesday", "Pairing with your buddy", "You have picked a starter ticket"],
                        ["Thursday", "Code review practice", "Your first pull request is open"],
                        ["Friday", "Team retro", "You have shared what was confusing"],
                    ],
                ),
            ),
            (
                "Local development",
                "The repository ships a task runner that sets up everything you need.",
                md_code(
                    "bash", "git clone git@example.com:kestrel/platform.git\ncd platform\nmake bootstrap\nmake test"
                ),
            ),
            ("Buddies and mentors", "Every new engineer gets a buddy from a neighbouring team.", ""),
            ("Shipping to production", "We ship small changes often, behind feature flags where needed.", ""),
        ],
        [
            (
                4,
                Fact(
                    "Onboarding rule {t}: every new engineer ships a change to production within their first 10"
                    " working days.",
                    "Within how many working days must a new engineer ship a change to production?",
                    "10",
                ),
            ),
            (
                3,
                Fact(
                    "Onboarding buddies for the Prague hub are assigned by Hana Novotná, as recorded in onboarding"
                    " ticket {t}.",
                    "Who assigns onboarding buddies for the Prague hub?",
                    "Hana Novotná",
                ),
            ),
        ],
        ["handbook-company-overview", "architecture-overview", "handbook-on-call"],
    ),
    MdDoc(
        "handbook-expenses-and-travel",
        "Expenses and travel",
        "Elise Moreau",
        "finance",
        1300,
        ["handbook", "finance", "travel"],
        [
            ("Principles", "Spend company money as if it were your own, and keep receipts.", ""),
            (
                "Allowances",
                "Allowances cover the usual costs of a working day away from home.",
                md_table(
                    ["Item", "Rule"],
                    [
                        ["Meals", "Daily allowance, no receipts needed"],
                        ["Hotels", "Mid-range business hotels, booked through the travel desk"],
                        ["Rail", "Standard class, first class for journeys over four hours"],
                        ["Flights", "Economy only, booked at least two weeks ahead"],
                    ],
                ),
            ),
            ("Approvals", "Most expenses need only your manager's approval.", ""),
            ("Travel choices", "Choose the lowest-carbon option that fits the trip.", ""),
            ("Submitting a claim", "Claims are submitted in the finance tool within a month of the expense.", ""),
        ],
        [
            (
                1,
                Fact(
                    "Expense rule {t}: the daily meal allowance for business travel is 62 EUR.",
                    "What is the daily meal allowance for business travel?",
                    "62 EUR",
                ),
            ),
            (
                2,
                Fact(
                    "Expense rule {t}: any single purchase above 1,500 EUR needs written approval from the CFO,"
                    " Elise Moreau.",
                    "Above what amount does a single purchase need written approval from the CFO?",
                    "1,500 EUR",
                ),
            ),
            (
                3,
                Fact(
                    "Travel rule {t}: rail is mandatory for trips shorter than 600 kilometres.",
                    "Below what distance is rail travel mandatory?",
                    "600",
                ),
            ),
        ],
        ["handbook-company-overview", "glossary"],
    ),
    MdDoc(
        "handbook-security-basics",
        "Security basics for everyone",
        "Lukas Brandt",
        "security",
        1500,
        ["handbook", "security"],
        [
            ("Why this matters", "Our customers trust us with their sales and inventory data.", ""),
            ("Your devices", "Company laptops are managed centrally and encrypted.", ""),
            ("Accounts and access", "Access follows the principle of least privilege.", ""),
            ("Phishing and reporting", "When something looks wrong, report it; nobody is blamed for reporting.", ""),
            (
                "Handling customer data",
                "Customer data stays in approved systems.",
                md_table(
                    ["Data class", "Examples", "Where it may live"],
                    [
                        ["Public", "Marketing pages", "Anywhere"],
                        ["Internal", "Roadmaps, runbooks", "Company workspace"],
                        ["Confidential", "Customer sales data", "Ledger and approved tools only"],
                    ],
                ),
            ),
        ],
        [
            (
                1,
                Fact(
                    "Security baseline {t}: laptops lock automatically after 5 minutes of inactivity.",
                    "After how many minutes of inactivity do laptops lock automatically?",
                    "5 minutes",
                ),
            ),
            (
                3,
                Fact(
                    "Security baseline {t}: phishing reports go to the security working group led by Lukas Brandt.",
                    "Who leads the security working group that receives phishing reports?",
                    "Lukas Brandt",
                ),
            ),
            (
                2,
                Fact(
                    "Security baseline {t}: access reviews for production systems run every 90 days.",
                    "How often do access reviews for production systems run?",
                    "90 days",
                ),
            ),
        ],
        ["handbook-on-call", "runbook-certificate-rotation"],
    ),
    MdDoc(
        "handbook-on-call",
        "On-call handbook",
        "Kwame Osei",
        "ops",
        1600,
        ["handbook", "on-call", "operations"],
        [
            ("How the rota works", "Each engineering team shares a weekly primary and secondary rota.", ""),
            ("Responding to a page", "Acknowledge first, then assess, then communicate.", ""),
            (
                "Severity levels",
                "Severity describes customer impact, not how hard the fix is.",
                md_table(
                    ["Severity", "Meaning", "Status page"],
                    [
                        ["SEV1", "A product is unavailable for many customers", "Yes"],
                        ["SEV2", "A major feature is degraded", "Yes"],
                        ["SEV3", "Minor impact or a single customer", "No"],
                    ],
                ),
            ),
            ("Compensation and rest", "On-call work is paid and followed by recovery time.", ""),
            ("Handover", "The outgoing engineer writes a handover note every Monday morning.", ""),
        ],
        [
            (
                1,
                Fact(
                    "On-call rule {t}: the primary on-call engineer acknowledges a page within 7 minutes.",
                    "Within how many minutes must the primary on-call engineer acknowledge a page?",
                    "7 minutes",
                ),
            ),
            (
                3,
                Fact(
                    "On-call rule {t}: the weekly on-call stipend is 340 EUR.",
                    "How much is the weekly on-call stipend?",
                    "340 EUR",
                ),
            ),
        ],
        ["runbook-hopper-ingest-backlog", "runbook-ledger-warehouse-failover", "meeting-2026-08-17-incident-retro"],
    ),
    MdDoc(
        "runbook-hopper-ingest-backlog",
        "Runbook: Hopper ingest backlog",
        "platform team",
        "ops",
        1700,
        ["runbook", "hopper", "ingest"],
        [
            ("Symptoms", "Customers see stale dashboards and the Hopper queue depth alert fires in Beacon.", ""),
            (
                "Check the queue",
                "Start by confirming the size and age of the backlog.",
                md_code("bash", "hopperctl queue stats --env prod\nhopperctl queue oldest --env prod --limit 20"),
            ),
            (
                "Scale the workers",
                "Scaling out is safe and reversible.",
                md_code(
                    "bash", "hopperctl workers scale --env prod --replicas 24\nhopperctl workers status --env prod"
                ),
            ),
            (
                "Drain the dead-letter queue",
                "Jobs that failed three times land in the dead-letter queue.",
                md_code(
                    "bash",
                    "hopperctl jobs run hopper-dlq-sweeper --env prod --dry-run\n"
                    "hopperctl jobs run hopper-dlq-sweeper --env prod",
                ),
            ),
            ("Communicate", "Post an update in the incident channel every thirty minutes until resolved.", ""),
            ("Scale back", "Return to the normal replica count once the queue is empty for an hour.", ""),
        ],
        [
            (
                2,
                Fact(
                    "Runbook step {t}: when the Hopper backlog exceeds 4,800 queued jobs, scale the ingest workers"
                    " to 24 replicas.",
                    "At what backlog size should the Hopper ingest workers be scaled out, and to how many replicas?",
                    "4,800",
                ),
            ),
            (
                3,
                Fact(
                    "Runbook note {t}: the Hopper dead-letter queue is drained by the job named hopper-dlq-sweeper.",
                    "Which job drains the Hopper dead-letter queue?",
                    "hopper-dlq-sweeper",
                ),
            ),
        ],
        ["architecture-overview", "handbook-on-call", "runbook-ledger-warehouse-failover"],
    ),
    MdDoc(
        "runbook-ledger-warehouse-failover",
        "Runbook: Ledger warehouse failover",
        "platform team",
        "ops",
        2000,
        ["runbook", "ledger", "disaster-recovery"],
        [
            ("When to fail over", "Fail over only when the primary region cannot recover within the objective.", ""),
            ("Targets", "The recovery objectives are agreed with customers in the service description.", ""),
            (
                "Prepare the standby",
                "Confirm that replication is healthy before promoting anything.",
                md_code(
                    "bash",
                    "ledgerctl replication status --region harbor-west\n"
                    "ledgerctl snapshot list --region harbor-west --last 5",
                ),
            ),
            (
                "Promote the standby",
                "Promotion takes a few minutes and is announced before it starts.",
                md_code("bash", "ledgerctl failover promote --region harbor-west --confirm"),
            ),
            ("Repoint the services", "Hopper, Pulse and Atlas read the warehouse endpoint from configuration.", ""),
            ("Fail back", "Fail back during a planned window after the primary has been rebuilt.", ""),
        ],
        [
            (
                1,
                Fact(
                    "Failover target {t}: the Ledger warehouse recovery time objective is 45 minutes.",
                    "What is the recovery time objective for the Ledger warehouse?",
                    "45 minutes",
                ),
            ),
            (
                1,
                Fact(
                    "Failover target {t}: the recovery point objective for Ledger is 15 minutes.",
                    "What is the recovery point objective for Ledger?",
                    "15 minutes",
                ),
            ),
            (
                2,
                Fact(
                    "The standby region for Ledger is called harbor-west, as recorded in change record {t}.",
                    "What is the name of the standby region for Ledger?",
                    "harbor-west",
                ),
            ),
        ],
        ["runbook-hopper-ingest-backlog", "architecture-overview"],
    ),
    MdDoc(
        "runbook-certificate-rotation",
        "Runbook: TLS certificate rotation",
        "platform team",
        "security",
        1200,
        ["runbook", "security", "certificates"],
        [
            ("Scope", "This runbook covers public certificates on customer-facing endpoints.", ""),
            ("Schedule", "Rotation is scheduled, never left to the last day.", ""),
            (
                "Rotate",
                "The rotation tool requests, validates and deploys the new certificate.",
                md_code("bash", "certctl plan --scope public\ncertctl rotate --scope public --announce"),
            ),
            ("Announce", "Every rotation is announced before and after it happens.", ""),
            ("Verify", "Check each endpoint from outside the network after the deploy.", ""),
        ],
        [
            (
                1,
                Fact(
                    "Rotation rule {t}: public TLS certificates are rotated 21 days before they expire.",
                    "How many days before expiry are public TLS certificates rotated?",
                    "21 days",
                ),
            ),
            (
                3,
                Fact(
                    "Rotation rule {t}: rotations are announced in the channel named platform-changes.",
                    "In which channel are certificate rotations announced?",
                    "platform-changes",
                ),
            ),
        ],
        ["handbook-security-basics", "handbook-on-call"],
    ),
    MdDoc(
        "runbook-customer-data-export",
        "Runbook: customer data export",
        "support rota",
        "data",
        1300,
        ["runbook", "data", "customers"],
        [
            ("When customers ask", "Customers may request a full export of their data at any time.", ""),
            (
                "Run the export",
                "Exports are produced from Ledger into a dedicated bucket.",
                md_code(
                    "bash",
                    "ledgerctl export create --customer northwind-outfitters --format parquet\n"
                    "ledgerctl export status --customer northwind-outfitters",
                ),
            ),
            ("Deliver", "The customer receives a time-limited download link.", ""),
            ("Clean up", "Export archives are deleted automatically.", ""),
        ],
        [
            (
                0,
                Fact(
                    "Export rule {t}: customer data exports are delivered within 5 business days of a signed request.",
                    "Within how many business days are customer data exports delivered?",
                    "5 business days",
                ),
            ),
            (
                3,
                Fact(
                    "Export rule {t}: export archives are kept for 30 days and then deleted.",
                    "How long are export archives kept?",
                    "30 days",
                ),
            ),
        ],
        ["data-dictionary-customers", "handbook-security-basics"],
    ),
    MdDoc(
        "meeting-2026-07-06-northwind-kickoff",
        "Meeting notes: Northwind pilot kickoff (6 July 2026)",
        "Jonah Achterberg",
        "sales",
        1100,
        ["meeting-notes", "northwind", "pilot"],
        [
            (
                "Attendees",
                (
                    "Jonah Achterberg, Priya Natarajan and Ines Carvalho from Kestrel; Dana Whitfield and Ravi Menon"
                    " from Northwind Outfitters."
                ),
                "",
            ),
            ("Goals of the pilot", "Northwind wants to reduce stockouts without increasing inventory.", ""),
            ("Scope", "The pilot is limited to one region and the outdoor footwear category.", ""),
            ("Decisions", "The group agreed the following points.", ""),
            (
                "Action items",
                "Owners and dates were agreed for each follow-up.",
                md_table(
                    ["Owner", "Action"],
                    [
                        ["Ravi Menon", "Share store-level sales history"],
                        ["Priya Natarajan", "Set up the Hopper feed for the pilot stores"],
                        ["Ines Carvalho", "Prepare the Pulse dashboard mock-up"],
                    ],
                ),
            ),
        ],
        [
            (
                2,
                Fact(
                    "Decision {t}: the Northwind Outfitters pilot covers 14 retail stores in the North region.",
                    "How many stores does the Northwind pilot cover?",
                    "14",
                ),
            ),
            (
                3,
                Fact(
                    "Decision {t}: Dana Whitfield is the executive sponsor on the Northwind side.",
                    "Who is the executive sponsor at Northwind Outfitters?",
                    "Dana Whitfield",
                ),
            ),
            (
                4,
                Fact(
                    "Action {t}: Jonah Achterberg sends the pilot success criteria by 10 July 2026.",
                    "By what date does Jonah Achterberg send the pilot success criteria?",
                    "10 July 2026",
                ),
            ),
        ],
        ["account-plan-northwind-outfitters", "meeting-2026-09-07-qbr-prep"],
        updated="2026-07-06",
    ),
    MdDoc(
        "meeting-2026-07-20-pricing-review",
        "Meeting notes: pricing review (20 July 2026)",
        "Elise Moreau",
        "finance",
        1000,
        ["meeting-notes", "pricing"],
        [
            ("Attendees", "Elise Moreau, Mara Lindqvist, Ines Carvalho and Jonah Achterberg.", ""),
            ("Context", "List prices have not changed for two years while the product has grown.", ""),
            ("Decisions", "The following pricing decisions were agreed.", ""),
            ("Open questions", "The group will revisit partner discounts next quarter.", ""),
        ],
        [
            (
                2,
                Fact(
                    "Decision {t}: the Kestrel Forecast list price rises to 1,180 EUR per seat per year from"
                    " 1 October 2026.",
                    "What is the new Kestrel Forecast list price per seat per year?",
                    "1,180 EUR",
                ),
            ),
            (
                2,
                Fact(
                    "Decision {t}: existing customers keep their current price until their next renewal date.",
                    "Until when do existing customers keep their current price?",
                    "next renewal",
                ),
            ),
        ],
        ["meeting-2026-08-03-roadmap-sync", "account-plan-northwind-outfitters"],
        updated="2026-07-20",
    ),
    MdDoc(
        "meeting-2026-08-03-roadmap-sync",
        "Meeting notes: roadmap sync (3 August 2026)",
        "Ines Carvalho",
        "product",
        1200,
        ["meeting-notes", "roadmap"],
        [
            ("Attendees", "Ines Carvalho, Tomas Reyes, Priya Natarajan and Olu Adeyemi.", ""),
            ("Mobile", "Customers keep asking for Pulse on their phones.", ""),
            ("Anomaly detection", "The team demoed the first anomaly detection prototype.", ""),
            (
                "Timeline",
                "The rough timeline for the second half of the year is below.",
                md_table(
                    ["Item", "Stage"],
                    [
                        ["Pulse mobile app", "Beta"],
                        ["Anomaly detection", "Internal alpha"],
                        ["Forecast v4", "General availability"],
                    ],
                ),
            ),
        ],
        [
            (
                1,
                Fact(
                    "Decision {t}: the Kestrel Pulse mobile app beta starts on 16 November 2026.",
                    "When does the Kestrel Pulse mobile app beta start?",
                    "16 November 2026",
                ),
            ),
            (
                2,
                Fact(
                    "Decision {t}: the anomaly detection feature is code-named Tern.",
                    "What is the code name of the anomaly detection feature?",
                    "Tern",
                ),
            ),
        ],
        ["product-spec-kestrel-forecast-v4", "meeting-2026-07-20-pricing-review"],
        updated="2026-08-03",
    ),
    MdDoc(
        "meeting-2026-08-17-incident-retro",
        "Incident retrospective: Beacon alerting outage (17 August 2026)",
        "Kwame Osei",
        "ops",
        1400,
        ["meeting-notes", "incident", "beacon"],
        [
            ("Summary", "Beacon stopped delivering alerts on 12 August 2026.", ""),
            (
                "Timeline",
                "All times are UTC.",
                md_table(
                    ["Time", "Event"],
                    [
                        ["06:02", "Alert router stops forwarding"],
                        ["06:40", "Support notices missing alerts"],
                        ["07:05", "Incident declared"],
                        ["07:39", "Service restored"],
                    ],
                ),
            ),
            ("Root cause", "The investigation found a single cause.", ""),
            ("What went well", "Support noticed the gap quickly and escalated.", ""),
            ("Follow-ups", "Each follow-up has an owner and a due date.", ""),
        ],
        [
            (
                0,
                Fact(
                    "Finding {t}: the 12 August Beacon outage lasted 97 minutes.",
                    "How long did the 12 August Beacon outage last?",
                    "97 minutes",
                ),
            ),
            (
                2,
                Fact(
                    "Finding {t}: the root cause was a full log volume on the alert router.",
                    "What was the root cause of the Beacon outage?",
                    "full log volume",
                ),
            ),
            (
                4,
                Fact(
                    "Action {t}: Kwame Osei owns the follow-up to add disk usage alerts, due 31 August 2026.",
                    "Who owns the follow-up to add disk usage alerts?",
                    "Kwame Osei",
                ),
            ),
        ],
        ["handbook-on-call", "architecture-overview"],
        updated="2026-08-17",
    ),
    MdDoc(
        "meeting-2026-09-07-qbr-prep",
        "Meeting notes: Northwind QBR preparation (7 September 2026)",
        "Jonah Achterberg",
        "sales",
        1000,
        ["meeting-notes", "northwind", "qbr"],
        [
            ("Attendees", "Jonah Achterberg, Priya Natarajan and Mara Lindqvist.", ""),
            ("Pilot results", "The pilot met its success criteria.", ""),
            ("Logistics", "The meeting is in person.", ""),
            ("Story for the deck", "Lead with measured outcomes, then the expansion proposal.", ""),
        ],
        [
            (
                1,
                Fact(
                    "Prep note {t}: Northwind's forecast accuracy in the pilot reached 91.6 percent.",
                    "What forecast accuracy did the Northwind pilot reach?",
                    "91.6",
                ),
            ),
            (
                2,
                Fact(
                    "Prep note {t}: the QBR with Northwind is scheduled for 24 September 2026 in Lisbon.",
                    "When and where is the Northwind QBR scheduled?",
                    "24 September 2026",
                ),
            ),
        ],
        ["meeting-2026-07-06-northwind-kickoff", "account-plan-northwind-outfitters"],
        updated="2026-09-07",
    ),
    MdDoc(
        "data-dictionary-orders",
        "Data dictionary: orders",
        "Priya Natarajan",
        "data",
        1300,
        ["data-dictionary", "orders"],
        [
            ("Overview", "The orders table holds one row per customer order across all channels.", ""),
            (
                "Columns",
                "Every column is described in Atlas as well.",
                md_table(
                    ["Column", "Type", "Description"],
                    [
                        ["order_id", "VARCHAR", "Unique order identifier"],
                        ["customer_id", "VARCHAR", "Reference to customers.customer_id"],
                        ["placed_at", "TIMESTAMP", "When the customer placed the order"],
                        ["shipped_at", "TIMESTAMP", "When the order left the warehouse"],
                        ["region", "VARCHAR", "Sales region of the store or Online"],
                        ["order_total", "DECIMAL(12,2)", "Order value"],
                        ["status", "VARCHAR", "delivered, shipped, cancelled or returned"],
                    ],
                ),
            ),
            ("Business rules", "These rules are applied in every report that uses orders.", ""),
            (
                "Example query",
                "Late orders per region for the last complete month:",
                md_code(
                    "sql",
                    "SELECT region, COUNT(*) AS late_orders\nFROM orders\n"
                    "WHERE shipped_at > placed_at + INTERVAL 72 HOUR\n"
                    "  AND placed_at >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL 1 MONTH\n"
                    "  AND placed_at < DATE_TRUNC('month', CURRENT_DATE)\n"
                    "GROUP BY region\nORDER BY late_orders DESC;",
                ),
            ),
        ],
        [
            (
                1,
                Fact(
                    "Dictionary note {t}: order_total is stored in EUR with two decimal places, including VAT.",
                    "Does order_total include VAT?",
                    "VAT",
                ),
            ),
            (
                2,
                Fact(
                    "Dictionary note {t}: an order counts as late when shipped_at is more than 72 hours after"
                    " placed_at.",
                    "When does an order count as late?",
                    "72 hours",
                ),
            ),
        ],
        ["data-dictionary-customers", "data-dictionary-web-sessions", "architecture-overview"],
    ),
    MdDoc(
        "data-dictionary-customers",
        "Data dictionary: customers",
        "Priya Natarajan",
        "data",
        1100,
        ["data-dictionary", "customers"],
        [
            ("Overview", "The customers table holds one row per business customer.", ""),
            (
                "Columns",
                "Personal data is not stored in this table.",
                md_table(
                    ["Column", "Type", "Description"],
                    [
                        ["customer_id", "VARCHAR", "Unique customer identifier"],
                        ["customer_name", "VARCHAR", "Trading name"],
                        ["customer_tier", "VARCHAR", "Commercial tier"],
                        ["signup_date", "DATE", "First contract start"],
                        ["churned_at", "DATE", "Set when the customer churns"],
                    ],
                ),
            ),
            ("Tiers", "Tiers drive support levels and discount limits.", ""),
            ("Churn", "Churn is derived, never entered by hand.", ""),
        ],
        [
            (
                2,
                Fact(
                    "Dictionary note {t}: customer_tier has four values: bronze, silver, gold and harbor, where"
                    " harbor is the highest tier.",
                    "Which customer tier is the highest?",
                    "harbor",
                ),
            ),
            (
                3,
                Fact(
                    "Dictionary note {t}: churn is recorded when a customer has placed no order for 180 days.",
                    "After how many days without an order is churn recorded?",
                    "180 days",
                ),
            ),
        ],
        ["data-dictionary-orders", "runbook-customer-data-export"],
    ),
    MdDoc(
        "data-dictionary-web-sessions",
        "Data dictionary: web sessions",
        "Priya Natarajan",
        "data",
        1000,
        ["data-dictionary", "web"],
        [
            ("Overview", "Web sessions are built from raw page events collected on customer storefronts.", ""),
            (
                "Columns",
                "Session-level columns are listed below.",
                md_table(
                    ["Column", "Type", "Description"],
                    [
                        ["session_id", "VARCHAR", "Unique session identifier"],
                        ["started_at", "TIMESTAMP", "First event in the session"],
                        ["ended_at", "TIMESTAMP", "Last event in the session"],
                        ["pages", "INTEGER", "Number of page views"],
                        ["is_bot", "BOOLEAN", "Automated traffic flag"],
                    ],
                ),
            ),
            ("Sessionisation", "Events are grouped into sessions per visitor.", ""),
            ("Bots", "Automated traffic is identified with a rules list and a model.", ""),
        ],
        [
            (
                2,
                Fact(
                    "Dictionary note {t}: a web session ends after 30 minutes without an event.",
                    "After how long without an event does a web session end?",
                    "30 minutes",
                ),
            ),
            (
                3,
                Fact(
                    "Dictionary note {t}: bot traffic is flagged with is_bot and excluded from every conversion"
                    " metric.",
                    "Which column flags bot traffic?",
                    "is_bot",
                ),
            ),
        ],
        ["data-dictionary-orders", "glossary"],
    ),
    MdDoc(
        "product-spec-kestrel-forecast-v4",
        "Product spec: Kestrel Forecast v4",
        "Ines Carvalho",
        "product",
        2600,
        ["product", "spec", "forecast"],
        [
            ("Problem", "Planners do not trust forecasts they cannot explain.", ""),
            ("Goals", "Version four focuses on explainability and new-store forecasts.", ""),
            ("Model", "The model family was chosen after a bake-off on three customers' data.", ""),
            ("Horizon and granularity", "Forecasts are produced per store, product and week.", ""),
            ("New stores", "New stores borrow patterns from similar stores until they have enough history.", ""),
            (
                "API",
                "Forecasts are available through the public API.",
                md_code("json", json.dumps({"store_id": "NW-0142", "sku": "TRAIL-40", "horizon_weeks": 13}, indent=2)),
            ),
            ("Rollout", "Rollout starts with the beta cohort and follows the usual flag process.", ""),
        ],
        [
            (
                3,
                Fact(
                    "Spec {t}: Kestrel Forecast v4 produces forecasts at a 13-week horizon by default.",
                    "What is the default forecast horizon of Kestrel Forecast v4?",
                    "13-week",
                ),
            ),
            (
                4,
                Fact(
                    "Spec {t}: the minimum history needed before a new store gets its own model is 26 weeks.",
                    "How much history does a new store need before it gets its own model?",
                    "26 weeks",
                ),
            ),
            (
                2,
                Fact(
                    "Spec {t}: the v4 model family is called Kittiwake.",
                    "What is the v4 model family called?",
                    "Kittiwake",
                ),
            ),
        ],
        ["meeting-2026-08-03-roadmap-sync", "architecture-overview"],
    ),
    MdDoc(
        "account-plan-northwind-outfitters",
        "Account plan: Northwind Outfitters",
        "Jonah Achterberg",
        "sales",
        1800,
        ["account-plan", "northwind"],
        [
            ("Customer profile", "Northwind Outfitters sells outdoor clothing and equipment.", ""),
            ("Commercial summary", "The account is the largest in the portfolio.", ""),
            (
                "Stakeholders",
                "Relationships are mapped at three levels.",
                md_table(
                    ["Name", "Role", "Relationship owner"],
                    [
                        ["Dana Whitfield", "VP Operations, executive sponsor", "Mara Lindqvist"],
                        ["Ravi Menon", "Head of Data", "Priya Natarajan"],
                        ["Store planning team", "Daily users", "Olu Adeyemi"],
                    ],
                ),
            ),
            ("Risks", "The main risk is a slow expansion decision.", ""),
            ("Plan for the next two quarters", "Expand the pilot and prepare the renewal.", ""),
        ],
        [
            (
                1,
                Fact(
                    "Account fact {t}: the Northwind annual contract value is 486,000 EUR.",
                    "What is the Northwind annual contract value?",
                    "486,000",
                ),
            ),
            (
                1,
                Fact(
                    "Account fact {t}: the Northwind renewal date is 31 March 2027.",
                    "When is the Northwind renewal date?",
                    "31 March 2027",
                ),
            ),
            (
                0,
                Fact(
                    "Account fact {t}: Northwind operates 118 stores across five countries.",
                    "How many stores does Northwind operate?",
                    "118",
                ),
            ),
        ],
        ["meeting-2026-07-06-northwind-kickoff", "meeting-2026-09-07-qbr-prep"],
    ),
    MdDoc(
        "glossary",
        "Glossary",
        "analytics guild",
        "people",
        900,
        ["glossary"],
        [
            (
                "Terms",
                "Internal terms used across Kestrel documents.",
                md_table(
                    ["Term", "Meaning"],
                    [
                        ["Atlas", "The data catalog"],
                        ["Beacon", "The alerting service"],
                        ["Hopper", "The ingest scheduler"],
                        ["Ledger", "The data warehouse"],
                        ["Pulse", "The dashboard product"],
                    ],
                ),
            ),
            ("Rituals", "Some terms describe how we work rather than what we build.", ""),
            ("Reviews", "Review vocabulary is shared by engineering and product.", ""),
        ],
        [
            (
                1,
                Fact(
                    "Glossary {t}: a harbor day is the internal name for the monthly no-meeting Friday.",
                    "What is a harbor day?",
                    "no-meeting Friday",
                ),
            ),
            (
                2,
                Fact(
                    "Glossary {t}: a flight check is a pre-release review with at least two approvers.",
                    "How many approvers does a flight check need?",
                    "two approvers",
                ),
            ),
        ],
        ["handbook-company-overview", "architecture-overview"],
    ),
    MdDoc(
        "architecture-overview",
        "Platform architecture overview",
        "Tomas Reyes",
        "data",
        2200,
        ["architecture", "platform"],
        [
            ("Components", "The platform is five services around one warehouse.", ""),
            ("Ingest", "Hopper schedules and runs every customer feed.", ""),
            ("Storage", "Ledger is the single warehouse for customer data.", ""),
            ("Catalog", "Every dataset is registered before anyone may build on it.", ""),
            ("Serving", "Pulse and the Forecast API read from Ledger only.", ""),
            ("Alerting", "Beacon watches both platform health and customer data freshness.", ""),
        ],
        [
            (
                1,
                Fact(
                    "Architecture note {t}: Hopper hands finished batches to Ledger through a queue named"
                    " ledger-intake.",
                    "Through which queue does Hopper hand batches to Ledger?",
                    "ledger-intake",
                ),
            ),
            (
                3,
                Fact(
                    "Architecture note {t}: Atlas is the catalog of record for every dataset in Ledger.",
                    "Which component is the catalog of record for Ledger datasets?",
                    "Atlas",
                ),
            ),
        ],
        ["runbook-hopper-ingest-backlog", "runbook-ledger-warehouse-failover", "data-dictionary-orders"],
    ),
]

CS_MD: list[MdDoc] = [
    MdDoc(
        "prirucka-prazska-pobocka",
        "Příručka pražské pobočky",
        "Hana Novotná",
        "people",
        1100,
        ["příručka", "praha"],
        [
            ("Kdo jsme", "Pražská pobočka je vývojové centrum společnosti Kestrel Analytics.", ""),
            ("Kancelář", "Kancelář najdete v Karlíně, pět minut od stanice metra.", ""),
            ("Vedení pobočky", "Pobočku řídí vedoucí, která odpovídá za rozpočet i nábor.", ""),
            (
                "Benefity",
                "Přehled hlavních benefitů je v tabulce.",
                md_table(
                    ["Benefit", "Pravidlo"],
                    [
                        ["Stravování", "Příspěvek za každý odpracovaný den"],
                        ["Vzdělávání", "Roční rozpočet na kurzy a konference"],
                        ["Práce z domova", "Dva dny v týdnu po dohodě s týmem"],
                    ],
                ),
            ),
        ],
        [
            (
                1,
                cs_fact(
                    "Pravidlo {t}: kancelář v Praze je otevřená od 7:30 do 19:00.",
                    "Kdy je otevřená pražská kancelář?",
                    "7:30",
                ),
            ),
            (
                2,
                cs_fact(
                    "Pravidlo {t}: vedoucí pražské pobočky je Hana Novotná.",
                    "Kdo vede pražskou pobočku?",
                    "Hana Novotná",
                ),
            ),
            (
                3,
                cs_fact(
                    "Pravidlo {t}: příspěvek na stravování činí 145 Kč za odpracovaný den.",
                    "Kolik činí příspěvek na stravování?",
                    "145 Kč",
                ),
            ),
        ],
        ["provozni-postup-zalohovani", "zapis-porada-2026-09-10"],
        lang="cs",
    ),
    MdDoc(
        "provozni-postup-zalohovani",
        "Provozní postup: zálohování skladu Ledger",
        "tým platformy",
        "ops",
        1000,
        ["provozní postup", "zálohy"],
        [
            ("Účel", "Tento postup popisuje pravidelné ověřování záloh datového skladu.", ""),
            (
                "Ověření zálohy",
                "Ověření spouští služba podpory podle kalendáře.",
                md_code("bash", "ledgerctl backup verify --region harbor-west --last 1"),
            ),
            ("Obnova", "Obnova ze zálohy se nejdřív vyzkouší na testovacím prostředí.", ""),
            ("Hlášení", "Výsledek každého ověření se zapíše do evidence.", ""),
        ],
        [
            (
                1,
                cs_fact(
                    "Postup {t}: zálohy skladu Ledger se ověřují každou středu.",
                    "Který den v týdnu se ověřují zálohy skladu Ledger?",
                    "středu",
                ),
            ),
            (
                2,
                cs_fact(
                    "Postup {t}: obnova ze zálohy musí proběhnout do 4 hodin.",
                    "Do kolika hodin musí proběhnout obnova ze zálohy?",
                    "4 hodin",
                ),
            ),
        ],
        ["prirucka-prazska-pobocka", "datovy-slovnik-pobocky"],
        lang="cs",
    ),
    MdDoc(
        "zapis-porada-2026-09-10",
        "Zápis z porady: český dashboard pro Northwind (10. září 2026)",
        "Tomáš Dvořák",
        "sales",
        900,
        ["zápis", "northwind"],
        [
            ("Účastníci", "Hana Novotná, Tomáš Dvořák, Jitka Horáková a Jonah Achterberg.", ""),
            ("Kontext", "Northwind Outfitters požádal o dashboard v češtině pro své sklady.", ""),
            ("Rozhodnutí", "Tým se dohodl na následujícím postupu.", ""),
            ("Úkoly", "Každý úkol má vlastníka a termín.", ""),
        ],
        [
            (
                2,
                cs_fact(
                    "Rozhodnutí {t}: český dashboard pro Northwind bude hotový do 30. listopadu 2026.",
                    "Do kdy bude hotový český dashboard pro Northwind?",
                    "30. listopadu 2026",
                ),
            ),
            (
                3,
                cs_fact(
                    "Úkol {t}: Tomáš Dvořák připraví překlad glosáře do češtiny.",
                    "Kdo připraví překlad glosáře?",
                    "Tomáš Dvořák",
                ),
            ),
        ],
        ["obchodni-plan-cesko-2027", "prirucka-prazska-pobocka"],
        lang="cs",
        updated="2026-09-10",
    ),
    MdDoc(
        "datovy-slovnik-pobocky",
        "Datový slovník: pobočky",
        "datový tým",
        "data",
        900,
        ["datový slovník", "pobočky"],
        [
            ("Přehled", "Tabulka pobočky obsahuje denní tržby českých poboček zákazníků.", ""),
            (
                "Sloupce",
                "Popis sloupců je uveden v tabulce.",
                md_table(
                    ["Sloupec", "Typ", "Popis"],
                    [
                        ["datum", "DATE", "Den prodeje"],
                        ["pobocka", "VARCHAR", "Kód pobočky"],
                        ["mesto", "VARCHAR", "Město"],
                        ["trzba_czk", "DECIMAL(12,2)", "Denní tržba"],
                        ["pocet_objednavek", "INTEGER", "Počet objednávek"],
                    ],
                ),
            ),
            ("Kódy poboček", "Každá pobočka má kód složený ze zkratky města a pořadového čísla.", ""),
        ],
        [
            (
                1,
                cs_fact(
                    "Poznámka {t}: sloupec trzba_czk obsahuje tržbu včetně DPH v korunách.",
                    "Obsahuje sloupec trzba_czk DPH?",
                    "DPH",
                ),
            ),
            (
                2,
                cs_fact(
                    "Poznámka {t}: pobočka v Plzni má kód PLZ-01.",
                    "Jaký kód má pobočka v Plzni?",
                    "PLZ-01",
                ),
            ),
        ],
        ["provozni-postup-zalohovani", "obchodni-plan-cesko-2027"],
        lang="cs",
    ),
    MdDoc(
        "obchodni-plan-cesko-2027",
        "Obchodní plán pro Česko na rok 2027",
        "Jitka Horáková",
        "sales",
        1200,
        ["obchodní plán", "2027"],
        [
            ("Shrnutí", "Český trh roste rychleji než zbytek regionu střední Evropy.", ""),
            ("Cíle", "Plán stanoví dva hlavní cíle pro příští rok.", ""),
            ("Zákaznické segmenty", "Zaměříme se na maloobchod a distribuci.", ""),
            ("Rizika", "Hlavním rizikem je nedostatek konzultantů se znalostí češtiny.", ""),
        ],
        [
            (
                1,
                cs_fact(
                    "Cíl {t}: v roce 2027 chceme získat 25 nových zákazníků v Česku.",
                    "Kolik nových zákazníků v Česku chce firma získat v roce 2027?",
                    "25",
                ),
            ),
            (
                1,
                cs_fact(
                    "Cíl {t}: průměrná roční hodnota smlouvy má dosáhnout 1,2 milionu Kč.",
                    "Jakou průměrnou roční hodnotu smlouvy plán předpokládá?",
                    "1,2 milionu Kč",
                ),
            ),
        ],
        ["zapis-porada-2026-09-10", "datovy-slovnik-pobocky"],
        lang="cs",
    ),
]


def render_md(doc: MdDoc, seed: int) -> str:
    prose = Prose(seed, doc.lang)
    blocks: list[list[str]] = []
    for index, (_, lead, _) in enumerate(doc.sections):
        section = [lead]
        for fact_index, fact in doc.facts:
            if fact_index == index:
                section.append(prose.with_fact(doc.topic, fact.text))
        blocks.append(section)
    total = sum(words(p) for block in blocks for p in block)
    cursor = 0
    while total < doc.target:
        paragraph = prose.paragraph(doc.topic)
        blocks[cursor % len(blocks)].append(paragraph)
        total += words(paragraph)
        cursor += 1
    tags = ", ".join(doc.tags)
    related_heading = "Související dokumenty" if doc.lang == "cs" else "Related documents"
    titles = {d.name: d.title for d in EN_MD + CS_MD}
    out = [
        "---",
        f"title: {json.dumps(doc.title, ensure_ascii=False)}",
        f"owner: {json.dumps(doc.owner, ensure_ascii=False)}",
        f"updated: {doc.updated}",
        f"lang: {doc.lang}",
        f"tags: [{tags}]",
        "---",
        "",
        f"# {doc.title}",
        "",
    ]
    for (heading, _, extra), block in zip(doc.sections, blocks, strict=True):
        out += [f"## {heading}", ""]
        for paragraph in block:
            out += [paragraph, ""]
        if extra:
            out += [extra, ""]
    out += [f"## {related_heading}", ""]
    out += [f"- [{titles[name]}]({name}.md)" for name in doc.related]
    return "\n".join(out) + "\n"


def build_markdown() -> None:
    for offset, doc in enumerate(EN_MD + CS_MD):
        target = DOCS_DIR / doc.lang / f"{doc.name}.md"
        text = render_md(doc, SEED + offset)
        target.write_text(text, encoding="utf-8")
        register(target, "md", doc.lang, [fact for _, fact in doc.facts], doc.title, words=words(text), kind="markdown")


def png_bytes(fig: plt.Figure) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", metadata={"Software": None})
    plt.close(fig)
    return buf.getvalue()


def chart_region_revenue(title: str, notes: list[str] | None = None, *, size: tuple[float, float] = (8, 4.5)) -> bytes:
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.hashsalt": "kestrel"})
    fig, ax = plt.subplots(figsize=size, dpi=150 if notes is None else 100)
    values = [REGION_REVENUE[r] / 1_000_000 for r in REGIONS]
    bars = ax.bar(REGIONS, values, color=["#2f5d8a", "#3f7cb0", "#5a9bd0", "#7bb6e0", "#9fcbe8", "#e0833f"])
    for bar, value in zip(bars, values, strict=True):
        ax.text(bar.get_x() + bar.get_width() / 2, value + 0.05, f"{value:.2f}", ha="center", fontsize=10)
    ax.set_ylabel("Revenue, million EUR")
    ax.set_title(title, fontsize=14 if notes is None else 22, fontweight="bold")
    ax.spines[["top", "right"]].set_visible(False)
    ax.set_ylim(0, max(values) * 1.25)
    if notes:
        for index, note in enumerate(notes):
            fig.text(0.5, 0.09 - index * 0.06, note, ha="center", fontsize=24, fontweight="bold", color="#1b1b1b")
        fig.subplots_adjust(bottom=0.26, top=0.9)
    else:
        fig.tight_layout()
    return png_bytes(fig)


def chart_monthly_revenue() -> bytes:
    fig, ax = plt.subplots(figsize=(8, 4), dpi=150)
    months = list(MONTH_REVENUE)
    values = [MONTH_REVENUE[m] / 1_000_000 for m in months]
    prior = [4.91, 5.02, 5.44]
    ax.plot(months, values, marker="o", linewidth=2.5, label="2026", color="#2f5d8a")
    ax.plot(months, prior, marker="s", linewidth=2, linestyle="--", label="2025", color="#999999")
    ax.set_ylabel("Revenue, million EUR")
    ax.set_title("Monthly revenue, Q3 2026 against Q3 2025", fontweight="bold")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    return png_bytes(fig)


def chart_retention_flow() -> bytes:
    fig, ax = plt.subplots(figsize=(8, 2.6), dpi=150)
    steps = ["Collect", "Store in Ledger", "Archive", "Delete"]
    for index, label in enumerate(steps):
        ax.add_patch(plt.Rectangle((index * 2.6, 0), 2.0, 1.0, color="#3f7cb0"))
        ax.text(index * 2.6 + 1.0, 0.5, label, color="white", ha="center", va="center", fontsize=12, weight="bold")
        if index < len(steps) - 1:
            ax.annotate(
                "",
                xy=(index * 2.6 + 2.55, 0.5),
                xytext=(index * 2.6 + 2.05, 0.5),
                arrowprops={"arrowstyle": "->", "lw": 2},
            )
    ax.set_xlim(-0.2, 10.2)
    ax.set_ylim(-0.3, 1.3)
    ax.axis("off")
    ax.set_title("Data lifecycle under the retention policy", fontweight="bold")
    fig.tight_layout()
    return png_bytes(fig)


COMPANY_A = [
    "Varnel",
    "Brightwater",
    "Hollin",
    "Quarry",
    "Saltmarsh",
    "Ember",
    "Fenwick",
    "Larchmont",
    "Cobble",
    "Driftwood",
    "Harrow",
    "Juniper",
    "Kettle",
    "Moorland",
    "Orchard",
    "Pebble",
    "Rookery",
    "Sable",
    "Thistle",
    "Umber",
    "Wren",
    "Yarrow",
    "Alder",
    "Birch",
]
COMPANY_B = [
    "Home Goods",
    "Grocers",
    "Outdoor",
    "Pharmacy",
    "Hardware",
    "Books",
    "Garden Centres",
    "Cycleworks",
    "Pet Supplies",
    "Furniture",
    "Toys",
    "Sports",
    "Electronics",
    "Apparel",
    "Wholesale",
    "Kitchens",
]


def account_names(count: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    names: list[str] = []
    while len(names) < count:
        name = f"{rng.choice(COMPANY_A)} {rng.choice(COMPANY_B)}"
        if name not in names:
            names.append(name)
    return names


def reportlab_setup() -> None:
    from reportlab import rl_config
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    rl_config.invariant = 1
    for name, source in (("DejaVu", FONT_REGULAR), ("DejaVu-Bold", FONT_BOLD), ("DejaVu-Mono", FONT_MONO)):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(source)))


def pdf_styles() -> dict:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle

    base = ParagraphStyle("body", fontName="DejaVu", fontSize=10, leading=14.5, spaceAfter=7)
    return {
        "body": base,
        "title": ParagraphStyle("title", parent=base, fontName="DejaVu-Bold", fontSize=26, leading=32, spaceAfter=18),
        "subtitle": ParagraphStyle("subtitle", parent=base, fontSize=14, leading=20, textColor=colors.HexColor("#444")),
        "h1": ParagraphStyle(
            "h1",
            parent=base,
            fontName="DejaVu-Bold",
            fontSize=17,
            leading=22,
            spaceBefore=10,
            spaceAfter=10,
            textColor=colors.HexColor("#1f3b5a"),
        ),
        "h2": ParagraphStyle(
            "h2", parent=base, fontName="DejaVu-Bold", fontSize=12.5, leading=17, spaceBefore=8, spaceAfter=6
        ),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.5, leading=11, spaceAfter=0),
        "caption": ParagraphStyle("caption", parent=base, fontSize=8.5, leading=11, textColor=colors.HexColor("#555")),
    }


def pdf_table(rows: list[list[str]], widths: list[float], styles: dict, *, repeat: int = 1):
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    data = [[Paragraph(cell, styles["cell"]) for cell in row] for row in rows]
    table = Table(data, colWidths=widths, repeatRows=repeat)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dce6f0")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9aa9b8")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f8fb")]),
            ]
        )
    )
    return table


def pdf_document(path: Path, title: str, author: str, subject: str, footer: str):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate

    def on_page(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("DejaVu", 8)
        canvas.drawString(18 * mm, 10 * mm, footer)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, str(doc.page))
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
        author=author,
        subject=subject,
        creator="Kestrel Analytics document tooling",
        producer="Kestrel Analytics document tooling",
        invariant=1,
        lang="cs" if "cs" in path.parts else "en",
    )
    return doc, on_page


def eur(amount: int) -> str:
    return f"{amount:,} EUR"


def build_quarterly_report_pdf() -> None:
    from reportlab.lib.units import mm
    from reportlab.platypus import Image as RLImage
    from reportlab.platypus import PageBreak, Paragraph, Spacer

    reportlab_setup()
    styles = pdf_styles()
    prose = Prose(SEED + 101)
    facts = [
        Fact(
            "Q3 fact {t}: total Q3 2026 revenue was 18.42 million EUR.",
            "What was total Kestrel revenue in Q3 2026?",
            "18.42 million",
        ),
        Fact(
            "Q3 fact {t}: Kestrel's Q3 net revenue retention was 113.5 percent.",
            "What was Kestrel's net revenue retention in Q3 2026?",
            "113.5",
        ),
        Fact(
            "Q3 fact {t}: the Online region grew fastest, at 27.9 percent year over year.",
            "Which region grew fastest in Q3 2026?",
            "Online",
        ),
        Fact(
            "Q3 fact {t}: gross margin in Q3 was 71.2 percent.",
            "What was the gross margin in Q3 2026?",
            "71.2",
        ),
    ]
    path = DOCS_DIR / "en" / "kestrel-q3-2026-quarterly-report.pdf"
    doc, on_page = pdf_document(
        path,
        "Kestrel Analytics quarterly report Q3 2026",
        "Kestrel Analytics finance office",
        "Quarterly business report",
        "Kestrel Analytics | Quarterly report Q3 2026 | Internal",
    )
    width = doc.width
    story: list = [
        Spacer(1, 50 * mm),
        Paragraph("Kestrel Analytics", styles["subtitle"]),
        Paragraph("Quarterly report Q3 2026", styles["title"]),
        Paragraph(
            "July to September 2026. Prepared by the finance office for the board and all staff.", styles["subtitle"]
        ),
        Spacer(1, 12 * mm),
        Paragraph("Published 15 October 2026. Figures are unaudited.", styles["body"]),
        PageBreak(),
        Paragraph("Contents", styles["h1"]),
    ]
    sections = [
        "Executive summary",
        "Financial overview",
        "Regional performance",
        "Product lines",
        "Customers and retention",
        "Operations and reliability",
        "People and offices",
        "Risks and outlook",
        "Appendix A: largest accounts",
        "Appendix B: definitions",
    ]
    for index, name in enumerate(sections, start=1):
        story.append(Paragraph(f"{index}. {name}", styles["body"]))
    story.append(PageBreak())

    def section(name: str, topic: str, paragraphs: int, fact: Fact | None = None) -> None:
        story.append(Paragraph(name, styles["h1"]))
        if fact:
            story.append(Paragraph(prose.with_fact(topic, fact.text), styles["body"]))
        for text in prose.paragraphs(topic, paragraphs):
            story.append(Paragraph(text, styles["body"]))

    section("1. Executive summary", "finance", 3, facts[0])
    story.append(Paragraph(prose.with_fact("finance", facts[1].text), styles["body"]))
    kpis = [
        ["Indicator", "Q3 2026", "Q3 2025", "Change"],
        ["Revenue", "18.42 million EUR", "15.37 million EUR", "+19.8 percent"],
        ["Gross margin", "71.2 percent", "69.0 percent", "+2.2 points"],
        ["Net revenue retention", "113.5 percent", "109.1 percent", "+4.4 points"],
        ["Active customers", "342", "297", "+45"],
        ["Employees at quarter end", "219", "188", "+31"],
    ]
    story.append(pdf_table(kpis, [width * 0.34, width * 0.22, width * 0.22, width * 0.22], styles))
    story.append(Paragraph("Table 1. Key indicators.", styles["caption"]))
    story.append(PageBreak())
    section("2. Financial overview", "finance", 4, facts[3])
    month_rows = [["Month", "Revenue"]] + [[m, eur(v)] for m, v in MONTH_REVENUE.items()]
    month_rows.append(["Total", eur(sum(MONTH_REVENUE.values()))])
    story.append(pdf_table(month_rows, [width * 0.4, width * 0.3], styles))
    story.append(Paragraph("Table 2. Revenue by month.", styles["caption"]))
    story.append(RLImage(io.BytesIO(chart_monthly_revenue()), width=width, height=width / 2))
    story.append(Paragraph("Figure 1. Monthly revenue compared with the same quarter last year.", styles["caption"]))
    for text in prose.paragraphs("finance", 3):
        story.append(Paragraph(text, styles["body"]))
    story.append(PageBreak())
    story.append(Paragraph("3. Regional performance", styles["h1"]))
    story.append(Paragraph(prose.with_fact("finance", facts[2].text), styles["body"]))
    story.append(
        RLImage(io.BytesIO(chart_region_revenue("Q3 2026 revenue by region")), width=width, height=width * 4.5 / 8)
    )
    story.append(Paragraph("Figure 2. Revenue by region, million EUR.", styles["caption"]))
    region_rows = [["Region", "Revenue", "Growth year over year"]]
    region_rows += [[r, eur(REGION_REVENUE[r]), f"{REGION_GROWTH[r]} percent"] for r in REGIONS]
    region_rows.append(["Total", eur(sum(REGION_REVENUE.values())), "19.8 percent"])
    story.append(pdf_table(region_rows, [width * 0.3, width * 0.3, width * 0.3], styles))
    story.append(Paragraph("Table 3. Revenue by region.", styles["caption"]))
    for region in REGIONS:
        story.append(Paragraph(f"3.{REGIONS.index(region) + 1} {region}", styles["h2"]))
        for text in prose.paragraphs("sales", 3):
            story.append(Paragraph(text, styles["body"]))
    story.append(PageBreak())
    section("4. Product lines", "product", 4)
    product_rows = [["Product", "Revenue", "Share"]]
    total = sum(PRODUCT_REVENUE.values())
    product_rows += [[p, eur(v), f"{v * 100 / total:.1f} percent"] for p, v in PRODUCT_REVENUE.items()]
    story.append(pdf_table(product_rows, [width * 0.35, width * 0.3, width * 0.2], styles))
    story.append(Paragraph("Table 4. Revenue by product line.", styles["caption"]))
    for product in PRODUCT_REVENUE:
        story.append(Paragraph(product, styles["h2"]))
        for text in prose.paragraphs("product", 3):
            story.append(Paragraph(text, styles["body"]))
    story.append(PageBreak())
    section("5. Customers and retention", "sales", 6)
    section("6. Operations and reliability", "ops", 5)
    availability = [["Service", "July", "August", "September"]]
    availability += [
        ["Kestrel Pulse", "99.97 percent", "99.91 percent", "99.94 percent"],
        ["Forecast API", "99.99 percent", "99.95 percent", "99.98 percent"],
        ["Hopper ingest", "99.93 percent", "99.88 percent", "99.95 percent"],
        ["Beacon alerting", "99.99 percent", "99.78 percent", "99.99 percent"],
    ]
    story.append(pdf_table(availability, [width * 0.31, width * 0.23, width * 0.23, width * 0.23], styles))
    story.append(Paragraph("Table 5. Monthly availability.", styles["caption"]))
    story.append(PageBreak())
    section("7. People and offices", "people", 6)
    section("8. Risks and outlook", "finance", 6)
    story.append(PageBreak())
    story.append(Paragraph("9. Appendix A: largest accounts", styles["h1"]))
    story.append(Paragraph("Annual contract value of the largest accounts at the end of the quarter.", styles["body"]))
    rng = random.Random(SEED + 102)
    names = ["Northwind Outfitters"] + account_names(219, SEED + 103)
    values = [486_000] + sorted((rng.randint(18, 470) * 1000 for _ in names[1:]), reverse=True)
    account_rows = [["Rank", "Account", "Region", "Annual contract value"]]
    for rank, (name, value) in enumerate(zip(names, values, strict=True), start=1):
        region = "North" if rank == 1 else rng.choice(REGIONS)
        account_rows.append([str(rank), name, region, eur(value)])
    story.append(pdf_table(account_rows, [width * 0.1, width * 0.45, width * 0.18, width * 0.27], styles))
    story.append(PageBreak())
    story.append(Paragraph("10. Appendix B: definitions", styles["h1"]))
    definitions = [
        ("Net revenue retention", "Recurring revenue from customers active a year ago, divided by their revenue then."),
        ("Gross margin", "Revenue minus hosting, support and third-party costs, divided by revenue."),
        ("Active customer", "A customer with at least one paid subscription on the last day of the quarter."),
        ("Availability", "Share of minutes in the month in which the service answered health checks."),
    ]
    for term, meaning in definitions:
        story.append(Paragraph(f"<b>{term}.</b> {meaning}", styles["body"]))
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    register(path, "pdf", "en", facts, "Kestrel Analytics quarterly report Q3 2026", kind="report")


def build_czech_report_pdf() -> None:
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, Spacer

    reportlab_setup()
    styles = pdf_styles()
    prose = Prose(SEED + 111, "cs")
    facts = [
        cs_fact(
            "Údaj {t}: tržby české pobočky ve třetím čtvrtletí dosáhly 38,6 milionu Kč.",
            "Jakých tržeb dosáhla česká pobočka ve třetím čtvrtletí?",
            "38,6",
        ),
        cs_fact(
            "Údaj {t}: počet aktivních zákazníků v Česku vzrostl na 47.",
            "Na kolik vzrostl počet aktivních zákazníků v Česku?",
            "47",
        ),
    ]
    path = DOCS_DIR / "cs" / "ctvrtletni-zprava-q3-2026.pdf"
    doc, on_page = pdf_document(
        path,
        "Čtvrtletní zpráva české pobočky, 3. čtvrtletí 2026",
        "Kestrel Analytics, pražská pobočka",
        "Čtvrtletní zpráva",
        "Kestrel Analytics | Čtvrtletní zpráva české pobočky | Interní",
    )
    width = doc.width
    story: list = [
        Spacer(1, 40 * mm),
        Paragraph("Kestrel Analytics, pražská pobočka", styles["subtitle"]),
        Paragraph("Čtvrtletní zpráva za 3. čtvrtletí 2026", styles["title"]),
        Paragraph(
            "Červenec až září 2026. Připravilo finanční oddělení ve spolupráci s vedením pobočky.", styles["subtitle"]
        ),
        PageBreak(),
    ]
    chapters = [
        ("1. Shrnutí", facts[0]),
        ("2. Zákazníci", facts[1]),
        ("3. Provoz a spolehlivost", None),
        ("4. Lidé a kancelář", None),
        ("5. Výhled na příští čtvrtletí", None),
    ]
    for heading, fact in chapters:
        story.append(Paragraph(heading, styles["h1"]))
        if fact:
            story.append(Paragraph(prose.with_fact("ops", fact.text), styles["body"]))
        for text in prose.paragraphs("ops", 6):
            story.append(Paragraph(text, styles["body"]))
        if heading.startswith("1."):
            rows = [
                ["Ukazatel", "3. čtvrtletí 2026", "3. čtvrtletí 2025"],
                ["Tržby", "38,6 milionu Kč", "31,2 milionu Kč"],
                ["Aktivní zákazníci", "47", "39"],
                ["Zaměstnanci", "58", "51"],
            ]
            story.append(pdf_table(rows, [width * 0.4, width * 0.3, width * 0.3], styles))
            story.append(Paragraph("Tabulka 1. Hlavní ukazatele české pobočky.", styles["caption"]))
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    register(path, "pdf", "cs", facts, "Čtvrtletní zpráva české pobočky, 3. čtvrtletí 2026", kind="report")


def docx_new(title: str, lang: str):
    from docx import Document

    document = Document()
    props = document.core_properties
    props.author = "Kestrel Analytics"
    props.last_modified_by = "Kestrel Analytics"
    props.title = title
    props.subject = "Policy"
    props.language = "cs-CZ" if lang == "cs" else "en-GB"
    props.created = FIXED_NAIVE
    props.modified = FIXED_NAIVE
    props.revision = 1
    return document


def docx_table(document, rows: list[list[str]]) -> None:
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            cell = table.cell(r, c)
            cell.text = value
            if r == 0:
                for run in cell.paragraphs[0].runs:
                    run.bold = True


def build_policy_docx() -> None:
    from docx.shared import Inches

    facts = [
        Fact(
            "Policy rule {t}: raw event data is retained for 400 days and then deleted.",
            "How long is raw event data retained?",
            "400 days",
        ),
        Fact(
            "Policy rule {t}: the data protection officer is Selma Okafor.",
            "Who is the data protection officer?",
            "Selma Okafor",
        ),
        Fact(
            "Policy rule {t}: database backups are encrypted and kept for 35 days.",
            "How long are database backups kept?",
            "35 days",
            where="table",
        ),
    ]
    prose = Prose(SEED + 201)
    title = "Data retention and deletion policy"
    document = docx_new(title, "en")
    document.add_heading(title, 0)
    document.add_paragraph("Kestrel Analytics. Version 3.1, effective 1 September 2026. Owner: security working group.")
    document.add_heading("1. Purpose", 1)
    document.add_paragraph(prose.paragraph("security"))
    document.add_paragraph(prose.paragraph("security"))
    document.add_heading("2. Scope", 1)
    document.add_paragraph("This policy applies to:")
    for item in [
        "customer data stored in the Ledger warehouse",
        "raw events collected by Hopper feeds",
        "exports, reports and backups derived from customer data",
        "employee records held by the people team",
    ]:
        document.add_paragraph(item, style="List Bullet")
    document.add_paragraph(prose.paragraph("data"))
    document.add_heading("3. Roles and responsibilities", 1)
    document.add_paragraph(prose.with_fact("security", facts[1].text))
    document.add_paragraph(prose.paragraph("security"))
    document.add_heading("4. Retention schedule", 1)
    document.add_paragraph(prose.with_fact("data", facts[0].text))
    docx_table(
        document,
        [
            ["Data category", "Retention", "Owner"],
            ["Raw events", "400 days", "Data engineering"],
            ["Aggregated metrics", "Contract term plus 1 year", "Data engineering"],
            ["Customer exports", "30 days", "Support"],
            ["Database backups", facts[2].text, "Platform team"],
            ["Support tickets", "3 years", "Support"],
            ["Employee records", "As required by local law", "People team"],
        ],
    )
    document.add_paragraph("")
    document.add_picture(io.BytesIO(chart_retention_flow()), width=Inches(6))
    document.add_paragraph("Figure 1. The data lifecycle under this policy.")
    document.add_heading("5. Deletion procedure", 1)
    for step in [
        "The owner confirms that the retention period has ended.",
        "The platform team schedules the deletion job in the change calendar.",
        "The deletion job runs and writes a deletion record to the audit log.",
        "The security working group samples deletion records every quarter.",
    ]:
        document.add_paragraph(step, style="List Number")
    for text in prose.paragraphs("security", 4):
        document.add_paragraph(text)
    document.add_heading("6. Exceptions", 1)
    for text in prose.paragraphs("security", 3):
        document.add_paragraph(text)
    document.add_heading("7. Review", 1)
    for text in prose.paragraphs("people", 3):
        document.add_paragraph(text)
    path = DOCS_DIR / "en" / "data-retention-policy.docx"
    document.save(path)
    normalize_zip(path, core_xml="docProps/core.xml")
    register(path, "docx", "en", facts, title, kind="policy")


def build_czech_policy_docx() -> None:
    facts = [
        cs_fact(
            "Pravidlo {t}: osobní údaje zákazníků se uchovávají nejdéle 3 roky po skončení smlouvy.",
            "Jak dlouho se uchovávají osobní údaje zákazníků po skončení smlouvy?",
            "3 roky",
        ),
        cs_fact(
            "Pravidlo {t}: pověřenkyní pro ochranu osobních údajů je Jitka Horáková.",
            "Kdo je pověřenkyní pro ochranu osobních údajů?",
            "Jitka Horáková",
        ),
    ]
    prose = Prose(SEED + 211, "cs")
    title = "Směrnice o ochraně osobních údajů"
    document = docx_new(title, "cs")
    document.add_heading(title, 0)
    document.add_paragraph("Kestrel Analytics, pražská pobočka. Verze 2.0, platná od 1. září 2026.")
    document.add_heading("1. Účel směrnice", 1)
    document.add_paragraph(prose.paragraph("security"))
    document.add_heading("2. Odpovědnosti", 1)
    document.add_paragraph(prose.with_fact("security", facts[1].text))
    document.add_heading("3. Doby uchovávání", 1)
    document.add_paragraph(prose.with_fact("security", facts[0].text))
    docx_table(
        document,
        [
            ["Kategorie údajů", "Doba uchovávání", "Vlastník"],
            ["Osobní údaje zákazníků", "3 roky po skončení smlouvy", "Obchodní tým"],
            ["Záznamy o přístupech", "1 rok", "Bezpečnostní skupina"],
            ["Účetní doklady", "10 let", "Finanční oddělení"],
        ],
    )
    document.add_heading("4. Postup při výmazu", 1)
    for step in [
        "Vlastník potvrdí konec doby uchovávání.",
        "Tým platformy naplánuje výmaz.",
        "Výmaz se zapíše do auditního záznamu.",
    ]:
        document.add_paragraph(step, style="List Number")
    for text in prose.paragraphs("security", 5):
        document.add_paragraph(text)
    path = DOCS_DIR / "cs" / "smernice-ochrana-udaju.docx"
    document.save(path)
    normalize_zip(path, core_xml="docProps/core.xml")
    register(path, "docx", "cs", facts, title, kind="policy")


def build_qbr_pptx() -> None:
    from pptx import Presentation
    from pptx.util import Inches, Pt

    facts = [
        Fact(
            "Result {t}: the pilot reduced stockouts in the 14 pilot stores by 18 percent.",
            "By how much did the pilot reduce stockouts?",
            "18 percent",
        ),
        Fact(
            "Proposal {t}: the expansion adds 60 stores in the first half of 2027.",
            "How many stores does the proposed expansion add?",
            "60 stores",
        ),
        Fact(
            "Speaker note {t}: mention that Northwind asked for a Czech-language dashboard.",
            "What did Northwind ask for according to the speaker notes?",
            "Czech-language dashboard",
            where="notes",
        ),
    ]
    prose = Prose(SEED + 301)
    prs = Presentation()
    props = prs.core_properties
    props.author = "Kestrel Analytics"
    props.last_modified_by = "Kestrel Analytics"
    props.title = "Northwind Outfitters QBR, Q3 2026"
    props.created = FIXED_NAIVE
    props.modified = FIXED_NAIVE
    props.revision = 1

    def notes(slide, extra: str | None = None) -> None:
        text = prose.paragraph("sales", 3, 4)
        slide.notes_slide.notes_text_frame.text = f"{extra} {text}" if extra else text

    def bullets(title: str, items: list[str], note: str | None = None) -> None:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        body = slide.placeholders[1].text_frame
        body.text = items[0]
        for item in items[1:]:
            body.add_paragraph().text = item
        for paragraph in body.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(18)
        notes(slide, note)

    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "Northwind Outfitters quarterly business review"
    slide.placeholders[1].text = "Q3 2026 | Lisbon, 24 September 2026 | Kestrel Analytics"
    notes(slide)
    bullets(
        "Agenda",
        [
            "Pilot recap",
            "Measured results",
            "Forecast accuracy",
            "Expansion proposal",
            "Commercial options",
            "Timeline and next steps",
        ],
    )
    bullets(
        "Pilot recap",
        [
            "14 stores in the North region",
            "Outdoor footwear category",
            "Kestrel Forecast and Kestrel Pulse",
            "Sponsor: Dana Whitfield",
        ],
    )
    bullets(
        "Measured results",
        [facts[0].text, "Inventory held flat across the pilot period", "Planners adopted the weekly Pulse report"],
    )
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Pilot metrics by month"
    rows = [
        ["Metric", "July", "August", "September"],
        ["Forecast accuracy", "88.9 percent", "90.4 percent", "91.6 percent"],
        ["Stockout rate", "6.1 percent", "5.4 percent", "5.0 percent"],
        ["Stores live", "14", "14", "14"],
        ["Weekly active planners", "21", "27", "31"],
    ]
    shape = slide.shapes.add_table(len(rows), 4, Inches(0.5), Inches(1.6), Inches(9), Inches(3))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            shape.table.cell(r, c).text = value
    notes(slide)
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Revenue context: Kestrel regions"
    slide.shapes.add_picture(
        io.BytesIO(chart_region_revenue("Q3 2026 revenue by region")), Inches(0.8), Inches(1.5), width=Inches(8.4)
    )
    notes(slide)
    bullets(
        "Forecast accuracy",
        [
            "Pilot accuracy reached 91.6 percent in September",
            "Largest gains on promotional weeks",
            "New stores still rely on similar-store models",
        ],
    )
    bullets(
        "Store rollout experience",
        [
            "Feeds connected in under two weeks",
            "No changes to the point-of-sale system",
            "Training delivered in two sessions",
        ],
    )
    bullets("Expansion proposal", [facts[1].text, "All regions except Online", "Same team and support model"])
    bullets(
        "Commercial options",
        ["Option A: Forecast only", "Option B: Forecast with Pulse", "Option C: Forecast, Pulse and managed Ingest"],
    )
    bullets(
        "Timeline",
        ["October: agree scope", "November: contract", "January: first 20 stores", "March: remaining 40 stores"],
    )
    bullets(
        "Risks",
        [
            "Store data quality in the South region",
            "Planner capacity during peak season",
            "Decision timing before the renewal",
        ],
    )
    bullets(
        "Support model",
        ["Named customer success lead", "Monthly steering meeting", "Shared incident channel"],
        note=facts[2].text,
    )
    bullets(
        "Next steps",
        [
            "Northwind confirms scope by 9 October 2026",
            "Kestrel sends the revised proposal",
            "Joint planning workshop in November",
        ],
    )
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "Thank you"
    slide.placeholders[1].text = "Questions and discussion"
    notes(slide)
    path = DOCS_DIR / "en" / "northwind-qbr-q3-2026.pptx"
    prs.save(path)
    normalize_zip(path, core_xml="docProps/core.xml")
    register(path, "pptx", "en", facts, "Northwind Outfitters QBR, Q3 2026", kind="deck", pages=len(prs.slides))


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def cents(values) -> str:
    return str(int(sum((money(v) for v in values), Decimal(0)) * 100))


def build_workbook_xlsx() -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    facts = [
        Fact(
            "Workbook note {t}: the Summary sheet totals were reconciled with Ledger on 2 September 2026.",
            "When were the Summary sheet totals reconciled with Ledger?",
            "2 September 2026",
            where="sheet:Notes",
        ),
        Fact(
            "Flagged order {t}: order KO-102417 was refunded in full.",
            "Which order was refunded in full?",
            "KO-102417",
            where="sheet:Orders",
        ),
    ]
    rng = random.Random(SEED + 401)
    wb = Workbook()
    wb.properties.creator = "Kestrel Analytics"
    wb.properties.lastModifiedBy = "Kestrel Analytics"
    wb.properties.title = "Kestrel operations workbook"
    wb.properties.created = FIXED_NAIVE
    wb.properties.modified = FIXED_NAIVE
    orders = wb.active
    orders.title = "Orders"
    header = [
        "order_id",
        "order_date",
        "region",
        "product_line",
        "units",
        "unit_price_eur",
        "revenue_eur",
        "margin_pct",
        "note",
    ]
    orders.append(header)
    lines = list(PRODUCT_REVENUE)
    revenues: list[Decimal] = []
    online = 0
    per_region: dict[str, list[Decimal]] = {r: [] for r in REGIONS}
    start = date(2026, 7, 1)
    for index in range(3000):
        order_id = f"KO-{100001 + index}"
        region = rng.choice(REGIONS)
        units = rng.randint(1, 40)
        price = money(Decimal(rng.randint(1900, 48000)) / 100)
        revenue = money(price * units)
        margin = Decimal(rng.randint(550, 820)) / 10
        note = facts[1].text if order_id == "KO-102417" else None
        orders.append(
            [
                order_id,
                start + timedelta(days=index % 92),
                region,
                rng.choice(lines),
                units,
                float(price),
                float(revenue),
                float(margin),
                note,
            ]
        )
        revenues.append(revenue)
        per_region[region].append(revenue)
        online += region == "Online"
    for row in orders.iter_rows(min_row=2, min_col=2, max_col=2):
        row[0].number_format = "yyyy-mm-dd"
    for cell in orders[1]:
        cell.font = Font(bold=True)
    summary = wb.create_sheet("Summary")
    summary.append(["region", "orders", "revenue_eur", "share_pct"])
    total = sum(revenues, Decimal(0))
    for region in REGIONS:
        region_total = sum(per_region[region], Decimal(0))
        summary.append(
            [
                region,
                len(per_region[region]),
                float(region_total),
                float((region_total * 100 / total).quantize(Decimal("0.1"))),
            ]
        )
    summary.append(["Total", len(revenues), float(total), 100.0])
    notes = wb.create_sheet("Notes")
    notes.append(["topic", "note"])
    notes.append(["Source", "Orders are exported from Ledger every Monday; values are pasted as values, not formulas."])
    notes.append(["Reconciliation", facts[0].text])
    notes.append(["Owner", "Finance office, with the data engineering group as reviewer."])
    path = DOCS_DIR / "en" / "kestrel-operations-workbook.xlsx"
    wb.save(path)
    normalize_zip(path, core_xml="docProps/core.xml")
    register(
        path,
        "xlsx",
        "en",
        facts,
        "Kestrel operations workbook",
        kind="workbook",
        sheets=["Orders", "Summary", "Notes"],
        rows=3000,
        columns=header,
        checks=[
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "3000"},
            {"sql": "SELECT CAST(ROUND(SUM(revenue_eur) * 100) AS BIGINT) FROM {table}", "expect": cents(revenues)},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE region = 'Online'", "expect": str(online)},
        ],
    )


def html_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_dashboard_html() -> None:
    facts = [
        Fact(
            "Operations fact {t}: median ingest latency in September was 4.2 minutes.",
            "What was the median ingest latency in September?",
            "4.2 minutes",
        ),
        Fact(
            "Operations fact {t}: Beacon sent 1,946 alerts in September, 38 of them critical.",
            "How many alerts did Beacon send in September?",
            "1,946",
        ),
        Fact(
            "Operations fact {t}: the September availability of Kestrel Pulse was 99.94 percent.",
            "What was the September availability of Kestrel Pulse?",
            "99.94",
        ),
    ]
    prose = Prose(SEED + 501)
    cards = [
        ("Median ingest latency", "4.2 min"),
        ("Alerts sent", "1,946"),
        ("Critical alerts", "38"),
        ("Pulse availability", "99.94%"),
    ]
    rows = [
        ("Hopper", "Ingest scheduler", "99.95%", "3", "Kwame Osei"),
        ("Ledger", "Warehouse", "99.98%", "1", "Tomas Reyes"),
        ("Pulse", "Dashboards", "99.94%", "2", "Ines Carvalho"),
        ("Beacon", "Alerting", "99.99%", "0", "Kwame Osei"),
        ("Atlas", "Catalog", "99.97%", "1", "Priya Natarajan"),
    ]
    sections = [
        ("Summary", [prose.with_fact("ops", facts[0].text), prose.paragraph("ops")]),
        ("Alerting", [prose.with_fact("ops", facts[1].text), prose.paragraph("ops"), prose.paragraph("ops")]),
        ("Availability", [prose.with_fact("ops", facts[2].text), prose.paragraph("ops")]),
        ("Capacity", prose.paragraphs("ops", 3)),
        ("Changes and incidents", prose.paragraphs("ops", 3)),
        ("Next month", prose.paragraphs("product", 2)),
    ]
    parts = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Kestrel operations report, September 2026</title>",
        '<meta name="author" content="Kestrel Analytics platform team">',
        "<style>",
        "body{font-family:system-ui,sans-serif;margin:0;background:#f6f8fa;color:#1d2733}",
        "header{background:#1f3b5a;color:#fff;padding:24px 32px}",
        "main{max-width:960px;margin:0 auto;padding:24px 16px}",
        ".cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}",
        ".card{background:#fff;border-radius:8px;padding:16px;box-shadow:0 1px 2px rgba(0,0,0,.08)}",
        ".card b{display:block;font-size:28px}",
        "table{border-collapse:collapse;width:100%;background:#fff}",
        "th,td{border:1px solid #d0d7de;padding:6px 10px;text-align:left}",
        "footer{color:#57606a;font-size:13px;padding:24px 32px}",
        "</style>",
        "</head>",
        "<body>",
        "<header><h1>Kestrel operations report</h1><p>September 2026, prepared by the platform team</p></header>",
        "<main>",
        '<section class="cards">',
    ]
    parts += [f'<div class="card"><span>{label}</span><b>{value}</b></div>' for label, value in cards]
    parts.append("</section>")
    for heading, paragraphs in sections:
        parts.append(f"<section><h2>{heading}</h2>")
        parts += [f"<p>{html_escape(p)}</p>" for p in paragraphs]
        if heading == "Availability":
            parts.append(
                "<table><thead><tr><th>Service</th><th>Role</th><th>Availability</th>"
                "<th>Incidents</th><th>Owner</th></tr></thead><tbody>"
            )
            parts += ["<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows]
            parts.append("</tbody></table>")
        parts.append("</section>")
    parts += [
        "</main>",
        (
            '<footer>Internal report. See the <a href="architecture-overview.md">architecture overview</a> and the '
            '<a href="handbook-on-call.md">on-call handbook</a>.</footer>'
        ),
        "</body>",
        "</html>",
    ]
    path = DOCS_DIR / "en" / "q3-operations-dashboard.html"
    text = "\n".join(parts) + "\n"
    path.write_text(text, encoding="utf-8")
    register(
        path,
        "html",
        "en",
        facts,
        "Kestrel operations report, September 2026",
        kind="report",
        words=words(re.sub(r"<[^>]+>", " ", text)),
    )


def build_memo_rtf() -> None:
    facts = [
        Fact(
            "Memo item {t}: the Lisbon office moves to a new building on 2 November 2026.",
            "When does the Lisbon office move to a new building?",
            "2 November 2026",
        ),
        Fact(
            "Memo item {t}: the company offsite takes place in Sintra from 11 to 13 March 2027.",
            "Where does the company offsite take place?",
            "Sintra",
        ),
    ]
    prose = Prose(SEED + 601)
    paragraphs = [
        "Dear colleagues,",
        prose.paragraph("people"),
        prose.with_fact("people", facts[0].text),
        prose.paragraph("finance"),
        prose.with_fact("people", facts[1].text),
        prose.paragraph("product"),
        prose.paragraph("people"),
        "Thank you for a strong quarter.",
        "Mara Lindqvist, Chief Executive Officer",
    ]
    out = [
        r"{\rtf1\ansi\ansicpg1252\deff0",
        r"{\fonttbl{\f0\fswiss Helvetica;}{\f1\froman Times New Roman;}}",
        (
            r"{\info{\title Memo from the CEO}{\author Mara Lindqvist}{\company Kestrel Analytics}"
            r"{\creatim\yr2026\mo9\dy15\hr9\min0}}"
        ),
        r"\paperw11906\paperh16838\margl1440\margr1440",
        r"\f0\fs22",
        r"{\pard\b\fs32 Memo: company update, 15 September 2026\par}",
        r"{\pard\i From: Mara Lindqvist. To: all staff.\par}",
        r"\pard\sa200",
    ]
    for paragraph in paragraphs:
        out.append(paragraph.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}") + r"\par")
    out.append("}")
    path = DOCS_DIR / "en" / "ceo-memo-2026-09-15.rtf"
    path.write_text("\n".join(out) + "\n", encoding="ascii")
    register(path, "rtf", "en", facts, "Memo: company update, 15 September 2026", kind="memo")


def build_field_guide_epub() -> None:
    facts = [
        Fact(
            "Guide note {t}: the guide recommends at least 104 weeks of history for seasonal models.",
            "How many weeks of history does the guide recommend for seasonal models?",
            "104 weeks",
            where="chapter-1",
        ),
        Fact(
            "Guide note {t}: the error metric Kestrel reports by default is weighted MAPE.",
            "Which error metric does Kestrel report by default?",
            "weighted MAPE",
            where="chapter-2",
        ),
        Fact(
            "Guide note {t}: the worked example in chapter three forecasts demand for the Trailhead 40 backpack.",
            "Which product does the worked example in chapter three forecast?",
            "Trailhead 40",
            where="chapter-3",
        ),
    ]
    prose = Prose(SEED + 701)
    chapters = [
        ("Chapter 1. Why history matters", facts[0], "data"),
        ("Chapter 2. Measuring forecast error", facts[1], "product"),
        ("Chapter 3. A worked example", facts[2], "sales"),
    ]
    uid = "urn:uuid:6f1c2d7e-4b8a-4c1e-9a53-1d2e3f405060"
    members: list[tuple[str, bytes]] = [
        ("mimetype", b"application/epub+zip"),
        (
            "META-INF/container.xml",
            (
                b'<?xml version="1.0" encoding="UTF-8"?>\n<container version="1.0" '
                b'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n<rootfiles><rootfile '
                b'full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n</container>\n'
            ),
        ),
    ]
    manifest_items = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    ]
    spine = []
    nav_points = []
    nav_items = []
    total_words = 0
    for index, (title, fact, topic) in enumerate(chapters, start=1):
        body = [prose.paragraph(topic), prose.with_fact(topic, fact.text)] + prose.paragraphs(topic, 12)
        total_words += sum(words(p) for p in body)
        xhtml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">\n'
            f"<head><title>{title}</title></head>\n<body>\n<h1>{title}</h1>\n"
            + "\n".join(f"<p>{html_escape(p)}</p>" for p in body)
            + "\n</body>\n</html>\n"
        )
        name = f"chapter-{index}.xhtml"
        members.append((f"OEBPS/{name}", xhtml.encode("utf-8")))
        manifest_items.append(f'<item id="ch{index}" href="{name}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="ch{index}"/>')
        nav_items.append(f'<li><a href="{name}">{title}</a></li>')
        nav_points.append(
            f'<navPoint id="np{index}" playOrder="{index}"><navLabel><text>{title}</text></navLabel>'
            f'<content src="{name}"/></navPoint>'
        )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="en">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:identifier id="bookid">{uid}</dc:identifier>\n'
        "<dc:title>A field guide to demand forecasting</dc:title>\n"
        "<dc:creator>Kestrel Analytics</dc:creator>\n<dc:language>en</dc:language>\n"
        "<dc:date>2026-09-01</dc:date>\n"
        '<meta property="dcterms:modified">2026-10-01T08:00:00Z</meta>\n'
        "</metadata>\n<manifest>\n" + "\n".join(manifest_items) + "\n</manifest>\n"
        '<spine toc="ncx">\n' + "\n".join(spine) + "\n</spine>\n</package>\n"
    )
    nav = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en">\n'
        "<head><title>Contents</title></head>\n<body>\n"
        '<nav epub:type="toc"><h1>Contents</h1><ol>' + "".join(nav_items) + "</ol></nav>\n</body>\n</html>\n"
    )
    ncx = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        f'<head><meta name="dtb:uid" content="{uid}"/></head>\n'
        "<docTitle><text>A field guide to demand forecasting</text></docTitle>\n"
        "<navMap>" + "".join(nav_points) + "</navMap>\n</ncx>\n"
    )
    members += [("OEBPS/content.opf", opf.encode()), ("OEBPS/nav.xhtml", nav.encode()), ("OEBPS/toc.ncx", ncx.encode())]
    path = DOCS_DIR / "en" / "field-guide-demand-forecasting.epub"
    write_zip(path, members, stored_first="mimetype")
    register(
        path,
        "epub",
        "en",
        facts,
        "A field guide to demand forecasting",
        kind="book",
        words=total_words,
        chapters=len(chapters),
    )


def build_renewal_eml() -> None:
    facts = [
        Fact(
            "Thread note {t}: Northwind asked for a three-year renewal with a 6 percent discount.",
            "What discount did Northwind ask for in the renewal thread?",
            "6 percent",
        ),
        Fact(
            "Thread note {t}: the revised proposal is due on 9 October 2026.",
            "When is the revised renewal proposal due?",
            "9 October 2026",
        ),
        Fact(
            "Attachment note {t}: option B bundles Kestrel Pulse at 92,000 EUR per year.",
            "What does option B cost per year?",
            "92,000",
            where="attachment",
        ),
    ]
    prose = Prose(SEED + 801)
    body = "\n\n".join(
        [
            "Hi Dana,",
            "Thank you for the call yesterday. " + prose.with_fact("sales", facts[0].text),
            prose.with_fact("sales", facts[1].text),
            prose.paragraph("sales"),
            "The attached sheet lists the three commercial options we discussed.",
            "Best regards,\nJonah Achterberg\nAccount Director, Kestrel Analytics",
            "> On 22 September 2026, Dana Whitfield wrote:\n> "
            + "\n> ".join(re.findall(r".{1,70}(?:\s|$)", prose.paragraph("sales"))),
        ]
    )
    html_body = "".join(f"<p>{html_escape(p)}</p>" for p in body.split("\n\n"))
    sheet = io.StringIO()
    csv.writer(sheet, lineterminator="\n").writerows(
        [
            ["option", "products", "annual_price_eur", "term_years", "note"],
            ["A", "Kestrel Forecast", 410000, 3, ""],
            ["B", "Kestrel Forecast and Kestrel Pulse", 92000, 3, facts[2].text],
            ["C", "Forecast + Pulse + managed Ingest", 538000, 3, "Includes 20 managed feeds"],
        ]
    )
    attachment = sheet.getvalue()
    msg = EmailMessage(policy=email_default_policy)
    msg["From"] = "Jonah Achterberg <jonah.achterberg@example.com>"
    msg["To"] = "Dana Whitfield <dana.whitfield@example.com>"
    msg["Cc"] = "Mara Lindqvist <mara.lindqvist@example.com>"
    msg["Subject"] = "Re: Northwind renewal options"
    msg["Date"] = "Wed, 23 Sep 2026 09:14:00 +0000"
    msg["Message-ID"] = "<renewal-options-3@mail.example.com>"
    msg["In-Reply-To"] = "<renewal-options-2@mail.example.com>"
    msg["References"] = "<renewal-options-1@mail.example.com> <renewal-options-2@mail.example.com>"
    wrapped = "\n".join(
        "\n".join(piece.rstrip() for piece in re.findall(r".{1,76}(?:\s|$)", line)) if len(line) > 76 else line
        for line in body.split("\n")
    )
    msg.set_content(wrapped, cte="7bit")
    msg.add_alternative(f"<html><body>{html_body}</body></html>", subtype="html")
    msg.add_attachment(attachment.encode(), maintype="text", subtype="csv", filename="renewal-options.csv")
    msg.set_boundary("=====kestrel-mixed-0001=====")
    for part in msg.walk():
        if part.is_multipart() and part is not msg:
            part.set_boundary("=====kestrel-alt-0001=====")
    path = DOCS_DIR / "en" / "northwind-renewal-thread.eml"
    path.write_bytes(msg.as_bytes())
    register(
        path, "eml", "en", facts, "Re: Northwind renewal options", kind="email", attachments=["renewal-options.csv"]
    )


def build_logs_txt() -> None:
    facts = [
        Fact(
            "Log note {t}: worker ingest-07 restarted after the memory limit of 6 GiB was reached.",
            "What memory limit did worker ingest-07 reach?",
            "6 GiB",
        ),
        Fact(
            "Log note {t}: the backfill for Bluefin Grocers finished with 1,284,090 rows.",
            "How many rows did the Bluefin Grocers backfill finish with?",
            "1,284,090",
        ),
    ]
    rng = random.Random(SEED + 901)
    customers = [
        "northwind-outfitters",
        "bluefin-grocers",
        "tallgrass-mobility",
        "oakridge-cycleworks",
        "marrow-and-pine",
    ]
    templates = [
        ("INFO", "job started job_id={job} customer={cust} feed={feed}"),
        ("INFO", "job finished job_id={job} customer={cust} rows={rows} duration_ms={ms}"),
        ("INFO", "batch handed to ledger-intake batch_id={batch} rows={rows}"),
        ("DEBUG", "heartbeat queue_depth={depth} in_flight={flight}"),
        ("WARN", "slow source response customer={cust} feed={feed} wait_ms={ms}"),
        ("WARN", "retrying job job_id={job} attempt={attempt} reason=timeout"),
        ("ERROR", "job failed job_id={job} customer={cust} reason=schema_mismatch column=order_total"),
        ("INFO", "checkpoint written job_id={job} offset={offset}"),
    ]
    feeds = ["orders", "inventory", "stores", "web_sessions", "returns"]
    lines = []
    moment = datetime(2026, 9, 14, 0, 0, 0, tzinfo=UTC)
    planted = {700: facts[0].text, 1900: facts[1].text}
    for index in range(2600):
        moment += timedelta(seconds=rng.randint(1, 60))
        worker = f"ingest-{rng.randint(1, 12):02d}"
        if index in planted:
            level, message = "WARN" if index == 700 else "INFO", f'note="{planted[index]}"'
            worker = "ingest-07" if index == 700 else worker
        else:
            level, template = rng.choice(templates)
            message = template.format(
                job=f"hj-{rng.randint(100000, 999999)}",
                cust=rng.choice(customers),
                feed=rng.choice(feeds),
                rows=rng.randint(10, 250000),
                ms=rng.randint(40, 90000),
                batch=f"b-{rng.randint(10000, 99999)}",
                depth=rng.randint(0, 4200),
                flight=rng.randint(0, 48),
                attempt=rng.randint(2, 3),
                offset=rng.randint(1000, 9_000_000),
            )
        lines.append(f"{moment:%Y-%m-%dT%H:%M:%SZ} {level:<5} hopper-worker[{worker}] {message}")
    path = DOCS_DIR / "en" / "ingest-worker-2026-09-14.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    register(path, "txt", "en", facts, "Hopper ingest worker log, 14 September 2026", kind="log", lines=len(lines))


def build_release_notes_txt() -> None:
    facts = [
        Fact(
            "Release note {t}: Hopper 5.3 raises the default batch size to 20,000 rows.",
            "What is the new default batch size in Hopper 5.3?",
            "20,000",
        ),
        Fact(
            "Release note {t}: Hopper 5.3 drops support for the legacy FTP source.",
            "Which source does Hopper 5.3 drop support for?",
            "FTP",
        ),
    ]
    prose = Prose(SEED + 911)
    sections = [
        ("Highlights", [prose.with_fact("ops", facts[0].text), prose.paragraph("ops")]),
        ("Breaking changes", [prose.with_fact("ops", facts[1].text)]),
        ("Improvements", prose.paragraphs("data", 3)),
        ("Fixes", prose.paragraphs("ops", 2)),
        ("Upgrade notes", prose.paragraphs("ops", 2)),
    ]
    out = ["HOPPER 5.3 RELEASE NOTES", "=========================", "", "Released 21 September 2026.", ""]
    for heading, paragraphs in sections:
        out += [heading, "-" * len(heading), ""]
        for paragraph in paragraphs:
            out += re.findall(r".{1,78}(?:\s|$)", paragraph)
            out.append("")
    path = DOCS_DIR / "en" / "release-notes-hopper-5-3.txt"
    text = "\n".join(line.rstrip() for line in out) + "\n"
    path.write_text(text, encoding="utf-8")
    register(path, "txt", "en", facts, "Hopper 5.3 release notes", kind="release-notes", words=words(text))


CUSTOMERS = [
    "Northwind Outfitters",
    "Bluefin Grocers",
    "Tallgrass Mobility",
    "Oakridge Cycleworks",
    "Marrow & Pine Furniture",
]


def build_tickets_json() -> None:
    facts = [
        Fact(
            "Ticket note {t}: Tallgrass Mobility reported that the export button was hidden on narrow screens.",
            "What did Tallgrass Mobility report as hidden on narrow screens?",
            "export button",
        ),
        Fact(
            "Ticket note {t}: the Bluefin Grocers dashboard outage was traced to an expired share link.",
            "What caused the Bluefin Grocers dashboard outage?",
            "expired share link",
        ),
    ]
    rng = random.Random(SEED + 1001)
    prose = Prose(SEED + 1002)
    subjects = [
        "Dashboard loads slowly",
        "Forecast missing for new store",
        "Question about invoice",
        "Export failed",
        "Cannot add a user",
        "Scheduled report not delivered",
        "Feed shows stale data",
    ]
    records = []
    planted = {41: (facts[0], "Tallgrass Mobility"), 187: (facts[1], "Bluefin Grocers")}
    urgent = 0
    total_minutes = 0
    for index in range(300):
        opened = datetime(2026, 9, 1, 7, 0, tzinfo=UTC) + timedelta(minutes=index * 139 + rng.randint(0, 60))
        priority = rng.choice(["low", "normal", "normal", "high", "urgent"])
        minutes = rng.randint(4, 240)
        customer = rng.choice(CUSTOMERS)
        description = prose.sentence("ops")
        if index in planted:
            description = planted[index][0].text
            customer = planted[index][1]
        resolved = opened + timedelta(hours=rng.randint(1, 96)) if rng.random() < 0.85 else None
        if resolved:
            minutes = min(minutes, int((resolved - opened).total_seconds() // 60))
        records.append(
            {
                "ticket_id": f"SUP-{58000 + index}",
                "opened_at": opened.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "customer": customer,
                "priority": priority,
                "channel": rng.choice(["email", "chat", "phone"]),
                "subject": rng.choice(subjects),
                "description": description,
                "status": "resolved" if resolved else "open",
                "first_response_minutes": minutes,
                "resolved_at": resolved.strftime("%Y-%m-%dT%H:%M:%SZ") if resolved else None,
            }
        )
        urgent += priority == "urgent"
        total_minutes += minutes
    path = DOCS_DIR / "en" / "support-tickets-2026-09.json"
    path.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    register(
        path,
        "json",
        "en",
        facts,
        "Support tickets, September 2026",
        kind="records",
        rows=len(records),
        columns=list(records[0]),
        checks=[
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": str(len(records))},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE priority = 'urgent'", "expect": str(urgent)},
            {"sql": "SELECT SUM(first_response_minutes) FROM {table}", "expect": str(total_minutes)},
        ],
    )


def build_audit_jsonl() -> None:
    facts = [
        Fact(
            "Audit note {t}: the retention job purged 3,112 expired export archives.",
            "How many expired export archives did the retention job purge?",
            "3,112",
        ),
        Fact(
            "Audit note {t}: the admin role was granted to the Oakridge Cycleworks integration account for 24 hours.",
            "For how long was the admin role granted to the Oakridge Cycleworks integration account?",
            "24 hours",
        ),
    ]
    rng = random.Random(SEED + 1101)
    actors = [
        "mara.lindqvist@example.com",
        "tomas.reyes@example.com",
        "priya.natarajan@example.com",
        "kwame.osei@example.com",
        "lukas.brandt@example.com",
        "retention-job",
        "hopper-scheduler",
    ]
    actions = [
        "login",
        "dataset.read",
        "dataset.update",
        "export.create",
        "role.grant",
        "role.revoke",
        "report.schedule",
        "retention.purge",
    ]
    lines = []
    denied = 0
    planted = {612: facts[0].text, 1333: facts[1].text}
    planted_actors = {612: "retention-job", 1333: "mara.lindqvist@example.com"}
    for index in range(1500):
        ts = datetime(2026, 9, 1, tzinfo=UTC) + timedelta(seconds=index * 1700 + rng.randint(0, 900))
        outcome = "denied" if rng.random() < 0.06 else "allowed"
        detail = planted.get(index) if index in planted else (None if rng.random() < 0.7 else prose_detail(rng))
        actor = rng.choice(actors)
        record = {
            "event_id": f"evt-{index + 1:06d}",
            "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "actor": planted_actors.get(index, actor),
            "action": "retention.purge" if index == 612 else "role.grant" if index == 1333 else rng.choice(actions),
            "target": rng.choice(
                ["ledger/orders", "ledger/customers", "pulse/weekly-report", "atlas/catalog", "exports/northwind"]
            ),
            "outcome": "allowed" if index in planted else outcome,
            "detail": detail,
        }
        denied += record["outcome"] == "denied"
        lines.append(json.dumps(record, ensure_ascii=False))
    path = DOCS_DIR / "en" / "audit-events-2026-09.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    distinct = len({json.loads(line)["actor"] for line in lines})
    register(
        path,
        "jsonl",
        "en",
        facts,
        "Audit events, September 2026",
        kind="records",
        rows=len(lines),
        columns=["event_id", "ts", "actor", "action", "target", "outcome", "detail"],
        checks=[
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": str(len(lines))},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE outcome = 'denied'", "expect": str(denied)},
            {"sql": "SELECT COUNT(DISTINCT actor) FROM {table}", "expect": str(distinct)},
        ],
    )


def prose_detail(rng: random.Random) -> str:
    return rng.choice(
        [
            "reviewed by the security working group",
            "requested through the support rota",
            "scheduled change",
            "automated by policy",
            "part of the quarterly access review",
        ]
    )


def build_field_kit_zip() -> None:
    facts = [
        Fact(
            "Field kit note {t}: the field kit is maintained by the Lisbon sales office.",
            "Who maintains the field kit?",
            "Lisbon",
            where="member:README.md",
        ),
        Fact(
            "Field kit note {t}: every site visit starts with a 20 minute data walkthrough.",
            "How long is the data walkthrough at the start of a site visit?",
            "20 minute",
            where="member:site-visit-checklist.txt",
        ),
        Fact(
            "Field kit note {t}: the demo tenant resets every Sunday at 02:00 UTC.",
            "When does the demo tenant reset?",
            "Sunday",
            where="member:faq.html",
        ),
    ]
    prose = Prose(SEED + 1201)
    readme = "\n\n".join(
        [
            "# Kestrel field kit",
            prose.with_fact("sales", facts[0].text),
            prose.paragraph("sales"),
            "## Contents",
            "- site-visit-checklist.txt\n- faq.html\n- demo-settings.json\n- contacts.csv",
        ]
    )
    checklist = "\n".join(
        [
            "SITE VISIT CHECKLIST",
            "",
            prose.with_fact("sales", facts[1].text),
            "",
            "[ ] Confirm attendees and goals",
            "[ ] Check the demo tenant is reachable",
            "[ ] Bring the pilot results one-pager",
            "[ ] Agree next steps and owners",
            "",
            prose.paragraph("sales"),
        ]
    )
    faq = (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>Field kit FAQ</title></head><body>'
        "<h1>Field kit FAQ</h1><h2>When is the demo tenant reset?</h2>"
        f"<p>{html_escape(prose.with_fact('product', facts[2].text))}</p>"
        f"<h2>Who can use the kit?</h2><p>{html_escape(prose.paragraph('sales'))}</p></body></html>\n"
    )
    settings = (
        json.dumps(
            {
                "tenant": "demo-harbor",
                "region": "harbor-west",
                "sample_customer": "Northwind Outfitters",
                "reset_schedule": "weekly",
                "features": ["forecast", "pulse"],
            },
            indent=2,
        )
        + "\n"
    )
    contacts = (
        "role,name,email\n"
        "Account director,Jonah Achterberg,jonah.achterberg@example.com\n"
        "Solutions engineer,Olu Adeyemi,olu.adeyemi@example.com\n"
        "Product manager,Ines Carvalho,ines.carvalho@example.com\n"
    )
    members = [
        ("kestrel-field-kit/README.md", readme.encode() + b"\n"),
        ("kestrel-field-kit/site-visit-checklist.txt", checklist.encode() + b"\n"),
        ("kestrel-field-kit/faq.html", faq.encode()),
        ("kestrel-field-kit/demo-settings.json", settings.encode()),
        ("kestrel-field-kit/contacts.csv", contacts.encode()),
    ]
    path = DOCS_DIR / "en" / "kestrel-field-kit.zip"
    write_zip(path, members)
    register(path, "zip", "en", facts, "Kestrel field kit", kind="bundle", members=[name for name, _ in members])


def wrap_pixels(text: str, face: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if face.getlength(candidate) <= width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def draw_block(
    draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, face, fill, width: int, spacing: float = 1.25
) -> int:
    x, y = xy
    for line in wrap_pixels(text, face, width):
        draw.text((x, y), line, font=face, fill=fill)
        y += int(face.size * spacing)
    return y


def noise_layer(size: tuple[int, int], sigma: float, seed: int):
    import numpy as np

    rng = np.random.default_rng(seed)
    return rng.normal(0.0, sigma, (size[1], size[0], 1))


def add_grain(image: Image.Image, sigma: float, seed: int) -> Image.Image:
    import numpy as np

    arr = np.asarray(image.convert("RGB"), dtype=np.float64)
    arr = arr + noise_layer(image.size, sigma, seed)
    return Image.fromarray(np.clip(arr, 0, 255).astype("uint8"), "RGB")


def build_images() -> None:
    import numpy as np

    en = DOCS_DIR / "en"
    chart_fact = Fact(
        "{t}: Online revenue grew 27.9 percent year over year.",
        "According to the chart, how much did Online revenue grow year over year?",
        "27.9",
        where="image",
    )
    chart_fact_2 = Fact(
        "{t}: North stayed the largest region at 3.96 million EUR.",
        "According to the chart, which region was the largest?",
        "North",
        where="image",
    )
    path = en / "q3-revenue-by-region.png"
    path.write_bytes(
        chart_region_revenue("Q3 2026 revenue by region", [chart_fact.text, chart_fact_2.text], size=(16, 10))
    )
    register(
        path, "png", "en", [chart_fact, chart_fact_2], "Q3 2026 revenue by region (chart)", kind="chart", visual=True
    )

    board_fact = Fact(
        "{t}: the sprint 42 demo is on 21 October.",
        "According to the whiteboard, when is the sprint 42 demo?",
        "21 October",
        where="image",
    )
    board_fact_2 = Fact(
        "{t}: Kwame owns the Ledger disk alert fix.",
        "According to the whiteboard, who owns the Ledger disk alert fix?",
        "Kwame",
        where="image",
    )
    width, height = 1600, 1100
    yy = np.linspace(0, 1, height)[:, None, None]
    base = np.array([238.0, 238.0, 232.0]) - 18 * yy + np.zeros((height, width, 3))
    board = Image.fromarray(np.clip(base, 0, 255).astype("uint8"), "RGB")
    draw = ImageDraw.Draw(board)
    draw.rectangle([0, 0, width - 1, height - 1], outline=(150, 150, 155), width=22)
    draw.text((90, 70), "SPRINT 42 PLANNING", font=font(84, bold=True), fill=(22, 52, 120))
    draw.line([90, 175, 980, 175], fill=(22, 52, 120), width=6)
    y = 230
    for line in ["Goal: ship Tern alerts to the beta cohort", "Owners: Ines and Kwame", "Risk: Ledger disk alerts"]:
        draw.text((110, y), "- " + line, font=font(58), fill=(25, 25, 25))
        y += 92
    y = draw_block(draw, (110, y + 40), board_fact.text, font(66, bold=True), (178, 30, 30), 1350)
    draw_block(draw, (110, y + 30), board_fact_2.text, font(60, bold=True), (20, 110, 60), 1350)
    for index, label in enumerate(["Docs", "Demo prep"]):
        x0 = 1150 + index * 210
        draw.rectangle([x0, 30, x0 + 180, 200], fill=(250, 226, 90))
        draw.text((x0 + 18, 95), label, font=font(30), fill=(40, 40, 40))
    board = board.rotate(1.2, resample=Image.Resampling.BICUBIC, fillcolor=(120, 118, 112))
    board = board.filter(ImageFilter.GaussianBlur(0.9))
    board = add_grain(board, 5.0, SEED + 1301)
    path = en / "whiteboard-sprint-planning.jpg"
    board.save(path, "JPEG", quality=86, optimize=True)
    register(
        path,
        "jpg",
        "en",
        [board_fact, board_fact_2],
        "Whiteboard photo: sprint 42 planning",
        kind="photo-with-text",
        visual=True,
    )

    banner_fact = Fact(
        "{t}: Northwind pilot status is GREEN, with 14 stores live.",
        "What status does the banner show for the Northwind pilot?",
        "GREEN",
        where="image",
    )
    banner_fact_2 = Fact(
        "{t}: the next pilot review is on 12 October.",
        "According to the banner, when is the next pilot review?",
        "12 October",
        where="image",
    )
    banner = Image.new("RGB", (1200, 600), (18, 110, 60))
    draw = ImageDraw.Draw(banner)
    draw.rectangle([0, 0, 1200, 90], fill=(12, 70, 38))
    draw.text((40, 18), "KESTREL PILOT STATUS", font=font(48, bold=True), fill=(230, 245, 235))
    y = draw_block(draw, (40, 130), banner_fact.text, font(56, bold=True), (255, 255, 255), 1120)
    draw_block(draw, (40, y + 20), banner_fact_2.text, font(46, bold=True), (250, 236, 150), 1120)
    path = en / "pilot-status-banner.gif"
    banner.quantize(colors=16, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(path, "GIF")
    register(path, "gif", "en", [banner_fact, banner_fact_2], "Pilot status banner", kind="banner", visual=True)

    plan_fact = Fact(
        "{t}: loading dock C is closed for repairs until 5 December.",
        "According to the floor plan, which loading dock is closed for repairs?",
        "dock C",
        where="image",
    )
    plan_fact_2 = Fact(
        "{t}: aisle 6 stores the Trailhead 40 backpacks.",
        "According to the floor plan, which aisle stores the Trailhead 40 backpacks?",
        "aisle 6",
        where="image",
    )
    plan = Image.new("RGB", (1600, 1100), (252, 252, 250))
    draw = ImageDraw.Draw(plan)
    for x in range(0, 1600, 50):
        draw.line([x, 0, x, 1100], fill=(232, 236, 240))
    for y in range(0, 1100, 50):
        draw.line([0, y, 1600, y], fill=(232, 236, 240))
    draw.text((60, 40), "Northwind distribution centre, floor plan", font=font(50, bold=True), fill=(30, 30, 30))
    for index, dock in enumerate("ABCD"):
        x0 = 80 + index * 360
        closed = dock == "C"
        draw.rectangle(
            [x0, 150, x0 + 300, 330],
            fill=(250, 210, 210) if closed else (210, 228, 246),
            outline=(178, 30, 30) if closed else (40, 80, 140),
            width=6,
        )
        draw.text((x0 + 40, 205), f"Dock {dock}", font=font(52, bold=True), fill=(30, 30, 30))
        if closed:
            draw.text((x0 + 40, 270), "CLOSED", font=font(36, bold=True), fill=(178, 30, 30))
    for index in range(8):
        x0 = 80 + index * 180
        draw.rectangle([x0, 400, x0 + 120, 720], fill=(236, 236, 236), outline=(120, 120, 120), width=3)
        draw.text((x0 + 16, 540), f"Aisle {index + 1}", font=font(26), fill=(60, 60, 60))
    y = draw_block(draw, (80, 770), plan_fact.text, font(56, bold=True), (178, 30, 30), 1440)
    draw_block(draw, (80, y + 20), plan_fact_2.text, font(50, bold=True), (40, 80, 140), 1440)
    path = en / "warehouse-floor-plan.webp"
    plan.save(path, "WEBP", quality=82, method=6)
    register(path, "webp", "en", [plan_fact, plan_fact_2], "Warehouse floor plan", kind="diagram", visual=True)

    width, height = 1600, 1000
    horizon = 600
    rows = np.arange(height)[:, None]
    cols = np.arange(width)[None, :]
    t = np.clip(rows / horizon, 0, 1)
    sky = np.stack([40 + 215 * t**1.6, 30 + 125 * t**1.8, 85 + 10 * t], axis=-1) * np.ones((1, width, 1))
    sun = np.exp(-(((cols - 520) ** 2) / 22000.0 + ((rows - horizon) ** 2) / 6000.0))[..., None]
    sky = sky + sun * np.array([60.0, 40.0, 10.0])
    rng = np.random.default_rng(SEED + 1401)
    waves = rng.normal(0, 1, (height, width // 8 + 1)).repeat(8, axis=1)[:, :width]
    depth = np.clip((rows - horizon) / (height - horizon), 0, 1)
    sea = np.stack([60 - 30 * depth, 50 - 25 * depth, 90 - 20 * depth], axis=-1) * np.ones((1, width, 1))
    glint = np.exp(-((cols - 520) ** 2) / (9000.0 + 60000.0 * depth)) * (1 - depth * 0.6)
    sea = sea + glint[..., None] * np.array([190.0, 120.0, 50.0]) + waves[..., None] * 9
    scene = np.where(rows[..., None] < horizon, sky, sea)
    stars = rng.random((height, width)) > 0.9994
    scene[(rows < 260) & stars] = 240
    image = Image.fromarray(np.clip(scene, 0, 255).astype("uint8"), "RGB")
    draw = ImageDraw.Draw(image, "RGBA")
    draw.polygon(
        [(1040, horizon + 5), (1180, 470), (1340, 430), (1600, 415), (1600, horizon + 40)], fill=(28, 24, 34, 255)
    )
    draw.polygon([(1352, 250), (1318, 250), (1302, 432), (1368, 432)], fill=(236, 232, 226, 255))
    for band in (300, 360):
        draw.polygon(
            [
                (1352 - (band - 250) * 0.09, band),
                (1318 - (band - 250) * 0.09 + 0, band),
                (1316 - (band - 250) * 0.09, band + 28),
                (1356 - (band - 250) * 0.09 + 4, band + 28),
            ],
            fill=(170, 40, 40, 255),
        )
    draw.rectangle([1312, 222, 1358, 250], fill=(255, 226, 140, 255))
    draw.polygon([(1312, 232), (700, 150), (700, 300)], fill=(255, 230, 160, 40))
    draw.polygon([(1300, 218), (1335, 196), (1370, 218)], fill=(40, 30, 40, 255))
    for x0, scale in ((300, 1.0), (760, 0.7)):
        draw.polygon(
            [(x0, 700), (x0 + 120 * scale, 700), (x0 + 100 * scale, 722), (x0 + 18 * scale, 722)],
            fill=(20, 18, 26, 255),
        )
        draw.line([x0 + 60 * scale, 700, x0 + 60 * scale, 620], fill=(20, 18, 26, 255), width=3)
    image = image.filter(ImageFilter.GaussianBlur(1.2))
    image = add_grain(image, 4.0, SEED + 1402)
    path = en / "harbor-at-dusk.jpeg"
    image.save(path, "JPEG", quality=88, optimize=True)
    register(
        path,
        "jpeg",
        "en",
        [],
        "Harbor at dusk (photo)",
        kind="photo",
        visual=True,
        visual_only=True,
        questions=[
            {"q": "What building stands on the headland in this photo?", "expect": "lighthouse"},
            {"q": "What time of day does the photo show?", "expect": "dusk"},
        ],
    )


def build_svg() -> None:
    fact_2 = Fact(
        "Diagram note {t}: Pulse and the Forecast API read only from Ledger.",
        "According to the diagram, which component do Pulse and the Forecast API read from?",
        "Ledger",
        where="image",
    )
    fact = Fact(
        "Diagram note {t}: Beacon reads metrics from Ledger every 60 seconds.",
        "How often does Beacon read metrics from Ledger?",
        "60 seconds",
        where="image",
    )
    boxes = [
        ("Hopper", 40, 120, "Ingest scheduler"),
        ("Ledger", 330, 120, "Warehouse"),
        ("Pulse", 620, 60, "Dashboards"),
        ("Forecast API", 620, 200, "Forecasts"),
        ("Atlas", 330, 290, "Catalog"),
        ("Beacon", 40, 290, "Alerting"),
    ]
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="520" viewBox="0 0 900 520" '
            'font-family="DejaVu Sans, Arial, sans-serif">'
        ),
        "<title>Kestrel platform architecture</title>",
        (
            "<desc>Hopper feeds Ledger; Pulse and the Forecast API read from Ledger; Atlas catalogues Ledger; "
            "Beacon watches everything.</desc>"
        ),
        '<rect width="900" height="520" fill="#ffffff"/>',
        (
            '<defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="9" refY="3" orient="auto">'
            '<path d="M0,0 L9,3 L0,6 z" fill="#1f3b5a"/></marker></defs>'
        ),
        '<text x="40" y="45" font-size="24" font-weight="bold" fill="#1f3b5a">Kestrel platform architecture</text>',
    ]
    for name, x, y, role in boxes:
        parts.append(
            f'<g><rect x="{x}" y="{y}" width="220" height="90" rx="10" fill="#dce6f0" stroke="#1f3b5a" '
            f'stroke-width="2"/><text x="{x + 110}" y="{y + 42}" font-size="20" text-anchor="middle" '
            f'font-weight="bold">{name}</text><text x="{x + 110}" y="{y + 68}" font-size="14" '
            f'text-anchor="middle" fill="#445">{role}</text></g>'
        )
    for x1, y1, x2, y2 in [
        (260, 165, 330, 165),
        (550, 150, 620, 110),
        (550, 180, 620, 240),
        (440, 210, 440, 290),
        (260, 335, 330, 210),
    ]:
        parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#1f3b5a" stroke-width="2.5" '
            'marker-end="url(#arrow)"/>'
        )
    parts.append(f'<text x="40" y="440" font-size="18" fill="#b21e1e" font-weight="bold">{fact.text}</text>')
    parts.append(f'<text x="40" y="470" font-size="18" fill="#1f3b5a" font-weight="bold">{fact_2.text}</text>')
    parts.append(
        '<text x="40" y="500" font-size="14" fill="#445">Queue between Hopper and Ledger: ledger-intake. '
        "Standby region: harbor-west.</text>"
    )
    parts.append("</svg>")
    path = DOCS_DIR / "en" / "platform-architecture.svg"
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    register(
        path, "svg", "en", [fact, fact_2], "Kestrel platform architecture (diagram)", kind="diagram", chat_only=True
    )


def register_table(
    path: Path, fmt: str, rows: int, columns: list[str], checks: list[dict], title: str, lang: str = "en"
) -> None:
    TABULAR.append(
        {"path": path, "format": fmt, "lang": lang, "title": title, "rows": rows, "columns": columns, "checks": checks}
    )


def write_delimited(path: Path, header: list[str], rows: list[list], delimiter: str) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    path.write_text(buf.getvalue(), encoding="utf-8")


def build_orders_csv() -> None:
    rng = random.Random(SEED + 2001)
    header = [
        "order_id",
        "customer_id",
        "order_date",
        "region",
        "channel",
        "status",
        "items",
        "total_amount",
        "discount_pct",
    ]
    rows = []
    totals: list[Decimal] = []
    cancelled = 0
    null_discount = 0
    customers = set()
    for index in range(2000):
        customer = f"C-{rng.randint(1, 450):04d}"
        status = rng.choices(["delivered", "shipped", "cancelled", "returned"], [70, 15, 8, 7])[0]
        total = money(Decimal(rng.randint(1500, 125000)) / 100)
        discount = None if rng.random() < 0.15 else f"{rng.choice([0, 5, 10, 15, 20])}.0"
        rows.append(
            [
                f"NW-{100001 + index}",
                customer,
                str(date(2026, 1, 1) + timedelta(days=rng.randint(0, 272))),
                rng.choice(REGIONS),
                rng.choice(["store", "web", "partner"]),
                status,
                rng.randint(1, 12),
                f"{total:.2f}",
                discount,
            ]
        )
        totals.append(total)
        cancelled += status == "cancelled"
        null_discount += discount is None
        customers.add(customer)
    path = TAB_DIR / "orders_2k.csv"
    write_delimited(path, header, rows, ",")
    register_table(
        path,
        "csv",
        2000,
        header,
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "2000"},
            {"sql": "SELECT CAST(ROUND(SUM(total_amount) * 100) AS BIGINT) FROM {table}", "expect": cents(totals)},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE status = 'cancelled'", "expect": str(cancelled)},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE discount_pct IS NULL", "expect": str(null_discount)},
            {"sql": "SELECT COUNT(DISTINCT customer_id) FROM {table}", "expect": str(len(customers))},
        ],
        "Northwind orders, 2,000 rows",
    )


def build_shipments_tsv() -> None:
    rng = random.Random(SEED + 2101)
    header = ["shipment_id", "order_id", "carrier", "shipped_at", "delivered_at", "weight_kg", "cost_eur"]
    rows = []
    weights: list[Decimal] = []
    undelivered = 0
    for index in range(1500):
        shipped = datetime(2026, 1, 2, 6, 0, tzinfo=UTC) + timedelta(minutes=rng.randint(0, 390_000))
        delivered = shipped + timedelta(hours=rng.randint(12, 140)) if rng.random() < 0.9 else None
        weight = (Decimal(rng.randint(150, 38000)) / 1000).quantize(Decimal("0.001"))
        rows.append(
            [
                f"SH-{500001 + index}",
                f"NW-{100001 + rng.randint(0, 1999)}",
                rng.choice(["Harbor Freight Lines", "Northline Parcel", "Tern Express"]),
                shipped.strftime("%Y-%m-%d %H:%M:%S"),
                delivered.strftime("%Y-%m-%d %H:%M:%S") if delivered else None,
                f"{weight:.3f}",
                f"{money(Decimal(rng.randint(450, 9800)) / 100):.2f}",
            ]
        )
        weights.append(weight)
        undelivered += delivered is None
    path = TAB_DIR / "shipments.tsv"
    write_delimited(path, header, rows, "\t")
    register_table(
        path,
        "tsv",
        1500,
        header,
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "1500"},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE delivered_at IS NULL", "expect": str(undelivered)},
            {
                "sql": "SELECT CAST(ROUND(SUM(weight_kg) * 1000) AS BIGINT) FROM {table}",
                "expect": str(int(sum(weights, Decimal(0)) * 1000)),
            },
        ],
        "Shipments, tab separated",
    )


def build_wide_parquet() -> None:
    rng = random.Random(SEED + 2201)
    metrics = [
        "footfall",
        "orders",
        "conversion_pct",
        "basket_eur",
        "returns",
        "stockouts",
        "staff_hours",
        "forecast_units",
        "actual_units",
        "margin_pct",
        "promo_share_pct",
        "nps",
        "waste_units",
    ]
    columns = ["kpi_date", "week_number"] + [f"{m}_{r.lower()}" for m in metrics for r in REGIONS]
    data: dict[str, list] = {c: [] for c in columns}
    for day in range(365):
        current = date(2025, 10, 1) + timedelta(days=day)
        data["kpi_date"].append(current)
        data["week_number"].append(current.isocalendar().week)
        for column in columns[2:]:
            if column.startswith(("conversion", "margin", "promo")):
                data[column].append(round(rng.uniform(1, 95), 2))
            elif column.startswith("basket"):
                data[column].append(round(rng.uniform(18, 140), 2))
            elif column.startswith("nps"):
                data[column].append(rng.randint(-20, 80))
            else:
                data[column].append(rng.randint(0, 9000))
    fields = [pa.field("kpi_date", pa.date32()), pa.field("week_number", pa.int32())]
    for column in columns[2:]:
        kind = pa.float64() if isinstance(data[column][0], float) else pa.int64()
        fields.append(pa.field(column, kind))
    table = pa.Table.from_pydict(data, schema=pa.schema(fields))
    path = TAB_DIR / "store_kpis_wide.parquet"
    pq.write_table(table, path, compression="zstd")
    register_table(
        path,
        "parquet",
        365,
        columns,
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "365"},
            {"sql": "SELECT SUM(footfall_north) FROM {table}", "expect": str(sum(data["footfall_north"]))},
            {"sql": "SELECT CAST(MIN(kpi_date) AS VARCHAR) FROM {table}", "expect": "2025-10-01"},
        ],
        "Store KPIs, 80 columns",
    )


def build_customers_parquet() -> None:
    rng = random.Random(SEED + 2301)
    names = account_names(380, SEED + 2302)
    rows = []
    for index in range(800):
        signup = date(2019, 1, 1) + timedelta(days=rng.randint(0, 2700))
        churned = signup + timedelta(days=rng.randint(200, 900)) if rng.random() < 0.18 else None
        rows.append(
            {
                "customer_id": f"C-{index + 1:04d}",
                "customer_name": f"{names[index % len(names)]} {index // len(names) + 1}",
                "customer_tier": rng.choices(["bronze", "silver", "gold", "harbor"], [40, 30, 20, 10])[0],
                "country": rng.choice(["PT", "CZ", "DE", "NL", "SE", "PL", "IE"]),
                "signup_date": signup,
                "annual_value_eur": money(Decimal(rng.randint(120000, 48000000)) / 100),
                "is_active": churned is None,
                "churned_at": churned,
                "account_manager": None
                if rng.random() < 0.2
                else rng.choice(["Jonah Achterberg", "Olu Adeyemi", "Hana Novotná", "Jitka Horáková"]),
            }
        )
    schema = pa.schema(
        [
            pa.field("customer_id", pa.string()),
            pa.field("customer_name", pa.string()),
            pa.field("customer_tier", pa.string()),
            pa.field("country", pa.string()),
            pa.field("signup_date", pa.date32()),
            pa.field("annual_value_eur", pa.decimal128(12, 2)),
            pa.field("is_active", pa.bool_()),
            pa.field("churned_at", pa.date32()),
            pa.field("account_manager", pa.string()),
        ]
    )
    table = pa.Table.from_pylist(rows, schema=schema)
    path = TAB_DIR / "customers_800.parquet"
    pq.write_table(table, path, compression="zstd")
    register_table(
        path,
        "parquet",
        800,
        list(schema.names),
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "800"},
            {
                "sql": "SELECT COUNT(*) FROM {table} WHERE churned_at IS NULL",
                "expect": str(sum(r["churned_at"] is None for r in rows)),
            },
            {
                "sql": "SELECT CAST(ROUND(SUM(annual_value_eur) * 100) AS BIGINT) FROM {table}",
                "expect": cents(r["annual_value_eur"] for r in rows),
            },
            {
                "sql": "SELECT COUNT(*) FROM {table} WHERE customer_tier = 'harbor'",
                "expect": str(sum(r["customer_tier"] == "harbor" for r in rows)),
            },
        ],
        "Customers with nulls, dates and decimals",
    )


CZ_BRANCHES = [
    ("PRG-01", "Praha", "Hlavní město Praha"),
    ("PRG-02", "Praha", "Hlavní město Praha"),
    ("BRN-01", "Brno", "Jihomoravský kraj"),
    ("OST-01", "Ostrava", "Moravskoslezský kraj"),
    ("PLZ-01", "Plzeň", "Plzeňský kraj"),
    ("CBU-01", "České Budějovice", "Jihočeský kraj"),
    ("ULK-01", "Ústí nad Labem", "Ústecký kraj"),
    ("HKR-01", "Hradec Králové", "Královéhradecký kraj"),
    ("PAR-01", "Pardubice", "Pardubický kraj"),
    ("OLO-01", "Olomouc", "Olomoucký kraj"),
    ("ZLN-01", "Zlín", "Zlínský kraj"),
    ("JIH-01", "Jihlava", "Kraj Vysočina"),
    ("LIB-01", "Liberec", "Liberecký kraj"),
    ("KVA-01", "Karlovy Vary", "Karlovarský kraj"),
]
CZ_NOTES = [
    "Výprodej zimní kolekce",
    "Inventura skladu",
    "Posílená směna o víkendu",
    "Výpadek pokladny na hodinu",
    "Dodávka stanů zpožděna",
    "Akce: sleva na trekové boty",
    "Nová vedoucí prodejny",
]


def build_czech_csv() -> None:
    rng = random.Random(SEED + 2401)
    header = ["datum", "pobocka", "mesto", "kraj", "trzba_czk", "pocet_objednavek", "poznamka"]
    rows = []
    revenue: list[Decimal] = []
    plzen = 0
    notes = 0
    for day in range(90):
        current = date(2026, 7, 1) + timedelta(days=day)
        for code, city, region in CZ_BRANCHES:
            amount = money(Decimal(rng.randint(1_800_000, 24_000_000)) / 100)
            note = rng.choice(CZ_NOTES) if rng.random() < 0.12 else None
            rows.append([str(current), code, city, region, f"{amount:.2f}", rng.randint(8, 190), note])
            revenue.append(amount)
            plzen += city == "Plzeň"
            notes += note is not None
    path = TAB_DIR / "pobocky_cz.csv"
    write_delimited(path, header, rows, ",")
    register_table(
        path,
        "csv",
        len(rows),
        header,
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": str(len(rows))},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE mesto = 'Plzeň'", "expect": str(plzen)},
            {"sql": "SELECT CAST(ROUND(SUM(trzba_czk) * 100) AS BIGINT) FROM {table}", "expect": cents(revenue)},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE poznamka IS NOT NULL", "expect": str(notes)},
        ],
        "Denní tržby českých poboček",
        lang="cs",
    )


def build_products_json() -> None:
    rng = random.Random(SEED + 2501)
    items = [
        "Trailhead 40 backpack",
        "Ridge rain jacket",
        "Summit trekking pole",
        "Fjord fleece",
        "Cairn tent",
        "Glacier sleeping bag",
        "Pathfinder boots",
        "Canopy hammock",
        "Tarn water bottle",
        "Ember stove",
    ]
    variants = ["Classic", "Lite", "Pro", "Kids", "Expedition", "Urban"]
    colours = ["Moss", "Slate", "Rust", "Ocean", "Sand"]
    records = []
    for index in range(240):
        item = items[index % len(items)]
        records.append(
            {
                "sku": f"NW-SKU-{30001 + index}",
                "name": f"{item} {variants[(index // 10) % 6]} {colours[(index // 60) % 5]}",
                "category": item.split()[-1],
                "list_price_eur": float(money(Decimal(rng.randint(990, 64900)) / 100)),
                "launched_on": str(date(2021, 3, 1) + timedelta(days=rng.randint(0, 1900))),
                "discontinued": rng.random() < 0.12,
                "weight_kg": None if rng.random() < 0.1 else round(rng.uniform(0.2, 6.5), 3),
            }
        )
    path = TAB_DIR / "products.json"
    path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    register_table(
        path,
        "json",
        240,
        list(records[0]),
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "240"},
            {
                "sql": "SELECT COUNT(*) FROM {table} WHERE discontinued",
                "expect": str(sum(r["discontinued"] for r in records)),
            },
            {
                "sql": "SELECT CAST(ROUND(SUM(list_price_eur) * 100) AS BIGINT) FROM {table}",
                "expect": cents(Decimal(str(r["list_price_eur"])) for r in records),
            },
        ],
        "Northwind product catalogue",
    )


def build_events_jsonl() -> None:
    rng = random.Random(SEED + 2601)
    types = ["page_view", "page_view", "page_view", "search", "add_to_cart", "checkout", "purchase"]
    lines = []
    sessions = set()
    purchases = 0
    for index in range(3000):
        session = f"s-{rng.randint(1, 700):05d}"
        kind = rng.choice(types)
        record = {
            "event_id": index + 1,
            "session_id": session,
            "ts": (datetime(2026, 9, 1, tzinfo=UTC) + timedelta(seconds=index * 850 + rng.randint(0, 600))).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            "event_type": kind,
            "page": rng.choice(["/", "/tents", "/boots", "/jackets", "/cart", "/checkout", "/stores"]),
            "duration_ms": None if kind in ("purchase", "checkout") else rng.randint(200, 90000),
            "country": rng.choice(["PT", "CZ", "DE", "NL", "SE"]),
        }
        lines.append(json.dumps(record))
        sessions.add(session)
        purchases += kind == "purchase"
    path = TAB_DIR / "web_events.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    register_table(
        path,
        "jsonl",
        3000,
        ["event_id", "session_id", "ts", "event_type", "page", "duration_ms", "country"],
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "3000"},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE event_type = 'purchase'", "expect": str(purchases)},
            {"sql": "SELECT COUNT(DISTINCT session_id) FROM {table}", "expect": str(len(sessions))},
        ],
        "Storefront web events",
    )


def build_budget_xlsx() -> None:
    from openpyxl import Workbook

    rng = random.Random(SEED + 2701)
    header = ["month", "cost_center", "category", "planned_eur", "actual_eur", "owner"]
    centers = [
        ("CC-100", "Engineering", "Tomas Reyes"),
        ("CC-110", "Platform", "Kwame Osei"),
        ("CC-200", "Sales", "Jonah Achterberg"),
        ("CC-210", "Customer success", "Olu Adeyemi"),
        ("CC-300", "Product", "Ines Carvalho"),
        ("CC-400", "Finance", "Elise Moreau"),
        ("CC-500", "People", "Mara Lindqvist"),
        ("CC-600", "Security", "Lukas Brandt"),
    ]
    wb = Workbook()
    wb.properties.creator = "Kestrel Analytics"
    wb.properties.lastModifiedBy = "Kestrel Analytics"
    wb.properties.created = FIXED_NAIVE
    wb.properties.modified = FIXED_NAIVE
    ws = wb.active
    ws.title = "Budget 2026"
    ws.append(header)
    planned: list[Decimal] = []
    missing = 0
    for month in range(1, 13):
        for code, name, owner in centers:
            plan = money(Decimal(rng.randint(4_000_000, 42_000_000)) / 100)
            actual = None if month >= 10 else money(plan * Decimal(rng.randint(86, 114)) / 100)
            ws.append([date(2026, month, 1), code, name, float(plan), None if actual is None else float(actual), owner])
            planned.append(plan)
            missing += actual is None
    for row in ws.iter_rows(min_row=2, min_col=1, max_col=1):
        row[0].number_format = "yyyy-mm-dd"
    path = TAB_DIR / "budget_2026.xlsx"
    wb.save(path)
    normalize_zip(path, core_xml="docProps/core.xml")
    register_table(
        path,
        "xlsx",
        96,
        header,
        [
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": "96"},
            {"sql": "SELECT CAST(ROUND(SUM(planned_eur) * 100) AS BIGINT) FROM {table}", "expect": cents(planned)},
            {"sql": "SELECT COUNT(*) FROM {table} WHERE actual_eur IS NULL", "expect": str(missing)},
        ],
        "Budget 2026 by cost centre",
    )


def biff_record(kind: int, data: bytes) -> bytes:
    if len(data) > 8224:
        raise ValueError(f"BIFF record 0x{kind:04x} too long: {len(data)}")
    return struct.pack("<HH", kind, len(data)) + data


def biff_short_string(text: str) -> bytes:
    return struct.pack("<BB", len(text), 1) + text.encode("utf-16-le")


def biff_string(text: str) -> bytes:
    return struct.pack("<HB", len(text), 1) + text.encode("utf-16-le")


def biff8_workbook(sheet_name: str, rows: list[list[object]], date_columns: set[int]) -> bytes:
    strings: list[str] = []
    index: dict[str, int] = {}
    total_strings = 0
    for row in rows:
        for value in row:
            if isinstance(value, str):
                total_strings += 1
                if value not in index:
                    index[value] = len(strings)
                    strings.append(value)
    style_xf = struct.pack("<HHHBBBBIIH", 0, 0, 0xFFF5, 0x20, 0, 0, 0, 0, 0, 0x20C0)
    cell_xf = struct.pack("<HHHBBBBIIH", 0, 0, 0x0001, 0x20, 0, 0, 0, 0, 0, 0x20C0)
    date_xf = struct.pack("<HHHBBBBIIH", 0, 14, 0x0001, 0x20, 0, 0, 0x04, 0, 0, 0x20C0)
    font = biff_record(
        0x0031, struct.pack("<HHHHHBBBB", 200, 0, 0x7FFF, 400, 0, 0, 0, 0, 0) + biff_short_string("Arial")
    )
    globals_head = b"".join(
        [
            biff_record(0x0809, struct.pack("<HHHHII", 0x0600, 0x0005, 0x0DBB, 0x07CC, 0, 6)),
            biff_record(0x0042, struct.pack("<H", 1200)),
            biff_record(0x003D, struct.pack("<HHHHHHHHH", 0, 0, 0x4000, 0x2000, 0x38, 0, 0, 1, 0x258)),
            font * 5,
            biff_record(0x00E0, style_xf) * 15,
            biff_record(0x00E0, cell_xf),
            biff_record(0x00E0, date_xf),
            biff_record(0x0293, struct.pack("<HBB", 0x8000, 0, 0xFF)),
        ]
    )
    sst = biff_record(
        0x00FC, struct.pack("<II", total_strings, len(strings)) + b"".join(biff_string(s) for s in strings)
    )
    eof = biff_record(0x000A, b"")
    boundsheet_size = 4 + 6 + len(biff_short_string(sheet_name))
    sheet_offset = len(globals_head) + boundsheet_size + len(sst) + len(eof)
    boundsheet = biff_record(0x0085, struct.pack("<IBB", sheet_offset, 0, 0) + biff_short_string(sheet_name))
    cells = []
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            if value is None:
                continue
            if isinstance(value, str):
                cells.append(biff_record(0x00FD, struct.pack("<HHHI", r, c, 15, index[value])))
            elif isinstance(value, date):
                serial = (value - date(1899, 12, 30)).days
                cells.append(biff_record(0x0203, struct.pack("<HHHd", r, c, 16, float(serial))))
            else:
                cells.append(
                    biff_record(0x0203, struct.pack("<HHHd", r, c, 16 if c in date_columns else 15, float(value)))
                )
    sheet = b"".join(
        [
            biff_record(0x0809, struct.pack("<HHHHII", 0x0600, 0x0010, 0x0DBB, 0x07CC, 0, 6)),
            biff_record(0x0200, struct.pack("<IIHHH", 0, len(rows), 0, max(len(r) for r in rows), 0)),
            biff_record(0x023E, struct.pack("<HHHHHHHI", 0x06B6, 0, 0, 0x40, 0, 0, 0, 0)),
            *cells,
            eof,
        ]
    )
    return globals_head + boundsheet + sst + eof + sheet


def compound_file(stream_name: str, stream: bytes) -> bytes:
    sector = 512
    endofchain, freesect, fatsect, nostream = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD, 0xFFFFFFFF
    data = stream + b"\0" * (max(4096, -(-len(stream) // sector) * sector) - len(stream))
    data_sectors = len(data) // sector
    fat_sectors = 1
    while (data_sectors + 1 + fat_sectors) > fat_sectors * (sector // 4):
        fat_sectors += 1
    dir_sector = data_sectors
    fat = [i + 1 for i in range(data_sectors - 1)] + [endofchain, endofchain] + [fatsect] * fat_sectors
    fat += [freesect] * (fat_sectors * (sector // 4) - len(fat))

    def entry(name: str, kind: int, child: int, start: int, size: int) -> bytes:
        encoded = (name.encode("utf-16-le") + b"\0\0") if name else b""
        return (
            encoded.ljust(64, b"\0")
            + struct.pack("<HBBIII", len(encoded), kind, 1, nostream, nostream, child)
            + b"\0" * 16
            + struct.pack("<I", 0)
            + b"\0" * 16
            + struct.pack("<III", start, size, 0)
        )

    directory = (
        entry("Root Entry", 5, 1, endofchain, 0)
        + entry(stream_name, 2, nostream, 0, len(stream))
        + b"".join(entry("", 0, nostream, 0, 0) for _ in range(2))
    )
    difat = [data_sectors + 1 + i for i in range(fat_sectors)] + [freesect] * (109 - fat_sectors)
    header = (
        bytes.fromhex("D0CF11E0A1B11AE1")
        + b"\0" * 16
        + struct.pack("<HHHHH", 0x003E, 0x0003, 0xFFFE, 9, 6)
        + b"\0" * 6
        + struct.pack("<IIIIIIIII", 0, fat_sectors, dir_sector, 0, 4096, endofchain, 0, endofchain, 0)
        + struct.pack("<109I", *difat)
    )
    return header + data + directory + struct.pack(f"<{len(fat)}I", *fat)


def build_legacy_xls() -> None:
    fact = Fact(
        "Target note {t}: the Online target for December 2026 is 540,000 EUR.",
        "What is the Online revenue target for December 2026?",
        "540,000",
        where="sheet:Targets",
    )
    fact_2 = Fact(
        "Target note {t}: targets are owned by the regional sales leads and reviewed monthly.",
        "How often are the regional targets reviewed?",
        "monthly",
        where="sheet:Targets",
    )
    rng = random.Random(SEED + 2801)
    owners = {
        "North": "Jonah Achterberg",
        "South": "Olu Adeyemi",
        "East": "Hana Novotná",
        "West": "Ines Carvalho",
        "Central": "Jitka Horáková",
        "Online": "Mara Lindqvist",
    }
    rows: list[list[object]] = [["region", "month", "target_eur", "owner", "note"]]
    targets: list[int] = []
    for region in REGIONS:
        for month in range(1, 13):
            value = 540_000 if (region, month) == ("Online", 12) else rng.randint(180, 520) * 1000
            note = {("Online", 12): fact.text, ("North", 1): fact_2.text}.get((region, month))
            rows.append([region, date(2026, month, 1), value, owners[region], note])
            targets.append(value)
    path = DOCS_DIR / "en" / "regional-targets-2026.xls"
    path.write_bytes(compound_file("Workbook", biff8_workbook("Targets", rows, {1})))
    register(
        path,
        "xls",
        "en",
        [fact, fact_2],
        "Regional targets 2026 (legacy Excel)",
        kind="workbook",
        chat_only=True,
        rows=len(rows) - 1,
        columns=rows[0],
        sheets=["Targets"],
        checks=[
            {"sql": "SELECT COUNT(*) FROM {table}", "expect": str(len(rows) - 1)},
            {"sql": "SELECT CAST(SUM(target_eur) AS BIGINT) FROM {table}", "expect": str(sum(targets))},
        ],
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    return path.relative_to(CORPUS_DIR).as_posix()


def document_entry(item: Built) -> dict:
    from pypdf import PdfReader

    entry: dict = {
        "path": rel(item.path),
        "format": item.fmt,
        "lang": item.lang,
        "title": item.title,
        "kind": item.extra.pop("kind", item.fmt),
        "bytes": item.path.stat().st_size,
        "sha256": sha256(item.path),
    }
    if item.fmt == "pdf":
        entry["pages"] = len(PdfReader(str(item.path)).pages)
    if "pages" in item.extra:
        entry["pages"] = item.extra.pop("pages")
    questions = item.extra.pop("questions", None)
    entry["planted"] = [{"token": f.token, "text": f.text, "where": f.where} for f in item.facts]
    entry["questions"] = questions or [
        {"q": f.question, "expect": f.expect, "token": f.token} for f in item.facts[:MAX_QUESTIONS]
    ]
    entry.update(item.extra)
    return entry


def table_entry(item: dict) -> dict:
    path = item["path"]
    return {
        "path": rel(path),
        "format": item["format"],
        "lang": item["lang"],
        "title": item["title"],
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "rows": item["rows"],
        "columns": item["columns"],
        "checks": item["checks"],
    }


def foreign_sections(text: str) -> str:
    blocks: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z_][\w-]*):", line)
        if match:
            blocks.append((match.group(1), [line]))
        elif blocks:
            blocks[-1][1].append(line)
    kept = ["\n".join(lines).rstrip("\n") for key, lines in blocks if key not in OWN_SECTIONS]
    return "\n".join(kept) + "\n" if kept else ""


def write_manifest() -> None:
    documents = sorted((document_entry(item) for item in BUILT), key=lambda e: e["path"])
    tabular = sorted((table_entry(item) for item in TABULAR), key=lambda e: e["path"])
    own = yaml.safe_dump({"documents": documents, "tabular": tabular}, sort_keys=False, allow_unicode=True, width=1000)
    previous = MANIFEST.read_text(encoding="utf-8") if MANIFEST.exists() else ""
    MANIFEST.write_text(own + foreign_sections(previous), encoding="utf-8")


def check_limits() -> None:
    files = [p for d in (DOCS_DIR, TAB_DIR) for p in d.rglob("*") if p.is_file()]
    oversized = [rel(p) for p in files if p.stat().st_size > MAX_FILE_BYTES]
    if oversized:
        raise SystemExit(f"files over {MAX_FILE_BYTES} bytes: {oversized}")
    whole = sum(p.stat().st_size for p in CORPUS_DIR.rglob("*") if p.is_file())
    if whole > MAX_TOTAL_BYTES:
        raise SystemExit(f"corpus is {whole} bytes, over {MAX_TOTAL_BYTES}")
    report = next(item for item in BUILT if item.path.name == "kestrel-q3-2026-quarterly-report.pdf")
    from pypdf import PdfReader

    pages = len(PdfReader(str(report.path)).pages)
    if not 20 <= pages <= 30:
        raise SystemExit(f"quarterly report has {pages} pages, expected 20-30")


def main() -> None:
    for directory in (DOCS_DIR, TAB_DIR):
        if directory.exists():
            shutil.rmtree(directory)
    for directory in (DOCS_DIR / "en", DOCS_DIR / "cs", TAB_DIR):
        directory.mkdir(parents=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.hashsalt": "kestrel"})
    build_markdown()
    build_quarterly_report_pdf()
    build_czech_report_pdf()
    build_policy_docx()
    build_czech_policy_docx()
    build_qbr_pptx()
    build_workbook_xlsx()
    build_dashboard_html()
    build_memo_rtf()
    build_field_guide_epub()
    build_renewal_eml()
    build_logs_txt()
    build_release_notes_txt()
    build_tickets_json()
    build_audit_jsonl()
    build_field_kit_zip()
    build_images()
    build_svg()
    build_legacy_xls()
    build_orders_csv()
    build_shipments_tsv()
    build_wide_parquet()
    build_customers_parquet()
    build_czech_csv()
    build_products_json()
    build_events_jsonl()
    build_budget_xlsx()
    check_limits()
    write_manifest()
    total = sum(p.stat().st_size for d in (DOCS_DIR, TAB_DIR) for p in d.rglob("*") if p.is_file())
    print(f"{len(BUILT)} documents, {len(TABULAR)} tables, {total} bytes", file=sys.stderr)


if __name__ == "__main__":
    main()
