from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime

ENV_URL = "AGNES_RC_URL"
ENV_TOKEN = "AGNES_RC_TOKEN"
ENV_EXPECTED_VERSION = "AGNES_RC_EXPECTED_VERSION"
ENV_RUN_ID = "AGNES_RC_RUN_ID"
RUN_PREFIX_RE = re.compile(
    r"^rcqa-(?:(?![gG][hH]-)[A-Za-z0-9]+|gh-[0-9]+-[0-9]+(?:-baseline|-(?:cand|base|upg|l1|l2)-[a-z0-9]+)?)-$"
)
ENV_LLM = "AGNES_RC_LLM"
ENV_KEEP_SEED = "AGNES_RC_KEEP_SEED"
ENV_VOLUME = "AGNES_RC_VOLUME"
VOLUME_STANDARD = "standard"
VOLUME_HEAVY = "heavy"
VOLUMES = (VOLUME_STANDARD, VOLUME_HEAVY)
ENV_SADPATH = "AGNES_RC_SADPATH"
ENV_DISPOSABLE = "AGNES_RC_DISPOSABLE"
HASHED_SLUG_TAG = "rq-"
HASHED_SLUG_DIGITS = 16

NUMERIC_DEFAULTS: dict[str, float] = {
    "AGNES_RC_HTTP_TIMEOUT_S": 30.0,
    "AGNES_RC_STREAM_TIMEOUT_S": 240.0,
    "AGNES_RC_OPENAPI_TIMEOUT_S": 240.0,
    "AGNES_RC_OPENAPI_ATTEMPTS": 2,
    "AGNES_RC_UPLOAD_POLL_S": 120.0,
    "AGNES_RC_POLL_INTERVAL_S": 2.0,
    "AGNES_RC_CATALOG_WAIT_S": 330.0,
    "AGNES_RC_TEST_TIMEOUT_S": 900.0,
    "AGNES_RC_CONCURRENT_POSTS": 5,
    "AGNES_RC_JOB_ENQUEUES": 10,
    "AGNES_RC_TOKEN_TTL_DAYS": 1,
    "AGNES_RC_CHAT_PURGE_PAGE_SIZE": 200,
    "AGNES_RC_INGEST_TIMEOUT_S": 600.0,
    "AGNES_RC_UPLOAD_TIMEOUT_S": 600.0,
    "AGNES_RC_QUERY_TIMEOUT_S": 180.0,
    "AGNES_RC_QUERY_WAIT_S": 330.0,
    "AGNES_RC_VIEW_WAIT_S": 90.0,
    "AGNES_RC_SEMANTIC_SYNC_TIMEOUT_S": 180.0,
    "AGNES_RC_KNOWLEDGE_WAIT_S": 900.0,
    "AGNES_RC_STORE_REVIEW_S": 240.0,
    "AGNES_RC_SAMPLE_TIMEOUT_S": 1800.0,
    "AGNES_RC_RATE_LIMIT_RETRY_MAX_S": 30.0,
    "AGNES_RC_VISION_RETRIES": 3,
    "AGNES_RC_VISION_BACKOFF_S": 30.0,
    "AGNES_RC_VISION_BACKOFF_MAX_S": 120.0,
    "AGNES_RC_UI_HSCROLL_TOLERANCE_PX": 2,
    "AGNES_RC_UI_HSCROLL_OFFENDERS": 3,
}

MISSING_ENV_REASON = f"remote regression suite needs {ENV_URL} and {ENV_TOKEN} (admin PAT); not set, skipping"
LLM_DISABLED_REASON = f"spends LLM tokens on the target instance; set {ENV_LLM}=1 to run"
HEAVY_DISABLED_REASON = f"heavy volume only; set {ENV_VOLUME}={VOLUME_HEAVY} to run"
SADPATH_DISABLED_REASON = (
    f"unconfirmed sad-path hypothesis, kept out of the acceptance run; set {ENV_SADPATH}=1 for a confirmation run"
)
DISPOSABLE_DISABLED_REASON = (
    "leaves store rows, plugin trees or stub users that cleanup cannot remove; runs only on a throwaway "
    f"instance with {ENV_DISPOSABLE}=1, never set in the shared env file"
)


@dataclass(frozen=True)
class RemoteConfig:
    base_url: str | None
    admin_token: str | None
    expected_version: str | None
    run_id: str
    llm_enabled: bool
    keep_seed: bool
    sadpath_enabled: bool
    disposable: bool
    http_timeout_s: float
    stream_timeout_s: float
    openapi_timeout_s: float
    openapi_attempts: int
    upload_poll_s: float
    poll_interval_s: float
    catalog_wait_s: float
    test_timeout_s: float
    concurrent_posts: int
    job_enqueues: int
    token_ttl_days: int
    chat_purge_page_size: int
    volume: str
    ingest_timeout_s: float
    upload_timeout_s: float
    query_timeout_s: float
    query_wait_s: float
    view_wait_s: float
    semantic_sync_timeout_s: float
    knowledge_wait_s: float
    store_review_s: float
    sample_timeout_s: float
    rate_limit_retry_max_s: float
    vision_retries: int
    vision_backoff_s: float
    vision_backoff_max_s: float
    ui_hscroll_tolerance_px: int
    ui_hscroll_offenders: int

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.admin_token)

    @property
    def heavy(self) -> bool:
        return self.volume == VOLUME_HEAVY

    @property
    def prefix(self) -> str:
        return f"rcqa-{self.run_id}-"

    @property
    def slug_prefix(self) -> str:
        return re.sub(r"[^a-z0-9-]+", "-", self.prefix.lower())

    def persona_email(self, persona: str) -> str:
        return f"{self.prefix}{persona}@example.com".lower()

    def __repr__(self) -> str:
        return f"RemoteConfig(base_url={self.base_url!r}, run_id={self.run_id!r}, configured={self.configured})"


def hashed_slug_prefix(prefix: str) -> str:
    digest = hashlib.sha256(prefix.lower().encode()).hexdigest()[:HASHED_SLUG_DIGITS]
    return f"{HASHED_SLUG_TAG}{digest}-"


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip() == "1"


def _number(name: str) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return float(NUMERIC_DEFAULTS[name])
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {raw!r}")
    return value


def _count(name: str) -> int:
    value = _number(name)
    if not value.is_integer():
        raise ValueError(f"{name} must be a whole number, got {value!r}")
    return int(value)


def _volume() -> str:
    value = os.environ.get(ENV_VOLUME, "").strip() or VOLUME_STANDARD
    if value not in VOLUMES:
        raise ValueError(f"{ENV_VOLUME} must be one of {VOLUMES}, got {value!r}")
    return value


def _default_run_id() -> str:
    return "local-" + datetime.now(UTC).strftime("%Y%m%d%H%M%S")


def load_config() -> RemoteConfig:
    base_url = os.environ.get(ENV_URL, "").strip().rstrip("/") or None
    admin_token = os.environ.get(ENV_TOKEN, "").strip() or None
    run_id = (os.environ.get(ENV_RUN_ID, "").strip() or _default_run_id()).lower()
    return RemoteConfig(
        base_url=base_url,
        admin_token=admin_token,
        expected_version=os.environ.get(ENV_EXPECTED_VERSION, "").strip() or None,
        run_id=run_id,
        llm_enabled=_flag(ENV_LLM),
        keep_seed=_flag(ENV_KEEP_SEED),
        sadpath_enabled=_flag(ENV_SADPATH),
        disposable=_flag(ENV_DISPOSABLE),
        http_timeout_s=_number("AGNES_RC_HTTP_TIMEOUT_S"),
        stream_timeout_s=_number("AGNES_RC_STREAM_TIMEOUT_S"),
        openapi_timeout_s=_number("AGNES_RC_OPENAPI_TIMEOUT_S"),
        openapi_attempts=int(_number("AGNES_RC_OPENAPI_ATTEMPTS")),
        upload_poll_s=_number("AGNES_RC_UPLOAD_POLL_S"),
        poll_interval_s=_number("AGNES_RC_POLL_INTERVAL_S"),
        catalog_wait_s=_number("AGNES_RC_CATALOG_WAIT_S"),
        test_timeout_s=_number("AGNES_RC_TEST_TIMEOUT_S"),
        concurrent_posts=int(_number("AGNES_RC_CONCURRENT_POSTS")),
        job_enqueues=int(_number("AGNES_RC_JOB_ENQUEUES")),
        token_ttl_days=int(_number("AGNES_RC_TOKEN_TTL_DAYS")),
        chat_purge_page_size=int(_number("AGNES_RC_CHAT_PURGE_PAGE_SIZE")),
        volume=_volume(),
        ingest_timeout_s=_number("AGNES_RC_INGEST_TIMEOUT_S"),
        upload_timeout_s=_number("AGNES_RC_UPLOAD_TIMEOUT_S"),
        query_timeout_s=_number("AGNES_RC_QUERY_TIMEOUT_S"),
        query_wait_s=_number("AGNES_RC_QUERY_WAIT_S"),
        view_wait_s=_number("AGNES_RC_VIEW_WAIT_S"),
        semantic_sync_timeout_s=_number("AGNES_RC_SEMANTIC_SYNC_TIMEOUT_S"),
        knowledge_wait_s=_number("AGNES_RC_KNOWLEDGE_WAIT_S"),
        store_review_s=_number("AGNES_RC_STORE_REVIEW_S"),
        sample_timeout_s=_number("AGNES_RC_SAMPLE_TIMEOUT_S"),
        rate_limit_retry_max_s=_number("AGNES_RC_RATE_LIMIT_RETRY_MAX_S"),
        vision_retries=_count("AGNES_RC_VISION_RETRIES"),
        vision_backoff_s=_number("AGNES_RC_VISION_BACKOFF_S"),
        vision_backoff_max_s=_number("AGNES_RC_VISION_BACKOFF_MAX_S"),
        ui_hscroll_tolerance_px=_count("AGNES_RC_UI_HSCROLL_TOLERANCE_PX"),
        ui_hscroll_offenders=_count("AGNES_RC_UI_HSCROLL_OFFENDERS"),
    )


_CONFIG: RemoteConfig | None = None


def get_config() -> RemoteConfig:
    global _CONFIG
    if _CONFIG is None:
        _CONFIG = load_config()
    return _CONFIG
