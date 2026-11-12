"""Base protocol for structured extraction from LLMs."""

from collections.abc import Callable
from typing import Protocol


class StructuredExtractor(Protocol):
    """Protocol for structured JSON extraction from language models.

    This is a structured extraction interface, NOT a general LLM chat
    interface. Implementations must return parsed JSON matching the
    provided schema.
    """

    def extract_json(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        system: str | None = None,
        *,
        timeout_s: float | None = None,
        max_attempts: int | None = None,
        before_attempt: Callable[[], None] | None = None,
        disable_thinking: bool = False,
    ) -> dict:
        """Extract structured JSON from a prompt.

        ``system`` is an optional trust-boundary system prompt. When the user
        ``prompt`` embeds untrusted third-party content (uploaded files, other
        users' notes), pass the rules here so a crafted payload in the user
        content cannot override them — the provider sends it via the model's
        separate system channel. Providers that cannot honor a system prompt
        must fold it into the request safely rather than ignore it.

        ``timeout_s``, when given, is a whole-call wall-clock budget the
        implementation owns end to end — spent across every provider request
        AND retry/backoff this one call makes, never just the first attempt.
        A caller with its own tick budget (e.g. a worker job) passes its
        remaining time so a call already in flight is cut by the SDK/HTTP
        transport rather than running to the provider's own worst case
        regardless of how little budget is left. ``None`` (the default) means
        "no caller-imposed budget" — implementations must leave their normal
        timeout/retry/backoff mechanics unchanged on this path, since most
        callers never pass it. (A provider 5xx is typed ``LLMUpstreamError``
        on every path, ``None`` included.)

        Args:
            prompt: The extraction prompt to send to the model.
            max_tokens: Maximum tokens in the response.
            json_schema: JSON Schema that the response must conform to.
            schema_name: Human-readable name for the schema (used in
                logging and error messages).
            timeout_s: Optional whole-call wall-clock budget in seconds.
            before_attempt: Optional callable run before every provider request, retries included; an
                exception it raises ends the call without sending that request.
            max_attempts: Optional cap on provider requests per call, and when set a
                truncated response is raised instead of retried with a larger budget.
                ``None`` leaves the normal retry mechanics unchanged.

        Returns:
            Parsed JSON dictionary conforming to the provided schema.

        Raises:
            LLMError: Base class for all LLM-related errors.
            LLMAuthError: Invalid API key (permanent, do not retry).
            LLMRateLimitError: Rate limited (transient, retry with backoff).
            LLMTimeoutError: Timeout or connection error (transient, retry) —
                also raised when ``timeout_s`` elapses before a retry could
                start.
            LLMQuotaExhaustedError: Account/workspace budget spent (permanent
                until a billing boundary — distinct from LLMRateLimitError,
                which clears in seconds; do not retry).
            LLMFormatError: Invalid JSON or unexpected structure.
            LLMRefusalError: Model refused due to safety filter.
        """
        ...
