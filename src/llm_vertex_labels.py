from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

SWITCH = "vertex_request_labels"
HEADER = "X-Vertex-AI-Labels"
INSTANCE_LABEL = "agnes_instance"
WORKLOAD_LABEL = "agnes_workload"
MAX_LABELS = 32
MAX_LENGTH = 63

_KEY = re.compile(r"[a-z][a-z0-9_-]{0,62}")
_INVALID_CHARS = re.compile(r"[^a-z0-9_-]+")


def sanitize_label_key(raw: object) -> str | None:
    key = _INVALID_CHARS.sub("_", str(raw or "").strip().lower())[:MAX_LENGTH]
    return key if _KEY.fullmatch(key) else None


def sanitize_label_value(raw: object) -> str | None:
    value = _INVALID_CHARS.sub("-", str(raw or "").strip().lower()).strip("-")[:MAX_LENGTH]
    return value or None


def build_labels(instance: object, workload: object, extra: object) -> dict[str, str]:
    wanted: dict[str, object] = {INSTANCE_LABEL: instance}
    if isinstance(extra, Mapping):
        wanted.update({str(key): value for key, value in sorted(extra.items(), key=lambda item: str(item[0]))})
    wanted[WORKLOAD_LABEL] = workload
    labels: dict[str, str] = {}
    for raw_key, raw_value in wanted.items():
        key = sanitize_label_key(raw_key)
        value = sanitize_label_value(raw_value)
        if key is None or value is None:
            labels.pop(key or "", None)
            continue
        labels[key] = value
    fixed = [key for key in (INSTANCE_LABEL, WORKLOAD_LABEL) if key in labels]
    rest = [key for key in labels if key not in (INSTANCE_LABEL, WORKLOAD_LABEL)]
    return {key: labels[key] for key in (fixed + rest)[:MAX_LABELS]}


def encode_header(labels: Mapping[str, str]) -> dict[str, str]:
    if not labels:
        return {}
    payload = json.dumps(dict(labels), separators=(",", ":"), sort_keys=True).encode("utf-8")
    return {HEADER: base64.b64encode(payload).decode("ascii")}


def request_labels(workload: str | None = None) -> dict[str, str]:
    try:
        from app.instance_config import get_value
        from app.switches import switch_value

        if not switch_value(SWITCH):
            return {}
        from src.observability.llm_context import current_llm_context
        from src.product_events.emit import instance_slug

        extra = get_value("ai", "vertex", "request_labels", default={})
        return build_labels(instance_slug(), workload or current_llm_context().workload, extra)
    except Exception:
        logger.warning("vertex request labels could not be built; the call goes out unlabelled", exc_info=True)
        return {}


def label_headers(workload: str | None = None) -> dict[str, str]:
    return encode_header(request_labels(workload))


def without_label_header(headers: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in headers.items() if key.lower() != HEADER.lower()}


def labelled_headers(headers: Mapping[str, Any], workload: str | None = None) -> dict[str, Any]:
    return {**without_label_header(headers), **label_headers(workload)}


def sync_middleware(request: Any, call_next: Any) -> Any:
    return call_next(request.copy(headers=labelled_headers(request.headers)))


async def async_middleware(request: Any, call_next: Any) -> Any:
    return await call_next(request.copy(headers=labelled_headers(request.headers)))


def google_model_settings() -> dict[str, Any] | None:
    labels = request_labels()
    return {"google_labels": labels} if labels else None
