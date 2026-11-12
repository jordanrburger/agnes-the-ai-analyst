from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

OAUTH_BETA_HEADER = {"anthropic-beta": "oauth-2025-04-20"}


class LlmCredentialsUnavailable(Exception):
    pass


@dataclass(frozen=True)
class LlmCredentials:
    api_key: str | None = None
    auth_token: str | None = None
    vertex: tuple[str, str] | None = None
    base_url: str | None = None


def build_messages_client(
    model: str,
    credentials: LlmCredentials,
    *,
    timeout: float,
    max_retries: int | None = None,
) -> tuple[Any, str]:
    import anthropic

    options: dict[str, Any] = {"timeout": timeout}
    if max_retries is not None:
        options["max_retries"] = max_retries
    if credentials.vertex is not None:
        from connectors.llm.vertex_provider import to_vertex_model_id, vertex_region_for_model

        region = vertex_region_for_model(model, credentials.vertex[1])
        vertex_client = anthropic.AnthropicVertex(project_id=credentials.vertex[0], region=region, **options)
        return vertex_client, to_vertex_model_id(model)
    if credentials.auth_token:
        token_client = anthropic.Anthropic(
            auth_token=credentials.auth_token, default_headers=dict(OAUTH_BETA_HEADER), **options
        )
        return token_client, model
    return anthropic.Anthropic(api_key=credentials.api_key, base_url=credentials.base_url, **options), model


def resolve_credentials(
    *, llm_auth: str, llm_provider: str, vertex: tuple[str, str] | None, follows_main: bool = False
) -> LlmCredentials:
    if follows_main:
        return _main_credentials(llm_provider, vertex)
    if llm_provider == "gateway":
        from app.chat.llm_gateway import ChatGatewayUnavailable, resolve

        try:
            gateway = resolve()
        except ChatGatewayUnavailable as exc:
            raise LlmCredentialsUnavailable(str(exc)) from exc
        return LlmCredentials(api_key=gateway.api_key, base_url=gateway.base_url)
    if llm_provider == "vertex":
        if vertex is not None and not all(vertex):
            vertex = None
        if vertex is None:
            from connectors.llm.factory import vertex_config_or_none

            vertex = vertex_config_or_none()
        if vertex is None:
            raise LlmCredentialsUnavailable("chat.llm.provider=vertex but no vertex project/region resolvable")
        return LlmCredentials(vertex=vertex)
    if llm_auth != "workload_identity":
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if api_key:
            return LlmCredentials(api_key=api_key)
    try:
        from app.auth.wif import get_federated_access_token

        return LlmCredentials(auth_token=get_federated_access_token())
    except Exception as exc:
        raise LlmCredentialsUnavailable(str(exc)) from exc


def _main_credentials(llm_provider: str, vertex: tuple[str, str] | None) -> LlmCredentials:
    from app.chat.llm_main import main_anthropic_key, switch_on

    if not switch_on():
        raise LlmCredentialsUnavailable("chat follows the main AI provider, but its rollout switch is off")
    if llm_provider == "vertex":
        if vertex is None or not all(vertex):
            raise LlmCredentialsUnavailable("chat follows a Vertex main provider without a project and region")
        return LlmCredentials(vertex=vertex)
    if llm_provider != "anthropic":
        raise LlmCredentialsUnavailable("chat follows a main provider that serves no Claude models")
    api_key = main_anthropic_key()
    if not api_key:
        raise LlmCredentialsUnavailable("chat follows the main AI provider, which has no key")
    return LlmCredentials(api_key=api_key)


def instance_credentials() -> LlmCredentials:
    from app.chat.llm_main import PROVIDER, chat_llm_route, running_route
    from app.instance_config import get_value

    llm = get_value("chat", "llm", default={})
    llm = llm if isinstance(llm, dict) else {}
    following = str(llm.get("provider") or "").strip().lower() == PROVIDER
    running = running_route()
    if running is not None and (following or running.follows_main):
        route = running
    else:
        route = chat_llm_route(llm, get_value("ai", default={}) if following else {})
    return resolve_credentials(
        llm_auth=str(llm.get("auth") or "api_key").strip().lower(),
        llm_provider=route.provider,
        vertex=(route.vertex_project_id, route.vertex_region),
        follows_main=route.follows_main,
    )


def messages_client(model: str, *, timeout: float = 60.0) -> tuple[Any, str]:
    return build_messages_client(model, instance_credentials(), timeout=timeout, max_retries=0)
