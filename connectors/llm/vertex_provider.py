"""Google Vertex AI provider for structured JSON extraction.

Claude on Vertex AI speaks the same Messages API as the first-party
endpoint — this module reuses :class:`AnthropicExtractor` wholesale and
only swaps the client (``anthropic.AnthropicVertex``) and the model-id
form. Auth is Google Application Default Credentials resolved inside the
SDK (GOOGLE_APPLICATION_CREDENTIALS -> gcloud ADC -> GCE/GKE metadata);
no API key exists in this mode.

This module is also the single home of :func:`to_vertex_model_id` — the
broker (``app/api/broker_vertex.py``) and readiness probes import it from
here rather than growing their own copies.
"""

import logging
import os
import re
from typing import Any

from .anthropic_provider import AnthropicExtractor
from .exceptions import LLMAuthError

logger = logging.getLogger(__name__)


def __getattr__(name: str) -> Any:
    # Same deferred-import hook as anthropic_provider: keeps the heavy SDK
    # off the app.main import path while leaving
    # `connectors.llm.vertex_provider.anthropic` patchable in tests.
    if name == "anthropic":
        import anthropic

        return anthropic
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# First-party dated model ids end in "-YYYYMMDD"; Vertex spells the same
# snapshot with an "@" separator ("claude-haiku-4-5@20251001"). Bare
# current-gen ids ("claude-sonnet-4-6") are identical on both platforms.
_DATED_ID = re.compile(r"^(.*)-(\d{8})$")

_DEFAULT_REGION = "global"

# The exact character classes ``app/api/broker_vertex.py``'s path parser
# enforces for the project and location segments. Configured values are held
# to them too, for two reasons:
#
# 1. A configured project/region outside these classes can never equal the
#    groups a native Vertex path parses to, so every sandbox request would be
#    refused with an opaque 403 and no boot-time signal.
# 2. Both are interpolated straight into the outbound URL for Messages-format
#    callers — and the region becomes part of the HOSTNAME
#    (``{region}-aiplatform.googleapis.com``). A region carrying ``/``, ``.``
#    or ``@`` would point the server-side Google OAuth token at a host that is
#    not Google's; a project id carrying ``/`` or ``?`` would walk the signed
#    request off its intended path. Validating where the value is read keeps
#    credential egress pinned, per the security playbook.
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_REGION_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def invalid_vertex_setting(project_id: str, region: str) -> str | None:
    """Name of the first malformed setting, or ``None`` when both are sane.

    Returns ``"project_id"`` / ``"region"`` so callers can name the offending
    key in an operator-facing message.
    """
    if not _PROJECT_ID_RE.match((project_id or "").strip()):
        return "project_id"
    if not is_valid_vertex_region(region):
        return "region"
    return None


def is_valid_vertex_region(region: str) -> bool:
    return bool(_REGION_RE.match((region or "").strip().lower()))


# The multi-regions are served neither by the global host nor by the regional
# "<region>-aiplatform" pattern -- "eu-aiplatform.googleapis.com" is not a host
# Vertex answers on. They have their own endpoint namespace. Kept a closed set
# so only these two names are ever interpolated into a hostname, per _REGION_RE
# above.
MULTI_REGIONS = frozenset({"eu", "us"})


def vertex_api_base(region: str) -> str:
    """The Vertex API origin for a configured region, with no version path.

    The single place that turns a configured region into a hostname: the
    broker composes outbound URLs from it, and ``create_vertex_client`` hands
    it to the SDK, whose own mapping is wrong for ``eu``.
    """
    r = (region or "").strip().lower()
    if r == "global":
        return "https://aiplatform.googleapis.com"
    if r in MULTI_REGIONS:
        return f"https://aiplatform.{r}.rep.googleapis.com"
    return f"https://{r}-aiplatform.googleapis.com"


def to_vertex_model_id(model: str) -> str:
    """Translate a first-party model id into its Vertex AI form.

    'claude-haiku-4-5-20251001' -> 'claude-haiku-4-5@20251001'; ids that
    already carry an '@' (or any non-dated id) pass through unchanged, so
    the function is idempotent and accepts either spelling.
    """
    m = (model or "").strip()
    if "@" in m:
        return m
    dated = _DATED_ID.match(m)
    if dated:
        return f"{dated.group(1)}@{dated.group(2)}"
    return m


def base_model_id(model: str) -> str:
    m = (model or "").strip().lower().split("@", 1)[0]
    dated = _DATED_ID.match(m)
    return dated.group(1) if dated else m


def _configured_model_regions() -> dict:
    try:
        from app.instance_config import get_value

        regions = get_value("ai", "vertex", "model_regions", default=None)
    except Exception:  # noqa: BLE001
        return {}
    return regions if isinstance(regions, dict) else {}


def vertex_region_for_model(model: str, region: str) -> str:
    wanted = base_model_id(model)
    for configured_model, configured_region in _configured_model_regions().items():
        if base_model_id(str(configured_model)) != wanted:
            continue
        mapped = str(configured_region or "").strip().lower()
        if not is_valid_vertex_region(mapped):
            raise ValueError(
                f"ai.vertex.model_regions[{configured_model!r}] is malformed — the region becomes part of the "
                "Vertex API hostname, so it is held to lowercase letters, digits and dash"
            )
        return mapped
    return region


def resolve_vertex_settings(vertex_cfg: dict | None) -> tuple[str, str]:
    """Resolve (project_id, region) from a config dict + environment.

    Accepts any plain dict with optional ``project_id`` / ``region`` keys
    (works for both the ``ai.vertex`` and ``chat.llm.vertex`` blocks).
    Falls back to the SDK-standard env vars ANTHROPIC_VERTEX_PROJECT_ID and
    CLOUD_ML_REGION; region defaults to "global". Missing project_id is a
    hard error — there is no sane default for where spend lands.
    """
    cfg = vertex_cfg if isinstance(vertex_cfg, dict) else {}
    project_id = str(cfg.get("project_id") or "").strip() or os.environ.get("ANTHROPIC_VERTEX_PROJECT_ID", "").strip()
    region = (
        str(cfg.get("region") or "").strip() or os.environ.get("CLOUD_ML_REGION", "").strip() or _DEFAULT_REGION
    ).lower()
    if not project_id:
        raise ValueError(
            "Vertex provider needs a GCP project id — set ai.vertex.project_id "
            "in instance.yaml or the ANTHROPIC_VERTEX_PROJECT_ID env var"
        )
    bad = invalid_vertex_setting(project_id, region)
    if bad:
        raise ValueError(
            f"Vertex {bad} is malformed — the value is interpolated into the "
            f"Vertex API URL (the region becomes part of the hostname), so it "
            f"is held to the Google resource-id character set: "
            f"{'letters, digits, dot, dash, underscore' if bad == 'project_id' else 'lowercase letters, digits, dash'}"
        )
    return project_id, region


def _vertex_client_kwargs(
    project_id: str, region: str, options: dict[str, Any], http_client: Any, *, pin_multi_region: bool = True
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {**options, "project_id": project_id, "region": region, "http_client": http_client}
    if pin_multi_region and (region or "").strip().lower() in MULTI_REGIONS:
        kwargs["base_url"] = f"{vertex_api_base(region)}/v1"
    return kwargs


def _labelled_http_client(anthropic: Any) -> Any:
    from src.llm_vertex_labels import label_request

    class LabelledHttpxClient(anthropic.DefaultHttpxClient):
        def __del__(self) -> None:
            try:
                if not self.is_closed:
                    self.close()
            except Exception:  # noqa: BLE001, S110
                pass

    return LabelledHttpxClient(event_hooks={"request": [label_request]})


def _labelled_async_http_client(anthropic: Any) -> Any:
    import asyncio

    from src.llm_vertex_labels import label_request_async

    class LabelledAsyncHttpxClient(anthropic.DefaultAsyncHttpxClient):
        def __del__(self) -> None:
            try:
                if not self.is_closed:
                    asyncio.get_running_loop().create_task(self.aclose())
            except Exception:  # noqa: BLE001, S110
                pass

    return LabelledAsyncHttpxClient(event_hooks={"request": [label_request_async]})


def create_vertex_client(
    *,
    project_id: str,
    region: str,
    timeout: float | None = None,
    max_retries: int | None = None,
    pin_multi_region: bool = True,
):
    """Raw ``anthropic.AnthropicVertex`` client for non-extractor call-sites

    (auto-title, vision OCR, readiness probes). Credentials come from
    Google ADC inside the SDK; nothing is minted here.
    """
    import anthropic  # deferred — see module __getattr__

    options: dict[str, Any] = {}
    if timeout is not None:
        options["timeout"] = timeout
    if max_retries is not None:
        options["max_retries"] = max_retries
    http_client = _labelled_http_client(anthropic)
    return anthropic.AnthropicVertex(
        **_vertex_client_kwargs(project_id, region, options, http_client, pin_multi_region=pin_multi_region)
    )


def create_async_vertex_client(*, project_id: str, region: str, **options: Any):
    import anthropic

    http_client = _labelled_async_http_client(anthropic)
    return anthropic.AsyncAnthropicVertex(**_vertex_client_kwargs(project_id, region, options, http_client))


def _is_google_auth_error(exc: BaseException) -> bool:
    """True when the exception chain contains a google.auth failure."""
    seen: BaseException | None = exc
    while seen is not None:
        if type(seen).__module__.startswith("google.auth"):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


class VertexExtractor(AnthropicExtractor):
    """Structured JSON extractor running Claude through Google Vertex AI.

    Inherits the whole retry/truncation/structured-output loop from
    AnthropicExtractor; only the client construction and the model-id
    spelling differ. Structured output (output_config json_schema) is GA
    on Vertex, so the request shape carries over unchanged.
    """

    # Vertex bills through Google Cloud, so its calls are labelled the same
    # way every other Vertex call site is
    # (`src/observability/llm_tracing.py::provider_label`) — never the bare
    # "vertex" setting value the config resolves to.
    _TRACE_PROVIDER = "gcp.vertex_ai"

    def __init__(self, project_id: str, region: str, model: str, *, region_pinned: bool = False) -> None:
        # Deliberately does NOT call super().__init__ — there is no API key.
        region = region if region_pinned else vertex_region_for_model(model, region)
        self._client = create_vertex_client(project_id=project_id, region=region)
        self._model = to_vertex_model_id(model)

    def _attempt_extraction(self, *args: Any, **kwargs: Any) -> dict:
        try:
            return super()._attempt_extraction(*args, **kwargs)
        except Exception as e:
            if _is_google_auth_error(e):
                raise LLMAuthError(
                    "Google ADC credentials unavailable — set GOOGLE_APPLICATION_CREDENTIALS "
                    "or run on a GCP workload identity"
                ) from e
            raise
