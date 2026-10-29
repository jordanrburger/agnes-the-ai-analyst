from __future__ import annotations

import dataclasses
import json
import threading
import time
from types import SimpleNamespace

import httpcore
import httpx
import pytest
from jsonschema import Draft202012Validator

from src.net import ssrf_safe_client as guard
from src.workflows import contracts, web_sources
from src.workflows.actions import web_reads
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, StepContext
from src.workflows.validator import ResolvedWorkflow, ValidationContext, validate_definition

ON = {"agent_workflows", "workflow_web_reads"}
SWITCHES = ON | {"workflow_email_send", "workflow_rework_loops"}
SCOPE = ["example.com"]
TINY = 0.05


@pytest.fixture
def switches_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": set(SWITCHES)}
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: name in state["on"] if name in SWITCHES else real(name, *a, **k),
    )
    return state


def _serve(monkeypatch, handler):
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    monkeypatch.setattr(web_sources, "make_transport", lambda deadline_at: httpx.MockTransport(record))
    return requests


def _html(body: str, **headers) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8", **headers}, content=body.encode())


def _fetch(url: str, scope=SCOPE, seconds: float = 5.0) -> dict:
    return web_sources.fetch_one(url, scope, time.monotonic() + seconds)


@pytest.mark.parametrize(
    "value",
    [
        "example.com",
        "www.example.com",
        "xn--bcher-kva.example",
        "a-b.example.org",
    ],
)
def test_a_domain_binding_is_one_exact_lowercase_ascii_host(value):
    assert web_sources.binding_problem(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "EXAMPLE.com",
        "example.com.",
        "example.com:443",
        "https://example.com",
        "example.com/path",
        "*example.com",
        "*.example.com",
        "*.example.co.uk",
        "*.a.b.de",
        "example.*",
        "kvi*ff.com",
        "*.com",
        "*.co.uk",
        "*.co.at",
        "*.com.pl",
        "*.gob.mx",
        "*.example.cz",
        "*.biz.pl",
        "*.com.au",
        "*.co.jp",
        "*.com.br",
        "*.co.nz",
        "*.org.uk",
        "*.ac.uk",
        "*.gov.uk",
        "*.*.example.com",
        "127.0.0.1",
        "1.2.3.4",
        "0x7f.1",
        "localhost",
        "a_b.example.com",
        "bücher.example",
        "",
    ],
)
def test_a_domain_binding_that_is_not_a_plain_host_is_refused(value):
    assert web_sources.binding_problem(value) is not None


def test_a_wildcard_binding_is_refused_with_a_clear_message():
    assert "wildcards are not supported" in web_sources.binding_problem("*.example.com")


def test_a_host_matches_only_the_exact_bound_hosts():
    assert web_sources.host_in_scope("example.com", ["example.com", "www.example.com"])
    assert web_sources.host_in_scope("www.example.com", ["example.com", "www.example.com"])
    assert not web_sources.host_in_scope("www.example.com", ["example.com"])
    assert not web_sources.host_in_scope("evilexample.com", ["example.com"])
    assert not web_sources.host_in_scope("a.www.example.com", ["example.com", "www.example.com"])


def test_a_url_is_canonicalized_before_it_is_compared():
    assert web_sources.check_url("https://EXAMPLE.com:443/a#frag") == ("https://example.com/a", "example.com")
    assert web_sources.check_url("https://example.com?q=1") == ("https://example.com/?q=1", "example.com")
    url, host = web_sources.check_url("https://bücher.example/")
    assert host == "xn--bcher-kva.example" and url == "https://xn--bcher-kva.example/"


def test_a_homograph_or_trailing_dot_host_never_matches_the_bound_domain():
    _, host = web_sources.check_url("https://ex\u0430mple.com/")
    assert host.startswith("xn--") and not web_sources.host_in_scope(host, SCOPE)
    with pytest.raises(web_sources.UrlRefused):
        web_sources.check_url("https://example.com./")


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/",
        "ftp://example.com/",
        "https://user:pw@example.com/",
        "https://example.com@evil.com/",
        "https://example.com:8443/",
        "https://example.com:/",
        "https://127.0.0.1/",
        "https://100.64.0.1/",
        "https://2130706433/",
        "https://[::1]/",
        "https:///x",
        "https://example.com\\@evil.com/",
        "https://example.com/a b",
        "https://example.com/a\x00b",
        "https://example.com/" + "a" * 2100,
        "",
    ],
)
def test_a_url_with_an_unsafe_scheme_authority_or_characters_is_refused_before_anything_is_sent(url):
    with pytest.raises(web_sources.UrlRefused):
        web_sources.check_url(url)


def test_a_page_becomes_text_title_and_same_site_links_without_scripts_or_base(monkeypatch):
    page = """<html><head><title> Partners  of EXAMPLE </title><base href="https://evil.com/"><style>.x{}</style></head>
    <body><script>steal()</script><h1>Partners</h1><p>Main partner: Bank</p>
    <a href="/partners/bank">The bank</a> <a href="https://example.com/press#top">Press</a>
    <a href="https://www.example.com/other">Other host</a> <a href="http://example.com/plain">Plain</a>
    <a href="mailto:a@b.cz">Mail</a> <a href="javascript:x()">Js</a> <a href="#local">Local</a>
    <a href="//evil.com/x">Evil</a> <a href="/partners/bank">Again</a><noscript>hidden</noscript></body></html>"""
    requests = _serve(monkeypatch, lambda request: _html(page))
    result = _fetch("https://example.com/partners")
    assert result["status"] == "ok" and result["title"] == "Partners of EXAMPLE"
    assert "Main partner: Bank" in result["text"]
    assert "steal" not in result["text"] and "hidden" not in result["text"] and ".x{}" not in result["text"]
    assert result["links"] == [
        {"text": "The bank", "url": "https://example.com/partners/bank"},
        {"text": "Press", "url": "https://example.com/press"},
    ]
    assert result["final_url"] == "https://example.com/partners"
    assert result["content_digest"].startswith("sha256:")
    sent = requests[0].headers
    assert sent["user-agent"] == web_sources.USER_AGENT and sent["accept-encoding"] == "identity"
    assert not {"cookie", "authorization", "referer"} & set(sent)


def test_text_links_and_the_whole_answer_are_bounded(monkeypatch):
    anchors = "".join(f'<a href="/p{i}">{"é" * 400}</a>' for i in range(80))
    body = f"<html><body><p>{'é' * 30000}</p>{anchors}</body></html>"
    _serve(monkeypatch, lambda request: _html(body))
    result = _fetch("https://example.com/big")
    assert len(result["text"]) == web_sources.MAX_TEXT_CHARS and result["truncated"] is True
    assert len(result["links"]) == web_sources.MAX_LINKS
    assert all(len(link["text"]) <= web_sources.MAX_LINK_TEXT_CHARS for link in result["links"])
    shaped = web_sources.shape_output([result] * 5, ["example.com"])
    assert len(json.dumps(shaped, ensure_ascii=False).encode()) <= web_sources.MAX_OUTPUT_BYTES
    assert all(item["truncated"] for item in shaped["results"])


def test_plain_text_and_json_pages_are_read_as_text(monkeypatch):
    def handler(request):
        if request.url.path == "/data.json":
            return httpx.Response(200, headers={"content-type": "application/json"}, content=b'{"a": 1}')
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"hello")

    _serve(monkeypatch, handler)
    assert _fetch("https://example.com/data.json")["text"] == '{"a": 1}'
    assert _fetch("https://example.com/readme")["text"] == "hello"


@pytest.mark.parametrize(
    "location",
    [
        "https://internal.example/x",
        "http://example.com/x",
        "//evil.com/x",
        "https://example.com:8080/x",
        "https://user@example.com/x",
        "https://127.0.0.1/x",
        "https://100.64.0.1/x",
        "https://example.com./x",
        "https://example.com/a b",
    ],
)
def test_a_redirect_that_leaves_the_policy_is_refused_before_it_is_sent(monkeypatch, location):
    requests = _serve(monkeypatch, lambda request: httpx.Response(302, headers={"location": location}))
    result = _fetch("https://example.com/start")
    assert result["status"] == "error" and result["error_code"] == "redirect_refused"
    assert len(requests) == 1 and result["final_url"] == "https://example.com/start"


def test_a_redirect_inside_the_scope_is_followed_without_cookies_or_referer(monkeypatch):
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/landing", "set-cookie": "session=1; Path=/"})
        return _html("<p>landed</p>")

    requests = _serve(monkeypatch, handler)
    result = _fetch("https://example.com/start")
    assert result["status"] == "ok" and result["final_url"] == "https://example.com/landing"
    assert len(requests) == 2
    assert not {"cookie", "authorization", "referer"} & set(requests[1].headers)


def test_more_than_five_redirects_are_refused(monkeypatch):
    requests = _serve(monkeypatch, lambda request: httpx.Response(302, headers={"location": request.url.path + "x"}))
    result = _fetch("https://example.com/a")
    assert result["error_code"] == "too_many_redirects" and len(requests) == web_sources.MAX_REDIRECTS + 1


def test_the_logical_url_and_never_the_pinned_ip_reaches_the_answer(monkeypatch):
    seen: list[httpx.Request] = []

    def fake(self, request):
        seen.append(request)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/final"}, request=request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b'<a href="/next">Next</a>',
            request=request,
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake)
    monkeypatch.setattr(guard.socket, "getaddrinfo", lambda *a, **k: [(guard.socket.AF_INET, 1, 0, "", ("8.8.8.8", 0))])
    result = _fetch("https://example.com/start")
    assert result["status"] == "ok"
    assert {request.url.host for request in seen} == {"8.8.8.8"}
    assert result["final_url"] == "https://example.com/final"
    assert result["links"] == [{"text": "Next", "url": "https://example.com/next"}]
    assert "8.8.8.8" not in json.dumps(result)


@pytest.mark.parametrize("address", ["10.0.0.5", "127.0.0.1", "169.254.169.254", "100.64.0.1", "fd00::5"])
def test_a_host_that_resolves_to_an_internal_or_shared_address_is_refused(monkeypatch, address):
    family = guard.socket.AF_INET6 if ":" in address else guard.socket.AF_INET
    monkeypatch.setattr(guard.socket, "getaddrinfo", lambda *a, **k: [(family, 1, 0, "", (address, 0))])
    result = _fetch("https://example.com/")
    assert result["status"] == "error" and result["error_code"] == "address_refused"


def test_a_lookup_that_never_answers_ends_at_the_deadline(monkeypatch):
    release = threading.Event()

    def slow(*args, **kwargs):
        release.wait(5)
        return [(guard.socket.AF_INET, 1, 0, "", ("8.8.8.8", 0))]

    monkeypatch.setattr(guard.socket, "getaddrinfo", slow)
    result = _fetch("https://example.com/", seconds=TINY)
    release.set()
    assert result["status"] == "error" and result["error_code"] == "timeout"


def test_compressed_oversized_and_unsupported_bodies_are_refused(monkeypatch):
    def handler(request):
        path = request.url.path
        if path == "/gz":
            return httpx.Response(200, headers={"content-type": "text/html", "content-encoding": "gzip"}, content=b"x")
        if path == "/declared":
            return httpx.Response(
                200, headers={"content-type": "text/html", "content-length": str(web_sources.MAX_BODY_BYTES + 1)}
            )
        if path == "/stream":
            chunks = iter([b"x" * 1024] * (web_sources.MAX_BODY_BYTES // 1024 + 10))
            return httpx.Response(200, headers={"content-type": "text/html"}, content=chunks)
        return httpx.Response(200, headers={"content-type": "image/png"}, content=b"\x89PNG")

    _serve(monkeypatch, handler)
    assert _fetch("https://example.com/gz")["error_code"] == "compressed_body"
    assert _fetch("https://example.com/declared")["error_code"] == "too_large"
    assert _fetch("https://example.com/stream")["error_code"] == "too_large"
    assert _fetch("https://example.com/image")["error_code"] == "unsupported_content_type"


def test_a_body_that_trickles_in_is_cut_at_the_wall_clock_deadline(monkeypatch):
    release = threading.Event()

    def trickle():
        yield b"a"
        release.wait(5)
        yield b"b"

    _serve(
        monkeypatch,
        lambda request: httpx.Response(200, headers={"content-type": "text/plain"}, content=trickle()),
    )
    result = _fetch("https://example.com/slow", seconds=TINY)
    release.set()
    assert result["error_code"] == "timeout"


def test_one_failed_page_never_hides_the_others_and_a_total_failure_is_classified(monkeypatch):
    def handler(request):
        if request.url.path == "/gone":
            return httpx.Response(404)
        if request.url.path == "/down":
            return httpx.Response(503)
        return _html("<p>fine</p>")

    _serve(monkeypatch, handler)
    mixed = web_sources.fetch_all(["https://example.com/ok", "https://example.com/gone"], SCOPE)
    assert [r["status"] for r in mixed] == ["ok", "error"] and mixed[1]["error_code"] == "http_404"
    assert web_sources.shape_output(mixed, SCOPE)["results"][1]["status"] == "error"
    assert web_sources.all_failed(mixed) == (False, False)

    gone = web_sources.fetch_all(["https://example.com/gone", "https://evil.com/x"], SCOPE)
    assert [r["error_code"] for r in gone] == ["http_404", "domain_not_allowed"]
    assert web_sources.all_failed(gone) == (True, True)
    transient = web_sources.fetch_all(["https://example.com/gone", "https://example.com/down"], SCOPE)
    assert web_sources.all_failed(transient) == (True, False)


def test_the_call_stops_at_its_total_deadline(monkeypatch):
    _serve(monkeypatch, lambda request: _html("<p>fine</p>"))
    ticks = iter([0.0, 1.0, 61.0])
    results = web_sources.fetch_all(
        ["https://example.com/a", "https://example.com/b"], SCOPE, clock=lambda: next(ticks)
    )
    assert results[0]["status"] == "ok" and results[1]["error_code"] == "call_deadline"


def _base() -> dict:
    return {
        "workflow": "event-scout",
        "goal": "Scout the partner pages",
        "owner": "owner@example.com",
        "trigger": "manual",
        "budget": {"usd": 5},
        "bindings": {
            "site": {"web_domain": "example.com"},
            "www": {"web_domain": "www.example.com"},
            "analyst": {"agent": "analyst"},
            "doc": {"artifact": "art_1"},
            "alerts": {"slack_channel": "#alerts"},
        },
        "do": [
            {
                "pages": {
                    "call": "web.fetch",
                    "input": {"domains": ["$bindings.site"], "urls": ["https://example.com/partners"]},
                }
            },
            {
                "digest": {
                    "agent": "$bindings.analyst",
                    "task": "Summarise",
                    "input": {"pages": "$pages.output.results"},
                    "output_schema": {"summary": "string"},
                }
            },
        ],
    }


def _publish(approval: str) -> dict:
    return {
        "publish": {
            "call": "artifact.update",
            "input": {"artifact": "$bindings.doc", "markdown": "$digest.output.summary"},
            "approval": approval,
        }
    }


def _codes(raw: dict, ctx: ValidationContext | None = None) -> list[str]:
    return [i.code for i in validate_definition(raw, ctx).errors]


def test_the_web_contract_and_binding_exist_only_while_the_switch_is_on(switches_on):
    assert validate_definition(_base()).valid
    assert "web.fetch" in {c.name for c in contracts.list_contracts()}
    switches_on["on"].discard("workflow_web_reads")
    assert contracts.get_contract("web.fetch") is None
    codes = _codes(_base())
    assert "unknown_action" in codes and "invalid_binding" in codes
    assert [d.code for d in contracts.detect_drift({"web.fetch": "sha256:x"})] == ["removed"]


def test_a_change_of_the_url_policy_shows_as_contract_drift(switches_on, monkeypatch):
    contract = contracts.REGISTRY["web.fetch"]
    pinned = contract.fingerprint()
    monkeypatch.setitem(contracts.REGISTRY, "web.fetch", dataclasses.replace(contract, policy_revision=99))
    assert [d.code for d in contracts.detect_drift({"web.fetch": pinned})] == ["changed"]


def test_a_web_read_is_never_a_tool_an_agent_step_can_call(switches_on):
    raw = _base()
    raw["do"][1]["digest"]["tools"] = ["web.fetch"]
    assert "tool_not_agent_readable" in _codes(raw)


@pytest.mark.parametrize(
    ("urls", "code"),
    [
        (["$run.input.url"], "url_not_fixed"),
        (["https://example.com/x?d=$digest.output.summary"], "url_not_fixed"),
        (["$digest.output.summary"], "url_not_fixed"),
        (["$bindings.site"], "url_not_fixed"),
        (["https://evil.com/x"], "url_domain_not_bound"),
        (["http://example.com/x"], "url_scheme"),
        (["https://user@example.com/x"], "url_userinfo"),
        (["https://example.com:81/x"], "url_port"),
        (["https://127.0.0.1/"], "url_host"),
        ([], "url_count"),
        ([f"https://example.com/{i}" for i in range(6)], "url_count"),
        ("$pages.output.urls", "input_field_type"),
    ],
)
def test_a_url_is_written_in_the_workflow_or_taken_from_a_fetched_link_and_nothing_else(switches_on, urls, code):
    raw = _base()
    raw["do"][0]["pages"]["input"]["urls"] = urls
    assert code in _codes(raw)


def test_a_link_an_earlier_fetch_returned_is_an_accepted_url(switches_on):
    raw = _base()
    raw["do"] = [
        raw["do"][0],
        {
            "more": {
                "call": "web.fetch",
                "input": {
                    "domains": ["$bindings.site"],
                    "urls": ["$pages.output.results[0].links[1].url"],
                },
            }
        },
        raw["do"][1],
    ]
    assert validate_definition(raw).valid
    raw["do"][1]["more"]["input"]["urls"] = ["$digest.output.results[0].links[1].url"]
    assert _codes(raw)


def test_a_link_reference_to_a_step_that_is_not_a_web_read_is_refused(switches_on):
    raw = _base()
    raw["do"].append(
        {
            "again": {
                "call": "web.fetch",
                "input": {"domains": ["$bindings.site"], "urls": ["$digest.output.results[0].links[0].url"]},
            }
        }
    )
    assert "url_not_fixed" in _codes(raw)


def test_domains_are_bindings_of_the_right_kind(switches_on):
    literal = _base()
    literal["do"][0]["pages"]["input"]["domains"] = ["example.com"]
    assert "destination_not_bound" in _codes(literal)
    wrong = _base()
    wrong["do"][0]["pages"]["input"]["domains"] = ["$bindings.alerts"]
    assert "destination_not_bound" in _codes(wrong)
    from_data = _base()
    from_data["do"][0]["pages"]["input"]["domains"] = ["$run.input.domain"]
    assert "destination_from_data" in _codes(from_data)


def test_a_web_domain_binding_must_be_a_plain_lowercase_host(switches_on):
    raw = _base()
    raw["bindings"]["site"] = {"web_domain": "EXAMPLE.com"}
    assert "invalid_binding" in _codes(raw)


@pytest.mark.parametrize("approval", ["none", "agent($bindings.analyst)"])
def test_a_write_in_a_workflow_that_reads_the_web_needs_a_persons_approval(switches_on, approval):
    raw = _base()
    raw["do"].append(_publish(approval))
    assert "web_write_needs_person" in _codes(raw)


def test_a_persons_approval_lets_a_web_source_reach_an_artifact_with_an_acknowledgement(switches_on):
    raw = _base()
    raw["do"].append(_publish("person"))
    result = validate_definition(raw)
    assert result.valid, [i.public() for i in result.errors]
    required = result.disclosure["acknowledgements_required"]
    assert any(
        p["source"] == {"kind": "web", "binding": "site"} and p["destination"]["kind"] == "artifact" for p in required
    )
    assert result.disclosure["blocked"] == []


def test_web_pages_may_not_reach_a_chat_channel(switches_on):
    raw = _base()
    raw["do"].append(
        {
            "tell": {
                "call": "slack.post_message",
                "input": {"channel": "$bindings.alerts", "text": "$digest.output.summary"},
                "approval": "person",
            }
        }
    )
    result = validate_definition(raw)
    assert any(p["source"]["kind"] == "web" for p in result.disclosure["blocked"])


def test_web_disclosure_pairs_follow_the_switches(switches_on):
    pairs = web_sources.web_disclosure_pairs()
    assert ("web", "artifact") in pairs and ("web", "slack_channel") not in pairs
    assert ("web", "email") in pairs
    switches_on["on"].discard("workflow_web_reads")
    assert web_sources.web_disclosure_pairs() == frozenset()


def _child(approval: str, *, fetches: bool) -> ResolvedWorkflow:
    body = {"call": "artifact.update", "input": {"artifact": "$bindings.doc", "markdown": "x"}, "approval": approval}
    steps = [{"publish": body}]
    if fetches:
        steps.insert(
            0,
            {
                "pages": {
                    "call": "web.fetch",
                    "input": {"domains": ["$bindings.site"], "urls": ["https://example.com/"]},
                }
            },
        )
    definition = {
        "workflow": "child",
        "bindings": {"doc": {"artifact": "art_1"}, "site": {"web_domain": "example.com"}},
        "do": steps,
    }
    return ResolvedWorkflow("child", None, definition, "sha256:" + "0" * 64)


def _nested_ctx(child: ResolvedWorkflow) -> ValidationContext:
    return ValidationContext(resolve_workflow=lambda ref, digest: child)


def _parent_with_child(*, reads: bool, approval: str) -> dict:
    raw = _base()
    if not reads:
        raw["do"] = [raw["do"][1]]
        raw["do"][0]["digest"]["input"] = {"pages": "none"}
    raw["do"].append({"child": {"workflow": "child", "digest": "sha256:" + "0" * 64}})
    raw["do"].append(_publish(approval))
    return raw


def test_a_nested_workflow_that_writes_without_a_person_is_refused_when_the_parent_reads_the_web(switches_on):
    codes = _codes(_parent_with_child(reads=True, approval="person"), _nested_ctx(_child("none", fetches=False)))
    assert "web_write_needs_person" in codes
    assert "web_write_needs_person" not in _codes(
        _parent_with_child(reads=True, approval="person"), _nested_ctx(_child("person", fetches=False))
    )


def test_a_parent_write_needs_a_person_when_only_a_nested_workflow_reads_the_web(switches_on):
    ctx = _nested_ctx(_child("person", fetches=True))
    assert "web_write_needs_person" in _codes(_parent_with_child(reads=False, approval="none"), ctx)
    assert "web_write_needs_person" not in _codes(_parent_with_child(reads=False, approval="person"), ctx)


def _context(urls_raw, urls_rendered, *, domains_raw=None, domains_rendered=None, bindings=None) -> StepContext:
    return StepContext(
        run_id="run1",
        root_run_id="root1",
        depth=0,
        artifact_id="art",
        activation_id="act",
        owner_user_id="owner",
        initiator_user_id="owner",
        mode="live",
        authority_epoch=1,
        step_run_id="sr_pages",
        step_name="pages",
        step_path="pages",
        branch="",
        iteration=0,
        attempt=1,
        max_attempts=1,
        invocation_key="pages#0",
        kind="call",
        body={
            "call": "web.fetch",
            "input": {"domains": domains_raw or ["$bindings.site"], "urls": urls_raw},
        },
        resolved={"input": {"domains": domains_rendered or ["example.com"], "urls": urls_rendered}},
        bindings=bindings or {"site": {"kind": "web_domain", "value": "example.com"}},
        execution_snapshot={},
        worker="w",
        budget=SimpleNamespace(),
    )


class FakeRepo:
    def __init__(self, invocations=(), steps=()):
        self.invocations = list(invocations)
        self.steps = list(steps)

    def invocations_for_root(self, root):
        return self.invocations

    def steps_for_root(self, root):
        return self.steps


@pytest.fixture
def executor(switches_on, monkeypatch):
    holder = SimpleNamespace(repo=FakeRepo(), pins={"web_domains": {"pages": ["example.com"]}})
    monkeypatch.setattr(web_reads, "require_switch", lambda: None)
    monkeypatch.setattr(web_reads, "activation_pins", lambda ctx: holder.pins)
    monkeypatch.setattr("src.repositories.workflow_engine_repo", lambda: holder.repo)
    monkeypatch.setattr(web_reads, "reauthorize", lambda plan, ctx, decision: "owner")
    monkeypatch.setattr(web_reads.WebFetch, "authorize", lambda self, plan, ctx: SimpleNamespace(allowed=True))
    holder.executor = web_reads.WebFetch()
    return holder


def _invocation(*, state="succeeded", refs=(), attempts=None, key="other#0", step_run="sr_scout", contract="web.fetch"):
    receipts = [{"provider_ref": ref} for ref in refs]
    return {
        "contract_name": contract,
        "invocation_key": key,
        "state": state,
        "step_run_id": step_run,
        "receipts": receipts,
        "attempts": [{}] * (len(receipts) if attempts is None else attempts),
    }


def _scout_step(step_id="sr_scout") -> dict:
    return {
        "id": step_id,
        "run_id": "run1",
        "step_path": "scout",
        "state": "succeeded",
        "output": {"results": [{"links": [{"text": "Partners", "url": "https://example.com/partners"}]}]},
    }


def test_a_plan_holds_canonical_urls_in_input_order_and_the_pinned_scope(executor):
    ctx = _context(
        ["https://example.com/a#x", "https://EXAMPLE.com:443/a"],
        ["https://example.com/a#x", "https://EXAMPLE.com:443/a"],
    )
    plan = executor.executor.plan(ctx)
    assert plan.payload["input"] == {
        "urls": ["https://example.com/a", "https://example.com/a"],
        "domains": ["example.com"],
    }
    assert plan.destination == {"domains": ["example.com"]}


def test_a_link_must_be_one_an_earlier_web_fetch_returned(executor):
    ref = "$scout.output.results[0].links[0].url"
    executor.repo = FakeRepo([_invocation()], [_scout_step()])
    ok = executor.executor.plan(_context([ref], ["https://example.com/partners"]))
    assert ok.payload["input"]["urls"] == ["https://example.com/partners"]

    with pytest.raises(ActionRefused) as invented:
        executor.executor.plan(_context([ref], ["https://example.com/secret?d=1"]))
    assert invented.value.code == "url_not_from_fetch"


def test_a_step_that_is_not_a_web_fetch_cannot_vouch_for_a_link(executor):
    ref = "$scout.output.results[0].links[0].url"
    executor.repo = FakeRepo([_invocation(contract="slack.post_message")], [_scout_step()])
    with pytest.raises(ActionRefused) as forged:
        executor.executor.plan(_context([ref], ["https://example.com/partners"]))
    assert forged.value.code == "url_not_from_fetch"


@pytest.mark.parametrize(
    ("raw", "rendered", "code"),
    [
        ("https://example.com/x?d=$run.input.v", "https://example.com/x?d=secret", "url_not_fixed"),
        ("$run.input.v", "https://example.com/x", "url_not_fixed"),
        ("https://evil.com/x", "https://evil.com/x", "domain_not_allowed"),
        ("http://example.com/x", "http://example.com/x", "url_scheme"),
        ("https://example.com:99/x", "https://example.com:99/x", "url_port"),
    ],
)
def test_the_executor_refuses_a_url_the_workflow_did_not_fix(executor, raw, rendered, code):
    with pytest.raises(ActionRefused) as refused:
        executor.executor.plan(_context([raw], [rendered]))
    assert refused.value.code == code


def test_domains_changed_after_activation_are_refused_at_plan_and_at_send(executor, monkeypatch):
    ctx = _context(["https://example.com/a"], ["https://example.com/a"])
    plan = executor.executor.plan(ctx)
    executor.pins = {"web_domains": {"pages": ["example.com", "other.example"]}}
    with pytest.raises(ActionRefused) as moved:
        executor.executor.plan(ctx)
    assert moved.value.code == "web_domains_changed"
    sent = executor.executor.send(ctx, plan, AttemptRef("i", "a", 1, False))
    assert sent.outcome == "rejected" and sent.permanent is True

    executor.pins = {}
    with pytest.raises(ActionRefused):
        executor.executor.plan(ctx)

    other = _context(
        ["https://example.com/a"],
        ["https://example.com/a"],
        bindings={"site": {"kind": "web_domain", "value": "x.example"}},
    )
    executor.pins = {"web_domains": {"pages": ["example.com"]}}
    with pytest.raises(ActionRefused) as rebound:
        executor.executor.plan(other)
    assert rebound.value.code == "destination_changed"


def test_the_switch_turned_off_between_plan_and_send_stops_the_fetch(executor, switches_on, monkeypatch):
    requests = _serve(monkeypatch, lambda request: _html("<p>x</p>"))
    ctx = _context(["https://example.com/a"], ["https://example.com/a"])
    plan = executor.executor.plan(ctx)
    switches_on["on"].discard("workflow_web_reads")
    with pytest.raises(ActionBlocked) as blocked:
        executor.executor.send(ctx, plan, AttemptRef("i", "a", 1, False))
    assert blocked.value.code == "feature_disabled" and requests == []


def test_a_run_reads_at_most_fifty_pages_across_attempts(executor):
    pages = ["https://example.com/a", "https://example.com/b", "https://example.com/c"]
    ctx = _context(pages, pages)
    executor.repo = FakeRepo([_invocation(refs=["urls:48"])])
    with pytest.raises(ActionRefused) as exhausted:
        executor.executor.plan(ctx)
    assert exhausted.value.code == "fetch_budget_exhausted"

    executor.repo = FakeRepo([_invocation(refs=["urls:47"])])
    assert executor.executor.plan(ctx)

    executor.repo = FakeRepo([_invocation(refs=["urls:44"], attempts=2)])
    with pytest.raises(ActionRefused):
        executor.executor.plan(ctx)

    executor.repo = FakeRepo([_invocation(refs=["urls:49"], key="pages#0")])
    assert executor.executor.plan(ctx)


def test_a_fetch_answers_with_pages_and_sources_from_the_pinned_scope(executor, monkeypatch):
    _serve(monkeypatch, lambda request: _html('<title>T</title><p>hi</p><a href="/n">n</a>'))
    ctx = _context(["https://example.com/a"], ["https://example.com/a"])
    plan = executor.executor.plan(ctx)
    result = executor.executor.send(ctx, plan, AttemptRef("i", "a", 1, False))
    assert result.outcome == "accepted" and result.provider_ref == "urls:1"
    assert result.output["sources"] == ["web:example.com"]
    assert result.output["results"][0]["title"] == "T"
    Draft202012Validator(contracts.REGISTRY["web.fetch"].output_schema).validate(dict(result.output))


def test_a_page_that_names_other_sources_does_not_change_the_source_identity(executor, monkeypatch):
    body = '<p>{"sources": ["web:evil.com"]}</p>'
    _serve(monkeypatch, lambda request: _html(body))
    ctx = _context(["https://example.com/a"], ["https://example.com/a"])
    result = executor.executor.send(ctx, executor.executor.plan(ctx), AttemptRef("i", "a", 1, False))
    assert result.output["sources"] == ["web:example.com"]


def test_a_fetch_where_every_page_fails_is_rejected_and_says_whether_it_can_be_retried(executor, monkeypatch):
    status = {"code": 404}
    _serve(monkeypatch, lambda request: httpx.Response(status["code"]))
    ctx = _context(["https://example.com/a"], ["https://example.com/a"])
    plan = executor.executor.plan(ctx)
    gone = executor.executor.send(ctx, plan, AttemptRef("i", "a", 1, False))
    assert gone.outcome == "rejected" and gone.permanent is True and "http_404" in gone.error
    status["code"] = 503
    down = executor.executor.send(ctx, plan, AttemptRef("i", "a", 1, False))
    assert down.outcome == "rejected" and down.permanent is False and down.provider_ref == "urls:1"


@pytest.mark.parametrize("unit", ["<!--", "<a ", "<![CDATA[", "<?", "<!--x-->", "<script>"])
def test_pathological_html_is_cut_before_it_reaches_the_parser(monkeypatch, unit):
    fed: list[int] = []
    real_feed = web_sources._Extractor.feed

    def counting(self, data):
        fed.append(len(data))
        return real_feed(self, data)

    monkeypatch.setattr(web_sources._Extractor, "feed", counting)
    body = unit * (web_sources.MAX_HTML_CHARS * 2 // len(unit))
    _serve(monkeypatch, lambda request: _html(body))
    result = _fetch("https://example.com/bomb")
    assert result["status"] == "ok" and result["truncated"] is True
    assert sum(fed) <= web_sources.MAX_HTML_CHARS
    if unit in {"<!--", "<a ", "<![CDATA[", "<?"}:
        assert sum(fed) == 0


def test_html_beyond_the_parse_cap_is_cut_and_says_so(monkeypatch):
    body = "<p>" + "word " * 100000 + "</p>"
    _serve(monkeypatch, lambda request: _html(body))
    result = _fetch("https://example.com/long")
    assert (
        result["status"] == "ok" and result["truncated"] is True and len(result["text"]) <= web_sources.MAX_TEXT_CHARS
    )


def test_parsing_stops_at_the_per_url_deadline():
    with pytest.raises(web_sources._Failed) as late:
        web_sources._extract_html("<p>" + "word " * 30000 + "</p>", time.monotonic() - 1)
    assert late.value.code == "timeout"


def test_dropping_links_to_fit_marks_the_page_truncated():
    page = {
        "url": "u",
        "final_url": "u",
        "status": "ok",
        "title": "",
        "text": "short",
        "links": [{"text": "x" * 200, "url": "https://example.com/" + "a" * 500} for _ in range(50)],
        "truncated": False,
        "fetched_at": "now",
        "content_digest": "",
    }
    shaped = web_sources.shape_output([page] * 5, SCOPE)["results"][0]
    assert len(shaped["links"]) < 50 and shaped["truncated"] is True


def test_only_known_charsets_are_decoded_and_anything_else_is_read_as_utf8():
    assert web_sources._decode("café".encode("iso-8859-1"), "text/html; charset=ISO-8859-1") == "café"
    assert web_sources._decode("café".encode("cp1250"), "text/html; charset=windows-1250") == "café"
    assert web_sources._decode(b"caf\xc3\xa9", "text/html; charset=utf-16") == "café"
    assert web_sources._decode(b"a", "text/html; charset=rot13") == "a"
    assert "\ufffd" in web_sources._decode(b"\xff\xfe", "text/html; charset=utf-7")


def test_a_redirect_status_that_is_not_followed_is_a_permanent_failure(monkeypatch):
    _serve(monkeypatch, lambda request: httpx.Response(304))
    result = _fetch("https://example.com/cached")
    assert result["error_code"] == "http_304" and web_sources.is_permanent("http_304")
    assert web_sources.is_permanent("http_300") and not web_sources.is_permanent("http_503")


def test_a_chunk_never_waits_longer_than_two_seconds(monkeypatch):
    requests = _serve(monkeypatch, lambda request: _html("<p>x</p>"))
    _fetch("https://example.com/a", seconds=30)
    assert requests[0].extensions["timeout"]["read"] <= web_sources.CHUNK_TIMEOUT_SECONDS


def test_a_persons_approval_alone_counts_and_agent_or_person_does_not(switches_on):
    raw = _base()
    raw["bindings"]["boss"] = {"person": "boss@example.com"}
    raw["do"].append(_publish("agent($bindings.analyst) or person($bindings.boss)"))
    assert "web_write_needs_person" in _codes(raw)
    raw["do"][-1] = _publish("person($bindings.boss)")
    assert "web_write_needs_person" not in _codes(raw)


def _engine_walk(finished: list):
    from src.workflows.engine.walk import Walk

    engine = SimpleNamespace(
        invocations_for_root=lambda root: [{"id": "inv1", "receipts": [{"id": "r1", "provider_ref": "urls:2"}]}],
        settle_pending=lambda *a, **k: None,
        finish_step=lambda root, step_id, state, decision, output, fence=None: finished.append((state, output)) or True,
    )
    return Walk(co=SimpleNamespace(engine=engine, fence=None), info=SimpleNamespace(run={"root_run_id": "root1"}))


def test_a_recovered_web_read_fails_instead_of_finishing_hollow():
    from src.workflows.engine.evaluate import Scope
    from src.workflows.engine.executors import EffectPlan

    finished: list = []
    walk = _engine_walk(finished)
    plan = EffectPlan("web.fetch", "read", "safe", {}, {})
    status = walk.finish_recorded(
        "pages", {"id": "s1", "decision": {}, "step_path": "pages"}, Scope(), {"id": "inv1"}, plan, None, None
    )
    assert status.kind == "failed"
    assert [state for state, _ in finished] == ["failed"]


def test_a_recovered_write_still_carries_the_provider_reference():
    from src.workflows.engine.evaluate import Scope
    from src.workflows.engine.executors import EffectPlan

    finished: list = []
    walk = _engine_walk(finished)
    plan = EffectPlan("artifact.update", "write", "keyed", {}, {})
    walk.finish_recorded(
        "publish", {"id": "s1", "decision": {}, "step_path": "pages"}, Scope(), {"id": "inv1"}, plan, None, None
    )
    assert finished == [("succeeded", {"ref": "urls:2"})]


def test_a_server_that_trickles_its_headers_is_cut_at_the_deadline(monkeypatch):
    release = threading.Event()

    def slow(request):
        release.wait(5)
        return _html("<p>late</p>")

    _serve(monkeypatch, slow)
    result = _fetch("https://example.com/slow", seconds=TINY)
    release.set()
    assert result["status"] == "error" and result["error_code"] == "timeout"


def test_immediate_retries_never_take_a_run_past_fifty_pages(executor, monkeypatch):
    pages = [f"https://example.com/{i}" for i in range(5)]
    ctx = _context(pages, pages)
    requests = _serve(monkeypatch, lambda request: httpx.Response(503))
    own = _invocation(state="claimed", key="pages#0", step_run="sr_pages", refs=())
    executor.repo = FakeRepo([_invocation(refs=["urls:45"]), own])
    plan = executor.executor.plan(ctx)
    outcomes = []
    for number in range(3):
        own["attempts"].append({})
        result = executor.executor.send(ctx, plan, AttemptRef("i", "a", number + 1, False))
        own["receipts"].append({"provider_ref": result.provider_ref})
        outcomes.append(result)
    assert len(requests) == 5
    assert outcomes[0].outcome == "rejected" and outcomes[0].permanent is False
    assert all(o.outcome == "rejected" and o.permanent for o in outcomes[1:])


class _FakeStream(httpcore.NetworkStream):
    def __init__(self, reply: bytes | None = None) -> None:
        self.reply = reply
        self.writes: list[bytes] = []
        self.reads = 0
        self.closed = threading.Event()
        self.after_reads = 0
        self.after = None

    def read(self, max_bytes, timeout=None):
        self.reads += 1
        if self.after is not None and self.reads == self.after_reads:
            self.after()
        return self.reply or b""

    def write(self, buffer, timeout=None):
        self.writes.append(bytes(buffer))

    def close(self):
        self.closed.set()

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        return self

    def get_extra_info(self, info):
        return None


class _FakeBackend(httpcore.NetworkBackend):
    def __init__(self, stream: _FakeStream, on_connect=None) -> None:
        self.stream = stream
        self.on_connect = on_connect

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if self.on_connect is not None:
            self.on_connect()
        return self.stream


def _fake_network(monkeypatch, backend: _FakeBackend) -> list:
    made: list = []
    monkeypatch.setattr(guard.socket, "getaddrinfo", lambda *a, **k: [(guard.socket.AF_INET, 1, 0, "", ("8.8.8.8", 0))])

    def make(deadline_at):
        transport = web_sources._WebTransport(deadline_at)
        transport._pool._network_backend._inner = backend
        made.append(transport)
        return transport

    monkeypatch.setattr(web_sources, "make_transport", make)
    return made


def test_a_connection_that_completes_after_the_deadline_never_sends_the_request(monkeypatch):
    stream = _FakeStream()
    made = _fake_network(monkeypatch, _FakeBackend(stream, lambda: made[0].gate.cancel.set()))
    result = _fetch("https://example.com/slow", seconds=30)
    assert result["status"] == "error" and result["error_code"] == "timeout"
    assert stream.closed.is_set()
    assert stream.writes == [] and stream.reads == 0


def test_endless_100_continue_replies_stop_once_the_deadline_has_passed(monkeypatch):
    stream = _FakeStream(b"HTTP/1.1 100 Continue\r\n\r\n")
    made = _fake_network(monkeypatch, _FakeBackend(stream))
    stream.after_reads = 100
    stream.after = lambda: made[0].gate.cancel.set()
    result = _fetch("https://example.com/continue", seconds=30)
    assert result["status"] == "error" and result["error_code"] == "timeout"
    assert stream.closed.is_set()
    assert stream.reads == 100 and len(stream.writes) >= 1


def test_every_socket_operation_refuses_once_the_deadline_has_passed():
    gate = web_sources._Gate(time.monotonic() - 1)
    stream = _FakeStream(b"x")
    wrapped = web_sources._DeadlineStream(stream, gate)
    with pytest.raises(httpcore.ReadTimeout):
        wrapped.read(10)
    with pytest.raises(httpcore.WriteTimeout):
        wrapped.write(b"GET")
    with pytest.raises(httpcore.ConnectTimeout):
        wrapped.start_tls(None)
    with pytest.raises(httpcore.ConnectTimeout):
        web_sources._DeadlineBackend(_FakeBackend(stream), gate).connect_tcp("8.8.8.8", 443)
    assert stream.writes == [] and stream.reads == 0


def test_a_cancelled_exchange_refuses_before_the_deadline():
    gate = web_sources._Gate(time.monotonic() + 60)
    wrapped = web_sources._DeadlineStream(_FakeStream(b"x"), gate)
    assert wrapped.read(10) == b"x"
    gate.cancel.set()
    with pytest.raises(httpcore.ReadTimeout):
        wrapped.read(10)


def test_every_input_position_gets_its_own_result_in_order(executor, monkeypatch):
    a, b = "https://example.com/a", "https://example.com/b"
    ctx = _context([a, b, a], [a, b, a])
    plan = executor.executor.plan(ctx)
    assert plan.payload["input"]["urls"] == [a, b, a]
    seen: list[str] = []

    def handler(request):
        seen.append(request.url.path)
        return _html(f"<title>{request.url.path}</title>")

    _serve(monkeypatch, handler)
    result = executor.executor.send(ctx, plan, AttemptRef("i", "a", 1, False))
    assert [item["url"] for item in result.output["results"]] == [a, b, a]
    assert [item["title"] for item in result.output["results"]] == ["/a", "/b", "/a"]
    assert result.provider_ref == "urls:3"
