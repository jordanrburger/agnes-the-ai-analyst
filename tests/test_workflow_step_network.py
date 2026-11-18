from __future__ import annotations

import socket

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from app.agent_execution_policy import ExecutionPolicy
from cli.mcp import step_web
from services.apps_runner import step_network
from services.egress_proxy.step import StepEgressProxy
from src.workflows import step_network as workflow_step_network
from src.workflows.validator import ValidationContext, validate_definition

PUBLIC = "93.184.215.14"
PRIVATE = "10.1.2.3"


def _resolver(table):
    def resolve(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], port))]

    return resolve


def _proxy(expires_at=10_000.0, now=1_000.0):
    return StepEgressProxy(
        ["example.com", "*.wikipedia.org"],
        expires_at=expires_at,
        agnes_host="app",
        agnes_port=8000,
        resolver=_resolver(
            {"example.com": PUBLIC, "en.wikipedia.org": PUBLIC, "evil.test": PUBLIC, "app": PRIVATE, "x.com": PRIVATE}
        ),
        clock=lambda: now,
    )


def test_step_proxy_reaches_only_listed_hosts_and_agnes():
    proxy = _proxy()
    assert proxy.decide_step("example.com", 443).allowed
    assert proxy.decide_step("en.wikipedia.org", 80).allowed
    assert proxy.decide_step("app", 8000).allowed
    assert not proxy.decide_step("evil.test", 443).allowed
    assert not proxy.decide_step("example.com", 8443).allowed
    assert not proxy.decide_step("app", 8001).allowed
    assert not proxy.decide_step("169.254.169.254", 80).allowed


def test_step_proxy_refuses_everything_after_its_lease():
    proxy = _proxy(expires_at=1_000.0, now=1_000.0)
    assert not proxy.decide_step("example.com", 443).allowed
    assert not proxy.decide_step("app", 8000).allowed


def test_sidecar_refuses_a_step_network_it_cannot_bound():
    agnes = {"host": "app", "port": 8000}
    ok = step_network.check_spec({"hosts": ["example.com"], "expires_at": 1_600.0, "agnes": agnes}, now=1_000.0)
    assert ok["hosts"] == ["example.com"]
    for bad in (
        {"hosts": ["*"], "expires_at": 1_600.0, "agnes": agnes},
        {"hosts": ["Example.COM"], "expires_at": 1_600.0, "agnes": agnes},
        {"hosts": [], "expires_at": 1_000.0 + 25 * 3600, "agnes": agnes},
        {"hosts": [], "expires_at": 900.0, "agnes": agnes},
        {"hosts": [], "expires_at": 1_600.0},
    ):
        with pytest.raises(ValueError):
            step_network.check_spec(bad, now=1_000.0)


def _web_definition():
    return {
        "workflow": "rates",
        "goal": "report the rate",
        "trigger": "manual",
        "bindings": {"analyst": {"agent": "analyst"}, "report": {"artifact": "rates-report"}},
        "budget": {"usd": 2},
        "do": [
            {
                "rate": {
                    "agent": "$bindings.analyst",
                    "task": "Read today's rate",
                    "output_schema": {"summary": "string"},
                    "profile": {"egress_allow": ["example.com"]},
                }
            },
            {
                "publish": {
                    "call": "artifact.update",
                    "input": {"artifact": "$bindings.report", "markdown": "$rate.output.summary"},
                    "approval": "none",
                }
            },
        ],
    }


def test_a_step_that_reads_websites_needs_a_person_on_every_outside_write():
    definition = _web_definition()
    context = ValidationContext(policy=ExecutionPolicy(allowed_egress_hosts=("example.com",)))
    result = validate_definition(definition, context)
    assert [issue.code for issue in result.errors] == ["web_write_needs_person"]
    definition["do"][1]["publish"]["approval"] = "person"
    result = validate_definition(definition, context)
    assert result.valid
    assert {"kind": "web", "binding": None, "value": "example.com"} in [
        pair["source"] for pair in result.disclosure["acknowledgements_required"] + result.disclosure["blocked"]
    ]


def test_a_step_lists_no_more_hosts_than_its_network_can_start_with():
    context = ValidationContext(policy=ExecutionPolicy(allowed_egress_hosts=("*.example.com",)))
    hosts = [f"h{n}.example.com" for n in range(step_network.MAX_HOSTS + 1)]
    definition = _web_definition()
    definition["do"][1]["publish"]["approval"] = "person"
    definition["do"][0]["rate"]["profile"]["egress_allow"] = hosts
    assert [issue.code for issue in validate_definition(definition, context).errors] == ["too_many_egress_hosts"]
    definition["do"][0]["rate"]["profile"]["egress_allow"] = hosts[:-1]
    assert validate_definition(definition, context).valid
    agnes = {"host": "app", "port": 8000}
    started = step_network.check_spec({"hosts": hosts[:-1], "expires_at": 1_600.0, "agnes": agnes}, now=1_000.0)
    assert started["hosts"] == hosts[:-1]


def test_a_run_longer_than_a_day_still_gets_a_network_the_sidecar_starts():
    lease = workflow_step_network.lease(["example.com"], {"max_run_minutes": 2000}, now=1_000.0)
    started = step_network.check_spec({**lease, "agnes": {"host": "app", "port": 8000}}, now=1_000.0)
    assert started["expires_at"] == 1_000.0 + step_network.MAX_LEASE_SECONDS


def _site(status, content_type, body):
    def handler(request):
        return httpx.Response(status, headers={"content-type": content_type}, stream=httpx.ByteStream(body))

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_a_sites_own_plain_text_403_is_the_page_and_a_proxy_denial_is_refused():
    page = step_web.fetch("https://example.com/x", ["example.com"], client=_site(403, "text/plain", b"Forbidden"))
    assert (page["status"], page["text"]) == (403, "Forbidden")
    with pytest.raises(ToolError) as refused:
        step_web.fetch(
            "http://example.com/x", ["example.com"], client=_site(403, "text/plain", b"egress denied: not listed\n")
        )
    assert str(refused.value).startswith(step_web.REFUSAL_MARK)
