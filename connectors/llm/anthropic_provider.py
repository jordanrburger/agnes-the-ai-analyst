"""Anthropic provider for structured JSON extraction.

Uses the Anthropic API with native structured output (json_schema)
for reliable JSON extraction. Includes retry logic for transient errors.
"""

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any

from connectors.llm.deadline import call_with_deadline
from connectors.llm.tape import taped

from .exceptions import (
    LLMAuthError,
    LLMFormatError,
    LLMModelNotFoundError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUnsupportedError,
    LLMUpstreamError,
)

logger = logging.getLogger(__name__)


def __getattr__(name: str) -> Any:
    # The anthropic SDK import pulls its full type tree (hundreds of modules,
    # seconds of cold-import wall time), and this module sits on the app.main
    # import path via store_guardrails — so the SDK is imported inside the
    # methods that talk to the API, not at module import. This hook keeps
    # `connectors.llm.anthropic_provider.anthropic` resolvable for
    # mock.patch targets.
    if name == "anthropic":
        import anthropic

        return anthropic
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Retry configuration
MAX_RETRIES = 3
INITIAL_BACKOFF_SECONDS = 2
BACKOFF_MULTIPLIER = 2

# Truncation retry: when the model hits max_tokens we retry with a
# doubled budget. Caps the multiplier at 4x the caller's original
# value so a runaway can't drain the per-call budget.
MAX_TRUNCATION_RETRIES = 2  # 2x then 4x
TRUNCATION_BUDGET_MULTIPLIER = 2


_UNSUPPORTED_KEYWORDS = frozenset(
    {
        "maxItems",
        "uniqueItems",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
    }
)
_SCHEMA_MAPS = frozenset({"properties", "patternProperties", "$defs", "definitions"})
_LITERAL_KEYS = frozenset({"enum", "const", "default", "examples"})
_TYPED_BY = frozenset({"type", "anyOf", "oneOf", "allOf", "$ref"})


def _json_type(value: object) -> str | None:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return None


def _enum_type(values: object) -> str | None:
    if not isinstance(values, list) or not values:
        return None
    kinds = {_json_type(value) for value in values}
    if len(kinds) != 1:
        return None
    return kinds.pop()


def _strict_json_schema(schema):
    """Return a copy of the schema with additionalProperties=False on every object type.

    The Anthropic structured-output API rejects schemas where a `{"type": "object"}` node
    omits `additionalProperties` (HTTP 400 invalid_request_error). We walk the schema
    recursively and force the field where missing.
    """
    if isinstance(schema, list):
        return [_strict_json_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key in _LITERAL_KEYS:
            out[key] = value
        elif key in _SCHEMA_MAPS and isinstance(value, dict):
            out[key] = {name: _strict_json_schema(sub) for name, sub in value.items()}
        elif key in _UNSUPPORTED_KEYWORDS or (key == "minItems" and isinstance(value, int) and value > 1):
            continue
        else:
            out[key] = _strict_json_schema(value)
    if out.get("type") == "object" and "additionalProperties" not in out:
        out["additionalProperties"] = False
    if "enum" in out and not _TYPED_BY & out.keys():
        inferred = _enum_type(out["enum"])
        if inferred:
            out["type"] = inferred
    return out


#: Phrases Anthropic uses for an exhausted account/workspace budget, matched
#: case-insensitively against a 400's message. There is no machine-readable
#: marker to key on — the error type is the same `invalid_request_error` a
#: malformed request gets — so this is deliberately narrow: it must not
#: swallow an ordinary bad request, and an unmatched quota wording stays
#: `LLMUnsupportedError`, which is what it was before this split existed.
# A provider 400 can quote the CALLER's schema, property names and all, so a
# quota matcher must key on wording only a refusal has — never on a noun a
# schema might contain. `billing` alone matched
# `…schema.properties.billing`; `billing account` alone still matched a
# property called `billing account` (Devin Review on #2436, twice). Each
# pattern below therefore carries the grammar around the noun: a verb, or the
# imperative a provider uses when it wants money.
_QUOTA_PATTERNS = (
    r"usage limits?",
    r"credit balance is too low",
    r"exceeded your current quota",
    r"billing (?:is|was|has|must be|needs to be)\b",
    r"billing account (?:is|was|has|for)\b",
    r"(?:enable|enabling|requires?) billing\b",
    r"billing to be enabled",
)
_QUOTA_RE = re.compile("|".join(_QUOTA_PATTERNS), re.IGNORECASE)


def _is_quota_exhausted(exc: Exception) -> bool:
    """True when a 400 is the provider saying the budget is spent."""
    return bool(_QUOTA_RE.search(str(exc)))


class AnthropicExtractor:
    """Structured JSON extractor using the Anthropic API.

    Uses output_config with json_schema format for structured output.
    Retries transient errors (rate limit, timeout, connection) with
    exponential backoff.
    """

    # Provider label recorded on observability traces; subclasses backed by
    # a different transport (e.g. Vertex) override this.
    _TRACE_PROVIDER = "anthropic"

    def __init__(self, api_key: str, model: str) -> None:
        """Initialize the Anthropic extractor.

        Args:
            api_key: Anthropic API key.
            model: Model identifier (e.g., "claude-haiku-5-5").
        """
        import anthropic  # deferred — see module __getattr__

        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model

    @taped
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
        """Extract structured JSON using the Anthropic API.

        Args:
            prompt: User-content prompt sent to the model.
            max_tokens: Maximum tokens in the response.
            json_schema: JSON Schema that the response must conform to.
            schema_name: Human-readable name for the schema.
            system: Optional system prompt — keeps trust boundary intact
                when the user content contains untrusted data (e.g.
                files uploaded by third parties). When the caller passes
                a system prompt here, the prompt-injection threat model
                relies on the SDK's separate ``system=`` parameter so a
                crafted user payload can't override the rules.
            disable_thinking: Send ``thinking`` disabled, so a thinking-capable
                model spends the whole ``max_tokens`` on the JSON answer.
            timeout_s: Optional whole-call wall-clock budget in seconds,
                spent across every attempt AND retry/backoff below — never
                just the first. ``None`` (the default) leaves the timeout and
                retry mechanics unchanged: no per-attempt timeout is set and
                the SDK's own default timeout/retry cushion applies. (A 5xx
                is typed ``LLMUpstreamError`` on both paths.)

        Returns:
            Parsed JSON dictionary conforming to the provided schema.

        Raises:
            LLMAuthError: Invalid API key.
            LLMModelNotFoundError: Model unknown to this provider/deployment.
            LLMUnsupportedError: The provider rejected the request as built.
            LLMQuotaExhaustedError: The account/workspace budget is spent
                (permanent until a billing boundary — never retried here).
            LLMRateLimitError: Rate limited after all retries.
            LLMTimeoutError: Timeout/connection error after all retries, or
                ``timeout_s`` elapsed before a(nother) attempt could start.
            LLMFormatError: Response is not valid JSON.
            LLMRefusalError: Model refused to respond.
        """
        self.last_usage = None
        last_exception: Exception | None = None
        # Truncation retries bump max_tokens; transient retries bump
        # backoff. Accounted separately so a verbose response under
        # rate-limit doesn't burn both budgets at once.
        truncation_retries = 0
        current_max_tokens = max_tokens
        # Computed once, spent by every attempt below — a whole-CALL budget,
        # not a per-attempt one. ``None`` when the caller passed no
        # timeout_s, so `remaining` stays `None` on every attempt and
        # `_attempt_extraction` takes today's no-timeout path unchanged.
        deadline = time.monotonic() + timeout_s if timeout_s is not None else None
        attempts = MAX_RETRIES if max_attempts is None else max(1, min(MAX_RETRIES, max_attempts))
        truncation_limit = MAX_TRUNCATION_RETRIES if max_attempts is None else 0

        for attempt in range(1, attempts + 1):
            if before_attempt is not None:
                before_attempt()
            remaining: float | None = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LLMTimeoutError(
                        f"timeout_s budget exhausted before attempt {attempt}/{MAX_RETRIES} for model {self._model}"
                    )
            try:
                return self._attempt_extraction(
                    prompt,
                    current_max_tokens,
                    json_schema,
                    schema_name,
                    attempt,
                    system=system,
                    deadline_at=deadline,
                    disable_thinking=disable_thinking,
                )
            except LLMAuthError:
                raise
            except LLMQuotaExhaustedError:
                # Permanent until a billing boundary — a backoff loop would
                # only spend attempts against a wall.
                raise
            except LLMRefusalError:
                raise
            except LLMTruncatedError:
                # Truncation is a special case: same prompt + schema,
                # but the model didn't have room to finish. Retry with
                # a doubled budget — capped — instead of giving up.
                # Other format errors (bad JSON, schema mismatch) won't
                # benefit from more tokens, so re-raise immediately.
                if truncation_retries < truncation_limit:
                    truncation_retries += 1
                    current_max_tokens *= TRUNCATION_BUDGET_MULTIPLIER
                    logger.warning(
                        "Response truncated on attempt %d for model %s, retrying with max_tokens=%d (%dx initial)",
                        attempt,
                        self._model,
                        current_max_tokens,
                        TRUNCATION_BUDGET_MULTIPLIER**truncation_retries,
                    )
                    continue
                raise
            except (LLMRateLimitError, LLMTimeoutError) as e:
                last_exception = e
                if attempt < attempts:
                    delay = INITIAL_BACKOFF_SECONDS * (BACKOFF_MULTIPLIER ** (attempt - 1))
                    if deadline is not None:
                        remaining_for_sleep = deadline - time.monotonic()
                        if delay >= remaining_for_sleep:
                            # The backoff itself would blow the caller's
                            # budget — stop now rather than sleep past it and
                            # fail the deadline check on the next attempt.
                            raise last_exception  # noqa: B904
                    logger.warning(
                        "Transient error on attempt %d/%d for model %s, retrying in %ds: %s",
                        attempt,
                        MAX_RETRIES,
                        self._model,
                        delay,
                        type(e).__name__,
                    )
                    time.sleep(delay)

        raise last_exception  # type: ignore[misc]

    @property
    def last_usage(self) -> dict[str, int] | None:
        return getattr(self._usage_local(), "usage", None)

    @last_usage.setter
    def last_usage(self, value: dict[str, int] | None) -> None:
        self._usage_local().usage = value

    def _usage_local(self) -> threading.local:
        local = self.__dict__.get("_usage_by_thread")
        if local is None:
            local = self.__dict__.setdefault("_usage_by_thread", threading.local())
        return local

    def _add_usage(self, usage: Any) -> None:
        if usage is None:
            return
        names = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        previous = self.last_usage or {}
        self.last_usage = {name: previous.get(name, 0) + int(getattr(usage, name, 0) or 0) for name in names}

    def _attempt_extraction(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        attempt: int,
        system: str | None = None,
        *,
        deadline_at: float | None = None,
        disable_thinking: bool = False,
    ) -> dict:
        """Single extraction attempt against the Anthropic API.

        ``deadline_at``, when given, is the whole call's absolute deadline (a ``time.monotonic()`` instant); the remaining budget for this one
        attempt (computed by the caller from its whole-call deadline) —
        applied via ``with_options(timeout=..., max_retries=0)`` so the SDK
        cuts an in-flight request at our own deadline instead of its
        default. ``max_retries=0`` is deliberate: the caller's retry loop
        already owns the whole call's wall clock, so the SDK's own hidden
        retry cushion would otherwise spend part of that budget invisibly.
        ``None`` (no caller-imposed budget) never touches ``with_options`` at
        all, leaving the client's own configured timeout/retries in effect —
        the pre-existing timeout/retry mechanics.
        """
        logger.info(
            "Anthropic extraction attempt %d/%d, model=%s, schema=%s",
            attempt,
            MAX_RETRIES,
            self._model,
            schema_name,
        )

        import anthropic  # deferred — see module __getattr__

        from src.observability import trace_generation

        try:
            with trace_generation(provider=self._TRACE_PROVIDER, model=self._model) as _trace:
                _trace.set_input(prompt)
                create_kwargs = {
                    "model": self._model,
                    "max_tokens": max_tokens,
                    "messages": [{"role": "user", "content": prompt}],
                    "output_config": {
                        "format": {
                            "type": "json_schema",
                            "schema": _strict_json_schema(json_schema),
                        },
                    },
                }
                if system:
                    create_kwargs["system"] = system
                if disable_thinking:
                    create_kwargs["thinking"] = {"type": "disabled"}
                client = self._client
                if deadline_at is not None:
                    # Measured NOW, after request preparation, so the wait
                    # never gets a budget that preparation already spent.
                    # The per-phase transport timeout keeps an abandoned
                    # request short; the deadline wrapper is what returns
                    # control to the caller on time (see connectors/llm/
                    # deadline.py for why the two are not the same thing).
                    remaining = deadline_at - time.monotonic()
                    if remaining <= 0:
                        raise LLMTimeoutError(
                            f"timeout_s budget exhausted before the request could start for model {self._model}"
                        )
                    client = client.with_options(timeout=remaining, max_retries=0)
                    response = call_with_deadline(
                        lambda: client.messages.create(**create_kwargs),
                        remaining,
                        what="anthropic messages.create",
                    )
                else:
                    response = client.messages.create(**create_kwargs)
                self._add_usage(getattr(response, "usage", None))
                _trace.set_output_from_anthropic(response)
                if response.stop_reason == "max_tokens":
                    raise LLMTruncatedError(f"Response truncated (max_tokens) for schema {schema_name}")
        except anthropic.AuthenticationError as e:
            raise LLMAuthError("Anthropic authentication failed (check API key)") from e
        except anthropic.PermissionDeniedError as e:
            # 403: key lacks access, or (on Vertex) the API/model isn't
            # enabled for the project — an auth-shaped, non-retryable error.
            raise LLMAuthError("Anthropic permission denied (check credentials / model access)") from e
        except anthropic.InternalServerError as e:
            # 5xx. With no caller timeout_s this would previously have been
            # absorbed by the SDK's own internal retry cushion; forcing
            # max_retries=0 above (only on the timeout_s path) removes that
            # cushion, so a bare 5xx must be typed rather than escape as a
            # raw SDK exception no caller catches.
            raise LLMUpstreamError(f"Anthropic upstream error ({type(e).__name__})") from e
        except anthropic.RateLimitError as e:
            raise LLMRateLimitError("Anthropic rate limited") from e
        except (anthropic.APITimeoutError, anthropic.APIConnectionError) as e:
            raise LLMTimeoutError(f"Anthropic connection error ({type(e).__name__})") from e
        except anthropic.NotFoundError as e:
            # 404: the deployment has never heard of this model. On Vertex that
            # usually means it is enabled in Model Garden for a different
            # project/region than the configured pair. Permanent, and only an
            # operator can fix it — so it is typed rather than left to escape
            # as a bare SDK exception the callers can only call "unknown".
            raise LLMModelNotFoundError(f"model {self._model!r} not available for this provider/deployment: {e}") from e
        except anthropic.BadRequestError as e:
            # 400 covers two unrelated situations. An exhausted workspace
            # budget arrives as a plain `invalid_request_error` with no
            # distinguishing type, so the message is the only thing that
            # separates "you are out of money until the 1st" from "your
            # request is malformed" — and calling the first one
            # "unsupported" sends an operator hunting a request defect that
            # does not exist.
            if _is_quota_exhausted(e):
                raise LLMQuotaExhaustedError(f"provider budget exhausted: {e}") from e
            # Carries the provider's own words, which are the only thing
            # that says WHICH part it disliked.
            raise LLMUnsupportedError(f"request rejected by the provider: {e}") from e

        if response.stop_reason == "refusal":
            raise LLMRefusalError(f"Model declined the request (stop_reason=refusal) for schema {schema_name}")

        # Check for refusal
        if response.stop_reason == "end_turn" and not response.content:
            raise LLMRefusalError(f"Model refused to generate response for schema {schema_name}")

        # Parse JSON from the first TEXT block, not from content[0].
        #
        # A thinking-capable model (the Claude 5 family thinks adaptively — no
        # `thinking` request parameter is involved) puts a `thinking` block
        # first on the turns it decides to think. That block carries
        # `.thinking`, never `.text`, so indexing position 0 raised
        # AttributeError on those turns and only those: an intermittent
        # "Failed to parse ... as JSON" that the retry loop re-raises at once,
        # because it treats every non-truncation format error as permanent.
        #
        # Discriminated on `.text` alone, the way `app/chat/auto_title.py`
        # already walks blocks: no non-text block type carries one (thinking
        # has `.thinking`, redacted_thinking `.data`, tool_use `.input`), so
        # this needs no `type` allowlist for a future block type to fall foul of.
        text = next((t for b in (response.content or []) if (t := getattr(b, "text", None))), None)
        if text is None:
            raise LLMFormatError(
                f"Anthropic response carried no text block for schema {schema_name} "
                f"(blocks: {[getattr(b, 'type', '?') for b in (response.content or [])]})"
            )
        try:
            return json.loads(text)
        # `text` is the model's own output, steerable by whoever writes the
        # prompt. CPython's C JSON scanner raises a bare RecursionError on
        # deep nesting and a bare ValueError past
        # sys.get_int_max_str_digits() on an oversized numeric literal —
        # neither is `json.JSONDecodeError`, so both used to escape this
        # function untyped. VertexExtractor inherits this method wholesale
        # (no override), so the fix covers it too.
        except (json.JSONDecodeError, RecursionError, ValueError) as e:
            raise LLMFormatError(
                f"Failed to parse Anthropic response as JSON for schema {schema_name} ({type(e).__name__})"
            ) from e
