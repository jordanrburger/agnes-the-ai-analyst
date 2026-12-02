from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Literal

ProviderName = Literal["anthropic", "vertex"]
PROVIDERS: tuple[ProviderName, ...] = ("anthropic", "vertex")


class CredentialMissing(RuntimeError):
    pass


REQUEST_TIMEOUT_S = 120.0


@dataclass(frozen=True)
class Provider:
    name: ProviderName
    api_key_env: str | None = None
    vertex_project: str | None = None
    vertex_region: str | None = None

    def describe(self, model: str) -> str:
        if self.name == "anthropic":
            return f"provider=anthropic key=${self.api_key_env} model={model}"
        return f"provider=vertex project={self.vertex_project} region={self.vertex_region} model={model}"

    def client(self, model: str) -> tuple[Any, str]:
        if self.name == "anthropic":
            import anthropic

            return anthropic.Anthropic(api_key=os.environ[str(self.api_key_env)], timeout=REQUEST_TIMEOUT_S), model
        from connectors.llm.vertex_provider import create_vertex_client, to_vertex_model_id

        client = create_vertex_client(project_id=str(self.vertex_project), region=str(self.vertex_region))
        return client, to_vertex_model_id(model)


def anthropic_provider(api_key_env: str) -> Provider:
    if not api_key_env.strip():
        raise CredentialMissing("api_key_env is blank; name the env var that holds the Anthropic key")
    if not os.environ.get(api_key_env):
        raise CredentialMissing(f"${api_key_env} is not set; the run uses no other credential in its place")
    return Provider(name="anthropic", api_key_env=api_key_env)


def vertex_provider(project: str | None, region: str | None, model: str) -> Provider:
    from connectors.llm.vertex_provider import invalid_vertex_setting, vertex_region_for_model

    if not project or not region:
        raise CredentialMissing("a vertex judge needs both --vertex-project and --vertex-region")
    bad = invalid_vertex_setting(project, region)
    if bad == "project_id":
        raise CredentialMissing(f"--vertex-project {project!r} is not a GCP project id")
    if bad == "region":
        raise CredentialMissing(f"--vertex-region {region!r} is not a Vertex region")
    try:
        resolved = vertex_region_for_model(model, region.strip().lower())
    except ValueError as exc:
        raise CredentialMissing(f"the instance's region for {model} is unusable: {exc}") from exc
    import google.auth
    import google.auth.exceptions

    try:
        google.auth.default()
    except google.auth.exceptions.DefaultCredentialsError as exc:
        raise CredentialMissing(
            "no Google application-default credentials: set $GOOGLE_APPLICATION_CREDENTIALS "
            "or run `gcloud auth application-default login`"
        ) from exc
    return Provider(name="vertex", vertex_project=project.strip(), vertex_region=resolved)


def resolve_provider(
    name: str, *, model: str, api_key_env: str, vertex_project: str | None = None, vertex_region: str | None = None
) -> Provider:
    if name == "anthropic":
        return anthropic_provider(api_key_env)
    if name == "vertex":
        return vertex_provider(vertex_project, vertex_region, model)
    raise CredentialMissing(f"unknown provider {name!r}; choose one of {', '.join(PROVIDERS)}")
