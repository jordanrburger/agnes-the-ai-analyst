from urllib.parse import quote

METRIC_PAGE_PREFIX = "/metric-catalog"
LEGACY_METRICS_TAB = "/semantic-layer?tab=all_metrics"


def metric_path(metric_id: str) -> str:
    segments = str(metric_id).split("/")
    return METRIC_PAGE_PREFIX + "/" + "/".join(quote(segment, safe="") for segment in segments)


def _governance_enabled() -> bool:
    from app.instance_config import get_metric_governance_enabled

    return get_metric_governance_enabled()


def metrics_browse_path() -> str:
    return METRIC_PAGE_PREFIX if _governance_enabled() else LEGACY_METRICS_TAB


def metric_link(metric_id: str, name: str) -> str:
    if _governance_enabled():
        return metric_path(metric_id)
    return f"{LEGACY_METRICS_TAB}&q={quote(str(name or metric_id))}"
