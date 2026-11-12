from __future__ import annotations

import json
import logging
from typing import Any

from src.llm_client_select import messages_client

__all__ = ["call_messages", "input_bound", "messages_client", "runtime_spec"]

log = logging.getLogger(__name__)


def call_messages(
    client: Any,
    *,
    model: str,
    user_id: str,
    agent_id: str,
    batch_id: str,
    system: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    max_tokens: int,
) -> Any:
    from src.observability import llm_context, trace_generation
    from src.observability.llm_tracing import provider_label

    provider = "vertex" if type(client).__name__ == "AnthropicVertex" else "anthropic"
    with (
        llm_context(workload="personal_agent", agent_id=agent_id, user_id=user_id, subject_id=batch_id),
        trace_generation(provider=provider_label(provider), model=model, purpose="personal_agent_wake") as cap,
    ):
        response = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            tools=tools,
        )
        cap.set_output_from_anthropic(response)
    return response


def usage_of(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    return {
        "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
        "cache_read_input_tokens": int(getattr(usage, "cache_read_input_tokens", 0) or 0),
        "cache_creation_input_tokens": int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
    }


def input_bound(
    client: Any, *, model: str, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> int:
    try:
        counted = client.messages.count_tokens(model=model, system=system, messages=messages, tools=tools)
        tokens = int(counted.input_tokens)
        if tokens > 0:
            return tokens
    except Exception:
        log.warning("personal agent: token count unavailable, bounding by characters", exc_info=True)
    return len(json.dumps({"system": system, "messages": messages, "tools": tools}, default=str))


def runtime_spec(model: str) -> Any:
    from connectors.llm.factory import runtime_model_spec
    from connectors.llm.runtime import ModelSpec
    from src.llm_client_select import instance_credentials

    if not model.strip().lower().startswith("claude"):
        return runtime_model_spec(model)
    credentials = instance_credentials()
    if credentials.vertex is not None:
        return ModelSpec("vertex", model, vertex=credentials.vertex)
    if credentials.auth_token:
        return ModelSpec("anthropic", model, auth_token=credentials.auth_token)
    return ModelSpec("anthropic", model, api_key=credentials.api_key, base_url=credentials.base_url)
