from __future__ import annotations

import hashlib

GENERATED_AGENT_NAMES: tuple[str, ...] = (
    "Report Ranger",
    "Pipeline Pilot",
    "Metric Hound",
    "Ledger Lynx",
    "Query Quokka",
    "Dashboard Dynamo",
    "Forecast Falcon",
    "Insight Owl",
    "Trend Tracker",
    "Invoice Ibis",
    "Backlog Badger",
    "Signal Scout",
    "Summary Sparrow",
    "Deadline Dingo",
    "Pivot Panther",
    "Budget Beaver",
    "Funnel Fox",
    "Churn Cheetah",
    "Inbox Otter",
    "Schema Sherpa",
    "Variance Viper",
    "Cohort Condor",
    "Ticket Terrier",
    "Quota Quail",
    "Margin Marmot",
    "Roadmap Raven",
    "Audit Alpaca",
    "Sprint Stork",
    "Revenue Robin",
    "Uptime Urchin",
    "Data Dolphin",
    "Status Stallion",
)


PLACEHOLDER_AGENT_NAME = "New agent"


def is_placeholder_name(name: object) -> bool:
    return isinstance(name, str) and name.strip() == PLACEHOLDER_AGENT_NAME


def generated_agent_name(seed: str) -> str:
    digest = int(hashlib.sha256(seed.encode()).hexdigest(), 16)
    return GENERATED_AGENT_NAMES[digest % len(GENERATED_AGENT_NAMES)]
