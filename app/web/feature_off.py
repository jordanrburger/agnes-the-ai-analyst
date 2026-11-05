from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.api.server_config_layout import FIELDS, setting_path
from app.switches import get_switch, switch_value


def _artifacts_switch() -> bool:
    from app.instance_config import artifacts_config

    return bool(artifacts_config().get("enabled"))


def _decisions_switch() -> bool:
    from app.instance_config import get_company_decisions_enabled

    return get_company_decisions_enabled()


@dataclass(frozen=True)
class OffFeature:
    name: str
    what: str
    switch: str
    switched_on: Callable[[], bool] | None = None


FEATURES: dict[str, OffFeature] = {
    "agent_profiles": OffFeature(
        "Agents", "Assistants with their own data, skills and schedules that work for you.", "agent_profiles"
    ),
    "artifacts": OffFeature(
        "Artifacts",
        "Pages, reports and apps published at a stable link, to read, comment on and share.",
        "artifacts",
        _artifacts_switch,
    ),
    "company_decisions": OffFeature(
        "Decisions",
        "One log of the decisions your company made, who made them and why.",
        "company_decisions",
        _decisions_switch,
    ),
    "metric_governance": OffFeature(
        "Metric catalog", "Certified metric definitions and queries everyone can trust.", "metric_governance"
    ),
    "news": OffFeature("News", "Announcements and product updates for everyone, in one place.", "news"),
    "agnes_features": OffFeature(
        "What's new", "A tour of what Agnes can do and what changed lately.", "agnes_features"
    ),
    "issue_reports": OffFeature(
        "Reports", "Report a wrong answer or a problem and follow it to a fix.", "issue_reports"
    ),
    "mcp_connector_ui": OffFeature(
        "Editor connection", "Connect your code editor or desktop assistant to Agnes.", "mcp_connector_ui"
    ),
    "data_apps": OffFeature("Apps", "Interactive tools built on your data, shared with your team.", "data_apps"),
    "sharepoint": OffFeature(
        "SharePoint extraction", "Documents from SharePoint, extracted and kept in sync for Agnes.", "sharepoint"
    ),
    "studio": OffFeature("Studio", "Build and suggest skills, definitions and other content for Agnes.", "studio"),
    "knowledge_digests": OffFeature(
        "Knowledge digests", "Regular summaries of what changed in your company's knowledge.", "knowledge_digests"
    ),
    "contribute_skill": OffFeature(
        "Contribute a skill", "Share a skill you made so others can use it.", "contribute_skill"
    ),
    "store_moderation": OffFeature(
        "Store moderation", "Review what people submit before it reaches everyone.", "store_moderation"
    ),
    "issue_triage": OffFeature(
        "Issue triage", "Which team holds each open report, and how often triage was unsure or failed.", "issue_triage"
    ),
    "telemetry_health": OffFeature(
        "Telemetry health",
        "Whether session telemetry is being refused, kept up with and complete.",
        "telemetry_health",
    ),
    "app_opens_telemetry": OffFeature(
        "App usage",
        "How often each app is opened and by how many people.",
        "app_opens_telemetry",
    ),
    "wallet": OffFeature(
        "Wallet", "Budgets and purchases of paid data and tools, in one place.", "wallet", lambda: _wallet_available()
    ),
}

PATH_NAMES: dict[str, tuple[str, str]] = {
    "/certified-queries": ("Certified queries", "Queries an owner checked, ready to reuse with confidence."),
}


def _switch_on(name: str) -> bool:
    try:
        return bool(switch_value(name))
    except (KeyError, ValueError):
        return True


def _wallet_available() -> bool:
    if _switch_on("wallet"):
        return True
    from src.repositories import RequiresPostgresBackend, wallet_repo

    try:
        return bool(wallet_repo().any_wallet_exists())
    except RequiresPostgresBackend:
        return False


def feature_off(guard: str | None, user: dict[str, Any] | None = None, path: str = "") -> OffFeature | None:
    feature = FEATURES.get(guard or "")
    if feature is None:
        return None
    if feature.switched_on() if feature.switched_on is not None else _switch_on(feature.switch):
        return None
    if path.startswith("/admin") and not (user or {}).get("is_admin"):
        return None
    return feature


def setting_href(feature: OffFeature) -> str | None:
    try:
        key = ".".join(get_switch(feature.switch).config_keys)
    except KeyError:
        return None
    return setting_path(key) if key in FIELDS else None


def off_payload(feature: OffFeature, user: dict[str, Any] | None, path: str = "") -> dict[str, Any]:
    name, what = next(
        ((n, w) for prefix, (n, w) in PATH_NAMES.items() if path == prefix or path.startswith(prefix + "/")),
        (feature.name, feature.what),
    )
    is_admin = bool((user or {}).get("is_admin"))
    return {
        "name": name,
        "what": what,
        "setting_href": setting_href(feature) if is_admin else None,
    }
