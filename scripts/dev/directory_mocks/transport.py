from __future__ import annotations

from urllib.parse import parse_qsl

import httpx

from scripts.dev.directory_mocks.state import Mock

DEFAULT_HOSTS = {
    "graph.microsoft.com": "entra",
    "login.microsoftonline.com": "entra",
    "admin.googleapis.com": "google",
    "oauth2.googleapis.com": "google",
    "www.googleapis.com": "google",
    "api.personio.de": "personio",
}


def _vendor_for(host: str, hosts: dict[str, str]) -> str | None:
    if host in hosts:
        return hosts[host]
    if "okta" in host:
        return "okta"
    if "workday" in host:
        return "workday"
    if "personio" in host:
        return "personio"
    if "google" in host:
        return "google"
    if "microsoft" in host:
        return "entra"
    return None


def mock_transport(mock: Mock | None = None, hosts: dict[str, str] | None = None) -> httpx.MockTransport:
    state = mock or Mock()
    table = {**DEFAULT_HOSTS, **(hosts or {})}

    def route(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        vendor = _vendor_for(host, table)
        if vendor is None:
            return httpx.Response(404, json={"error": "unknown_host", "host": host})
        query = dict(parse_qsl(request.url.query.decode(), keep_blank_values=True))
        headers = dict(request.headers)
        headers["x-mock-base"] = (
            f"https://{host}" if host != "login.microsoftonline.com" else "https://graph.microsoft.com"
        )
        status, out_headers, body = state.handle(
            vendor, request.method, request.url.path, query, headers, request.content
        )
        return httpx.Response(status, headers=out_headers, content=body)

    transport = httpx.MockTransport(route)
    transport.mock = state
    return transport


def mock_client(mock: Mock | None = None, hosts: dict[str, str] | None = None) -> httpx.Client:
    return httpx.Client(transport=mock_transport(mock, hosts))
