from __future__ import annotations

import socket

import pytest

from app.render import policy
from app.render.policy import RenderRefused, plan_for_reader, plan_for_url
from services.egress_proxy.authz import decide


def _public(host: str, port: int) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", port))]


def _egress(monkeypatch, mode: str, hosts: list[str]) -> None:
    monkeypatch.setattr(policy, "sandbox_egress_policy", lambda: (mode, hosts))


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://10.0.0.5/",
        "http://127.0.0.1:8000/api/health",
        "http://[::ffff:169.254.169.254]/",
        "http://localhost:8000/",
        "http://app:8000/api/me",
        "http://apps-runner:8600/renders/run",
    ],
)
def test_internal_and_metadata_addresses_are_refused_even_with_open_egress(monkeypatch, url):
    _egress(monkeypatch, "open", [])

    with pytest.raises(RenderRefused) as refused:
        plan_for_url(url)

    assert refused.value.status == 403
    assert refused.value.code == "render_host_not_allowed"


def test_url_renders_are_refused_while_sandbox_egress_is_off(monkeypatch):
    _egress(monkeypatch, "none", ["example.com"])

    with pytest.raises(RenderRefused) as refused:
        plan_for_url("https://example.com/")

    assert refused.value.code == "render_url_not_allowed"


def test_a_redirect_to_a_host_outside_the_allowlist_is_denied_by_the_job_proxy_policy(monkeypatch):
    _egress(monkeypatch, "allowlist", ["docs.example.com"])

    plan = plan_for_url("https://docs.example.com/start")

    assert plan.block_private is True
    assert decide("docs.example.com", 443, plan.allow_hosts, block_private=plan.block_private, resolver=_public).allowed
    redirected = decide("evil.example.net", 443, plan.allow_hosts, block_private=plan.block_private, resolver=_public)
    assert not redirected.allowed
    rebound = decide(
        "docs.example.com",
        443,
        plan.allow_hosts,
        block_private=plan.block_private,
        resolver=lambda h, p: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", p))],
    )
    assert not rebound.allowed


def test_the_reader_connection_reaches_only_the_reader_host_and_never_metadata():
    plan = plan_for_reader("hub.agnes.example.com")

    assert plan.allow_hosts == ("hub.agnes.example.com",)
    assert decide(
        "hub.agnes.example.com", 443, plan.allow_hosts, block_private=plan.block_private, resolver=_public
    ).allowed
    assert not decide(
        "cdn.example.net", 443, plan.allow_hosts, block_private=plan.block_private, resolver=_public
    ).allowed
    assert not decide("169.254.169.254", 80, ("169.254.169.254",), block_private=plan.block_private).allowed


@pytest.mark.parametrize(
    "url", ["ftp://example.com/", "file:///etc/passwd", "https://user:secret@example.com/", "javascript:alert(1)"]
)
def test_only_plain_http_urls_without_credentials_are_accepted(monkeypatch, url):
    _egress(monkeypatch, "open", [])

    with pytest.raises(RenderRefused) as refused:
        plan_for_url(url)

    assert refused.value.code == "invalid_url"
