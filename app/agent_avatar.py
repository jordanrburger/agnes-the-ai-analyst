from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

AGENT_COLORS: tuple[str, ...] = (
    "lime",
    "green",
    "teal",
    "sky",
    "slate",
    "violet",
    "orchid",
    "pink",
    "peach",
    "amber",
)

_MASK = 0xFFFFFFFF


def avatar_hash(seed: str) -> int:
    h = 2166136261
    data = seed.encode("utf-16-le", "surrogatepass")
    for i in range(0, len(data), 2):
        h ^= data[i] | (data[i + 1] << 8)
        h = (h * 16777619) & _MASK
    h ^= h >> 13
    h = (h * 0x5BD1E995) & _MASK
    h ^= h >> 15
    return h


_FROM_EIGHT: tuple[str, ...] = ("green", "teal", "sky", "slate", "pink", "violet", "orchid", "amber")
_EXTRA: tuple[str, ...] = ("lime", "peach")


BUILTIN_AGENT_COLORS: dict[str, str] = {
    "builtin:account-brief": "amber",
    "builtin:anomaly-watcher": "teal",
    "builtin:board-metrics-pack": "violet",
    "builtin:churn-early-warning": "peach",
    "builtin:cohort-retention": "green",
    "builtin:data-freshness-monitor": "slate",
    "builtin:metric-explainer": "pink",
    "builtin:month-end-close-check": "lime",
    "builtin:pipeline-hygiene-review": "sky",
    "builtin:sql-helper": "orchid",
    "builtin:support-ticket-triage": "amber",
    "builtin:weekly-kpi-digest": "teal",
}


def avatar_colour(seed: str) -> str:
    if seed in BUILTIN_AGENT_COLORS:
        return BUILTIN_AGENT_COLORS[seed]
    h = avatar_hash(seed)
    if (h >> 3) % 5 == 0:
        return _EXTRA[(h >> 6) % 2]
    return _FROM_EIGHT[h % 8]


def new_agent_id(own_ids: Iterable[str], other_ids: Iterable[str] = (), *, attempts: int = 200) -> str:
    counts = [Counter(avatar_colour(i) for i in ids) for ids in (own_ids, other_ids)]

    def score(colour: str) -> tuple[int, ...]:
        return tuple(c[colour] for c in counts)

    candidates = [str(uuid.uuid4()) for _ in range(attempts)]
    return min(candidates, key=lambda c: score(avatar_colour(c)))


GLASS_COLORS: tuple[str, ...] = (
    "cobalt",
    "violet",
    "magenta",
    "rose",
    "amber",
    "lime",
    "emerald",
    "teal",
    "pearl",
    "midnight",
)

_FROM_LEGACY: dict[str, str] = {
    "lime": "lime",
    "green": "emerald",
    "teal": "teal",
    "sky": "cobalt",
    "slate": "midnight",
    "violet": "violet",
    "orchid": "magenta",
    "pink": "rose",
    "peach": "pearl",
    "amber": "amber",
}


def glass_colour(seed: str) -> str:
    return _FROM_LEGACY[avatar_colour(seed)]


GLASS_SHAPES: tuple[str, ...] = ("pebble", "loaf", "bean", "egg", "cloud", "dome")


def glass_shape(seed: str) -> str:
    h = 2166136261
    data = seed.encode("utf-16-le", "surrogatepass")
    for i in range(0, len(data), 2):
        h = ((h ^ (data[i] | (data[i + 1] << 8))) * 16777619) & _MASK
    return GLASS_SHAPES[h % len(GLASS_SHAPES)]


ROLES: dict[str, str] = {
    "analyst": "glasses",
    "finance": "monocle",
    "marketing": "flower",
    "support": "headset",
    "monitor": "antenna",
    "engineer": "visor",
    "research": "cap",
    "sales": "bowtie",
    "writer": "pencil",
    "general": "sprout",
}

ACCESSORIES: tuple[str, ...] = tuple(ROLES.values())

ROLE_DESCRIPTIONS: dict[str, str] = {
    "analyst": "answers questions with data: metrics, KPIs, dashboards, cohorts, trends, segments",
    "finance": "works on money: revenue, invoices, billing, budgets, forecasts, month-end close, accounting",
    "marketing": "works on audience and brand: campaigns, content, SEO, social, newsletters, growth",
    "support": "helps customers: tickets, triage, escalations, incidents, customer success",
    "monitor": "watches for problems: alerts, anomalies, data freshness, health, uptime, outages, drift",
    "engineer": "builds and maintains technical things: SQL, code, pipelines, dbt, APIs, schemas, deployments",
    "research": "looks things up and explains them: research, documents, knowledge, definitions, investigations",
    "sales": "works the revenue pipeline: deals, opportunities, CRM, accounts, leads, quotas, renewals",
    "writer": "produces written summaries: digests, briefs, reports, recaps, memos, drafts",
    "general": "a general-purpose helper that fits none of the other roles",
}

ROLE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "analyst": (
        "analy",
        "insight",
        "kpi",
        "metric",
        "dashboard",
        "cohort",
        "retention",
        "trend",
        "segment",
        "statistic",
        "churn",
        "funnel",
    ),
    "finance": (
        "financ",
        "revenue",
        "invoice",
        "billing",
        "budget",
        "forecast",
        "cash",
        "close the books",
        "month end",
        "ledger",
        "accounting",
        "pricing",
        "cost",
        "expense",
        "reconcil",
    ),
    "marketing": (
        "marketing",
        "campaign",
        "content ",
        "brand",
        "seo",
        "social",
        "newsletter",
        "audience",
        "ad ",
        "ads ",
        "growth",
        "conversion",
    ),
    "support": (
        "support",
        "ticket",
        "customer",
        "helpdesk",
        "triage",
        "customer success",
        "csat",
        "incident",
        "escalat",
        "zendesk",
    ),
    "monitor": (
        "monitor",
        "alert",
        "anomal",
        "watch",
        "freshness",
        "health",
        "uptime",
        "sla ",
        "outage",
        "drift",
        "early warning",
    ),
    "engineer": (
        "sql",
        "code",
        "pipeline",
        "dbt",
        "api",
        "engineer",
        "schema",
        "query",
        "queries",
        "python",
        "deploy",
        "git",
        "debug",
        "etl",
        "data model",
    ),
    "research": (
        "research",
        "knowledge",
        "docs",
        "document",
        "explain",
        "learn",
        "study",
        "investigat",
        "definition",
        "glossary",
    ),
    "sales": (
        "sales",
        "pipeline review",
        "pipeline hygiene",
        "sales pipeline",
        "pipeline coverage",
        "deal ",
        "deals ",
        "opportunit",
        "crm",
        "account ",
        "accounts ",
        "account brief",
        "lead ",
        "leads ",
        "prospect",
        "quota",
        "renewal",
        "salesforce",
        "hubspot",
    ),
    "writer": (
        "digest",
        "brief",
        "summary",
        "summar",
        "report",
        "recap",
        "weekly",
        "write",
        "memo",
        "draft",
        "newsletter draft",
    ),
    "general": (),
}

_NAME_WEIGHT = 3
_ROLE_WEIGHT = 3
_DESCRIPTION_WEIGHT = 2
_INSTRUCTIONS_WEIGHT = 1
_EXTRAS_WEIGHT = 1
_PROMPT_CLIP = 4000


def _normalize(text: Any) -> str:
    return " ".join(re.findall(r"\w+", str(text or "").lower().replace("_", " ")))


def _keyword_pattern(keyword: str) -> tuple[re.Pattern[str], int]:
    whole_word = keyword.endswith(" ")
    stem = _normalize(keyword)
    pattern = rf"\b{re.escape(stem)}\b" if whole_word else rf"\b{re.escape(stem)}"
    return re.compile(pattern), 2 if " " in stem else 1


_PATTERNS: dict[str, tuple[tuple[re.Pattern[str], int], ...]] = {
    role: tuple(_keyword_pattern(keyword) for keyword in keywords) for role, keywords in ROLE_KEYWORDS.items()
}


def _listish(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text[0] in "[{":
            try:
                value = json.loads(text)
            except ValueError:
                return [text]
        else:
            return [text]
    if isinstance(value, Mapping):
        value = list(value)
    if isinstance(value, Iterable):
        return [str(v) for v in value if v is not None and str(v).strip()]
    return [str(value)]


def keyword_role(
    name: Any = None,
    role: Any = None,
    description: Any = None,
    instructions: Any = None,
    extras: Any = None,
) -> str:
    fields = (
        (_normalize(name), _NAME_WEIGHT),
        (_normalize(role), _ROLE_WEIGHT),
        (_normalize(description), _DESCRIPTION_WEIGHT),
        (_normalize(str(instructions or "")[:_PROMPT_CLIP]), _INSTRUCTIONS_WEIGHT),
        (_normalize(" ".join(_listish(extras))), _EXTRAS_WEIGHT),
    )
    best_role, best_score = "general", 0
    for candidate in ROLES:
        score = sum(
            weight * keyword_weight
            for text, weight in fields
            if text
            for pattern, keyword_weight in _PATTERNS[candidate]
            if pattern.search(text)
        )
        if candidate == "writer":
            score *= 0.5
        if score > best_score:
            best_role, best_score = candidate, score
    return best_role


def purpose_basis(row: Mapping[str, Any]) -> str:
    parts = [
        _normalize(row.get("name")),
        _normalize(row.get("role")),
        _normalize(row.get("description")),
        _normalize(str(row.get("system_prompt") or "")[:_PROMPT_CLIP]),
        "|".join(sorted(_listish(row.get("plugins")))),
        "|".join(sorted(_listish(row.get("knowledge")))),
    ]
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def row_extras(row: Mapping[str, Any]) -> list[str]:
    return [*_listish(row.get("plugins")), *_listish(row.get("knowledge"))]


def row_role(row: Mapping[str, Any]) -> str:
    return keyword_role(
        row.get("name"),
        row.get("role"),
        row.get("description"),
        row.get("system_prompt"),
        row_extras(row),
    )


_BUILTIN_ACCESSORIES: dict[str, str] = {
    "builtin:account-brief": "bowtie",
    "builtin:anomaly-watcher": "antenna",
    "builtin:board-metrics-pack": "glasses",
    "builtin:churn-early-warning": "antenna",
    "builtin:cohort-retention": "glasses",
    "builtin:data-freshness-monitor": "antenna",
    "builtin:metric-explainer": "cap",
    "builtin:month-end-close-check": "monocle",
    "builtin:pipeline-hygiene-review": "bowtie",
    "builtin:sql-helper": "visor",
    "builtin:support-ticket-triage": "headset",
    "builtin:weekly-kpi-digest": "pencil",
}

BUILTIN_LOOKS: dict[str, tuple[str, str, str]] = {
    key: (_FROM_LEGACY[colour], _BUILTIN_ACCESSORIES[key], glass_shape(key))
    for key, colour in BUILTIN_AGENT_COLORS.items()
}
