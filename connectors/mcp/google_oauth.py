from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from connectors.mcp.oauth_client import ManualClientRequired

GOOGLE_ISSUER = "https://accounts.google.com"
_GOOGLE_AUTHORIZATION_HOST = "accounts.google.com"
_GOOGLE_TOKEN_HOST = "oauth2.googleapis.com"
_GOOGLE_RESOURCE_HOST_SUFFIX = ".googleapis.com"
_GOOGLE_OFFLINE_ACCESS = {"access_type": "offline", "prompt": "consent"}


def _host(url: str | None) -> str:
    parts = urlsplit(url or "")
    return (parts.hostname or "").lower() if parts.scheme == "https" else ""


def _is_google_authorization_server(authorization_endpoint: str | None, token_endpoint: str | None) -> bool:
    return _host(authorization_endpoint) == _GOOGLE_AUTHORIZATION_HOST and _host(token_endpoint) == _GOOGLE_TOKEN_HOST


def is_google_resource(url: str | None) -> bool:
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and host.endswith(_GOOGLE_RESOURCE_HOST_SUFFIX)


def instance_google_client() -> tuple[str, str] | None:
    from app.auth.providers.google_data_oauth import google_client_credentials
    from src.source_access.refusals import SourceAccessRefusal

    try:
        return google_client_credentials()
    except SourceAccessRefusal:
        return None


def published_scopes(resource_metadata: Mapping[str, Any]) -> str | None:
    scopes = resource_metadata.get("scopes_supported")
    if not isinstance(scopes, list):
        return None
    joined = " ".join(scope for scope in scopes if isinstance(scope, str) and scope.strip())
    return joined or None


class AgentClientRequired(ManualClientRequired):
    pass


def require_agent_client(resource_url: str | None, as_metadata: Mapping[str, Any]) -> None:
    if not is_google_resource(resource_url) or as_metadata.get("issuer") != GOOGLE_ISSUER:
        return
    if not _is_google_authorization_server(
        as_metadata.get("authorization_endpoint"), as_metadata.get("token_endpoint")
    ):
        return
    raise AgentClientRequired(
        "Google MCP servers accept only an OAuth client marked 'Use this client for an AI-powered agent'. "
        "Create one in Google Cloud, separate from the sign-in client, and enter it here"
    )


def _sign_in_credentials_for(client_row: Mapping[str, Any]) -> tuple[str, str] | None:
    if client_row.get("issuer") != GOOGLE_ISSUER:
        return None
    if not _is_google_authorization_server(client_row.get("authorization_endpoint"), client_row.get("token_endpoint")):
        return None
    credentials = instance_google_client()
    if credentials is None or credentials[0] != client_row.get("client_id"):
        return None
    return credentials


def uses_sign_in_client(client_row: Mapping[str, Any]) -> bool:
    return _sign_in_credentials_for(client_row) is not None


def client_secret_for(client_row: Mapping[str, Any]) -> str | None:
    credentials = _sign_in_credentials_for(client_row)
    return credentials[1] if credentials else client_row.get("client_secret")


def authorize_params_for(authorization_endpoint: str) -> dict[str, str]:
    return dict(_GOOGLE_OFFLINE_ACCESS) if _host(authorization_endpoint) == _GOOGLE_AUTHORIZATION_HOST else {}
