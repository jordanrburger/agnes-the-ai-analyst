from urllib.parse import quote

METRIC_PAGE_PREFIX = "/metric-catalog"


def metric_path(metric_id: str) -> str:
    segments = str(metric_id).split("/")
    return METRIC_PAGE_PREFIX + "/" + "/".join(quote(segment, safe="") for segment in segments)
