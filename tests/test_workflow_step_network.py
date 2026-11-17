from __future__ import annotations

import socket

import pytest

from app.agent_execution_policy import ExecutionPolicy
from services.apps_runner import step_network
from services.egress_proxy.step import StepEgressProxy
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


def test_a_step_that_reads_websites_needs_a_person_on_every_outside_write():
    definition = {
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
    context = ValidationContext(policy=ExecutionPolicy(allowed_egress_hosts=("example.com",)))
    result = validate_definition(definition, context)
    assert [issue.code for issue in result.errors] == ["web_write_needs_person"]
    definition["do"][1]["publish"]["approval"] = "person"
    result = validate_definition(definition, context)
    assert result.valid
    assert {"kind": "web", "binding": None, "value": "example.com"} in [
        pair["source"] for pair in result.disclosure["acknowledgements_required"] + result.disclosure["blocked"]
    ]
