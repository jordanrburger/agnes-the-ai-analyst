"""Exception hierarchy for LLM connector errors.

All exceptions inherit from LLMError so callers can catch the base
class for broad error handling or specific subclasses for targeted
recovery strategies.
"""


class LLMError(Exception):
    """Base exception for all LLM-related errors."""


class LLMAuthError(LLMError):
    """Invalid API key or authentication failure.

    This is a permanent error - do not retry.
    """


class LLMRateLimitError(LLMError):
    """Rate limited by the provider.

    This is a transient error - retry with exponential backoff.
    """


class LLMTimeoutError(LLMError):
    """Timeout or connection error.

    This is a transient error - retry with exponential backoff.
    """


class LLMUpstreamError(LLMTimeoutError):
    """Provider-side 5xx (internal server error) after our own retry budget
    took over the SDK's.

    A caller-imposed ``timeout_s`` (see :class:`connectors.llm.base.
    StructuredExtractor`) forces every provider request through
    ``max_retries=0`` so OUR retry loop owns the whole call's wall clock
    instead of racing the SDK's own hidden retry cushion against it. That
    cushion is what quietly absorbed a transient 5xx before; removing it
    means a raw 5xx now reaches the caller on the very first attempt. This
    subclasses :class:`LLMTimeoutError` (not :class:`LLMError` directly) so
    it is retried exactly where a timeout already is — the worker's
    transient-failure set (``_TRANSIENT_LLM_ERRORS`` in
    ``app/worker/kinds_session_facets.py``) and each provider's own
    ``except (LLMRateLimitError, LLMTimeoutError)`` backoff branch keep
    matching it without their own edit. Applied on every request, not just
    the ``timeout_s`` path, so a provider 5xx is never a bare, unclassified
    SDK exception regardless of which call site raised it.
    """


class LLMFormatError(LLMError):
    """Invalid JSON or unexpected response structure.

    The model returned content that could not be parsed as valid JSON
    or did not match the expected schema.
    """


class LLMTruncatedError(LLMFormatError):
    """The response stopped at ``max_tokens`` before the JSON was complete."""


class LLMUnsupportedError(LLMError):
    """Provider does not support a required feature.

    For example, the provider does not support structured output
    (json_schema response format) and the configuration does not
    allow fallback strategies.
    """


class LLMModelNotFoundError(LLMError):
    """The configured model does not exist for this provider/deployment.

    A permanent error with an operator-shaped fix — no retry and no
    fallback strategy will help. Distinct from LLMUnsupportedError, which
    means the model is there but will not do what the request asked for.
    On Vertex this is the "enabled in Model Garden for a different
    project/region than the one configured" case.
    """


class LLMQuotaExhaustedError(LLMError):
    """The account/workspace budget for this provider is spent.

    Permanent for now and NOT retryable: unlike
    :class:`LLMRateLimitError`, which clears in seconds, a spend cap
    clears on a billing boundary — so a backoff loop only burns attempts
    against a wall. Distinct from :class:`LLMUnsupportedError` because
    nothing is wrong with the request: Anthropic reports an exhausted
    workspace budget as a plain ``400 invalid_request_error``, which read
    as "request rejected by the provider" and sent operators looking for
    the malformed part of a request that was fine.

    Carries the provider's own words, because the reset instant ("You will
    regain access on YYYY-MM-DD at HH:MM UTC") is the only actionable fact
    in the whole error and it exists nowhere else.
    """


class LLMRefusalError(LLMError):
    """Model refused to generate a response.

    Typically triggered by safety filters or content policy violations.
    """


TRANSIENT_LLM_ERRORS: tuple[type[LLMError], ...] = (LLMRateLimitError, LLMTimeoutError)
