from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import httpx

from connectors.confluence.source import ConfluenceDocumentSource, ConfluenceSourceError, service_source_prefix
from src.net.ssrf_safe_client import SSRFGuardTransport


def _field(config: Mapping[str, Any], name: str) -> str:
    value = config.get(name)
    if not isinstance(value, str) or not value:
        raise ConfluenceSourceError(f"Confluence service connection is missing {name}")
    return value


def service_stable_id_prefix(connection_id: str, config: Mapping[str, Any]) -> str:
    return service_source_prefix(_field(config, "site_url"), connection_id)


@contextmanager
def open_service_source(
    connection_id: str,
    config: Mapping[str, Any],
    token: str,
    previous_inventory: Mapping[str, str] | None = None,
) -> Iterator[ConfluenceDocumentSource]:
    if not token.strip():
        raise ConfluenceSourceError("The Confluence service account token is missing")
    with httpx.Client(
        transport=SSRFGuardTransport(https_only=True, require_global=True),
        auth=httpx.BasicAuth(_field(config, "service_account_email"), token),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        try:
            source = ConfluenceDocumentSource(
                client,
                _field(config, "site_url"),
                connection_id,
                (_field(config, "space_id"),),
                cloud_id=_field(config, "cloud_id"),
                previous_inventory=previous_inventory,
            )
        except ValueError:
            raise ConfluenceSourceError("The Confluence service connection settings are invalid") from None
        source.verify_service_tenant()
        yield source


def probe_service_connection(config: Mapping[str, Any], token: str) -> None:
    with open_service_source("probe", config, token) as source:
        source.probe_service_space()
