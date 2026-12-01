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


def _reader_decide(plan, host: str, port: int, resolver=_public):
    return decide(
        host, port, plan.allow_hosts, block_private=plan.block_private, resolver=resolver, allow_ports=plan.allow_ports
    )


def test_the_reader_connection_reaches_only_the_reader_origin_and_never_metadata():
    plan = plan_for_reader("https://hub.agnes.example.com")
    private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))]

    assert (plan.allow_hosts, plan.allow_ports) == (("hub.agnes.example.com",), (443,))
    assert _reader_decide(plan, "hub.agnes.example.com", 443).allowed
    assert _reader_decide(plan, "hub.agnes.example.com", 443, resolver=lambda h, p: private).allowed
    assert not _reader_decide(plan, "hub.agnes.example.com", 22, resolver=lambda h, p: private).allowed
    assert not _reader_decide(plan, "hub.agnes.example.com", 5432, resolver=lambda h, p: private).allowed
    assert not _reader_decide(plan, "cdn.example.net", 443).allowed
    assert not decide("169.254.169.254", 80, ("169.254.169.254",), block_private=plan.block_private).allowed


def test_a_local_reader_origin_pins_its_own_port():
    plan = plan_for_reader("http://hub.localhost:9000")

    assert plan.allow_ports == (9000,)


def test_max_queued_has_a_floor_of_one(monkeypatch):
    from app.render import settings as render_settings

    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: {"max_queued": 0})

    assert render_settings.settings().max_queued == 1


def test_access_logs_hide_render_grants_and_embed_codes():
    from app.logging_config import redact_secret_path

    line = redact_secret_path("/p/shareR1/v/3/embed?g=SECRETGRANT&view=1")
    code = redact_secret_path("/p/shareR1/v/3/embed?c=SECRETCODE")

    assert "SECRETGRANT" not in line and "g={token}" in line and "view=1" in line
    assert "SECRETCODE" not in code
    for path in (
        "/p/shareR1/pages/ap_1/v/2/embed?c=SECRETCODE",
        "/p/shareR1/pages/ap_1/v/2/embed/?x=1&c=SECRETCODE",
        "/p/shareR1/p%61ges/ap_1/v/2/embed?c=SECRETCODE",
        "/p/shareR1%2Fpages/ap_1/v/2/embed?%63=SECRETCODE",
        "/p/shareR1/pages/ap_1/v/2/embed%3Fc%3DSECRETCODE",
        "/w/wc_1/preview?c=SECRETCODE",
        "/_handoff?c=SECRETCODE",
    ):
        assert "SECRETCODE" not in redact_secret_path(path), path
    assert redact_secret_path("/p/shareR1/pages/ap_1?c=1") == "/p/shareR1/pages/ap_1?c=1"


def test_the_browser_driver_redacts_grants_inside_error_text():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "services" / "render" / "render_driver.py"
    spec = importlib.util.spec_from_file_location("render_driver_under_test", path)
    driver = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(driver)

    text = driver._clip("net::ERR_ABORTED at https://hub.example.com/p/s/v/1/embed?g=SECRETGRANT&x=1")

    assert "SECRETGRANT" not in text and "g=REDACTED" in text


@pytest.mark.parametrize(
    "url", ["ftp://example.com/", "file:///etc/passwd", "https://user:secret@example.com/", "javascript:alert(1)"]
)
def test_only_plain_http_urls_without_credentials_are_accepted(monkeypatch, url):
    _egress(monkeypatch, "open", [])

    with pytest.raises(RenderRefused) as refused:
        plan_for_url(url)

    assert refused.value.code == "invalid_url"


def test_an_app_shot_reaches_only_the_apps_own_host_and_port():
    from app.render.policy import plan_for_app

    plan = plan_for_app("https://sales.apps.example.com/")
    private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))]

    assert (plan.allow_hosts, plan.allow_ports) == (("sales.apps.example.com",), (443,))
    assert _reader_decide(plan, "sales.apps.example.com", 443, resolver=lambda h, p: private).allowed
    assert not _reader_decide(plan, "other.apps.example.com", 443).allowed
    assert not _reader_decide(plan, "sales.apps.example.com", 5432, resolver=lambda h, p: private).allowed
    assert not _reader_decide(plan, "cdn.example.net", 443).allowed
    for origin in ("http://sales.apps.example.com", "https://*.apps.example.com", "https://a:b@x.example.com", ""):
        with pytest.raises(RenderRefused):
            plan_for_app(origin)
