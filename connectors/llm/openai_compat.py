"""OpenAI-compatible provider for structured JSON extraction.

Supports any OpenAI-compatible API endpoint with progressive fallback
for structured output: json_schema -> json_object -> prompt-based JSON.
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from connectors.llm.deadline import call_with_deadline

from .exceptions import (
    LLMAuthError,
    LLMFormatError,
    LLMModelNotFoundError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUnsupportedError,
    LLMUpstreamError,
)

logger = logging.getLogger(__name__)


def __getattr__(name: str) -> Any:
    # The openai SDK import pulls its full type tree (hundreds of modules,
    # seconds of cold-import wall time), and this module is reachable from
    # the app.main import path via connectors.llm.factory — so the SDK is
    # imported inside the methods that talk to the API, not at module
    # import. This hook keeps `connectors.llm.openai_compat.openai`
    # resolvable for mock.patch targets.
    if name == "openai":
        import openai

        return openai
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Retry configuration
MAX_RETRIES = 3
INITIAL_BACKOFF_SECONDS = 2
BACKOFF_MULTIPLIER = 2

#: A markdown code fence, opening or closing (```json ... ``` or plain ``` ... ```).
_FENCE = "```"


def _fenced_body(text: str) -> str | None:
    """The stripped contents of the first fenced code block in ``text``, or ``None``.

    An optional lowercase ``json`` language tag right after the opening fence is not part
    of the contents, and an opening fence that is never closed is not a block.

    Found with two ``str.find`` calls, not a ``(.*?)`` regex: that pattern is cubic on
    exactly the input this has to survive (an unclosed fence followed by 3,200 spaces took
    seven seconds), the text is the model's and whoever writes the prompt steers it, and
    ``re`` holds the GIL for the whole match, so a thread does not save the caller.
    """
    opening = text.find(_FENCE)
    if opening == -1:
        return None
    body_start = opening + len(_FENCE)
    closing = text.find(_FENCE, body_start)
    if closing == -1:
        return None
    if text.startswith("json", body_start):
        body_start += len("json")
    return text[body_start:closing].strip()


def _sanitize_url(url: str) -> str:
    """Extract scheme://host from a URL for safe logging.

    Never logs path, query params, or fragments which may contain
    tokens or sensitive information.
    """
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _extract_json_from_text(text: str) -> dict:
    """Parse JSON from potentially markdown-wrapped text.

    Tries direct parsing first, then strips markdown code fences,
    then falls back to finding content between first { and last }.

    ``text`` is the model's own output, and whoever writes the prompt
    steers it — so each attempt below catches not only a syntax error
    (``json.JSONDecodeError``, itself a ``ValueError``) but also the two
    other bare exceptions CPython's C JSON scanner can raise on
    pathological-but-plausible input: ``RecursionError`` on deep nesting
    (a ``RuntimeError``, not a ``ValueError``, so it needs its own name
    here) and a bare ``ValueError`` when a numeric literal exceeds
    ``sys.get_int_max_str_digits()`` (3.11+, default 4300 digits).
    Neither is a parsing outcome this function's caller should see as
    anything other than "could not extract JSON".

    Raises:
        LLMFormatError: If no valid JSON can be extracted.
    """
    # Try direct parse first
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except (json.JSONDecodeError, RecursionError, ValueError):
        pass

    # Try stripping markdown code fences
    fenced = _fenced_body(stripped)
    if fenced is not None:
        try:
            return json.loads(fenced)
        except (json.JSONDecodeError, RecursionError, ValueError):
            pass

    # Fallback: find JSON between first { and last }
    first_brace = stripped.find("{")
    last_brace = stripped.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        try:
            return json.loads(stripped[first_brace : last_brace + 1])
        except (json.JSONDecodeError, RecursionError, ValueError):
            pass

    raise LLMFormatError("Could not extract valid JSON from model response")


class OpenAICompatExtractor:
    """Structured JSON extractor for OpenAI-compatible APIs.

    Supports progressive fallback for structured output based on the
    configured strategy:
    - "strict": json_schema only, raises LLMUnsupportedError if not supported
    - "json": json_schema -> json_object fallback
    - "auto": json_schema -> json_object -> prompt-based JSON (default)
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        structured_output: str = "auto",
        verify_ssl: bool = True,
    ) -> None:
        """Initialize the OpenAI-compatible extractor.

        Args:
            api_key: API key for authentication.
            base_url: Base URL of the OpenAI-compatible API.
            model: Model identifier.
            structured_output: Fallback strategy - "strict", "json", or "auto".
            verify_ssl: Whether to verify SSL certificates. Set to False for
                corporate proxies with self-signed certificates.
        """

        import openai  # deferred — see module __getattr__

        # Custom httpx client for SSL control (corporate proxies often use self-signed certs)
        http_client = httpx.Client(verify=verify_ssl)
        self._client = openai.OpenAI(
            api_key=api_key,
            base_url=base_url,
            http_client=http_client,
        )
        self._model = model
        self._structured_output = structured_output
        self._safe_url = _sanitize_url(base_url)

        # Suppress OpenAI SDK and HTTP client debug logging which dumps full
        # request bodies including prompt content — this is a security requirement
        for noisy_logger in ("openai", "httpx", "httpcore"):
            logging.getLogger(noisy_logger).setLevel(logging.WARNING)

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
    ) -> dict:
        """Extract structured JSON using an OpenAI-compatible API.

        Attempts structured output strategies in order of preference,
        falling back as allowed by the configured strategy.

        Args:
            prompt: The extraction prompt to send to the model.
            max_tokens: Maximum tokens in the response.
            json_schema: JSON Schema that the response must conform to.
            schema_name: Human-readable name for the schema.
            timeout_s: Optional whole-call wall-clock budget in seconds,
                spent across every strategy fallback AND retry/backoff below
                — never just the first attempt. ``None`` (the default)
                leaves the timeout and retry mechanics unchanged (a 5xx is
                typed ``LLMUpstreamError`` on both paths).

        Returns:
            Parsed JSON dictionary conforming to the provided schema.

        Raises:
            LLMAuthError: Invalid API key.
            LLMRateLimitError: Rate limited after all retries.
            LLMTimeoutError: Timeout/connection error after all retries, or
                ``timeout_s`` elapsed before a(nother) attempt could start.
            LLMFormatError: Response is not valid JSON.
            LLMRefusalError: Model refused to respond.
            LLMUnsupportedError: Required feature not supported and no fallback allowed.
        """
        self.last_usage = None
        strategies = self._get_strategies()
        # Computed once, shared by every strategy fallback below — a
        # whole-CALL budget, not one per strategy attempt.
        deadline = time.monotonic() + timeout_s if timeout_s is not None else None

        for strategy in strategies:
            try:
                logger.info(
                    "OpenAI-compat extraction: url=%s, model=%s, strategy=%s, schema=%s",
                    self._safe_url,
                    self._model,
                    strategy,
                    schema_name,
                )
                return self._extract_with_strategy(
                    prompt,
                    max_tokens,
                    json_schema,
                    schema_name,
                    strategy,
                    system,
                    deadline=deadline,
                    max_attempts=max_attempts,
                    before_attempt=before_attempt,
                )
            except LLMUnsupportedError:
                logger.info(
                    "Strategy %s not supported at %s, trying next fallback",
                    strategy,
                    self._safe_url,
                )
                continue

        raise LLMUnsupportedError(
            f"No supported structured output strategy for {self._safe_url} "
            f"with configured mode '{self._structured_output}'"
        )

    last_usage: dict[str, int] | None = None

    def _add_usage(self, usage: Any) -> None:
        if usage is None:
            return
        previous = self.last_usage or {}
        self.last_usage = {
            "input_tokens": previous.get("input_tokens", 0) + int(getattr(usage, "prompt_tokens", 0) or 0),
            "output_tokens": previous.get("output_tokens", 0) + int(getattr(usage, "completion_tokens", 0) or 0),
        }

    def _get_strategies(self) -> list[str]:
        """Get ordered list of strategies to try based on configuration."""
        if self._structured_output == "strict":
            return ["json_schema"]
        elif self._structured_output == "json":
            return ["json_schema", "json_object"]
        else:  # "auto"
            return ["json_schema", "json_object", "text"]

    def _extract_with_strategy(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        strategy: str,
        system: str | None = None,
        *,
        deadline: float | None = None,
        max_attempts: int | None = None,
        before_attempt: Callable[[], None] | None = None,
    ) -> dict:
        """Execute extraction with a specific structured output strategy.

        ``deadline`` (a ``time.monotonic()`` instant, not a duration) is the
        whole-call budget computed once by ``extract_json`` and shared across
        every strategy fallback — ``None`` when the caller passed no
        ``timeout_s``, in which case every attempt below takes today's
        no-timeout path unchanged.
        """
        last_exception: Exception | None = None
        attempts = MAX_RETRIES if max_attempts is None else max(1, min(MAX_RETRIES, max_attempts))

        for attempt in range(1, attempts + 1):
            if before_attempt is not None:
                before_attempt()
            remaining: float | None = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LLMTimeoutError(
                        f"timeout_s budget exhausted before attempt {attempt}/{MAX_RETRIES} "
                        f"at {self._safe_url} (strategy={strategy})"
                    )
            try:
                return self._attempt_extraction(
                    prompt,
                    max_tokens,
                    json_schema,
                    schema_name,
                    strategy,
                    attempt,
                    system,
                    deadline_at=deadline,
                )
            except LLMAuthError:
                raise
            except LLMRefusalError:
                raise
            except LLMUnsupportedError:
                raise
            except (LLMRateLimitError, LLMTimeoutError) as e:
                last_exception = e
                if attempt < attempts:
                    delay = INITIAL_BACKOFF_SECONDS * (BACKOFF_MULTIPLIER ** (attempt - 1))
                    if deadline is not None:
                        remaining_for_sleep = deadline - time.monotonic()
                        if delay >= remaining_for_sleep:
                            raise last_exception
                    logger.warning(
                        "Transient error on attempt %d/%d for %s model %s, retrying in %ds: %s",
                        attempt,
                        MAX_RETRIES,
                        self._safe_url,
                        self._model,
                        delay,
                        type(e).__name__,
                    )
                    time.sleep(delay)

        raise last_exception  # type: ignore[misc]

    def _attempt_extraction(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        strategy: str,
        attempt: int,
        system: str | None = None,
        *,
        deadline_at: float | None = None,
    ) -> dict:
        """Single extraction attempt with a specific strategy.

        ``deadline_at``, when given, is the whole call's absolute deadline (a ``time.monotonic()`` instant); the remaining budget for this one
        attempt — applied via ``with_options(timeout=..., max_retries=0)``
        so the SDK cuts an in-flight request at our own deadline instead of
        its default. ``None`` never touches ``with_options`` at all.
        """
        logger.info(
            "OpenAI-compat attempt %d/%d, url=%s, model=%s, strategy=%s",
            attempt,
            MAX_RETRIES,
            self._safe_url,
            self._model,
            strategy,
        )

        # A trust-boundary system prompt (when supplied) rides the separate
        # system role so untrusted content in `prompt` can't override it.
        system_messages = [{"role": "system", "content": system}] if system else []
        messages = system_messages + [{"role": "user", "content": prompt}]
        kwargs: dict = {
            "model": self._model,
            "max_tokens": max_tokens,
            "messages": messages,
        }

        if strategy == "json_schema":
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "strict": True,
                    "schema": json_schema,
                },
            }
        elif strategy == "json_object":
            kwargs["response_format"] = {"type": "json_object"}
        elif strategy == "text":
            # Append JSON instruction to prompt for text-based fallback,
            # preserving the trust-boundary system message.
            messages = system_messages + [
                {
                    "role": "user",
                    "content": prompt + "\n\nIMPORTANT: Respond with valid JSON only, no markdown.",
                },
            ]
            kwargs["messages"] = messages

        import openai  # deferred — see module __getattr__

        from src.observability import trace_generation

        try:
            with trace_generation(provider="openai_compat", model=self._model) as _trace:
                _trace.set_input(prompt)
                client = self._client
                if deadline_at is not None:
                    # Measured NOW, after request preparation, so the wait
                    # never gets a budget that preparation already spent. See
                    # connectors/llm/deadline.py: the transport timeout is per
                    # phase, the wrapper is the caller's real deadline.
                    remaining = deadline_at - time.monotonic()
                    if remaining <= 0:
                        raise LLMTimeoutError(
                            f"timeout_s budget exhausted before the request could start for model {self._model}"
                        )
                    client = client.with_options(timeout=remaining, max_retries=0)
                    response = call_with_deadline(
                        lambda: client.chat.completions.create(**kwargs),
                        remaining,
                        what="openai chat.completions.create",
                    )
                else:
                    response = client.chat.completions.create(**kwargs)
                self._add_usage(getattr(response, "usage", None))
                _trace.set_output_from_openai(response)
                if response.choices[0].finish_reason == "length":
                    raise LLMTruncatedError(
                        f"Response truncated (max_tokens) for schema {schema_name} at {self._safe_url}"
                    )
        except openai.AuthenticationError as e:
            raise LLMAuthError(f"OpenAI-compat authentication failed at {self._safe_url} (check API key)") from e
        except openai.InternalServerError as e:
            # 5xx. With no caller timeout_s this would previously have been
            # absorbed by the SDK's own internal retry cushion; forcing
            # max_retries=0 above (only on the timeout_s path) removes that
            # cushion, so a bare 5xx must be typed rather than escape as a
            # raw SDK exception no caller catches.
            raise LLMUpstreamError(f"OpenAI-compat upstream error at {self._safe_url} ({type(e).__name__})") from e
        except openai.RateLimitError as e:
            raise LLMRateLimitError(f"OpenAI-compat rate limited at {self._safe_url}") from e
        except (openai.APITimeoutError, openai.APIConnectionError) as e:
            raise LLMTimeoutError(f"OpenAI-compat connection error at {self._safe_url} ({type(e).__name__})") from e
        except openai.NotFoundError as e:
            raise LLMModelNotFoundError(f"model {self._model!r} not available at {self._safe_url} (HTTP 404)") from e
        except openai.BadRequestError as e:
            # json_schema format not supported by this endpoint
            error_msg = str(e).lower()
            if "response_format" in error_msg or "json_schema" in error_msg:
                raise LLMUnsupportedError(
                    f"Structured output strategy '{strategy}' not supported at {self._safe_url}"
                ) from e
            raise LLMFormatError(f"Bad request at {self._safe_url} ({type(e).__name__})") from e

        choice = response.choices[0]

        # Check for refusal
        content = choice.message.content
        if not content:
            raise LLMRefusalError(f"Model at {self._safe_url} refused to generate response for schema {schema_name}")

        # Parse JSON from response
        if strategy == "text":
            return _extract_json_from_text(content)

        try:
            return json.loads(content)
        # Same three-way catch as `_extract_json_from_text` above, and for
        # the same reason: `content` is the model's own text, steerable by
        # whoever writes the prompt, and CPython's C JSON scanner raises a
        # bare RecursionError or ValueError on pathological-but-plausible
        # input that `except json.JSONDecodeError` alone does not catch.
        except (json.JSONDecodeError, RecursionError, ValueError) as e:
            raise LLMFormatError(
                f"Failed to parse response as JSON for schema {schema_name} at {self._safe_url} ({type(e).__name__})"
            ) from e
