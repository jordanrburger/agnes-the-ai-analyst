from __future__ import annotations

import asyncio
import socket
import ssl
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from app.agent_execution_policy import ExecutionPolicy
from app.chat.docker_provider import _step_network_spec
from cli.mcp import step_web
from services.apps_runner import step_network
from services.egress_proxy import step as step_proxy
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


def _client_hello(server_name):
    tls = ssl.create_default_context().wrap_bio(
        ssl.MemoryBIO(), outgoing := ssl.MemoryBIO(), server_hostname=server_name
    )
    with pytest.raises(ssl.SSLWantReadError):
        tls.do_handshake()
    return outgoing.read()


def _opening(proxy, host, port, data):
    async def run():
        reader = asyncio.StreamReader()
        reader.feed_data(data)
        reader.feed_eof()
        return await proxy._tunnel_opening(host, port, reader)

    return asyncio.run(run())


def test_a_step_reaches_only_the_name_it_asked_the_proxy_for():
    proxy = _proxy()
    hello = _client_hello("example.com")
    assert step_proxy.server_name(hello[5:]) == "example.com"
    assert _opening(proxy, "example.com", 443, hello) == hello
    assert _opening(proxy, "example.com", 443, _client_hello("fronted.example.net")) is None
    assert _opening(proxy, "example.com", 80, b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n") is None
    to_agnes = b"GET /api/x HTTP/1.1\r\nHost: app:8000\r\n\r\n"
    assert _opening(proxy, "app", 8000, to_agnes) == to_agnes
    assert _opening(proxy, "app", 8000, b"GET / HTTP/1.1\r\nHost: grafana.example.com\r\n\r\n") is None
    assert _opening(proxy, "app", 8000, _client_hello("other.example.com")) is None
    request = b"GET http://example.com/x HTTP/1.1\r\nHost: %s\r\n\r\n"
    assert proxy._request_refusal("example.com", 80, request % b"example.com") is None
    assert proxy._request_refusal("example.com", 80, request % b"Example.COM:80") is None
    for host in (b"fronted.example.net", b"example.com:8080", b"evil@example.com"):
        assert proxy._request_refusal("example.com", 80, request % host), host
    assert proxy._request_refusal("example.com", 80, b"GET http://example.com/ HTTP/1.1\r\n\r\n")


def test_the_step_proxy_answers_only_its_own_network():
    proxy = StepEgressProxy([], expires_at=10_000.0, client_networks=["172.30.0.0/16"], clock=lambda: 1_000.0)

    def peer(address):
        return SimpleNamespace(get_extra_info=lambda key: address)

    assert proxy.client_allowed(peer(("172.30.0.5", 40000)))
    assert not proxy.client_allowed(peer(("172.18.0.5", 40000)))
    assert not proxy.client_allowed(peer(None))
    env = {"STEP_EGRESS_HOSTS": "[]", "STEP_EGRESS_EXPIRES_AT": "2000"}
    with pytest.raises(ValueError):
        step_proxy.config_from_env(env)
    assert step_proxy.config_from_env({**env, "STEP_EGRESS_CLIENT_NETWORKS": '["172.30.0.0/16"]'})["client_networks"]


class _Docker:
    def __init__(self, subnet):
        self.listed = []
        self.env = None
        self.subnet = subnet
        self.containers = SimpleNamespace(list=self._list, get=self._missing, create=self._create, run=None)
        self.networks = SimpleNamespace(list=self._networks, create=self._network)

    def _list(self, **kwargs):
        self.listed.append(("containers", kwargs.get("filters")))
        return []

    def _missing(self, name):
        import docker.errors

        raise docker.errors.NotFound(name)

    def _networks(self, **kwargs):
        if "filters" in kwargs:
            self.listed.append(("networks", kwargs["filters"]))
        return []

    def _network(self, name, **kwargs):
        config = [{"Subnet": self.subnet}] if self.subnet else []
        return SimpleNamespace(
            name=name, attrs={"IPAM": {"Config": config}}, connect=lambda c: None, reload=lambda: None
        )

    def _create(self, image, **kwargs):
        self.env = kwargs["environment"]
        return SimpleNamespace(
            start=lambda: None, reload=lambda: None, status="running", logs=lambda **k: step_network.READY_LINE
        )


def test_the_sidecar_sweeps_only_its_own_instance_and_tells_the_proxy_its_network():
    spec = {"hosts": ["example.com"], "expires_at": time.time() + 600, "agnes": {"host": "app", "port": 8000}}
    docker = _Docker("172.30.0.0/16")
    step_network.create(
        docker, sandbox="sbx", image="img", owner_network="chat", spec=spec, marks={}, scope="agnes.instance=a"
    )
    assert docker.env["STEP_EGRESS_CLIENT_NETWORKS"] == '["172.30.0.0/16"]'
    scopes = [filters["label"] for _kind, filters in docker.listed]
    assert scopes == [[step_network.PROXY_LABEL, "agnes.instance=a"], [step_network.NETWORK_LABEL, "agnes.instance=a"]]
    unscoped = _Docker("172.30.0.0/16")
    step_network.sweep(unscoped, "")
    assert unscoped.listed == []
    with pytest.raises(RuntimeError):
        step_network.create(
            _Docker(None), sandbox="sbx", image="img", owner_network="chat", spec=spec, marks={}, scope=""
        )


def test_a_respawned_step_keeps_the_lease_of_its_first_start():
    started = datetime.fromtimestamp(1_000.0, UTC)
    lease = workflow_step_network.lease(["example.com"], {"max_run_minutes": 30}, started_at=started, now=2_000.0)
    assert lease["expires_at"] == 1_000.0 + 30 * 60
    naive = workflow_step_network.lease([], None, started_at=started.replace(tzinfo=None), now=2_000.0)
    assert naive["expires_at"] == 1_000.0 + workflow_step_network.DEFAULT_LEASE_MINUTES * 60
    with pytest.raises(RuntimeError):
        _step_network_spec("sbx", {"AGNES_SERVER": "http://app:8000"}, {"hosts": [], "expires_at": time.time() - 1})
