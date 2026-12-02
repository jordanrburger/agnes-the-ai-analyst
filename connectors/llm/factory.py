"""Factory for creating structured extractors from instance configuration.

Reads the ai: section from instance.yaml (already resolved by config/loader.py)
and creates the appropriate StructuredExtractor implementation.
"""

import logging
import os
from functools import partial
from urllib.parse import urlparse

from .anthropic_provider import AnthropicExtractor
from .base import StructuredExtractor
from .openai_compat import OpenAICompatExtractor
from .providers import PROVIDER_KINDS, PROVIDER_NAME, NamedProvider, ProviderBoundExtractor, provider_key_secret
from .pydantic_ai_provider import PydanticAIExtractor
from .runtime import PROVIDERS, RUNTIME_ONLY_PROVIDERS, SWITCH, ModelSpec, runtime_enabled
from .vertex_provider import VertexExtractor, invalid_vertex_setting, resolve_vertex_settings

logger = logging.getLogger(__name__)

# Default model when not specified in config
DEFAULT_MODEL = "claude-haiku-5-5"

# Default structured output strategy
DEFAULT_STRUCTURED_OUTPUT = "auto"

# Tier → concrete model ID. Used by guardrails (and any future feature)
# that wants to expose a "haiku|sonnet|opus" knob to operators without
# pinning them to a specific dated model. Update here when bumping the
# fleet to a newer model family — callers stay on the abstract tier.
MODEL_TIERS: dict[str, str] = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
}


#: Current Claude models, newest first — what an admin is offered when the
#: provider cannot list its own models (Vertex, or a listing that failed).
#: Keep only models worth picking today; update with MODEL_TIERS.
CURRENT_CLAUDE_MODELS: tuple[str, ...] = (
    "claude-opus-5-5",
    "claude-fable-5-2",
    "claude-sonnet-5-5",
    "claude-haiku-5-5",
)


def resolve_model_tier(tier: str) -> str:
    """Map an abstract tier ('haiku'|'sonnet'|'opus') to a concrete model ID.

    Accepts the tier name OR a concrete model ID (passed through unchanged
    so operators who already know the exact ID they want can hard-pin it
    in instance.yaml). Unknown tier names raise ValueError so a typo in
    config surfaces at startup, not at first review call.
    """
    if not tier:
        return DEFAULT_MODEL
    tier = tier.strip()
    if tier in MODEL_TIERS:
        return MODEL_TIERS[tier]
    if tier.startswith("claude-"):
        return tier
    raise ValueError(f"Unknown model tier {tier!r}. Use one of {sorted(MODEL_TIERS)} or a concrete claude-* model ID.")


def page_ai_key() -> str:
    try:
        from src.repositories import system_secrets_repo

        return (system_secrets_repo().get("ai/api_key") or "").strip()
    except Exception:
        logger.warning("could not read the AI key saved in the vault (ai/api_key)", exc_info=True)
        return ""


def provider_key(name: str) -> str:
    try:
        from src.repositories import system_secrets_repo

        return (system_secrets_repo().get(provider_key_secret(name)) or "").strip()
    except Exception:
        logger.warning("could not read the key of AI provider %s from the vault", name, exc_info=True)
        return ""


def create_extractor(ai_config: dict, *, api_key: str | None = None) -> StructuredExtractor:
    """Create a structured extractor from the ai: config section.

    Supports two configuration formats:

    New format (explicit provider):
        ai:
          provider: anthropic | openai_compat | vertex
          api_key: ${ANTHROPIC_API_KEY}       # not used by vertex (Google ADC)
          model: claude-haiku-5-5
          base_url: https://api.example.com/v1  # required for openai_compat
          structured_output: auto  # strict | json | auto (ignored by
                                   # anthropic/vertex — both are native json_schema)
          vertex:                  # vertex only
            project_id: my-gcp-project
            region: global

    Legacy format (backward compatible):
        ai:
          anthropic_api_key: ${ANTHROPIC_API_KEY}

    Args:
        ai_config: The ai: section dict from instance.yaml,
            already resolved by config/loader.py.

    Returns:
        A StructuredExtractor instance.

    Raises:
        ValueError: If configuration is invalid or incomplete.
    """
    if not ai_config or not isinstance(ai_config, dict):
        raise ValueError(
            "ai: section in instance.yaml must be a non-empty dict. "
            "Example:\n  ai:\n    provider: anthropic\n    api_key: ${ANTHROPIC_API_KEY}"
        )

    provider = ai_config.get("provider") or (
        "anthropic" if "anthropic_api_key" not in ai_config and page_ai_key() else None
    )

    if runtime_enabled():
        return _create_runtime_extractor(ai_config, provider, api_key=api_key)

    if provider in RUNTIME_ONLY_PROVIDERS:
        raise ValueError(
            f"ai.provider '{provider}' needs the {SWITCH} switch on. "
            "Supported without it: 'anthropic', 'openai_compat', 'vertex'."
        )

    # Legacy format detection: anthropic_api_key present, no provider
    if not provider and "anthropic_api_key" in ai_config:
        api_key = page_ai_key() or ai_config["anthropic_api_key"]
        _validate_api_key(api_key)
        model = ai_config.get("model", DEFAULT_MODEL)
        logger.info("Creating AnthropicExtractor (legacy config), model=%s", model)
        return AnthropicExtractor(api_key=api_key, model=model)

    if not provider:
        raise ValueError(
            "ai.provider is required in instance.yaml. "
            "Supported: 'anthropic', 'openai_compat', 'vertex'. "
            "Hint: use ${ENV_VAR} syntax for secrets."
        )

    if provider == "vertex":
        # No API key in this mode — auth is Google ADC inside the SDK.
        # Fail fast on the missing extra: AnthropicVertex constructs fine
        # without google-auth and would only blow up at first request.
        try:
            import google.auth  # noqa: F401
        except ImportError as e:
            raise ValueError(
                "ai.provider 'vertex' requires the anthropic[vertex] extra (pip install 'anthropic[vertex]')"
            ) from e
        project_id, region = resolve_vertex_settings(ai_config.get("vertex"))
        model = ai_config.get("model", DEFAULT_MODEL)
        # project/region are not secrets — safe to log.
        logger.info("Creating VertexExtractor, project=%s, region=%s, model=%s", project_id, region, model)
        return VertexExtractor(project_id=project_id, region=region, model=model)

    if api_key is None:
        api_key = page_ai_key() or ai_config.get("api_key", "")
    _validate_api_key(api_key)
    model = ai_config.get("model", DEFAULT_MODEL)

    if provider == "anthropic":
        logger.info("Creating AnthropicExtractor, model=%s", model)
        return AnthropicExtractor(api_key=api_key, model=model)

    elif provider == "openai_compat":
        base_url = ai_config.get("base_url", "")
        if not base_url:
            raise ValueError(
                "ai.base_url is required when provider is 'openai_compat'. Example: base_url: https://api.openai.com/v1"
            )
        _require_allowed_base_url(base_url)
        structured_output = ai_config.get(
            "structured_output",
            DEFAULT_STRUCTURED_OUTPUT,
        )
        if structured_output not in ("strict", "json", "auto"):
            raise ValueError(f"ai.structured_output must be 'strict', 'json', or 'auto', got '{structured_output}'")

        verify_ssl = ai_config.get("verify_ssl", True)

        safe_url = _sanitize_url(base_url)
        logger.info(
            "Creating OpenAICompatExtractor, url=%s, model=%s, structured_output=%s, verify_ssl=%s",
            safe_url,
            model,
            structured_output,
            verify_ssl,
        )
        return OpenAICompatExtractor(
            api_key=api_key,
            base_url=base_url,
            model=model,
            structured_output=structured_output,
            verify_ssl=verify_ssl,
        )

    else:
        raise ValueError(
            f"Unknown ai.provider '{provider}'. "
            f"Supported: 'anthropic', 'openai_compat', 'vertex'. "
            f"Hint: use ${{ENV_VAR}} syntax for secrets."
        )


def _create_runtime_extractor(
    ai_config: dict, provider: str | None, *, api_key: str | None = None
) -> PydanticAIExtractor:
    default_model = "" if provider in RUNTIME_ONLY_PROVIDERS else DEFAULT_MODEL
    spec = _runtime_spec(ai_config, provider, ai_config.get("model") or default_model, api_key=api_key)
    if spec.provider != "openai_compat":
        return PydanticAIExtractor(spec)
    structured_output = ai_config.get("structured_output", DEFAULT_STRUCTURED_OUTPUT)
    if structured_output not in ("strict", "json", "auto"):
        raise ValueError(f"ai.structured_output must be 'strict', 'json', or 'auto', got '{structured_output}'")
    return PydanticAIExtractor(spec, structured_output=structured_output)


def _runtime_spec(ai_config: dict, provider: str | None, model: str, *, api_key: str | None = None) -> ModelSpec:
    if not provider and "anthropic_api_key" in ai_config:
        api_key = page_ai_key() or ai_config["anthropic_api_key"]
        _validate_api_key(api_key)
        logger.info("Creating LLM runtime model (legacy config), provider=anthropic, model=%s", model)
        return ModelSpec("anthropic", model, api_key=api_key)
    if not provider:
        raise ValueError(f"ai.provider is required in instance.yaml. Supported: {', '.join(PROVIDERS)}.")
    if provider not in PROVIDERS:
        raise ValueError(f"Unknown ai.provider '{provider}'. Supported: {', '.join(PROVIDERS)}.")
    if provider == "vertex":
        project_id, region = resolve_vertex_settings(ai_config.get("vertex"))
        logger.info(
            "Creating LLM runtime model, provider=vertex, project=%s, region=%s, model=%s", project_id, region, model
        )
        return ModelSpec("vertex", model, vertex=(project_id, region))
    if provider in RUNTIME_ONLY_PROVIDERS and not model:
        raise ValueError(f"ai.model is required when ai.provider is '{provider}'.")
    if api_key is None:
        api_key = page_ai_key() or ai_config.get("api_key", "")
    _validate_api_key(api_key)
    if provider != "openai_compat":
        logger.info("Creating LLM runtime model, provider=%s, model=%s", provider, model)
        return ModelSpec(provider, model, api_key=api_key)
    base_url = ai_config.get("base_url", "")
    if not base_url:
        raise ValueError(
            "ai.base_url is required when provider is 'openai_compat'. Example: base_url: https://api.openai.com/v1"
        )
    _require_allowed_base_url(base_url)
    logger.info("Creating LLM runtime model, provider=openai_compat, url=%s, model=%s", _sanitize_url(base_url), model)
    return ModelSpec(
        "openai_compat",
        model,
        api_key=api_key,
        base_url=base_url,
        verify_ssl=bool(ai_config.get("verify_ssl", True)),
    )


def runtime_model_spec(model: str, ai_config: dict | None = None) -> ModelSpec:
    cfg = ai_config if ai_config is not None else _load_ai_config_or_none()
    if not isinstance(cfg, dict) or not cfg:
        raise ValueError(f"model {model!r} is served by the ai: provider, and instance.yaml has no ai: block")
    provider = cfg.get("provider") or ("anthropic" if "anthropic_api_key" not in cfg and page_ai_key() else None)
    return _runtime_spec(cfg, provider, model)


def create_named_extractor(provider: NamedProvider, model: str) -> StructuredExtractor:
    if not PROVIDER_NAME.fullmatch(provider.name):
        raise ValueError(f"{provider.path} is not a valid AI provider name")
    if provider.kind not in PROVIDER_KINDS:
        raise ValueError(f"{provider.path}.provider must be one of {', '.join(PROVIDER_KINDS)}")
    if provider.kind in RUNTIME_ONLY_PROVIDERS and not runtime_enabled():
        raise ValueError(f"{provider.path} is a {provider.kind} provider, which needs the {SWITCH} switch on")
    settings = {**provider.settings, "model": model}
    if provider.kind == "vertex":
        block = settings.get("vertex")
        vertex = block if isinstance(block, dict) else {}
        project_id = str(vertex.get("project_id") or "").strip()
        region = str(vertex.get("region") or "").strip().lower() or "global"
        if not project_id:
            raise ValueError(f"{provider.path}.vertex.project_id is required")
        bad = invalid_vertex_setting(project_id, region)
        if bad:
            raise ValueError(f"{provider.path}.vertex.{bad} is malformed")
        if runtime_enabled():
            spec = ModelSpec("vertex", model, vertex=(project_id, region), region_pinned=True)
            return ProviderBoundExtractor(PydanticAIExtractor(spec), provider.name)
        return ProviderBoundExtractor(
            VertexExtractor(project_id=project_id, region=region, model=model, region_pinned=True), provider.name
        )
    if provider.kind == "openai_compat":
        base_url = settings.get("base_url")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError(f"{provider.path}.base_url is required for an openai_compat provider")
        _require_allowed_base_url(base_url, field=f"{provider.path}.base_url")
    api_key = provider_key(provider.name)
    if not api_key:
        raise ValueError(f"{provider.path} has no key; set it with agnes admin ai-key set --provider {provider.name}")
    return ProviderBoundExtractor(create_extractor(settings, api_key=api_key), provider.name)


def _anthropic_extractor(api_key: str, model: str) -> AnthropicExtractor:
    if runtime_enabled():
        return PydanticAIExtractor(ModelSpec("anthropic", model, api_key=api_key))
    return AnthropicExtractor(api_key=api_key, model=model)


def _vertex_extractor(project_id: str, region: str, model: str) -> AnthropicExtractor:
    if runtime_enabled():
        return PydanticAIExtractor(ModelSpec("vertex", model, vertex=(project_id, region)))
    return VertexExtractor(project_id=project_id, region=region, model=model)


def llm_configured(ai_config: dict | None = None) -> bool:
    """Whether a provider is configured, without building a client.

    Answers at RENDER time what :func:`create_extractor_from_env_or_config`
    answers at call time. A page that can only learn "there is no model" by
    dispatching a turn has to greet the user, take their message, and only
    then withdraw the offer — which is what both builders did, discarding
    what the person had typed.

    Asks the resolution below rather than restating it. A first attempt
    restated it — "is there an ai: block, or one of three env vars?" — and was
    wrong in the ordinary case: a config carrying ``provider: anthropic`` with
    no key present resolves as configured by that reading and raises
    ``ValueError`` when the turn actually builds the client. The page then
    promised an assistant that could not answer, which is the exact failure
    this predicate exists to prevent.

    Building the extractor is local work — imports and argument validation, no
    network — and this runs once per builder page render.
    """
    if ai_config is None:
        ai_config = _load_ai_config_or_none()
    try:
        create_extractor_from_env_or_config(ai_config)
        return True
    except ValueError:
        return False


ROUTING_KEYS = ("tiers", "routes", "cascades", "fallbacks", "prices", "providers")


def provider_settings(ai_config: dict | None) -> dict | None:
    if not ai_config:
        return None
    return {key: value for key, value in ai_config.items() if key not in ROUTING_KEYS} or None


def create_extractor_from_env_or_config(
    ai_config: dict | None,
    *,
    model: str | None = None,
) -> StructuredExtractor:
    """Build an extractor from config, falling back to env vars.

    Resolution order (#176):

    1. ``ai_config`` is a non-empty dict → delegate to :func:`create_extractor`.
    2. ``ANTHROPIC_API_KEY`` set → AnthropicExtractor with the default model.
    3. ``LLM_API_KEY`` set without a base_url → AnthropicExtractor (the proxy
       case typically also wires a base_url, in which case the operator should
       use the explicit ai: block; this fallback is a best-effort convenience).
    4. Vertex env pair (ANTHROPIC_VERTEX_PROJECT_ID [+ CLOUD_ML_REGION]) set
       → VertexExtractor with the default model. Static keys deliberately win
       over the env pair so existing deployments are unchanged.
    5. Otherwise raise ``ValueError`` with a clear actionable message — never
       silently exit, never return ``None``. The previous "skip when ai: is
       missing" behavior was the silent-failure root cause in #176.

    ``model`` overrides the model on the env-var fallbacks (2-4), which
    otherwise use ``DEFAULT_MODEL``; with an ``ai_config`` the caller sets
    the model in that dict.
    """
    ai_config = provider_settings(ai_config)
    if ai_config:
        return create_extractor(ai_config)

    if saved_key := page_ai_key():
        return _anthropic_extractor(saved_key, model or DEFAULT_MODEL)

    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    llm_key = os.environ.get("LLM_API_KEY", "").strip()

    if anthropic_key:
        logger.info("No ai: block in instance.yaml; falling back to ANTHROPIC_API_KEY env var")
        return _anthropic_extractor(anthropic_key, model or DEFAULT_MODEL)

    if llm_key:
        logger.info("No ai: block in instance.yaml; falling back to LLM_API_KEY env var")
        return _anthropic_extractor(llm_key, model or DEFAULT_MODEL)

    vertex = vertex_config_or_none(None)
    if vertex:
        logger.info("No ai: block in instance.yaml; falling back to Vertex env vars (project=%s)", vertex[0])
        return _vertex_extractor(vertex[0], vertex[1], model or DEFAULT_MODEL)

    raise ValueError(
        "LLM not configured. Add an ai: block to instance.yaml (see "
        "config/instance.yaml.example — provider: anthropic | openai_compat | "
        "vertex) OR set ANTHROPIC_API_KEY / LLM_API_KEY / "
        "ANTHROPIC_VERTEX_PROJECT_ID in the environment."
    )


class _Unset:
    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSET"


UNSET = _Unset()


def create_routed_extractor(
    workload: str,
    *,
    purpose: str | None = None,
    legacy_model: str | None = None,
    default_tier: str | None = None,
    agent_model: str | None = None,
    ai_config: dict | None | _Unset = UNSET,
) -> StructuredExtractor:
    from .cascade import CascadeExtractor
    from .fallback import FallbackExtractor
    from .providers import serving_provider
    from .routing import LabelledExtractor, resolve_route, route_key, routing_enabled, uses_named_providers

    ai = _load_ai_config_or_none() if isinstance(ai_config, _Unset) else ai_config
    enabled = routing_enabled()
    decision = resolve_route(
        workload,
        purpose,
        ai_config=ai,
        agent_model=agent_model,
        legacy_model=legacy_model,
        default_tier=default_tier,
        enabled=enabled,
    )

    settings = provider_settings(ai)
    named = uses_named_providers(workload, decision.source, enabled=enabled)

    def build(model: str | None) -> StructuredExtractor:
        if model is None:
            return create_extractor_from_env_or_config(settings)
        provider = serving_provider(model, ai) if named else None
        if provider is not None:
            return create_named_extractor(provider, model)
        return create_extractor_from_env_or_config({**settings, "model": model} if settings else None, model=model)

    extractor = build(None if decision.source == "default" else decision.model)
    if decision.cascade_model:
        try:
            secondary = build(decision.cascade_model)
        except ValueError:
            logger.warning(
                "the cascade model %s of %s cannot be built, so its calls run without the cascade",
                decision.cascade_model,
                route_key(workload, purpose),
                exc_info=True,
            )
        else:
            extractor = CascadeExtractor(extractor, secondary)
    if decision.fallback_models:
        extractor = FallbackExtractor(extractor, [(model, partial(build, model)) for model in decision.fallback_models])
    return LabelledExtractor(extractor, decision, workload, purpose)


def _load_ai_config_or_none() -> dict | None:
    """Best-effort load of the instance.yaml ``ai:`` block.

    Lazy import so this module stays importable without the config package
    (precedent: connectors/keboola/extractor.py). Never raises.
    """
    # The MERGED view first (static instance.yaml + the admin-writable
    # overlay under the data dir): an instance whose whole configuration
    # lives in the overlay has NO static file at all, and reading only the
    # static loader made a correctly configured `ai.provider: vertex`
    # instance answer "no usable Vertex configuration" (live finding,
    # 2026-09 — fact extraction could not switch providers).
    try:
        from app.instance_config import get_value

        ai = get_value("ai", default=None)
        if isinstance(ai, dict):
            return ai
    except Exception:
        logger.debug("could not read the merged ai: block, trying the static loader", exc_info=True)
    try:
        from config.loader import load_instance_config

        cfg = load_instance_config()
        ai = cfg.get("ai") if isinstance(cfg, dict) else None
        return ai if isinstance(ai, dict) else None
    except Exception:  # pragma: no cover - any config failure means "no ai block"  # noqa: BLE001
        return None


def configured_provider(ai_config: dict | None = None) -> str | None:
    """The provider this instance EXPLICITLY selected, or None when the choice
    is left to environment fallbacks.

    Separate from :func:`vertex_config_or_none` on purpose. That function
    answers "can Vertex be used right now", and returns None both when another
    provider was chosen AND when Vertex was chosen but its settings are
    incomplete — it is deliberately non-raising. A caller that needs to know
    what was ASKED FOR cannot tell those apart from its return value, and one
    that guesses will silently fall back to a static key on a misconfigured
    Vertex instance (Devin Review on #2434).
    """
    cfg = ai_config if ai_config is not None else _load_ai_config_or_none()
    if not isinstance(cfg, dict):
        return None
    provider = cfg.get("provider")
    return provider.strip().lower() if isinstance(provider, str) and provider.strip() else None


def vertex_config_or_none(ai_config: dict | None = None) -> tuple[str, str] | None:
    """(project_id, region) when this instance should use Vertex, else None.

    Precedence:
    - An ``ai:`` block (passed in, or loaded from instance.yaml when omitted)
      with ``provider: vertex`` → its settings.
    - An ``ai:`` block naming any other provider → None (explicit config wins).
    - No ``ai:`` block → the env pair counts only when neither
      ANTHROPIC_API_KEY nor LLM_API_KEY is set (static keys win, so every
      existing deployment is byte-for-byte unchanged).

    Never raises: a ``provider: vertex`` block with a missing project_id logs
    a warning and returns None here — the creation paths raise instead.
    """
    cfg = ai_config if ai_config is not None else _load_ai_config_or_none()
    if cfg is not None:
        if cfg.get("provider") != "vertex":
            return None
        try:
            return resolve_vertex_settings(cfg.get("vertex"))
        except ValueError as e:
            logger.warning("ai.provider is 'vertex' but its config is incomplete: %s", e)
            return None

    if os.environ.get("ANTHROPIC_API_KEY", "").strip() or os.environ.get("LLM_API_KEY", "").strip():
        return None
    if not os.environ.get("ANTHROPIC_VERTEX_PROJECT_ID", "").strip():
        return None
    try:
        return resolve_vertex_settings(None)
    except ValueError as e:
        # Presence was checked just above, so this is the format check
        # rejecting a malformed ANTHROPIC_VERTEX_PROJECT_ID / CLOUD_ML_REGION.
        # Same posture as the ai-block branch: warn, report "not configured",
        # and let the creation paths be the ones that raise.
        logger.warning("Vertex env fallback is set but malformed: %s", e)
        return None


def assert_vertex_configured(ai_config: dict | None = None) -> tuple[str, str]:
    """(project_id, region) for an instance that SELECTED Vertex — raising,
    like :func:`create_vertex_extractor`, when the settings are incomplete.

    For callers that need the validation without building an extractor. Uses
    the same loader as every other function here, so it cannot disagree with
    them about what the instance is configured to do.
    """
    cfg = ai_config if ai_config is not None else _load_ai_config_or_none()
    return resolve_vertex_settings(cfg.get("vertex") if isinstance(cfg, dict) else None)


def create_vertex_extractor(model: str, ai_config: dict | None = None) -> AnthropicExtractor:
    """VertexExtractor for a caller that already chose Vertex.

    Resolves project/region the same way as :func:`vertex_config_or_none`
    but raises (instead of returning None) when the config is incomplete.
    """
    cfg = ai_config if ai_config is not None else _load_ai_config_or_none()
    vertex_block = cfg.get("vertex") if isinstance(cfg, dict) else None
    project_id, region = resolve_vertex_settings(vertex_block)
    return _vertex_extractor(project_id, region, model)


def _require_allowed_base_url(base_url: str, *, field: str = "ai.base_url") -> None:
    """Refuse an ``ai.base_url`` whose host an operator has not allowlisted.

    ``ai.api_key`` is resolved from the server's environment and sent to this
    host as a bearer token, and both leaves are admin-editable through
    ``POST /api/admin/server-config`` — so without this gate an admin can
    redirect a credential they never see in clear (#2515). The allowlist is
    DEFAULT-CLOSED; the shipped ``ai.provider`` default is ``anthropic``,
    which never reaches this branch, so an instance that has configured
    nothing is unaffected.

    Enforced here as well as at the admin write path on purpose: this is the
    last point before the key is handed to a client, and it catches a
    ``base_url`` that arrived through a hand-edited overlay, a restored
    backup, or the static ``config/instance.yaml`` the editor never touches.

    Lazy import, like the rest of this module's optional dependencies, so the
    factory stays importable without the ``src`` package on the path (mirrors
    ``src/anonymization_ner.py``'s import of the sibling check).
    """
    from src.orchestrator_security import is_llm_base_url_host_allowed

    if is_llm_base_url_host_allowed(base_url):
        return
    raise ValueError(
        f"{field} host is not allowlisted: {_sanitize_url(base_url)}. The resolved key "
        "is sent to this host as a bearer token, so the host must be named in "
        "AGNES_LLM_BASE_URL_HOST_ALLOWLIST (comma-separated host[:port]) on the deployment. "
        "This allowlist is default-closed: unset allows nothing."
    )


def _validate_api_key(api_key: str) -> None:
    """Validate that an API key is present and non-empty.

    Raises:
        ValueError: If api_key is empty or missing.
    """
    if not api_key or not api_key.strip():
        raise ValueError(
            "ai.api_key (or ai.anthropic_api_key) must not be empty. "
            "Check that the corresponding environment variable is set "
            "and referenced with ${ENV_VAR} syntax in instance.yaml."
        )


def _sanitize_url(url: str) -> str:
    """Extract scheme://host from a URL for safe logging."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"
