from __future__ import annotations

import base64
import json
import logging
import re
import threading
import urllib.request
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

HEADER = "X-Vertex-AI-Labels"
OBSERVABILITY_HEADER_PREFIX = "x-goog-agent-platform-observability-label-"
INSTANCE_LABEL = "agnes_instance"
WORKLOAD_LABEL = "agnes_workload"
HOSTNAME_LABEL = "agnes_hostname"
GCP_PROJECT_ID_LABEL = "gcp_project_id"
GCP_PROJECT_NUMBER_LABEL = "gcp_project_number"
FIXED_LABELS = (INSTANCE_LABEL, WORKLOAD_LABEL, HOSTNAME_LABEL, GCP_PROJECT_ID_LABEL, GCP_PROJECT_NUMBER_LABEL)
RESERVED_LABELS = frozenset(FIXED_LABELS) - {INSTANCE_LABEL}
METADATA_PROJECT_URL = "http://metadata.google.internal/computeMetadata/v1/project/"
METADATA_TIMEOUT_S = 1.0
METADATA_THREAD_NAME = "vertex-labels-gcp-metadata"
MAX_LABELS = 32
MAX_LENGTH = 63

_KEY = re.compile(r"[a-z][a-z0-9_-]{0,62}")
_INVALID_CHARS = re.compile(r"[^a-z0-9_-]+")
_METADATA_MAX_BYTES = 256
_GCP_PROJECT_ID = re.compile(r"(?:[a-z0-9][a-z0-9.-]{0,252}:)?[a-z][a-z0-9-]{4,28}[a-z0-9]")
_GCP_PROJECT_NUMBER = re.compile(r"[0-9]{1,20}")

_gcp_project: tuple[str | None, str | None] | None = None
_gcp_fetching = False
_gcp_lock = threading.Lock()


def sanitize_label_key(raw: object) -> str | None:
    key = _INVALID_CHARS.sub("_", str(raw or "").strip().lower())[:MAX_LENGTH]
    return key if _KEY.fullmatch(key) else None


def sanitize_label_value(raw: object) -> str | None:
    value = _INVALID_CHARS.sub("-", str(raw or "").strip().lower()).strip("-")[:MAX_LENGTH]
    return value or None


def build_labels(
    instance: object,
    workload: object,
    extra: object,
    *,
    hostname: object = None,
    gcp_project_id: object = None,
    gcp_project_number: object = None,
) -> dict[str, str]:
    labels: dict[str, str] = {}
    instance_value = sanitize_label_value(instance)
    if instance_value is not None:
        labels[INSTANCE_LABEL] = instance_value
    extras = sorted(extra.items(), key=lambda item: str(item[0])) if isinstance(extra, Mapping) else []
    for raw_key, raw_value in extras:
        key = sanitize_label_key(raw_key)
        if key is None or key in RESERVED_LABELS:
            continue
        value = sanitize_label_value(raw_value)
        if value is None:
            labels.pop(key, None)
        else:
            labels[key] = value
    workload_value = sanitize_label_value(workload)
    if workload_value is not None:
        labels[WORKLOAD_LABEL] = workload_value
    for key, raw_value in (
        (HOSTNAME_LABEL, hostname),
        (GCP_PROJECT_ID_LABEL, gcp_project_id),
        (GCP_PROJECT_NUMBER_LABEL, gcp_project_number),
    ):
        value = sanitize_label_value(raw_value)
        if value is not None:
            labels[key] = value
    fixed = [key for key in FIXED_LABELS if key in labels]
    rest = [key for key in labels if key not in FIXED_LABELS]
    return {key: labels[key] for key in (fixed + rest)[:MAX_LABELS]}


def encode_header(labels: Mapping[str, str]) -> dict[str, str]:
    if not labels:
        return {}
    payload = json.dumps(dict(labels), separators=(",", ":"), sort_keys=True).encode("utf-8")
    return {HEADER: base64.b64encode(payload).decode("ascii")}


def encode_headers(labels: Mapping[str, str]) -> dict[str, str]:
    if not labels:
        return {}
    observability = {f"{OBSERVABILITY_HEADER_PREFIX}{key}": value for key, value in labels.items()}
    return {**encode_header(labels), **observability}


def is_label_header(name: str) -> bool:
    lowered = name.lower()
    return lowered == HEADER.lower() or lowered.startswith(OBSERVABILITY_HEADER_PREFIX)


def _instance_name() -> str | None:
    from app.instance_config import get_instance_slug, get_value

    slug = get_instance_slug()
    if slug:
        return slug
    configured = str(get_value("product_events", "instance_slug", default="") or "").strip()
    if configured:
        return configured
    return _public_host()


def _public_host() -> str | None:
    from urllib.parse import urlparse

    from app.instance_config import get_public_url

    try:
        host = urlparse(get_public_url()).hostname
    except ValueError:
        return None
    return None if host is None or _is_loopback(host) else host


def _is_loopback(host: str) -> bool:
    import ipaddress

    host = host.rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _read_project_metadata(name: str, pattern: re.Pattern[str]) -> str | None:
    request = urllib.request.Request(f"{METADATA_PROJECT_URL}{name}", headers={"Metadata-Flavor": "Google"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=METADATA_TIMEOUT_S) as response:
            if response.headers.get("Metadata-Flavor") != "Google":
                return None
            body = response.read(_METADATA_MAX_BYTES + 1)
    except (OSError, ValueError):
        return None
    if len(body) > _METADATA_MAX_BYTES:
        return None
    try:
        value = body.decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    return value if pattern.fullmatch(value) else None


def _fetch_gcp_project() -> None:
    global _gcp_project
    project: tuple[str | None, str | None] = (None, None)
    try:
        project_id = _read_project_metadata("project-id", _GCP_PROJECT_ID)
        if project_id is not None:
            project = (project_id, _read_project_metadata("numeric-project-id", _GCP_PROJECT_NUMBER))
    except Exception:
        logger.debug("gcp project metadata could not be read", exc_info=True)
    finally:
        _gcp_project = project


def prefetch_gcp_project() -> None:
    global _gcp_fetching, _gcp_project
    with _gcp_lock:
        if _gcp_project is not None or _gcp_fetching:
            return
        _gcp_fetching = True
    try:
        threading.Thread(target=_fetch_gcp_project, name=METADATA_THREAD_NAME, daemon=True).start()
    except RuntimeError:
        _gcp_project = (None, None)


def prefetch_gcp_project_if_vertex() -> None:
    from app.instance_config import get_value

    providers = (get_value("ai", "provider", default=""), get_value("chat", "llm", "provider", default=""))
    if any(str(provider or "").strip().lower() == "vertex" for provider in providers):
        prefetch_gcp_project()


def gcp_project() -> tuple[str | None, str | None]:
    project = _gcp_project
    if project is None:
        prefetch_gcp_project()
        return (None, None)
    return project


def request_labels(workload: str | None = None) -> dict[str, str]:
    try:
        from app.instance_config import get_value
        from src.observability.llm_context import current_llm_context

        extra = get_value("ai", "vertex", "request_labels", default={})
        project_id, project_number = gcp_project()
        return build_labels(
            _instance_name(),
            workload or current_llm_context().workload,
            extra,
            hostname=_public_host(),
            gcp_project_id=project_id,
            gcp_project_number=project_number,
        )
    except Exception:
        logger.warning("vertex request labels could not be built; the call goes out unlabelled", exc_info=True)
        return {}


def label_headers(workload: str | None = None) -> dict[str, str]:
    try:
        return encode_headers(request_labels(workload))
    except Exception:
        logger.warning("vertex request labels could not be encoded; the call goes out unlabelled", exc_info=True)
        return {}


def label_request(request: Any) -> None:
    try:
        for name in [name for name in request.headers if is_label_header(name)]:
            del request.headers[name]
        request.headers.update(label_headers())
    except Exception:
        logger.warning("vertex request labels could not be attached; the call goes out as it is", exc_info=True)


async def label_request_async(request: Any) -> None:
    label_request(request)


def labelled_google_settings(model_settings: Any) -> Any:
    try:
        labels = request_labels()
        if not labels:
            return model_settings
        return {**(model_settings or {}), "google_labels": labels}
    except Exception:
        logger.warning("vertex request labels could not be attached; the call goes out as it is", exc_info=True)
        return model_settings
